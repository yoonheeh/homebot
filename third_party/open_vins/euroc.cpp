#include <boost/filesystem.hpp>
#include <charconv>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <opencv2/geometry.hpp>
#include <opencv2/imgcodecs.hpp>
#include <sstream>
#include <stdexcept>

#include "core/VioManager.h"
#include "state/State.h"
#include "utils/sensor_data.h"

namespace {
namespace fs = boost::filesystem;

struct Sample {
  int64_t ns;
  std::string data;
};

std::vector<Sample> read_samples(const fs::path &path) {
  std::ifstream input(path.string());
  std::string line;
  std::vector<Sample> rows;
  while (std::getline(input, line)) {
    if (line.empty() || line.front() == '#') continue;
    if (line.back() == '\r') line.pop_back();
    int64_t ns;
    const auto end = line.data() + line.size();
    auto [p, error] = std::from_chars(line.data(), end, ns);
    if (error != std::errc() || p == end || *p != ',' || ns <= 0 ||
        (!rows.empty() && ns <= rows.back().ns))
      throw std::runtime_error("Invalid timestamp in " + path.string() + ": " +
                               line);
    rows.push_back({ns, line.substr(p - line.data() + 1)});
  }
  if (input.bad() || rows.empty())
    throw std::runtime_error("Cannot read " + path.string());
  return rows;
}

void replay(const std::string &config, const fs::path &root,
            const fs::path &output) {
  const auto left = read_samples(root / "cam0/data.csv");
  const auto right = read_samples(root / "cam1/data.csv");
  const auto imu = read_samples(root / "imu0/data.csv");
  if (left.size() != right.size())
    throw std::runtime_error("Unequal camera counts");

  auto parser = std::make_shared<ov_core::YamlParser>(config);
  ov_msckf::VioManagerOptions options;
  options.print_and_load(parser);
  if (!parser->successful()) throw std::runtime_error("Cannot load " + config);
  options.num_opencv_threads = 0;
  options.use_multi_threading_pubs = false;
  options.use_multi_threading_subs = false;
  ov_msckf::VioManager estimator(options);

  fs::create_directories(output);
  std::ofstream csv;
  csv.exceptions(std::ios::badbit | std::ios::failbit);
  csv.open((output / "poses.csv").string());
  csv << "camera_ns,imu_s,imu_count,initialized,fresh,x,y,z,qx,qy,qz,qw\n"
      << std::setprecision(17);
  auto seconds = [&](int64_t ns) { return (ns - left.front().ns) * 1e-9; };
  size_t j = 0;
  for (size_t i = 0; i < left.size(); ++i) {
    if (left[i].ns != right[i].ns)
      throw std::runtime_error("Unpaired stereo timestamp " +
                               std::to_string(left[i].ns));
    ov_core::CameraData frame;
    frame.timestamp = seconds(left[i].ns);
    for (int id : {0, 1}) {
      const auto &name = (id ? right : left)[i].data;
      const auto path = root / (id ? "cam1/data" : "cam0/data") / name;
      auto image = cv::imread(path.string(), cv::IMREAD_GRAYSCALE);
      if (image.size() != cv::Size(752, 480))
        throw std::runtime_error("Missing or invalid image " + path.string());
      frame.sensor_ids.push_back(id);
      frame.images.push_back(image);
      frame.masks.push_back(cv::Mat::zeros(image.size(), CV_8UC1));
    }

    // Buffer one frame ahead so propagation can interpolate across the
    // exposure.
    const auto until = i + 1 < left.size() ? left[i + 1].ns : imu.back().ns;
    while (j < imu.size() && imu[j].ns <= until) {
      ov_core::ImuData sample;
      sample.timestamp = seconds(imu[j].ns);
      std::istringstream values(imu[j].data);
      char comma;
      for (int k = 0; k < 6; ++k) {
        double value;
        if ((k && (!(values >> comma) || comma != ',')) || !(values >> value) ||
            !std::isfinite(value))
          throw std::runtime_error("Invalid IMU sample " +
                                   std::to_string(imu[j].ns));
        (k < 3 ? sample.wm : sample.am)(k % 3) = value;
      }
      estimator.feed_measurement_imu(sample);
      ++j;
    }
    estimator.feed_measurement_camera(frame);
    const auto state = estimator.get_state();
    const bool initialized = estimator.initialized();
    const bool fresh = initialized && state->_timestamp == frame.timestamp;
    csv << left[i].ns << ','
        << frame.timestamp + state->_calib_dt_CAMtoIMU->value()(0) << ',' << j
        << ',' << initialized << ',' << fresh;
    if (fresh) {
      const auto position = state->_imu->pos();
      const auto q = state->_imu->quat();
      for (int k = 0; k < 3; ++k) csv << ',' << position[k];
      for (int k = 0; k < 4; ++k) csv << ',' << q[k];
    } else {
      csv << ",,,,,,,";
    }
    csv << '\n';
  }
  csv.close();
}
}  // namespace

int main(int argc, char **argv) {
  try {
    if (argc != 4) throw std::runtime_error("Usage: euroc CONFIG MAV0 OUTPUT");
    replay(argv[1], argv[2], argv[3]);
    return 0;
  } catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
  }
}

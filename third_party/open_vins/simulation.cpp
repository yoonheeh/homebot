#include <opencv2/geometry.hpp>

#include <cmath>
#include <boost/filesystem.hpp>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <optional>
#include <utility>
#include <vector>
#include <stdexcept>

#include "core/VioManager.h"
#include "sim/Simulator.h"
#include "state/State.h"
#include "utils/print.h"
#include "utils/sensor_data.h"

namespace {
struct Frame {
  double time;
  std::vector<int> cameras;
  std::vector<std::vector<std::pair<size_t, Eigen::VectorXf>>> features;
};

void simulate(const std::string &config, const boost::filesystem::path &trajectory,
              const boost::filesystem::path &directory) {
  auto parser = std::make_shared<ov_core::YamlParser>(config);
  ov_msckf::VioManagerOptions options;
  options.print_and_load(parser);
  options.print_and_load_simulation(parser);
  if (!parser->successful())
    throw std::runtime_error("Failed to load " + config);
  options.sim_traj_path = trajectory.string();
  options.num_opencv_threads = 0;
  options.use_multi_threading_pubs = false;
  options.use_multi_threading_subs = false;

  ov_msckf::Simulator simulator(options);
  ov_msckf::VioManager estimator(options);
  const double offset = simulator.get_true_parameters().calib_camimu_dt;
  Eigen::Matrix<double, 17, 1> truth;
  if (!simulator.get_state(simulator.current_timestamp() + 1.0 / options.sim_freq_imu, truth))
    throw std::runtime_error("Missing initial IMU state");
  truth(0) -= offset;
  estimator.initialize_with_gt(truth);

  const auto path = directory / (trajectory.stem().string() + ".csv");
  std::ofstream csv;
  csv.exceptions(std::ios::failbit | std::ios::badbit);
  csv.open(path.string());
  csv << "imu_s,true_x,true_y,true_z,est_x,est_y,est_z,position_m,orientation_deg,velocity_mps\n"
      << std::setprecision(17);
  Eigen::Vector3d squares = Eigen::Vector3d::Zero();
  size_t count = 0;
  std::optional<Frame> pending;
  while (simulator.ok()) {
    ov_core::ImuData imu;
    if (simulator.get_next_imu(imu.timestamp, imu.wm, imu.am))
      estimator.feed_measurement_imu(imu);

    Frame next;
    if (!simulator.get_next_cam(next.time, next.cameras, next.features))
      continue;
    // As in run_simulation.cpp, wait one frame for IMU data past the exposure.
    const auto previous = std::exchange(pending, std::move(next));
    if (!previous)
      continue;
    const auto &frame = *previous;
    estimator.feed_measurement_simulation(frame.time, frame.cameras, frame.features);
    const auto state = estimator.get_state();
    const double time = frame.time + offset;
    if (state->_timestamp != frame.time || !simulator.get_state(time, truth))
      throw std::runtime_error("Missing estimate or truth at " + std::to_string(time));

    const auto position = state->_imu->pos();
    const auto expected = truth.segment<3>(5);
    Eigen::Quaterniond q, q_true;
    q.coeffs() = state->_imu->quat();
    q_true.coeffs() = truth.segment<4>(1);
    const Eigen::Vector3d errors((position - expected).norm(),
                                 q.angularDistance(q_true) * 180.0 / std::acos(-1.0),
                                 (state->_imu->vel() - truth.segment<3>(8)).norm());
    if (!errors.allFinite())
      throw std::runtime_error("Nonfinite error at " + std::to_string(time));
    squares += errors.cwiseAbs2();
    ++count;
    csv << time;
    for (int i = 0; i < 3; ++i) csv << ',' << expected(i);
    for (int i = 0; i < 3; ++i) csv << ',' << position(i);
    for (int i = 0; i < 3; ++i) csv << ',' << errors(i);
    csv << '\n';
  }
  csv.close();
  if (!count)
    throw std::runtime_error("No camera updates");
  std::cout << path << " samples=" << count << " RMSE (m, deg, m/s): "
            << (squares / count).cwiseSqrt().transpose() << std::endl;
}
}  // namespace

int main(int argc, char **argv) {
  if (argc != 5) {
    std::cerr << "Usage: simulation CONFIG CORRIDOR ARL OUTPUT_DIRECTORY\n";
    return 1;
  }
  try {
    ov_core::Printer::setPrintLevel("WARNING");
    boost::filesystem::create_directories(argv[4]);
    for (int i : {2, 3})
      simulate(argv[1], argv[i], argv[4]);
  } catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
  }
}

#include <cmath>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <opencv2/geometry.hpp>
#include <stdexcept>

#include "cam/CamRadtan.h"
#include "core/VioManager.h"
#include "state/State.h"
#include "state/StateHelper.h"
#include "utils/quat_ops.h"
#include "utils/sensor_data.h"

namespace {
// The pinned manager exposes this decision to subclasses. Capture uses
// synchronous camera updates with ZUPT enabled throughout the run.
class LiveEstimator final : public ov_msckf::VioManager {
 public:
  using ov_msckf::VioManager::VioManager;
  bool used_zero_velocity_update() const { return did_zupt_update; }
};

// oak_live.py writes ASCII measurements and two fixed-size grayscale images
// immediately after each frame header. Keep estimator logging off the CSV.
double number() {
  double x;
  if (!(std::cin >> x) || !std::isfinite(x))
    throw std::runtime_error("Invalid or truncated sensor input");
  return x;
}

ov_msckf::VioManagerOptions configure() {
  ov_msckf::VioManagerOptions o{};
  o.state_options.num_cameras = o.init_options.num_cameras = 2;
  o.use_aruco = false;
  o.use_multi_threading_pubs = o.use_multi_threading_subs = false;
  o.num_opencv_threads = 0;
  o.try_zupt = true;  // Allow normal initialization while stationary.
  o.vec_dw << 1, 0, 0, 1, 0, 1;
  o.vec_da = o.vec_dw;
  o.vec_tg.setZero();
  o.q_GYROtoIMU << 0, 0, 0, 1;
  o.q_ACCtoIMU = o.q_GYROtoIMU;
  for (int id : {0, 1}) {
    auto camera = std::make_shared<ov_core::CamRadtan>(640, 400);
    Eigen::VectorXd k = Eigen::VectorXd::Zero(8);
    for (int i = 0; i < 4; ++i) k(i) = number();
    camera->set_value(k);
    o.camera_intrinsics[id] = camera;
    Eigen::Matrix<double, 3, 4> transform;
    for (int row = 0; row < 3; ++row)
      for (int col = 0; col < 4; ++col) transform(row, col) = number();
    Eigen::VectorXd pose(7);
    pose << ov_core::rot_2_quat(transform.leftCols<3>()), transform.col(3);
    o.camera_extrinsics[id] = pose;
  }
  o.init_options.camera_intrinsics = o.camera_intrinsics;
  o.init_options.camera_extrinsics = o.camera_extrinsics;
  return o;
}
}  // namespace

int main(int argc, char **argv) try {
  std::ofstream stream;
  const bool status = argc == 4 && std::string(argv[2]) == "--pose-status-fd";
  if (status || (argc == 4 && std::string(argv[2]) == "--pose-fd")) {
    stream.exceptions(std::ios::failbit | std::ios::badbit);
    stream.open(std::string("/dev/fd/") + argv[3]);
    stream << std::setprecision(17);
  } else if (argc != 2) {
    throw std::runtime_error(
        "Usage: live poses.csv [--pose-fd FD | --pose-status-fd FD]");
  }
  std::cin.tie(nullptr);
  std::ofstream csv;
  csv.exceptions(std::ios::failbit | std::ios::badbit);
  csv.open(argv[1]);
  csv << "device_s,x_m,y_m,z_m,qx,qy,qz,qw,initialized\n"
      << std::setprecision(17);
  auto options = configure();
  LiveEstimator estimator(options);
  double first = -1, imu = -1, camera = -1;
  double first_camera = -1;
  bool visual = false;
  int poses = 0, frames = 0;
  char type;
  while (std::cin >> type && type != 'E') {
    double t = number();
    if (type == 'I') {
      if (t <= imu) throw std::runtime_error("IMU time reversed");
      if (first < 0) first = t;
      imu = t;
      ov_core::ImuData sample;
      sample.timestamp = t;
      for (int i = 0; i < 3; ++i) sample.wm(i) = number();
      for (int i = 0; i < 3; ++i) sample.am(i) = number();
      estimator.feed_measurement_imu(sample);
      continue;
    }
    if (type != 'F' || std::cin.get() != '\n' || t <= camera || first < 0 ||
        t <= first || t >= imu)
      throw std::runtime_error("Invalid frame or missing IMU coverage");
    camera = t;
    ov_core::CameraData frame;
    frame.timestamp = t;
    for (int id : {0, 1}) {
      cv::Mat image(400, 640, CV_8UC1);
      if (!std::cin.read(reinterpret_cast<char *>(image.data), image.total()))
        throw std::runtime_error("Truncated stereo pair");
      frame.sensor_ids.push_back(id);
      frame.images.push_back(image);
      frame.masks.push_back(cv::Mat::zeros(image.size(), CV_8UC1));
    }
    if (++frames == 1) first_camera = t;
    estimator.feed_measurement_camera(frame);
    const auto state = estimator.get_state();
    // Zero-velocity updates can advance the initialized IMU state before
    // OpenVINS has completed its first visual update. Expose both stages.
    if (estimator.initialized_time() < 0 || state->_timestamp != t) continue;
    const auto p = state->_imu->pos();
    const auto q = state->_imu->quat();
    if (!p.allFinite() || !q.allFinite() || std::abs(q.norm() - 1) > 1e-5)
      throw std::runtime_error("Invalid pose");
    if (++poses == 1)
      std::cerr << "First fresh pose at frame " << frames << " after "
                << t - first_camera << " s from first image\n";
    if (!visual && estimator.initialized()) {
      visual = true;
      std::cerr << "First full visual update at frame " << frames << " after "
                << t - first_camera << " s from first image\n";
    }
    auto write_pose = [&](std::ostream &out) {
      out << t << ',' << p.x() << ',' << p.y() << ',' << p.z() << ',' << q(0)
          << ',' << q(1) << ',' << q(2) << ',' << q(3) << ','
          << estimator.initialized();
    };
    write_pose(csv);
    csv << std::endl;
    if (stream.is_open()) {
      const auto cov = ov_msckf::StateHelper::get_marginal_covariance(
          state, {state->_imu->p(), state->_imu->q()});
      write_pose(stream);
      for (int i = 0; i < 6; ++i) stream << ',' << cov(i, i);
      if (status) stream << ',' << estimator.used_zero_velocity_update();
      stream << std::endl;
    }
  }
  if (!std::cin) throw std::runtime_error("Capture stopped unexpectedly");
  std::cerr << "frames=" << frames << " poses=" << poses << '\n';
  return poses >= 2 ? 0 : 1;
} catch (const std::exception &e) {
  std::cerr << e.what() << '\n';
  return 1;
}

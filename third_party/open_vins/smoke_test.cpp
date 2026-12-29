#include <opencv2/geometry.hpp>

#include <iostream>
#include <memory>

#include "cam/CamRadtan.h"
#include "core/VioManager.h"
#include "core/VioManagerOptions.h"
#include "state/State.h"

int main() {
  ov_msckf::VioManagerOptions options{};
  options.use_stereo = false;
  options.use_aruco = false;

  // One undistorted camera at the IMU origin, with identity IMU calibration.
  auto camera = std::make_shared<ov_core::CamRadtan>(640, 480);
  Eigen::Matrix<double, 8, 1> intrinsics;
  intrinsics << 400, 400, 320, 240, 0, 0, 0, 0;
  camera->set_value(intrinsics);
  options.camera_intrinsics.emplace(0, camera);
  options.camera_extrinsics[0] = Eigen::VectorXd::Zero(7);
  options.camera_extrinsics[0](3) = 1;
  options.vec_dw << 1, 0, 0, 1, 0, 1;
  options.vec_da = options.vec_dw;
  options.vec_tg.setZero();
  options.q_GYROtoIMU << 0, 0, 0, 1;
  options.q_ACCtoIMU = options.q_GYROtoIMU;

  // The initializer validates its own copy of the camera configuration.
  options.init_options.use_stereo = options.use_stereo;
  options.init_options.camera_intrinsics = options.camera_intrinsics;
  options.init_options.camera_extrinsics = options.camera_extrinsics;

  ov_msckf::VioManager manager(options);
  const auto state = manager.get_state();
  if (!state || !state->_imu || state->_cam_intrinsics.size() != 1 ||
      !state->_cam_intrinsics.at(0)->value().isApprox(intrinsics)) {
    std::cerr << "OpenVINS did not load the expected camera and IMU state\n";
    return 1;
  }
  std::cout << "OpenVINS smoke test passed\n";
  return 0;
}

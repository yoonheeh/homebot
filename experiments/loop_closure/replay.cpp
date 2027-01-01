// Standalone host experiment. See README.md for the fixture's frame convention.
#include <rtabmap/core/Rtabmap.h>
#include <rtabmap/core/SensorData.h>

#include <algorithm>
#include <iomanip>
#include <iostream>
#include <opencv2/imgproc.hpp>
#include <sstream>
#include <stdexcept>

using rtabmap::Transform;

int main(int argc, char** argv) try {
  const bool linear = argc == 5 && std::string(argv[4]) == "--linear";
  if (argc != 4 && !linear)
    throw std::runtime_error(
        "Usage: replay map|loc database first_texture [--linear]");
  const bool mapping = std::string(argv[1]) == "map";
  if (!mapping && std::string(argv[1]) != "loc")
    throw std::runtime_error("bad mode");
  cv::setNumThreads(1);
  rtabmap::Rtabmap slam;
  rtabmap::ParametersMap parameters{
      {"Mem/IncrementalMemory", mapping ? "true" : "false"},
      {"Mem/InitWMWithAllNodes", "true"},
      {"Mem/LocalizationReadOnly", "true"},
      {"Mem/STMSize", "5"},
      {"RGBD/ProximityBySpace", "false"},
      {"RGBD/ProximityByTime", "false"},
      {"RGBD/LinearUpdate", "0"},
      {"RGBD/AngularUpdate", "0"},
      {"RGBD/StartAtOrigin", "false"},
      {"Rtabmap/LoopThr", "0.11"}};
  if (linear) {
    parameters["Kp/NNStrategy"] = "0";
    parameters["Vis/CorNNType"] = "0";
  }
  slam.init(parameters, argv[2]);
  const rtabmap::CameraModel camera(400, 400, 320, 240);
  const cv::Mat depth(480, 640, CV_16UC1, cv::Scalar(2000));
  std::string line;
  std::getline(std::cin, line);
  if (line != "device_s,x_m,y_m,z_m,qx,qy,qz,qw,initialized")
    throw std::runtime_error("bad header");
  std::cout << std::setprecision(17);
  int frame = 0;
  double previous = -1;
  while (std::getline(std::cin, line)) {
    std::replace(line.begin(), line.end(), ',', ' ');
    std::istringstream row(line);
    double t, x, y, z, qx, qy, qz, qw;
    int ready;
    if (!(row >> t >> x >> y >> z >> qx >> qy >> qz >> qw >> ready) ||
        t <= previous)
      throw std::runtime_error("bad pose or time");
    previous = t;
    if (!ready) continue;
    // JPL world-to-IMU xyzw gives the same coefficients for Hamilton
    // IMU-to-world.
    Transform local(x, y, z, qx, qy, qz, qw);
    int seed = std::stoi(argv[3]) + frame++ % 24;
    cv::Mat image(depth.size(), CV_8UC1);
    cv::RNG(seed).fill(image, cv::RNG::UNIFORM, 0, 256);
    cv::GaussianBlur(image, image, {5, 5}, 1.2);
    if (!slam.process(rtabmap::SensorData(image, depth, camera, 0, t), local,
                      0.001f, 0.0001f))
      throw std::runtime_error("frame rejected");
    Transform pose = slam.getMapCorrection() * local;
    std::cout << "RESULT " << t << " " << slam.getLoopClosureId() << " "
              << pose.x() << " " << pose.y() << " " << pose.z() << " "
              << Eigen::AngleAxisf(pose.getQuaternionf()).angle() << "\n";
  }
  slam.close(mapping);
  return 0;
} catch (const std::exception& e) {
  std::cerr << e.what() << "\n";
  return 1;
}

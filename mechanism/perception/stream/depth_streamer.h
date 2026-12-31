#pragma once

#include "base_streamer.h"

class DepthStreamer : public BaseStreamer {
 private:
  int stream_fps_;
  uint16_t width_, height_;

 public:
  DepthStreamer(homebot::Session& session, const std::string& key,
                int stream_fps, uint16_t width, uint16_t height)
      : BaseStreamer(session, key),
        stream_fps_(stream_fps),
        width_(width),
        height_(height) {}

  void setupPipeline(dai::Pipeline& pipeline) override {
    auto monoLeft = pipeline.create<dai::node::Camera>()->build(
        dai::CameraBoardSocket::CAM_B);
    auto monoRight = pipeline.create<dai::node::Camera>()->build(
        dai::CameraBoardSocket::CAM_C);

    auto stereo = pipeline.create<dai::node::StereoDepth>();

    // TODO: set custom width and height??
    // auto monoLeftOut = monoLeft->requestFullResolutionOutput(std::nullopt,
    // (float)stream_fps_, false); auto monoRightOut =
    // monoRight->requestFullResolutionOutput(std::nullopt, (float)stream_fps_,
    // false);

    auto monoLeftOut = monoLeft->requestOutput(
        std::make_pair(width_, height_), std::nullopt, dai::ImgResizeMode::CROP,
        (float)stream_fps_, std::nullopt);
    auto monoRightOut = monoRight->requestOutput(
        std::make_pair(width_, height_), std::nullopt, dai::ImgResizeMode::CROP,
        (float)stream_fps_, std::nullopt);
    monoLeftOut->link(stereo->left);
    monoRightOut->link(stereo->right);

    stereo->setRectification(true);
    stereo->setExtendedDisparity(true);
    stereo->setLeftRightCheck(true);

    auto disparityQueue = stereo->disparity.createOutputQueue();

    loop_function_ = [this, disparityQueue](dai::Pipeline* current_pipeline) {
      std::cout << "Depth Camera ready at " << stream_fps_ << " FPS..."
                << std::endl;

      while (current_pipeline->isRunning() && !quitEvent) {
        auto disparity = disparityQueue->tryGet<dai::ImgFrame>();
        if (!disparity) {
          std::this_thread::sleep_for(std::chrono::milliseconds(2));
          continue;
        }
        const auto& bytes = disparity->getData();
        if (!publisher_.send(bytes.data(), bytes.size())) {
          std::cerr << "Failed to publish depth frame\n";
          quitEvent = true;
        }
      }
    };
  }
};

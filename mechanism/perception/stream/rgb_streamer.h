#pragma once

#include "base_streamer.h"

class RgbStreamer : public BaseStreamer {
 private:
  int stream_fps_;
  uint16_t width_, height_;

 public:
  RgbStreamer(homebot::Session& session, const std::string& key, int stream_fps,
              uint16_t width, uint16_t height)
      : BaseStreamer(session, key),
        stream_fps_(stream_fps),
        width_(width),
        height_(height) {}

  void setupPipeline(dai::Pipeline& pipeline) override {
    auto cam = pipeline.create<dai::node::Camera>()->build();
    auto videoQueue =
        cam->requestOutput(std::make_pair(width_, height_),
                           dai::ImgFrame::Type::NV12, dai::ImgResizeMode::CROP,
                           (float)stream_fps_, std::nullopt)
            ->createOutputQueue();

    auto controlQueue = cam->inputControl.createInputQueue();

    // Capture the queues into the lambda and use Pipeline pointer
    loop_function_ = [this, videoQueue,
                      controlQueue](dai::Pipeline* current_pipeline) {
      auto ctrl = std::make_shared<dai::CameraControl>();
      ctrl->setManualExposure(20000, 400);
      ctrl->setManualWhiteBalance(4500);
      ctrl->setManualFocus(80);
      controlQueue->send(ctrl);

      std::cout << "RGB Camera ready at " << stream_fps_ << " FPS..."
                << std::endl;
      while (current_pipeline->isRunning() && !quitEvent) {
        auto videoIn = videoQueue->tryGet<dai::ImgFrame>();
        if (!videoIn) {
          std::this_thread::sleep_for(std::chrono::milliseconds(2));
          continue;
        }
        const auto& bytes = videoIn->getData();
        // The topic carries only bytes. I420 has the same size as NV12.
        if (videoIn->getType() != dai::ImgFrame::Type::NV12 ||
            videoIn->getWidth() != width_ || videoIn->getHeight() != height_ ||
            videoIn->getStride() != width_ ||
            bytes.size() != static_cast<size_t>(width_) * height_ * 3 / 2) {
          std::cerr << "Expected packed NV12 " << width_ << "x" << height_
                    << ", got type " << static_cast<int>(videoIn->getType())
                    << " " << videoIn->getWidth() << "x" << videoIn->getHeight()
                    << " stride " << videoIn->getStride() << " bytes "
                    << bytes.size() << "\n";
          quitEvent = true;
          break;
        }
        if (!publisher_.send(bytes.data(), bytes.size())) {
          std::cerr << "Failed to publish rgb frame\n";
          quitEvent = true;
        }
      }
    };
  }
};

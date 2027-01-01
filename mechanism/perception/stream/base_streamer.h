#pragma once

#include <atomic>
#include <depthai/depthai.hpp>
#include <functional>
#include <iostream>
#include <string>
#include <thread>
#include <vector>

#include "mechanism/perception/stream/camera.h"

// Shared global kill switch
extern std::atomic<bool> quitEvent;

class BaseStreamer {
 protected:
  homebot::CameraPublisher publisher_;

  std::thread worker_thread_;
  std::function<void(dai::Pipeline*)> loop_function_;

 public:
  BaseStreamer(homebot::Session& session, const std::string& key)
      : publisher_(session, key) {}

  virtual ~BaseStreamer() { stop(); }

  // Inheriting classes must implement this to attach their nodes to the
  // pipeline
  virtual void setupPipeline(dai::Pipeline& pipeline) = 0;

  // Starts the worker thread executing the derived class's processing loop
  void start(dai::Pipeline* pipeline) {
    if (loop_function_) {
      worker_thread_ = std::thread(loop_function_, pipeline);
    }
  }

  // Safely joins the worker thread
  void stop() {
    if (worker_thread_.joinable()) {
      worker_thread_.join();
    }
  }
};

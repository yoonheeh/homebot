#include <atomic>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <opencv2/imgcodecs.hpp>
#include <opencv2/imgproc.hpp>
#include <thread>

#include "data_collector/Collector.hpp"
#include "mechanism/perception/stream/camera.h"
#include "train/data_collector/wheel_receiver.h"

namespace fs = std::filesystem;

// The Hardware implementation of the Writer
class DiskDatasetWriter : public IDatasetWriter {
 public:
  DiskDatasetWriter(const std::string& directory) : dir_(directory) {
    fs::create_directories(dir_);
    metadata_.open(dir_ + "/metadata.csv");
    metadata_ << "timestamp,frame_id,v_left,v_right,prompt\n";
  }

  ~DiskDatasetWriter() {
    if (metadata_.is_open()) metadata_.close();
  }

  void saveImage(const std::string& filename, const cv::Mat& image) override {
    cv::imwrite(dir_ + "/" + filename, image);
  }

  void logFrame(double ts, const std::string& fname, float l, float r,
                const std::string& prompt) override {
    metadata_ << std::fixed << std::setprecision(4) << ts << "," << fname << ","
              << l << "," << r << "," << prompt << "\n";
  }

 private:
  std::string dir_;
  std::ofstream metadata_;
};

// --- Threads ---
void control_subscriber_thread(DataCollectorCore& core,
                               std::atomic<bool>& running) {
  homebot::receiveWheels(core, running);
}

void camera_subscriber_thread(DataCollectorCore& core,
                              std::atomic<bool>& running) {
  homebot::receiveRgb(running, [&](std::vector<uint8_t>& msg) {
    auto now = std::chrono::system_clock::now();
    double ts = std::chrono::duration<double>(now.time_since_epoch()).count();
    cv::Mat image;
    constexpr int width = 640, height = 400;
    if (msg.size() == width * height * 3 / 2) {
      cv::Mat nv12(height * 3 / 2, width, CV_8UC1, msg.data());
      cv::cvtColor(nv12, image, cv::COLOR_YUV2BGR_NV12);
    } else if (msg.size() == 640 * 480 * 3) {
      image = cv::Mat(480, 640, CV_8UC3, msg.data()).clone();
    } else if (!msg.empty()) {
      image = cv::imdecode(msg, cv::IMREAD_COLOR);
    }
    if (!image.empty()) {
      core.onCameraMessage(image, ts);
    } else {
      std::cerr << "Could not decode image payload of size: " << msg.size()
                << " bytes.\n";
    }
  });
}

int main() {
  std::string prompt;
  std::cout << "Enter prompt: ";
  std::getline(std::cin, prompt);

  auto now_time = std::time(nullptr);
  std::stringstream dir_name;
  dir_name << "episode_"
           << std::put_time(std::localtime(&now_time), "%Y%m%d_%H%M%S");

  DiskDatasetWriter writer(dir_name.str());
  DataCollectorCore core(writer, prompt);

  std::atomic<bool> running(true);
  std::thread t1(control_subscriber_thread, std::ref(core), std::ref(running));
  std::thread t2(camera_subscriber_thread, std::ref(core), std::ref(running));

  std::cout << "Recording... Press ENTER to stop.\n";
  std::cin.ignore();
  running = false;

  t1.join();
  t2.join();
  return 0;
}

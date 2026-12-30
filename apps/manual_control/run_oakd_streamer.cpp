#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <atomic>
#include <chrono>
#include <csignal>
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <depthai/depthai.hpp>
#include <fstream>
#include <iostream>
#include <memory>
#include <nlohmann/json.hpp>
#include <thread>
#include <zmq.hpp>

#include "mechanism/perception/stream/depth_streamer.h"
#include "mechanism/perception/stream/rgb_streamer.h"

using json = nlohmann::json;

std::atomic<bool> quitEvent(false);

void signalHandler(int) { quitEvent = true; }

// The manual runner has no notification socket. Under systemd the main
// process sends a heartbeat only when both publishers have advanced.
void notifySystemd(const char* message) {
  const char* path = std::getenv("NOTIFY_SOCKET");
  if (!path) return;

  sockaddr_un addr{};
  addr.sun_family = AF_UNIX;
  const size_t length = std::strlen(path);
  if (length == 0 || length >= sizeof(addr.sun_path)) return;
  std::memcpy(addr.sun_path, path, length);
  if (path[0] == '@') addr.sun_path[0] = 0;

  int fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC, 0);
  if (fd < 0) {
    perror("notify socket");
    return;
  }
  if (sendto(fd, message, std::strlen(message), MSG_DONTWAIT,
             reinterpret_cast<sockaddr*>(&addr),
             offsetof(sockaddr_un, sun_path) + length) < 0) {
    perror("notify systemd");
  }
  close(fd);
}

int main() {
  signal(SIGTERM, signalHandler);
  signal(SIGINT, signalHandler);

  // Initialize unified resources
  zmq::context_t zmq_context(1);
  std::shared_ptr<dai::Device> device = std::make_shared<dai::Device>();
  dai::Pipeline pipeline(device);

  // Load config
  std::ifstream f("vision_config.json");
  if (!f.is_open()) {
    std::cerr << "[Error] Could not find vision_config.json!" << std::endl;
    return 1;
  }

  // Parse the file into the JSON object
  json config = json::parse(f);

  int rgb_width = config["rgb"]["width"];
  int rgb_height = config["rgb"]["height"];
  int depth_width = config["depth"]["width"];
  int depth_height = config["depth"]["height"];
  std::string rgb_ipc = config["pipeline"]["rgb_ipc"];
  std::string depth_ipc = config["pipeline"]["depth_ipc"];
  uint16_t rgb_fps = config["rgb"]["fps"];
  uint16_t depth_fps = config["depth"]["fps"];
  RgbStreamer rgb(zmq_context, rgb_ipc, rgb_fps, rgb_width, rgb_height);
  DepthStreamer depth(zmq_context, depth_ipc, depth_fps, depth_width,
                      depth_height);

  rgb.setupPipeline(pipeline);
  depth.setupPipeline(pipeline);

  std::cout << "Starting OAK-D Lite pipeline..." << std::endl;

  pipeline.start();

  rgb.start(&pipeline);
  depth.start(&pipeline);

  uint64_t last_rgb = 0, last_depth = 0;
  auto next_report = std::chrono::steady_clock::now();
  while (!quitEvent) {
    const auto now = std::chrono::steady_clock::now();
    const auto rgb_count = rgb.publishedFrames();
    const auto depth_count = depth.publishedFrames();
    if (now >= next_report && rgb_count > last_rgb &&
        depth_count > last_depth) {
      notifySystemd(
          last_rgb == 0
              ? "READY=1\nWATCHDOG=1\nSTATUS=Publishing RGB and disparity"
              : "WATCHDOG=1");
      last_rgb = rgb_count;
      last_depth = depth_count;
      next_report = now + std::chrono::seconds(2);
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
  }

  std::cout << "\nShutting down pipelines safely..." << std::endl;

  rgb.stop();
  depth.stop();

  pipeline.stop();
  pipeline.wait();

  return 0;
}

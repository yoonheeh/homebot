// HardwareImpl.hpp
#pragma once
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <termios.h>
#include <unistd.h>

#include <atomic>
#include <chrono>
#include <cstdio>
#include <string>
#include <thread>

#include "hardware_interfaces.h"
#include "infrastructure/zenoh/session.h"
#include "mechanism/common/telemetry.h"
#include "serial_motor_driver.h"

class RawTerminalGuard {
 public:
  RawTerminalGuard() {
    tcgetattr(STDIN_FILENO, &oldt_);
    struct termios newt = oldt_;
    newt.c_lflag &= ~(ICANON | ECHO);
    newt.c_cc[VMIN] = 0;
    newt.c_cc[VTIME] = 0;
    tcsetattr(STDIN_FILENO, TCSANOW, &newt);
  }
  ~RawTerminalGuard() { tcsetattr(STDIN_FILENO, TCSANOW, &oldt_); }

 private:
  struct termios oldt_;
};

class KeyboardInput : public IInputProvider {
 public:
  bool readChar(char& ch) override { return read(STDIN_FILENO, &ch, 1) > 0; }
};

// UDP Motor Driver implementation for Isaac Sim HIL Bridge
class IsaacSimMotorDriver : public IMotorDriver {
 public:
  IsaacSimMotorDriver(const std::string& ip = "127.0.0.1", int port = 5005) {
    sock_ = socket(AF_INET, SOCK_DGRAM, 0);
    server_addr_.sin_family = AF_INET;
    server_addr_.sin_port = htons(port);
    inet_pton(AF_INET, ip.c_str(), &server_addr_.sin_addr);
  }

  ~IsaacSimMotorDriver() override {
    if (sock_ >= 0) {
      close(sock_);
    }
  }

  void sendVelocityCommand(float left_target, float right_target) override {
    std::string payload =
        std::to_string(left_target) + "," + std::to_string(right_target);
    sendto(sock_, payload.c_str(), payload.length(), 0,
           reinterpret_cast<struct sockaddr*>(&server_addr_),
           sizeof(server_addr_));
  }

 private:
  int sock_ = -1;
  struct sockaddr_in server_addr_ {};
};

// Recording is optional. The control loop never opens a session, allocates a
// message or waits for a subscriber. A slow sender skips superseded commands.
class WheelTelemetryPublisher : public ITelemetryPublisher {
 public:
  WheelTelemetryPublisher() noexcept {
    try {
      worker_ = std::thread([this] {
        try {
          run();
        } catch (...) {
          std::fputs("Wheel recording stopped\n", stderr);
        }
      });
    } catch (...) {
      std::fputs("Cannot start wheel recording\n", stderr);
    }
  }

  ~WheelTelemetryPublisher() override {
    stop_ = true;
    if (worker_.joinable()) worker_.join();
  }

  void publishAction(float left, float right) noexcept override {
    latest_.store({left, right});
    pending_ = true;
  }

 private:
  struct Pair {
    float left, right;
  };
  static_assert(std::atomic<Pair>::is_always_lock_free);
  std::atomic<Pair> latest_{Pair{}};
  std::atomic<bool> pending_{false}, stop_{false};
  std::thread worker_;

  void run() {
    using namespace homebot;
    bool warned = false;
    while (!stop_) {
      Session session;
      if (session.open(Stream::Wheel, Role::Publisher)) {
        publish(session);
        return;
      }
      if (!warned) {
        std::fputs("Cannot open wheel recording socket, retrying\n", stderr);
        warned = true;
      }
      std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }
  }

  void publish(homebot::Session& session) {
    z_view_keyexpr_t key;
    if (z_view_keyexpr_from_str(&key, homebot::kWheelKey) != 0) return;
    z_put_options_t options;
    z_put_options_default(&options);
    options.congestion_control = Z_CONGESTION_CONTROL_DROP;
    while (!stop_) {
      if (!pending_.exchange(false)) {
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
        continue;
      }
      auto pair = latest_.load();
      auto json = "{\"v_left\": " + std::to_string(pair.left) +
                  ", \"v_right\": " + std::to_string(pair.right) + "}";
      z_owned_bytes_t payload;
      if (z_bytes_copy_from_str(&payload, json.c_str()) == 0)
        z_put(z_loan(session.handle), z_loan(key), z_move(payload), &options);
    }
  }
};

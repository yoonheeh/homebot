#pragma once
#include <unistd.h>

#include <atomic>
#include <cstring>
#include <string>
#include <thread>

#include "mechanism/common/telemetry.h"
#include "mechanism/common/telemetry_queue.h"

class DataReader {
 private:
  std::string port_name_;
  int fd_ = -1;
  std::atomic<bool> run_reader_{false};
  std::thread reader_thread_;
  TelemetryQueue<EncoderIMUTelemetry>& rx_queue_;

  void reader_loop() {
    PacketReader<EncoderIMUTelemetry> reader;
    EncoderIMUTelemetry incoming{};
    CommandDiagnostics diagnostics{};
    while (run_reader_) {
      uint8_t c;
      if (read(fd_, &c, 1) > 0) {
        if (reader.feed(c, incoming, &diagnostics) == FrameResult::Valid)
          rx_queue_.push(incoming);
      } else {
        // Short sleep in microseconds to reduce CPU usage when no characters
        // are ready
        usleep(100);
      }
    }
  }

 public:
  DataReader(const std::string& port_name,
             TelemetryQueue<EncoderIMUTelemetry>& rx_queue)
      : port_name_(port_name), rx_queue_(rx_queue) {}

  ~DataReader() { stop(); }

  bool start() {
    fd_ = configure_serial(port_name_.c_str());
    if (fd_ < 0) return false;

    run_reader_ = true;
    reader_thread_ = std::thread([this]() { reader_loop(); });
    return true;
  }

  void stop() {
    run_reader_ = false;
    if (reader_thread_.joinable()) {
      reader_thread_.join();
    }
    if (fd_ >= 0) {
      close(fd_);
      fd_ = -1;
    }
  }
};

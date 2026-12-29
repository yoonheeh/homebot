#pragma once

#include <cstddef>
#include <utility>

#include "transport.h"

namespace ipc {
class Fd {
 public:
  explicit Fd(int fd = -1) : fd_(fd) {}
  Fd(Fd&& other) noexcept : fd_(std::exchange(other.fd_, -1)) {}
  ~Fd() { reset(); }
  void reset();
  int get() const { return fd_; }

 private:
  int fd_;
};

struct Channel {
  Fd reader, writer;
  static Channel pipe_pair();
  Channel(int read_fd, int write_fd);
};

// Nonblocking I/O for pipes and Unix streams. A short read on EOF is an error.
void write_all(int fd, const void* data, size_t size, Deadline until);
ReadResult read_until(int fd, void* data, size_t size, size_t& offset, Deadline until);

class StreamPublisher : public Publisher {
 public:
  explicit StreamPublisher(Fd fd) : fd_(std::move(fd)) {}
  void publish(Header header, const Payload& data, Deadline until) override;

 private:
  Fd fd_;
};

class StreamSubscriber : public Subscriber {
 public:
  explicit StreamSubscriber(Fd fd) : fd_(std::move(fd)) {}
  ReadResult receive_until(Header& header, Payload& data, Deadline until) override;

 private:
  Fd fd_;
  Header pending_{};
  size_t header_bytes_ = 0, payload_bytes_ = 0;
};
}  // namespace ipc

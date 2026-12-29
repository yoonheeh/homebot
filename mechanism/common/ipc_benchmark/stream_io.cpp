#include "stream_io.h"

#include <fcntl.h>
#include <poll.h>
#include <unistd.h>

#include <cerrno>
#include <stdexcept>
#include <system_error>

namespace ipc {
namespace {
[[noreturn]] void fail(const char* op) {
  throw std::system_error(errno, std::generic_category(), op);
}

bool ready(int fd, short events, Deadline until) {
  pollfd p{fd, events, 0};
  while (true) {
    auto remaining = until - std::chrono::steady_clock::now();
    if (remaining <= Deadline::duration::zero()) return false;
    auto ms = std::chrono::ceil<std::chrono::milliseconds>(remaining).count();
    int n = poll(&p, 1, static_cast<int>(ms));
    if (n >= 0) return n > 0;
    if (errno != EINTR) fail("poll");
  }
}
}  // namespace

void Fd::reset() {
  if (fd_ >= 0) close(std::exchange(fd_, -1));
}

Channel::Channel(int read_fd, int write_fd) : reader(read_fd), writer(write_fd) {
  for (auto fd : {read_fd, write_fd}) {
    int flags = fcntl(fd, F_GETFL);
    if (flags < 0 || fcntl(fd, F_SETFL, flags | O_NONBLOCK) < 0) fail("fcntl");
  }
}

Channel Channel::pipe_pair() {
  int pair[2];
  if (pipe(pair)) fail("pipe");
  return {pair[0], pair[1]};
}

void write_all(int fd, const void* data, size_t size, Deadline until) {
  auto p = static_cast<const char*>(data);
  while (size) {
    if (!ready(fd, POLLOUT, until)) throw std::runtime_error("write timeout");
    auto n = write(fd, p, size);
    if (n < 0 && (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK)) continue;
    if (n < 0) fail("write");
    if (!n) throw std::runtime_error("short write");
    p += n;
    size -= n;
  }
}

ReadResult read_until(int fd, void* data, size_t size, size_t& offset, Deadline until) {
  auto p = static_cast<char*>(data);
  while (offset < size) {
    if (!ready(fd, POLLIN, until)) return ReadResult::timeout;
    auto n = read(fd, p + offset, size - offset);
    if (n < 0 && (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK)) continue;
    if (n < 0) fail("read");
    if (!n) {
      if (offset) throw std::runtime_error("truncated frame");
      return ReadResult::closed;
    }
    offset += n;
  }
  return ReadResult::frame;
}

void StreamPublisher::publish(Header header, const Payload& data, Deadline until) {
  write_all(fd_.get(), &header, sizeof header, until);
  write_all(fd_.get(), data.data(), data.size(), until);
}

ReadResult StreamSubscriber::receive_until(Header& header, Payload& data, Deadline until) {
  auto result = read_until(fd_.get(), &pending_, sizeof pending_, header_bytes_, until);
  if (result != ReadResult::frame) return result;
  result = read_until(fd_.get(), data.data(), data.size(), payload_bytes_, until);
  if (result == ReadResult::closed) throw std::runtime_error("missing payload");
  if (result == ReadResult::frame) {
    header = pending_;
    header_bytes_ = payload_bytes_ = 0;
  }
  return result;
}
}  // namespace ipc

#include "local_transport.h"

#include <unistd.h>

#include <cerrno>
#include <stdexcept>
#include <system_error>

namespace ipc {
void write_all(int fd, const void* data, size_t size) {
  auto p = static_cast<const char*>(data);
  while (size) {
    auto n = write(fd, p, size);
    if (n < 0 && errno == EINTR) continue;
    if (n < 0) throw std::system_error(errno, std::generic_category(), "write");
    if (!n) throw std::runtime_error("short write");
    p += n;
    size -= n;
  }
}

void read_all(int fd, void* data, size_t size) {
  auto p = static_cast<char*>(data);
  while (size) {
    auto n = read(fd, p, size);
    if (n < 0 && errno == EINTR) continue;
    if (n < 0) throw std::system_error(errno, std::generic_category(), "read");
    if (!n) throw std::runtime_error("unexpected end of stream");
    p += n;
    size -= n;
  }
}

void send_frame(int fd, const Header& header, const std::vector<char>& payload) {
  write_all(fd, &header, sizeof header);
  write_all(fd, payload.data(), payload.size());
}

bool receive_frame(int fd, Header& header, std::vector<char>& payload) {
  read_all(fd, &header, sizeof header);
  if (header.id == UINT64_MAX) return false;
  read_all(fd, payload.data(), payload.size());
  return true;
}
}  // namespace ipc

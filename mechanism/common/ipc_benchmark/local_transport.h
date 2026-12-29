#pragma once

#include <stddef.h>
#include <cstdint>
#include <vector>

namespace ipc {
// Both processes agree on the fixed payload length before starting.
struct Header {
  uint64_t id, sent_ns;
};

void send_frame(int fd, const Header& header, const std::vector<char>& payload);
bool receive_frame(int fd, Header& header, std::vector<char>& payload);
void write_all(int fd, const void* data, size_t size);
void read_all(int fd, void* data, size_t size);
}  // namespace ipc

#pragma once

#include <string_view>

#include "mechanism/common/ipc_benchmark/transport.h"

namespace ipc {
void cleanup_zenoh_shm();
std::unique_ptr<TransportFactory> zenoh(std::string_view mode,
                                        uint16_t port = 27391);
}  // namespace ipc

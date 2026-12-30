#pragma once

#include <string_view>

#include "mechanism/common/ipc_benchmark/transport.h"

namespace ipc {
std::unique_ptr<TransportFactory> zenoh(std::string_view mode);
}

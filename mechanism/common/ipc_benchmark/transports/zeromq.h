#pragma once
#include "mechanism/common/ipc_benchmark/transport.h"

namespace ipc {
std::unique_ptr<TransportFactory> zeromq();
}

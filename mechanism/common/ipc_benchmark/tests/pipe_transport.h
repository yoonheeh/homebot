#pragma once

#include "mechanism/common/ipc_benchmark/transport.h"

namespace ipc {
enum class Scenario {
  clean,
  reorder,
  drop_all,
  delayed,
  fail_send,
  stall_setup,
  stall_exit,
  exit_early,
};

std::unique_ptr<TransportFactory> pipe_transport(Scenario scenario = Scenario::clean);
}  // namespace ipc

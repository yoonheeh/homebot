#pragma once

#include <nlohmann/json.hpp>

#include "transport.h"

namespace ipc {
struct Settings {
  uint64_t bytes, hz, count;
  std::chrono::milliseconds timeout{5000};
};

// Call before starting threads. The parent publishes and returns the report.
nlohmann::json run_benchmark(const Settings& settings, TransportFactory& factory);
}  // namespace ipc

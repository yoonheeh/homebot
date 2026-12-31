#pragma once

#include <nlohmann/json.hpp>

#include "transport.h"

namespace ipc {
inline constexpr char wheel_json[] =
    R"({"v_left": 1.000000, "v_right": 2.000000})";

struct CpuUsage {
  uint64_t sender_ns{}, receiver_ns{};
};

struct Settings {
  uint64_t bytes, hz, count;
  std::chrono::milliseconds timeout{5000};
  bool wheel = false;
  CpuUsage* cpu = nullptr;
  std::string trace_dir{};
};

// Call before starting threads. The parent publishes and returns the report.
nlohmann::json run_benchmark(const Settings& settings,
                             TransportFactory& factory);
}  // namespace ipc

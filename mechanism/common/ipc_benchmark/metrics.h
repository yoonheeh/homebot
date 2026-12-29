#pragma once

#include <cstdint>
#include <nlohmann/json.hpp>
#include <vector>

namespace ipc {
struct Receipt {
  uint64_t id, sent_ns, received_ns;
};

// Supply receipts in arrival order and times from the same monotonic clock.
nlohmann::json summarize(uint64_t sent, uint64_t payload_bytes, uint64_t start_ns,
                         uint64_t close_ns, const std::vector<Receipt>& receipts);
}  // namespace ipc

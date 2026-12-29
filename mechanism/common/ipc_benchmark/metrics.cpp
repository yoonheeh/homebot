#include "metrics.h"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace ipc {
nlohmann::json summarize(uint64_t sent, uint64_t payload_bytes, uint64_t start_ns,
                         uint64_t close_ns, const std::vector<Receipt>& receipts) {
  if (!sent || close_ns < start_ns) throw std::invalid_argument("invalid run");
  std::vector<bool> seen(sent);
  std::vector<double> delays;
  double variation = 0;
  uint64_t end_ns = start_ns;
  for (const auto& r : receipts) {
    if (r.received_ns > close_ns) continue;
    if (r.id >= sent || r.sent_ns < start_ns || r.received_ns < r.sent_ns ||
        r.received_ns < end_ns)
      throw std::invalid_argument("invalid receipt");
    if (seen[r.id]) continue;
    seen[r.id] = true;
    end_ns = r.received_ns;
    double us = (r.received_ns - r.sent_ns) / 1000.0;
    if (!delays.empty()) variation += std::abs(us - delays.back());
    delays.push_back(us);
  }
  const auto n = delays.size();
  nlohmann::json result = {{"sent", sent}, {"received", n}, {"lost", sent - n},
                           {"loss_fraction", double(sent - n) / sent},
                           {"bytes_per_second", 0}, {"jitter_us", nullptr},
                           {"p50_us", nullptr}, {"p95_us", nullptr},
                           {"p99_us", nullptr}, {"max_us", nullptr}};
  if (!n) return result;
  if (end_ns == start_ns)
    result["bytes_per_second"] = nullptr;
  else
    result["bytes_per_second"] = 1e9 * payload_bytes * n / (end_ns - start_ns);
  if (n > 1) result["jitter_us"] = variation / (n - 1);
  std::sort(delays.begin(), delays.end());
  auto rank = [&](size_t percent) { return delays[(percent * n - 1) / 100]; };
  result["p50_us"] = rank(50);
  result["p95_us"] = rank(95);
  result["p99_us"] = rank(99);
  result["max_us"] = delays.back();
  return result;
}
}  // namespace ipc

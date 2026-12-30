#pragma once

#include <chrono>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace ipc {
using Deadline = std::chrono::steady_clock::time_point;
struct Header {
  uint64_t id, sent_ns;
};
using Payload = std::vector<char>;
enum class ReadResult { frame, timeout, closed };

// Methods throw on errors and must honor the deadline. Probes used during
// setup must never reach receive_until as measurements.
struct Publisher {
  virtual ~Publisher() = default;
  virtual void publish(Header header, const Payload& data, Deadline until) = 0;
};

struct Subscriber {
  virtual ~Subscriber() = default;
  virtual bool last_shared() const { return false; }
  // Fill the whole fixed-size payload. Preserve partial reads across timeouts.
  virtual ReadResult receive_until(Header& header, Payload& data,
                                   Deadline until) = 0;
};

// One factory per run. Prepare shared addresses or descriptors before fork.
// Each process opens its own endpoint and releases the unused end in setup.
struct TransportFactory {
  virtual ~TransportFactory() = default;
  virtual std::string endpoint() const { return {}; }
  virtual const char* name() const = 0;
  virtual std::unique_ptr<Publisher> publisher(Deadline until) = 0;
  virtual std::unique_ptr<Subscriber> subscriber(Deadline until) = 0;
};
}  // namespace ipc

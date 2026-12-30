#include "benchmark_runner.h"

#include <poll.h>
#include <signal.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cerrno>
#include <cstdio>
#include <exception>
#include <fstream>
#include <stdexcept>
#include <system_error>
#include <thread>

#include "metrics.h"
#include "stream_io.h"

namespace ipc {
namespace {
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
constexpr uint64_t second = 1000000000;

struct Completion {
  uint64_t start_ns, sent, close_ns;
};

uint64_t now_ns(clockid_t clock = CLOCK_MONOTONIC) {
  timespec t;
  if (clock_gettime(clock, &t))
    throw std::system_error(errno, std::generic_category(), "clock_gettime");
  return t.tv_sec * second + t.tv_nsec;
}

void require_read(int fd, void* data, size_t size, Deadline until) {
  size_t offset = 0;
  auto status = read_until(fd, data, size, offset, until);
  if (status == ReadResult::timeout)
    throw std::runtime_error("control timeout");
  if (status == ReadResult::closed) throw std::runtime_error("peer exited");
}

void save(const Settings& s, const char* file, const nlohmann::json& value) {
  std::ofstream out;
  out.exceptions(std::ios::badbit | std::ios::failbit);
  out.open(s.trace_dir + "/" + file);
  out << value.dump();
  out.close();
}

// Preserve incomplete evidence on orderly failures without masking the error.
template <class Events>
struct PartialTrace {
  const Settings& settings;
  const char* file;
  const Events& events;
  ~PartialTrace() {
    if (settings.trace_dir.empty() || !std::uncaught_exceptions()) return;
    try {
      save(settings, file, events);
    } catch (const std::exception& e) {
      std::fprintf(stderr, "partial trace: %s\n", e.what());
    }
  }
};

// The coordinator publishes start by atomic rename after all three handshakes.
uint64_t await_start(const Settings& s, pid_t sender,
                     TransportFactory& factory) {
  save(s, sender == getpid() ? "ready" : "receiver-ready",
       {{"sender", sender},
        {"pid", getpid()},
        {"endpoint", factory.endpoint()}});
  const auto limit = Clock::now() + s.timeout;
  while (Clock::now() < limit) {
    uint64_t start;
    if (std::ifstream(s.trace_dir + "/../start") >> start) {
      auto now = now_ns();
      if (start <= now || start - now > second * 3)
        throw std::runtime_error("invalid start time");
      // Receive before the first send, even if the first frame is delivered
      // immediately.
      if (sender == getpid())
        std::this_thread::sleep_for(std::chrono::nanoseconds(start - now));
      return start;
    }
    std::this_thread::sleep_for(1ms);
  }
  throw std::runtime_error("missing start time");
}

nlohmann::json send_run(const Settings& s, TransportFactory& factory, int done,
                        int replies) {
  Payload data(s.bytes, 'x');
  if (s.wheel) std::copy_n(wheel_json, s.bytes, data.begin());
  auto publisher = factory.publisher(Clock::now() + s.timeout);
  char ready;
  require_read(replies, &ready, 1, Clock::now() + s.timeout);
  if (ready != 'R') throw std::runtime_error("invalid readiness reply");

  Completion completion{};
  std::vector<uint64_t> sends;
  PartialTrace<decltype(sends)> partial{s, "partial-sends.json", sends};
  if (!s.trace_dir.empty()) sends.reserve(s.count);
  const auto start =
      s.trace_dir.empty() ? 0 : await_start(s, getpid(), factory);
  const auto cpu_start = s.cpu ? now_ns(CLOCK_PROCESS_CPUTIME_ID) : 0;
  const auto origin = Clock::now();
  for (uint64_t id = 0; id < s.count; ++id) {
    if (start) {
      auto target = start + id * second / s.hz;
      auto now = now_ns();
      if (target > now)
        std::this_thread::sleep_for(std::chrono::nanoseconds(target - now));
    } else
      std::this_thread::sleep_until(
          origin + std::chrono::nanoseconds(id * second / s.hz));
    // A publisher may still accept messages after its subscriber has died.
    pollfd peer{replies, POLLIN, 0};
    int state;
    do {
      state = poll(&peer, 1, 0);
    } while (state < 0 && errno == EINTR);
    if (state < 0)
      throw std::system_error(errno, std::generic_category(), "poll");
    if (state) throw std::runtime_error("receiver exited during send");
    const auto deadline = Clock::now() + s.timeout;
    const auto stamp = now_ns();
    publisher->publish({id, stamp}, data, deadline);
    if (start) sends.push_back(stamp);
    if (!id) completion.start_ns = stamp;
    ++completion.sent;
  }
  completion.close_ns = now_ns() + second;
  if (s.cpu) s.cpu->sender_ns = now_ns(CLOCK_PROCESS_CPUTIME_ID) - cpu_start;
  write_all(done, &completion, sizeof completion, Clock::now() + s.timeout);

  // Keep the publisher alive until the receiver acknowledges with its report.
  const auto deadline = Clock::now() + 1s + s.timeout;
  uint32_t size;
  require_read(replies, &size, sizeof size, deadline);
  if (size > 65536) throw std::runtime_error("invalid report length");
  std::string report(size, '\0');
  require_read(replies, report.data(), size, deadline);
  if (s.cpu)
    require_read(replies, &s.cpu->receiver_ns, sizeof(uint64_t), deadline);
  if (start)
    save(s, "sender.json",
         {{"send", sends},
          {"endpoint", factory.endpoint()},
          {"cutoff", completion.close_ns},
          {"start", start}});
  return nlohmann::json::parse(report);
}

void receive_run(const Settings& s, TransportFactory& factory, int done,
                 int replies, pid_t sender) {
  Payload data(s.bytes);
  std::vector<Receipt> receipts;
  receipts.reserve(s.count);
  std::vector<bool> seen(s.count);
  std::vector<std::array<uint64_t, 4>> trace;
  PartialTrace<decltype(trace)> partial{s, "partial-receipts.json", trace};
  if (!s.trace_dir.empty()) trace.reserve(s.count);
  auto subscriber = factory.subscriber(Clock::now() + s.timeout);
  write_all(replies, "R", 1, Clock::now() + s.timeout);
  if (!s.trace_dir.empty()) await_start(s, sender, factory);
  const auto cpu_start = s.cpu ? now_ns(CLOCK_PROCESS_CPUTIME_ID) : 0;
  Completion completion{};
  bool finished = false;
  Header header{};
  while (true) {
    // Completion may overtake data or arrive after all frames. It is a single
    // atomic pipe write, independent of the measured transport.
    if (!finished) {
      auto n = read(done, &completion, sizeof completion);
      if (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)
        throw std::system_error(errno, std::generic_category(), "completion");
      if (n >= 0) {
        if (n != sizeof completion || completion.sent != s.count)
          throw std::runtime_error("incomplete send");
        finished = true;
      }
    }
    if (finished && s.trace_dir.empty() && receipts.size() == s.count) break;
    auto until = Clock::now() + 10ms;
    if (finished) {
      const auto now = now_ns();
      if (now > completion.close_ns) break;
      until = std::min(until, Clock::now() + std::chrono::nanoseconds(
                                                 completion.close_ns - now));
    }
    const auto result = subscriber->receive_until(header, data, until);
    if (result == ReadResult::timeout) continue;
    if (result == ReadResult::closed) {
      if (!finished) {
        require_read(done, &completion, sizeof completion,
                     Clock::now() + s.timeout);
        if (completion.sent != s.count)
          throw std::runtime_error("incomplete send");
      }
      break;
    }
    const auto stamp = now_ns();
    if (header.id >= s.count || data.size() != s.bytes)
      throw std::runtime_error("invalid frame");
    if (!s.trace_dir.empty())
      trace.push_back(
          {header.id, header.sent_ns, stamp, subscriber->last_shared()});
    if (!seen[header.id]) {
      seen[header.id] = true;
      receipts.push_back({header.id, header.sent_ns, stamp});
    }
  }

  const auto cpu_ns = s.cpu ? now_ns(CLOCK_PROCESS_CPUTIME_ID) - cpu_start : 0;
  if (!s.trace_dir.empty()) save(s, "receiver.json", trace);
  auto result = summarize(completion.sent, s.bytes, completion.start_ns,
                          completion.close_ns, receipts);
  result.update({{"transport", factory.name()},
                 {"sender_pid", sender},
                 {"receiver_pid", getpid()},
                 {"payload_bytes", s.bytes},
                 {"rate_hz", s.hz},
                 {"grace_ms", 1000}});
  const auto report = result.dump();
  const uint32_t size = report.size();
  const auto until = Clock::now() + s.timeout;
  write_all(replies, &size, sizeof size, until);
  write_all(replies, report.data(), size, until);
  if (s.cpu) write_all(replies, &cpu_ns, sizeof cpu_ns, until);
}

void wait_for_child(pid_t child, Deadline until) {
  int status;
  while (true) {
    const auto result = waitpid(child, &status, WNOHANG);
    if (result == child) {
      if (!WIFEXITED(status) || WEXITSTATUS(status))
        throw std::runtime_error("receiver failed");
      return;
    }
    if (result < 0 && errno != EINTR)
      throw std::system_error(errno, std::generic_category(), "waitpid");
    if (Clock::now() >= until)
      throw std::runtime_error("receiver exit timeout");
    std::this_thread::sleep_for(1ms);
  }
}

struct IgnoreBrokenPipe {
  decltype(SIG_IGN) previous = signal(SIGPIPE, SIG_IGN);
  ~IgnoreBrokenPipe() { signal(SIGPIPE, previous); }
};
}  // namespace

nlohmann::json run_benchmark(const Settings& s, TransportFactory& factory) {
  if ((s.wheel && s.bytes != sizeof wheel_json - 1) || !s.bytes || !s.hz ||
      !s.count || s.count > 1000000 || s.bytes > 16777216 || s.hz > 1000000 ||
      s.timeout <= 0ms)
    throw std::invalid_argument("invalid benchmark settings");
  IgnoreBrokenPipe guard;
  auto done = Channel::pipe_pair();
  auto replies = Channel::pipe_pair();
  const auto sender = getpid();
  const auto child = fork();
  if (child < 0)
    throw std::system_error(errno, std::generic_category(), "fork");
  if (!child) {
    done.writer.reset();
    replies.reader.reset();
    try {
      receive_run(s, factory, done.reader.get(), replies.writer.get(), sender);
      _exit(0);
    } catch (const std::exception& e) {
      std::fprintf(stderr, "receiver: %s\n", e.what());
      _exit(1);
    }
  }
  done.reader.reset();
  replies.writer.reset();
  nlohmann::json report;
  try {
    report = send_run(s, factory, done.writer.get(), replies.reader.get());
    wait_for_child(child, Clock::now() + s.timeout);
  } catch (...) {
    int status;
    // Only signal a child we still own.
    pid_t state;
    do {
      state = waitpid(child, &status, WNOHANG);
    } while (state < 0 && errno == EINTR);
    if (!state) {
      kill(child, SIGKILL);
      while (waitpid(child, &status, 0) < 0 && errno == EINTR) {
      }
    }
    throw;
  }
  return report;
}
}  // namespace ipc

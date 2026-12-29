#include "local_transport.h"
#include "metrics.h"

#include <signal.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include <cerrno>
#include <charconv>
#include <chrono>
#include <exception>
#include <iostream>
#include <stdexcept>
#include <string_view>
#include <system_error>
#include <thread>

namespace ipc {
constexpr uint64_t second = 1000000000;
struct Settings {
  uint64_t bytes, hz, count;
};

uint64_t parse(std::string_view arg, uint64_t limit) {
  uint64_t value;
  const auto end = arg.data() + arg.size();
  auto result = std::from_chars(arg.data(), end, value);
  if (result.ec != std::errc{} || result.ptr != end || !value || value > limit)
    throw std::invalid_argument("expected integer in 1.." + std::to_string(limit));
  return value;
}

uint64_t now_ns() {
  timespec t;
  if (clock_gettime(CLOCK_MONOTONIC, &t))
    throw std::system_error(errno, std::generic_category(), "clock_gettime");
  return t.tv_sec * second + t.tv_nsec;
}

void send_run(int fd, const Settings& s) {
  std::vector<char> data(s.bytes, 'x');
  char ready;
  read_all(fd, &ready, 1);
  const auto origin = std::chrono::steady_clock::now();
  uint64_t start = 0;
  for (uint64_t id = 0; id < s.count; ++id) {
    std::this_thread::sleep_until(origin + std::chrono::nanoseconds(id * second / s.hz));
    const auto stamp = now_ns();
    if (!id) start = stamp;
    send_frame(fd, {id, stamp}, data);
  }
  // The ordered stream guarantees all payloads precede the end marker.
  const Header end{UINT64_MAX, now_ns() + second};
  write_all(fd, &end, sizeof end);
  write_all(fd, &start, sizeof start);
}

void receive_run(int fd, const Settings& s, pid_t sender) {
  std::vector<char> data(s.bytes);
  std::vector<Receipt> receipts;
  receipts.reserve(s.count);
  write_all(fd, "R", 1);
  Header h;
  while (receive_frame(fd, h, data)) {
    const auto stamp = now_ns();
    if (receipts.size() >= s.count) throw std::runtime_error("extra frame");
    receipts.push_back({h.id, h.sent_ns, stamp});
  }
  uint64_t start;
  read_all(fd, &start, sizeof start);
  auto result = summarize(s.count, s.bytes, start, h.sent_ns, receipts);
  result.update({{"transport", "unix_stream"}, {"sender_pid", sender},
                 {"receiver_pid", getpid()}, {"payload_bytes", s.bytes},
                 {"rate_hz", s.hz}, {"grace_ms", 1000}});
  std::cout << result.dump() << std::endl;
  if (!std::cout) throw std::runtime_error("cannot write result");
}

int run(const Settings& s) {
  signal(SIGPIPE, SIG_IGN);
  int pair[2];
  if (socketpair(AF_UNIX, SOCK_STREAM, 0, pair))
    throw std::system_error(errno, std::generic_category(), "socketpair");
  // Bound each blocked operation without limiting the duration of a healthy run.
  const timeval timeout{5, 0};
  for (int fd : pair)
    for (int option : {SO_RCVTIMEO, SO_SNDTIMEO})
      if (setsockopt(fd, SOL_SOCKET, option, &timeout, sizeof timeout))
        throw std::system_error(errno, std::generic_category(), "setsockopt");
  const auto sender = getpid();
  const auto child = fork();
  if (child < 0) throw std::system_error(errno, std::generic_category(), "fork");
  if (!child) {
    close(pair[0]);
    receive_run(pair[1], s, sender);
    close(pair[1]);
    return 0;
  }
  close(pair[1]);
  std::exception_ptr failure;
  try {
    send_run(pair[0], s);
  } catch (...) {
    failure = std::current_exception();
  }
  close(pair[0]);
  int status;
  const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
  while (true) {
    if (failure) kill(child, SIGKILL);
    const auto result = waitpid(child, &status, failure ? 0 : WNOHANG);
    if (result == child) break;
    if (result < 0) {
      if (errno == EINTR) continue;
      throw std::system_error(errno, std::generic_category(), "waitpid");
    }
    if (std::chrono::steady_clock::now() >= deadline)
      failure = std::make_exception_ptr(std::runtime_error("receiver timed out"));
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
  }
  if (failure) std::rethrow_exception(failure);
  if (!WIFEXITED(status) || WEXITSTATUS(status))
    throw std::runtime_error("receiver failed or timed out");
  return 0;
}
}  // namespace ipc

int main(int argc, char** argv) {
  try {
    if (argc != 4)
      throw std::invalid_argument("usage: ipc_benchmark PAYLOAD_BYTES RATE_HZ COUNT");
    return ipc::run({ipc::parse(argv[1], 16777216), ipc::parse(argv[2], 1000000),
                     ipc::parse(argv[3], 1000000)});
  } catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
  }
}

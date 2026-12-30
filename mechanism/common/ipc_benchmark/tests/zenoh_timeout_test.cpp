#include <sys/wait.h>
#include <unistd.h>

#include <atomic>
#include <chrono>
#include <csignal>
#include <cstdio>
#include <stdexcept>
#include <string_view>
#include <thread>

#include "mechanism/common/ipc_benchmark/transports/zenoh.h"

using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;

int main() {
  auto factory = ipc::zenoh("zenoh_tcp");
  // Hold the listening pipe open without ever sending the readiness byte.
  const auto peer = fork();
  if (peer < 0) return 1;
  if (!peer) {
    sleep(2);
    _exit(0);
  }

  const auto deadline = Clock::now() + 150ms;
  bool timed_out = false;
  try {
    factory->publisher(deadline);
  } catch (const std::runtime_error& error) {
    const auto end = Clock::now();
    timed_out = std::string_view(error.what()) == "Zenoh setup failed" &&
                end >= deadline && end < deadline + 500ms;
  }
  int status;
  if (waitpid(peer, &status, 0) != peer || status != 0 || !timed_out) return 1;
  std::puts("Publisher respected setup deadline with silent peer");

  // Stop the entire subscriber, including its transport threads. Send more
  // than the loopback socket can hold and require bounded publication.
  factory = ipc::zenoh("zenoh_tcp");
  const auto child = fork();
  if (child < 0) return 1;
  if (!child) {
    auto receiver = factory->subscriber(Clock::now() + 5s);
    raise(SIGSTOP);
    receiver.reset();
    _exit(0);
  }
  std::atomic<bool> sent{false};
  std::thread resume;
  try {
    auto sender = factory->publisher(Clock::now() + 5s);
    if (waitpid(child, &status, WUNTRACED) != child || !WIFSTOPPED(status))
      return 1;
    const ipc::Payload frame(614400, 'x');
    const auto until = Clock::now() + 5s;
    resume = std::thread([child, until, &sent] {
      while (!sent && Clock::now() < until) std::this_thread::sleep_for(10ms);
      kill(child, SIGCONT);
    });
    for (unsigned i = 0; i < 128; ++i) sender->publish({i, 0}, frame, until);
    sent = Clock::now() < until;
    resume.join();
  } catch (const std::exception& error) {
    std::fprintf(stderr, "%s\n", error.what());
    kill(child, SIGKILL);
    if (resume.joinable()) resume.join();
  }
  if (waitpid(child, &status, 0) != child || status != 0 || !sent) return 1;
  std::puts(
      "128 depth puts returned within five seconds with subscriber stopped");
}

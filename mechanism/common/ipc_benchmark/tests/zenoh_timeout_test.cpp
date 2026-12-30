#include <sys/wait.h>
#include <unistd.h>

#include <chrono>
#include <cstdio>
#include <stdexcept>
#include <string_view>

#include "mechanism/common/ipc_benchmark/transports/zenoh.h"

int main() {
  using namespace std::chrono_literals;
  using Clock = std::chrono::steady_clock;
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
}

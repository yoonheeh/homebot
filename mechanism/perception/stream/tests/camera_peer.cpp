// Exercise the same sender and pre-decode receiver as the two binaries.
#include <time.h>

#include <fstream>
#include <iostream>
#include <thread>

#include "mechanism/perception/stream/camera.h"

int main(int argc, char** argv) {
  std::ios::sync_with_stdio(false);
  if (argc == 1) {
    std::atomic<bool> running{true};
    std::thread reader([&] {
      homebot::receiveRgb(running, [](std::vector<uint8_t>& bytes) {
        std::cout << bytes.size() << '\n';
        std::cout
            .write(reinterpret_cast<const char*>(bytes.data()), bytes.size())
            .flush();
      });
    });
    std::cin.get();
    running = false;
    reader.join();
    return 0;
  }
  homebot::Session session;
  if (!session.open(homebot::Stream::Camera, homebot::Role::Publisher))
    return 1;
  homebot::CameraPublisher rgb(session, argv[1]), depth(session, argv[2]);
  // Only lifecycle publishers have a private metadata file. Keep the pipe
  // protocol and the bytes sent by all other tests unchanged.
  std::ofstream trace;
  if (argc == 4) {
    trace.open(argv[3], std::ios::app);
    if (!trace) return 1;
  }
  // Match Python's clock ID. steady_clock may have a different epoch on macOS.
  auto now = [] {
    timespec t{};
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000000LL + t.tv_nsec;
  };
  auto publish = [&](bool color, uint8_t* data, size_t size, int tick,
                     long long scheduled) {
    auto begin = now();
    bool ok = (color ? rgb : depth).send(data, size);
    if (trace.is_open()) {
      auto end = now();
      trace << (color ? "rgb " : "depth ") << tick << ' ' << scheduled << ' '
            << begin << ' ' << end << ' ' << ok << std::endl;
    }
    return ok;
  };
  std::cout << "ready" << std::endl;
  char stream;
  size_t count;
  while (std::cin >> stream >> count && std::cin.get() == '\n') {
    std::vector<uint8_t> bytes(count);
    if (!std::cin.read(reinterpret_cast<char*>(bytes.data()), count)) return 1;
    if (stream == 'p') {
      // Replay a pair from memory. Sending a megabyte over the test driver
      // pipe for every tick would measure pipe scheduling in the diagnostics.
      using namespace std::chrono;
      constexpr size_t rgb_size = 384000;
      if (count != rgb_size + 614400) return 1;
      auto epoch = now();
      auto start = steady_clock::now();
      for (int tick = 0; tick < 108; ++tick) {
        auto offset = microseconds(tick * 1000000 / 30);
        std::this_thread::sleep_until(start + offset);
        auto send_tick = [&](bool color, size_t first, size_t end) {
          // Tag both final bytes so a single corrupt byte cannot mimic a
          // different tick. Tick zero keeps the original fixture intact.
          bytes[end - 2] ^= tick;
          bytes[end - 1] ^= tick;
          bool ok = publish(color, bytes.data() + first, end - first, tick,
                            epoch + offset.count() * 1000);
          bytes[end - 2] ^= tick;
          bytes[end - 1] ^= tick;
          return ok;
        };
        if (tick % 2 == 0 && !send_tick(true, 0, rgb_size)) return 1;
        if (tick % 3 == 0 && !send_tick(false, rgb_size, count)) return 1;
      }
    } else if (!publish(stream == 'r', bytes.data(), count, -1, 0)) {
      return 1;
    }
    std::cout << "sent" << std::endl;
  }
}

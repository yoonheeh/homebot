// Exercise the same sender and pre-decode receiver as the two binaries.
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
      auto start = steady_clock::now();
      for (int tick = 0; tick < 108; ++tick) {
        std::this_thread::sleep_until(start +
                                      microseconds(tick * 1000000 / 30));
        if (tick % 2 == 0 && !rgb.send(bytes.data(), rgb_size)) return 1;
        if (tick % 3 == 0 &&
            !depth.send(bytes.data() + rgb_size, count - rgb_size))
          return 1;
      }
    } else if (!(stream == 'r' ? rgb : depth).send(bytes.data(), bytes.size()))
      return 1;
    std::cout << "sent" << std::endl;
  }
}

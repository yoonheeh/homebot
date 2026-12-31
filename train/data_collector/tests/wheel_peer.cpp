#include <cstdio>
#include <iostream>

#include "train/data_collector/wheel_receiver.h"

struct Recorder {
  void onControlMessage(float left, float right) {
    std::printf("%f,%f\n", left, right);
    std::fflush(stdout);
  }
};

// Use a separate subscription and literal key and payload. A coordinated
// change to both production endpoints must still fail this check.
void observe(const std::atomic<bool>& running) {
  using namespace homebot;
  Session session;
  z_view_keyexpr_t key;
  if (!session.open(Stream::Wheel, Role::Subscriber) ||
      z_view_keyexpr_from_str(&key, "homebot/control/wheels") != 0)
    std::abort();
  z_owned_closure_sample_t callback;
  z_closure_sample(
      &callback,
      [](z_loaned_sample_t* sample, void*) {
        z_owned_string_t text;
        if (z_bytes_to_string(z_sample_payload(sample), &text) != 0)
          std::abort();
        std::string_view data(z_string_data(z_loan(text)),
                              z_string_len(z_loan(text)));
        if (data == R"({"v_left": -9.500000, "v_right": 9.500000})")
          Recorder{}.onControlMessage(-9.5, 9.5);
        if (data == R"({"v_left": 9.500000, "v_right": -9.500000})")
          Recorder{}.onControlMessage(9.5, -9.5);
        z_drop(z_move(text));
      },
      nullptr, nullptr);
  z_owned_subscriber_t sub;
  if (z_declare_subscriber(z_loan(session.handle), &sub, z_loan(key),
                           z_move(callback), nullptr) != 0)
    std::abort();
  while (running) std::this_thread::sleep_for(std::chrono::milliseconds(10));
  z_drop(z_move(sub));
}

int main(int argc, char** argv) {
  std::atomic<bool> running{true};
  std::thread worker([&] {
    Recorder recorder;
    if (argc == 2 && std::string_view(argv[1]) == "independent")
      observe(running);
    else
      homebot::receiveWheels(recorder, running);
  });
  std::cin.get();
  running = false;
  worker.join();
}

#pragma once

#include <atomic>
#include <chrono>
#include <cmath>
#include <thread>

#include "infrastructure/zenoh/session.h"

namespace homebot {
template <class Receiver>
void receiveWheels(Receiver& receiver, const std::atomic<bool>& running) {
  using namespace std::chrono_literals;
  z_view_keyexpr_t key;
  if (z_view_keyexpr_from_str(&key, kWheelKey) != 0) return;
  while (running) {
    Session session;
    if (!session.open(Stream::Wheel, Role::Subscriber)) {
      std::this_thread::sleep_for(50ms);
      continue;
    }

    // The next frame needs only the latest complete pair.
    z_owned_closure_sample_t callback;
    z_owned_ring_handler_sample_t queue;
    z_ring_channel_sample_new(&callback, &queue, 1);
    z_owned_subscriber_t subscriber;
    if (z_declare_subscriber(z_loan(session.handle), &subscriber, z_loan(key),
                             z_move(callback), nullptr) != 0) {
      z_drop(z_move(queue));
      std::this_thread::sleep_for(50ms);
      continue;
    }
    while (running && session.connected()) {
      z_owned_sample_t sample;
      auto rc = z_ring_handler_sample_try_recv(z_loan(queue), &sample);
      if (rc == Z_CHANNEL_NODATA) {
        std::this_thread::sleep_for(5ms);
        continue;
      }
      if (rc != 0) break;

      z_owned_string_t text;
      auto result = z_bytes_to_string(z_sample_payload(z_loan(sample)), &text);
      z_drop(z_move(sample));
      if (result != 0) continue;
      const char* begin = z_string_data(z_loan(text));
      auto value = nlohmann::json::parse(
          begin, begin + z_string_len(z_loan(text)), nullptr, false);
      z_drop(z_move(text));
      if (!value.contains("v_left") || !value.contains("v_right") ||
          !value["v_left"].is_number() || !value["v_right"].is_number())
        continue;
      float left = value["v_left"].get<float>();
      float right = value["v_right"].get<float>();
      if (std::isfinite(left) && std::isfinite(right))
        receiver.onControlMessage(left, right);
    }
    z_drop(z_move(subscriber));
    z_drop(z_move(queue));
  }
}
}  // namespace homebot

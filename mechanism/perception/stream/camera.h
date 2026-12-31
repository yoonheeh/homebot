#pragma once

#include <atomic>
#include <chrono>
#include <stdexcept>
#include <thread>
#include <vector>

#include "infrastructure/zenoh/session.h"

namespace homebot {
inline constexpr char kRgbKey[] = "homebot/camera/rgb";

class CameraPublisher {
 public:
  CameraPublisher(Session& session, const std::string& name) {
    z_view_keyexpr_t key;
    z_publisher_options_t options;
    z_publisher_options_default(&options);
    options.congestion_control = Z_CONGESTION_CONTROL_DROP;
    if (z_view_keyexpr_from_str(&key, name.c_str()) != 0 ||
        z_declare_publisher(z_loan(session.handle), &publisher_, z_loan(key),
                            &options) != 0)
      throw std::runtime_error("Cannot publish " + name);
  }
  CameraPublisher(const CameraPublisher&) = delete;
  CameraPublisher& operator=(const CameraPublisher&) = delete;
  ~CameraPublisher() { z_drop(z_move(publisher_)); }

  bool send(const uint8_t* data, size_t size) {
    // DepthAI may reuse the frame as soon as the capture loop advances.
    z_owned_bytes_t payload;
    if (z_bytes_copy_from_buf(&payload, data, size) != 0) return false;
    return z_publisher_put(z_loan(publisher_), z_move(payload), nullptr) == 0;
  }

 private:
  z_owned_publisher_t publisher_;
};

// After SIGKILL the session and socket can both outlive the remote peer.
inline bool cameraConnected(Session& session) {
  if (!session.connected()) return false;
  bool found = false;
  z_owned_closure_zid_t inspect;
  z_closure_zid(
      &inspect,
      [](const z_id_t*, void* context) { *static_cast<bool*>(context) = true; },
      nullptr, &found);
  return z_info_peers_zid(z_loan(session.handle), z_move(inspect)) == 0 &&
         found;
}

template <class Consume>
void receiveRgb(const std::atomic<bool>& running, Consume consume) {
  using namespace std::chrono_literals;
  z_view_keyexpr_t key;
  if (z_view_keyexpr_from_str(&key, kRgbKey) != 0) return;
  while (running) {
    Session session;
    if (!session.open(Stream::Camera, Role::Subscriber)) {
      std::this_thread::sleep_for(50ms);
      continue;
    }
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
    while (running && cameraConnected(session)) {
      z_owned_sample_t sample;
      auto rc = z_ring_handler_sample_try_recv(z_loan(queue), &sample);
      if (rc == Z_CHANNEL_NODATA) {
        std::this_thread::sleep_for(5ms);
        continue;
      }
      if (rc != 0) break;
      const auto* payload = z_sample_payload(z_loan(sample));
      std::vector<uint8_t> bytes(z_bytes_len(payload));
      auto reader = z_bytes_get_reader(payload);
      auto count = z_bytes_reader_read(&reader, bytes.data(), bytes.size());
      z_drop(z_move(sample));
      if (count == bytes.size()) consume(bytes);
    }
    z_drop(z_move(subscriber));
    z_drop(z_move(queue));
  }
}
}  // namespace homebot

#include <chrono>
#include <thread>

#include "examples/zenoh/peer.h"
#include "examples/zenoh/sample.h"

using namespace std::chrono_literals;

std::optional<Sample> receive(z_owned_fifo_handler_sample_t& queue) {
  const auto deadline = std::chrono::steady_clock::now() + 45s;
  while (std::chrono::steady_clock::now() < deadline) {
    z_owned_sample_t sample;
    auto result = z_fifo_handler_sample_try_recv(z_loan(queue), &sample);
    if (result == Z_CHANNEL_NODATA) {
      std::this_thread::sleep_for(20ms);
      continue;
    }
    if (result != 0) break;
    z_owned_string_t text;
    auto rc = z_bytes_to_string(z_sample_payload(z_loan(sample)), &text);
    z_drop(z_move(sample));
    if (rc != 0) break;
    auto values =
        decode({z_string_data(z_loan(text)), z_string_len(z_loan(text))});
    z_drop(z_move(text));
    return values;
  }
  return std::nullopt;
}

int main(int argc, char** argv) {
  const bool tcp = argc == 2 && std::string_view(argv[1]) == "--tcp";
  if (argc != 1 && !tcp) {
    std::cerr << "Usage: subscriber [--tcp]\n";
    return 2;
  }
  Peer peer;
  if (!peer.open(Peer::Role::Subscriber, tcp)) return 1;
  z_owned_closure_sample_t callback;
  z_owned_fifo_handler_sample_t queue;
  z_fifo_channel_sample_new(&callback, &queue, 1);
  z_owned_subscriber_t subscriber;
  if (z_declare_subscriber(z_loan(peer.session), &subscriber, z_loan(peer.key),
                           z_move(callback), nullptr) != 0) {
    z_drop(z_move(queue));
    return 1;
  }
  std::cout << "Ready" << std::endl;
  auto values = receive(queue);
  z_drop(z_move(subscriber));
  z_drop(z_move(queue));
  if (!values) {
    std::cerr << "No valid sample received\n";
    return 1;
  }
  std::cout << "Received " << encode(*values) << std::endl;
}

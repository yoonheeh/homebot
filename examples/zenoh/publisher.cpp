#include <chrono>
#include <cmath>
#include <cstdlib>
#include <thread>

#include "examples/zenoh/peer.h"
#include "examples/zenoh/sample.h"

using namespace std::chrono_literals;

bool parse(const char* input, double& value) {
  char* end;
  value = std::strtod(input, &end);
  return end != input && *end == '\0' && std::isfinite(value);
}

bool publish(z_owned_publisher_t& publisher, const std::string& message) {
  const auto deadline = std::chrono::steady_clock::now() + 10s;
  while (std::chrono::steady_clock::now() < deadline) {
    z_matching_status_t status;
    if (z_publisher_get_matching_status(z_loan(publisher), &status) != 0)
      return false;
    if (status.matching) {
      z_owned_bytes_t payload;
      if (z_bytes_copy_from_str(&payload, message.c_str()) != 0) return false;
      return z_publisher_put(z_loan(publisher), z_move(payload), nullptr) == 0;
    }
    std::this_thread::sleep_for(20ms);
  }
  std::cerr << "No matching subscriber within 10 seconds\n";
  return false;
}

int main(int argc, char** argv) {
  const bool tcp = argc > 1 && std::string_view(argv[1]) == "--tcp";
  const int first = tcp ? 2 : 1;
  Sample sample;
  if (argc != first + 2 || !parse(argv[first], sample[0]) ||
      !parse(argv[first + 1], sample[1])) {
    std::cerr << "Usage: publisher [--tcp] X Y\n";
    return 2;
  }
  Peer peer;
  if (!peer.open(Peer::Role::Publisher, tcp)) return 1;
  z_owned_publisher_t publisher;
  if (z_declare_publisher(z_loan(peer.session), &publisher, z_loan(peer.key),
                          nullptr) != 0)
    return 1;
  const auto message = encode(sample);
  const bool sent = publish(publisher, message);
  z_drop(z_move(publisher));
  if (!sent) return 1;
  std::cout << "Published " << message << std::endl;
}

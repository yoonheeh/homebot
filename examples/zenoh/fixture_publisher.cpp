#include <chrono>
#include <cstdint>
#include <fstream>
#include <thread>
#include <vector>

#include "examples/zenoh/peer.h"

using namespace std::chrono_literals;
using Bytes = std::vector<uint8_t>;

Bytes fixture(const std::string& stream) {
  if (stream == "wheel") {
    const std::string json = R"({"v_left": 1.000000, "v_right": 2.000000})";
    return Bytes(json.begin(), json.end());
  }
  const bool rgb = stream == "rgb";
  Bytes data(rgb ? 640 * 400 * 3 / 2 : 640 * 480 * 2);
  for (size_t i = 0; i < data.size(); ++i)
    data[i] = rgb ? i % 256 : 255 - i % 256;
  return data;
}

bool sendFixture(z_owned_publisher_t& publisher, const Bytes& data) {
  const auto deadline = std::chrono::steady_clock::now() + 10s;
  bool submitted = false;
  while (std::chrono::steady_clock::now() < deadline) {
    z_matching_status_t status;
    if (z_publisher_get_matching_status(z_loan(publisher), &status) != 0)
      return false;
    // A successful put can leave fragments queued. Keep the session open
    // until the one-shot receiver drops its subscription after reading.
    if (submitted && !status.matching) return true;
    if (!submitted && status.matching) {
      z_owned_bytes_t payload;
      if (z_bytes_copy_from_buf(&payload, data.data(), data.size()) != 0)
        return false;
      if (z_publisher_put(z_loan(publisher), z_move(payload), nullptr) != 0)
        return false;
      submitted = true;
    }
    std::this_thread::sleep_for(20ms);
  }
  std::cerr << "Subscriber did not connect and disconnect within 10 seconds\n";
  return false;
}

int main(int argc, char** argv) {
  const std::string stream = argc > 1 ? argv[1] : "";
  if ((argc != 3 && argc != 4) ||
      (stream != "wheel" && stream != "rgb" && stream != "depth")) {
    std::cerr << "Usage: fixture_publisher wheel|rgb|depth SENT [INPUT]\n";
    return 2;
  }
  Bytes data = fixture(stream);
  if (argc == 4) {
    std::ifstream input(argv[3], std::ios::binary);
    if (!input.read(reinterpret_cast<char*>(data.data()), data.size()) ||
        input.peek() != EOF || input.bad()) {
      std::cerr << "Expected " << data.size() << " input bytes\n";
      return 2;
    }
  }
  Peer peer;
  if (!peer.open(Peer::Role::Publisher, false)) return 1;
  const std::string name = "homebot/examples/fixtures/" + stream;
  z_view_keyexpr_t key;
  if (z_view_keyexpr_from_str(&key, name.c_str()) != 0) return 1;
  z_owned_publisher_t publisher;
  if (z_declare_publisher(z_loan(peer.session), &publisher, z_loan(key),
                          nullptr) != 0)
    return 1;
  const bool sent = sendFixture(publisher, data);
  z_drop(z_move(publisher));
  if (!sent) return 1;
  std::ofstream output(argv[2], std::ios::binary);
  output.write(reinterpret_cast<const char*>(data.data()), data.size());
  output.close();
  if (!output) {
    std::cerr << "Cannot save sent payload\n";
    return 1;
  }
  std::cout << "Published " << name << " " << data.size() << " bytes\n";
}

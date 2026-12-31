#include <poll.h>
#include <unistd.h>
#include <zenoh.h>

#include <algorithm>
#include <chrono>
#include <cstring>
#include <iostream>
#include <mutex>
#include <nlohmann/json.hpp>
#include <vector>

namespace {
using Json = nlohmann::json;
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;

int64_t now() {
  timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec * 1000000000LL + t.tv_nsec;
}

void log_event(Json event) {
  static std::mutex mutex;
  std::lock_guard lock(mutex);
  std::cout << event.dump() << std::endl;
}

void check(int rc) {
  if (rc) throw std::runtime_error("Zenoh error " + std::to_string(rc));
}

struct Header {
  uint32_t generation, id;
  int64_t sent;
};
static_assert(sizeof(Header) == 16);

uint8_t pattern(Header h) { return (h.generation * 31 + h.id) % 251; }

void receive(z_loaned_sample_t* sample, void* context) {
  auto bytes = z_sample_payload(sample);
  const z_loaned_shm_t* backing = nullptr;
  bool shm = z_bytes_as_loaned_shm(bytes, &backing) == 0 && backing;
  auto reader = z_bytes_get_reader(bytes);
  auto length = z_bytes_reader_remaining(&reader);
  auto& data = *static_cast<std::vector<uint8_t>*>(context);
  Header h{};
  bool complete =
      length == sizeof h + data.size() &&
      z_bytes_reader_read(&reader, reinterpret_cast<uint8_t*>(&h), sizeof h) ==
          sizeof h &&
      z_bytes_reader_read(&reader, data.data(), data.size()) == data.size();
  auto received = now();
  bool valid = complete && std::all_of(data.begin(), data.end(),
                                       [expected = pattern(h)](uint8_t b) {
                                         return b == expected;
                                       });
  log_event({{"kind", "rx"},
             {"t", received},
             {"gen", h.generation},
             {"id", h.id},
             {"sent", h.sent},
             {"length", length},
             {"valid", valid},
             {"shm", shm}});
}

std::string take(z_owned_string_t& s) {
  std::string result(z_string_data(z_loan(s)), z_string_len(z_loan(s)));
  z_drop(z_move(s));
  return result;
}

void inspect(z_owned_session_t& session) {
  Json link = Json::array();
  bool negotiated = false;
  z_owned_closure_transport_t transports;
  z_closure_transport(
      &transports,
      [](z_loaned_transport_t* item, void* context) {
        *static_cast<bool*>(context) = z_transport_is_shm(item);
      },
      nullptr, &negotiated);
  check(z_info_transports(z_loan(session), z_move(transports)));
  z_owned_closure_link_t callback;
  z_closure_link(
      &callback,
      [](z_loaned_link_t* item, void* context) {
        auto& links = *static_cast<Json*>(context);
        z_owned_string_t src, dst;
        z_link_src(item, &src);
        z_link_dst(item, &dst);
        links.push_back({{"src", take(src)}, {"dst", take(dst)}});
      },
      nullptr, &link);
  check(z_info_links(z_loan(session), z_move(callback), nullptr));
  auto id = z_info_zid(z_loan(session));
  z_owned_string_t zid;
  z_id_to_string(&id, &zid);
  log_event({{"kind", "state"},
             {"t", now()},
             {"zid", take(zid)},
             {"links", link},
             {"negotiated", negotiated},
             {"closed", z_session_is_closed(z_loan(session))}});
}
}  // namespace

int main(int argc, char** argv) try {
  if (argc != 8) return 2;
  bool pub = std::string(argv[1]) == "pub",
       listen = std::string(argv[2]) == "listen";
  int size = std::stoi(argv[4]);
  if (size != 384000 && size != 614400) return 2;
  uint32_t generation = std::stoul(argv[5]);
  bool shared = std::string(argv[6]) == "shm";
  std::string fault = argv[7];
  Json config;
  config["mode"] = listen ? "peer" : "client";
  config["scouting"]["multicast"]["enabled"] = false;
  config["scouting"]["gossip"]["enabled"] = false;
  config["transport"]["link"]["protocols"] = {"tcp"};
  auto& shm = config["transport"]["shared_memory"];
  shm["enabled"] = shared;
  if (shared)
    shm["transport_optimization"] = {{"enabled", true},
                                     {"pool_size", 16777216},
                                     {"message_size_threshold", 4096}};
  auto& link = config[listen ? "listen" : "connect"];
  link["endpoints"] = {std::string("tcp/127.0.0.1:") + argv[3]};
  link["timeout_ms"] = listen ? 0 : -1;
  link["exit_on_failure"] = listen;
  z_owned_session_t session;
  z_owned_config_t settings;
  check(zc_config_from_str(&settings, config.dump().c_str()));
  check(z_open(&session, z_move(settings), nullptr));
  z_view_keyexpr_t key;
  check(z_view_keyexpr_from_str(&key, "homebot/benchmark/reconnect"));
  z_owned_subscriber_t sub;
  z_owned_publisher_t publisher;
  std::vector<uint8_t> data(size);
  if (pub)
    check(
        z_declare_publisher(z_loan(session), &publisher, z_loan(key), nullptr));
  else {
    z_owned_closure_sample_t cb;
    z_closure_sample(&cb, receive, nullptr, &data);
    check(z_declare_subscriber(z_loan(session), &sub, z_loan(key), z_move(cb),
                               nullptr));
  }
  inspect(session);
  pollfd input{STDIN_FILENO, POLLIN, 0};
  bool started = false;
  uint32_t id = 0;
  auto period = 1s / (size == 384000 ? 15.0 : 10.0);
  auto next = Clock::now();
  while (true) {
    if (poll(&input, 1, started ? 1 : 10) > 0) {
      char c;
      if (read(0, &c, 1) != 1) break;
      inspect(session);
    }
    if (!pub) continue;
    if (!started) {
      z_matching_status_t match;
      check(z_publisher_get_matching_status(z_loan(publisher), &match));
      if (!match.matching) continue;
      started = true;
      next = Clock::now();
    }
    if (Clock::now() < next) continue;
    next += std::chrono::duration_cast<Clock::duration>(period);
    Header h{generation, id++, 0};
    std::fill(data.begin(), data.end(), pattern(h));
    if (fault == "corrupt") data.back() ^= 1;
    auto* frame = new uint8_t[sizeof h + size];
    h.sent = now();
    std::memcpy(frame, &h, sizeof h);
    std::memcpy(frame + sizeof h, data.data(), size);
    z_owned_bytes_t bytes;
    check(z_bytes_from_buf(
        &bytes, frame, sizeof h + size,
        [](void* p, void*) { delete[] static_cast<uint8_t*>(p); }, nullptr));
    int rc = z_publisher_put(z_loan(publisher), z_move(bytes), nullptr);
    log_event({{"kind", "tx"},
               {"gen", generation},
               {"id", h.id},
               {"t", h.sent},
               {"rc", rc},
               {"done", now()}});
  }
  if (pub)
    z_drop(z_move(publisher));
  else
    z_drop(z_move(sub));
  z_drop(z_move(session));
  return 0;
} catch (const std::exception& e) {
  std::cerr << e.what() << std::endl;
  return 1;
}

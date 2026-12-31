#include <time.h>
#include <zenoh.h>

#include <atomic>
#include <chrono>
#include <cstring>
#include <functional>
#include <iostream>
#include <memory>
#include <mutex>
#include <nlohmann/json.hpp>
#include <thread>
#include <vector>
#include <zmq.hpp>

namespace {
using Json = nlohmann::json;
using namespace std::chrono_literals;
using Frame = std::vector<uint8_t>;
struct Header {
  uint64_t id, sent;
};

uint64_t nanos(clockid_t which = CLOCK_MONOTONIC) {
  timespec ts{};
  if (clock_gettime(which, &ts)) throw std::runtime_error("clock");
  return ts.tv_sec * 1000000000ULL + ts.tv_nsec;
}

void log_event(Json event) {
  static std::mutex output;
  std::lock_guard<std::mutex> lock(output);
  event["time"] = nanos();
  event["cpu"] = nanos(CLOCK_PROCESS_CPUTIME_ID);
  std::cout << event.dump() << std::endl;
}

void check(int rc, const char* msg) {
  if (rc) throw std::runtime_error(msg);
}

Frame frame(size_t size, uint64_t id) {
  Frame data(sizeof(Header) + size);
  for (size_t i = sizeof(Header); i < data.size(); ++i)
    data[i] = uint8_t((i * 31) ^ (i >> 8) ^ id ^ (id >> 8));
  return data;
}

// The slow reader holds the original sample until consumption or replacement.
struct Loan {
  z_owned_sample_t sample;
  explicit Loan(z_loaned_sample_t* s) { z_sample_clone(&sample, s); }
  ~Loan() { z_drop(z_move(sample)); }
};

struct Reader {
  size_t size;
  bool slow;
  std::mutex mutex;
  std::atomic<bool> skip{false};
  std::function<uint8_t()> held;
  uint64_t latest = 0;
  Reader(size_t bytes, bool delayed) : size(bytes), slow(delayed) {}
  void release(const char* action) {
    if (!held) return;
    Json record = {{"event", action}, {"id", latest}, {"depth", 0}};
    if (!std::strcmp(action, "take")) record["pixel"] = held();
    record["end"] = nanos();
    held = nullptr;
    log_event(record);
  }
  void receive(const void* data, size_t len, uint64_t arrival, const char* path,
               std::function<uint8_t()> owner) {
    if (len == 1) {
      log_event({{"event", "probe"}});
      return;
    }
    if (len != sizeof(Header) + size) throw std::runtime_error("length");
    Header h;
    std::memcpy(&h, data, sizeof h);
    auto expected = frame(size, h.id);
    std::memcpy(expected.data(), &h, sizeof h);
    bool valid = h.sent <= arrival && !std::memcmp(data, expected.data(), len);
    std::lock_guard<std::mutex> lock(mutex);
    if (skip.exchange(false)) return;
    release("drop");
    latest = h.id;
    held = std::move(owner);
    log_event({{"event", "receive"},
               {"id", h.id},
               {"sent", h.sent},
               {"arrival", arrival},
               {"held_since", nanos()},
               {"bytes", len},
               {"path", path},
               {"valid", valid},
               {"depth", 1}});
    if (!slow) release("take");
  }
  static void callback(z_loaned_sample_t* sample, void* context) noexcept {
    auto arrival = nanos();
    auto& self = *static_cast<Reader*>(context);
    auto bytes = z_sample_payload(sample);
    const z_loaned_shm_t* backing = nullptr;
    bool shared = !z_bytes_as_loaned_shm(bytes, &backing) && backing;
    auto reader = z_bytes_get_reader(bytes);
    Frame copy(z_bytes_reader_remaining(&reader));
    if (z_bytes_reader_read(&reader, copy.data(), copy.size()) != copy.size())
      std::terminate();
    self.receive(copy.data(), copy.size(), arrival, shared ? "shm" : "tcp",
                 [loan = std::make_shared<Loan>(sample)] {
                   auto input = z_bytes_get_reader(
                       z_sample_payload(z_loan(loan->sample)));
                   uint8_t prefix[sizeof(Header) + 1];
                   if (z_bytes_reader_read(&input, prefix, sizeof prefix) !=
                       sizeof prefix)
                     std::terminate();
                   return prefix[sizeof(Header)];
                 });
  }
};

struct Zenoh {
  z_owned_session_t session;
  z_view_keyexpr_t key;
  z_owned_publisher_t pub;
  z_owned_subscriber_t sub;
  bool publisher;
  Json link = Json::array();
  bool negotiated = false;
  Zenoh(const std::string& path, Reader* reader) : publisher(!reader) {
    bool listen = publisher;

    Json config;
    config["mode"] = listen ? "peer" : "client";
    config["scouting"]["multicast"]["enabled"] = false;
    config["scouting"]["gossip"]["enabled"] = false;
    config["transport"]["link"]["protocols"] = {"tcp"};
    auto& shm = config["transport"]["shared_memory"];
    shm["enabled"] = true;

    shm["transport_optimization"] = {{"enabled", true},
                                     {"pool_size", 16777216},
                                     {"message_size_threshold", 4096}};
    auto& endpoint = config[listen ? "listen" : "connect"];
    endpoint["endpoints"] = {path};
    endpoint["timeout_ms"] = 0;
    endpoint["exit_on_failure"] = true;
    check(z_view_keyexpr_from_str(&key, "homebot/benchmark/frames"), "key");
    z_owned_config_t settings;
    check(zc_config_from_str(&settings, config.dump().c_str()), "Zenoh config");
    check(z_open(&session, z_move(settings), nullptr), "Zenoh open");
    if (publisher) {
      check(z_declare_publisher(z_loan(session), &pub, z_loan(key), nullptr),
            "publisher");
    } else {
      z_owned_closure_sample_t callback;
      z_closure_sample(&callback, Reader::callback, nullptr, reader);
      check(z_declare_subscriber(z_loan(session), &sub, z_loan(key),
                                 z_move(callback), nullptr),
            "subscribe");
      inspect();
      log_event(
          {{"event", "link"}, {"links", link}, {"negotiated", negotiated}});
    }
  }
  ~Zenoh() {
    if (publisher)
      z_drop(z_move(pub));
    else
      z_drop(z_move(sub));
    z_drop(z_move(session));
  }
  void send(const Frame& data) {
    z_owned_bytes_t bytes;
    check(z_bytes_copy_from_buf(&bytes, data.data(), data.size()), "copy");
    check(z_publisher_put(z_loan(pub), z_move(bytes), nullptr), "put");
  }
  // Query only after publishing an image. Provider access can trigger
  // initialization.
  Json pool() {
    z_owned_shared_shm_provider_t provider;
    z_shm_provider_state state;
    if (z_obtain_shm_provider(z_loan(session), false, &provider, &state))
      return {{"state", static_cast<int>(state)}, {"available", nullptr}};
    auto available = z_shm_provider_available(
        z_shared_shm_provider_loan_as(z_loan(provider)));
    z_drop(z_move(provider));
    return {{"state", static_cast<int>(state)}, {"available", available}};
  }
  void inspect() {
    z_owned_closure_transport_t transports;
    z_closure_transport(
        &transports,
        [](z_loaned_transport_t* item, void* context) {
          *static_cast<bool*>(context) = z_transport_is_shm(item);
        },
        nullptr, &negotiated);
    check(z_info_transports(z_loan(session), z_move(transports)),
          "Zenoh transports");
    z_owned_closure_link_t callback;
    z_closure_link(
        &callback,
        [](z_loaned_link_t* item, void* context) {
          auto& links = *static_cast<Json*>(context);
          z_owned_string_t src, dst;
          z_link_src(item, &src);
          z_link_dst(item, &dst);
          links.push_back({{"src", std::string(z_string_data(z_loan(src)),
                                               z_string_len(z_loan(src)))},
                           {"dst", std::string(z_string_data(z_loan(dst)),
                                               z_string_len(z_loan(dst)))}});
          z_drop(z_move(src));
          z_drop(z_move(dst));
        },
        nullptr, &link);
    check(z_info_links(z_loan(session), z_move(callback), nullptr),
          "Zenoh links");
    if (link.size() != 1)
      throw std::runtime_error("expected one live Zenoh link");
  }
};

struct ZeroMQ {
  zmq::context_t context;
  zmq::socket_t socket;
  std::atomic<bool> stop{false};
  std::thread thread;
  ZeroMQ(const std::string& path, Reader* reader)
      : socket(context,
               reader ? zmq::socket_type::sub : zmq::socket_type::pub) {
    socket.set(zmq::sockopt::linger, 0);
    if (!reader)
      socket.bind(path);
    else {
      socket.set(zmq::sockopt::subscribe, "");
      socket.set(zmq::sockopt::rcvtimeo, 20);
      socket.connect(path);
    }
    log_event({{"event", "link"},
               {"endpoint", socket.get(zmq::sockopt::last_endpoint)}});
    if (reader)
      thread = std::thread([this, reader] {
        while (!stop) {
          auto message = std::make_shared<zmq::message_t>();
          if (socket.recv(*message))
            reader->receive(message->data(), message->size(), nanos(), "ipc",
                            [message] {
                              return static_cast<const uint8_t*>(
                                  message->data())[sizeof(Header)];
                            });
        }
      });
  }
  ~ZeroMQ() {
    stop = true;
    if (thread.joinable()) thread.join();
  }
  void send(const Frame& data) {
    if (!socket.send(zmq::buffer(data))) throw std::runtime_error("send");
  }
};

void run(const std::string& mode, const std::string& path,
         const std::string& role, size_t size) {
  Reader reader(size, role == "slow");
  auto receiver = role == "pub" ? nullptr : &reader;
  std::unique_ptr<ZeroMQ> mq;
  std::unique_ptr<Zenoh> zen;
  if (mode == "zenoh")
    zen = std::make_unique<Zenoh>(path, receiver);
  else
    mq = std::make_unique<ZeroMQ>(path, receiver);
  log_event({{"event", "ready"}});
  std::string command;
  while (std::cin >> command && command != "quit") {
    if (command == "stall") {
      mq.reset();
      zen.reset();
      std::this_thread::sleep_for(60s);
      return;
    } else if (command == "block")
      std::this_thread::sleep_for(4s);
    else if (command == "skip") {
      reader.skip = true;
      log_event({{"event", "skipping"}});
    } else if (command == "take") {
      std::lock_guard<std::mutex> lock(reader.mutex);
      reader.release("take");
    } else if (!receiver) {
      if (command == "probe") {
        if (zen)
          zen->send({0});
        else
          mq->send({0});
        continue;
      }
      uint64_t id;
      if (!(std::cin >> id)) throw std::runtime_error("missing id");
      auto data = frame(size, id);
      if (command == "corrupt") data.back() ^= 1;
      Header h{id, nanos()};
      std::memcpy(data.data(), &h, sizeof h);
      if (zen)
        zen->send(data);
      else
        mq->send(data);
      Json record = {{"event", "send"},
                     {"id", id},
                     {"sent", h.sent},
                     {"bytes", data.size()},
                     {"returned", nanos()}};
      if (zen) record["pool"] = zen->pool();
      log_event(record);
    } else
      throw std::runtime_error("unexpected command");
  }
  mq.reset();
  zen.reset();
  reader.release("discard");
}
}  // namespace
int main(int argc, char** argv) {
  try {
    if (argc != 5) return 2;
    log_event({{"event", "start"}});
    run(argv[1], argv[2], argv[3], std::stoul(argv[4]));
    log_event({{"event", "exit"}});
  } catch (const std::exception& error) {
    std::cerr << error.what() << std::endl;
    return 1;
  }
}

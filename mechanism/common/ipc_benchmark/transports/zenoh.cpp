#include "zenoh.h"

#include <unistd.h>
#include <zenoh.h>

#include <algorithm>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <mutex>
#include <stdexcept>
#include <thread>

#include "mechanism/common/ipc_benchmark/benchmark_runner.h"
#include "mechanism/common/ipc_benchmark/stream_io.h"

namespace ipc {
namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
using Json = nlohmann::json;

void check(int rc, const char* operation) {
  if (rc) throw std::runtime_error(operation);
}

struct Session {
  z_owned_session_t session;
  z_view_keyexpr_t key;

  Session(const std::string& path, bool shared, bool listen) {
    const bool tcp = path.rfind("tcp/", 0) == 0;
    Json config;
    config["mode"] = listen ? "peer" : "client";
    config["scouting"]["multicast"]["enabled"] = false;
    config["scouting"]["gossip"]["enabled"] = false;
    config["transport"]["link"]["protocols"] = {tcp ? "tcp"
                                                    : "unixsock-stream"};
    auto& shm = config["transport"]["shared_memory"];
    shm["enabled"] = shared;
    if (shared)
      shm["transport_optimization"] = {{"enabled", true},
                                       {"pool_size", 16777216},
                                       {"message_size_threshold", 4096}};
    auto& link = config[listen ? "listen" : "connect"];
    link["endpoints"] = {tcp ? path : "unixsock-stream/" + path};
    link["timeout_ms"] = 0;
    link["exit_on_failure"] = true;
    check(z_view_keyexpr_from_str(&key, "homebot/benchmark/frames"), "key");
    z_owned_config_t settings;
    check(zc_config_from_str(&settings, config.dump().c_str()), "Zenoh config");
    check(z_open(&session, z_move(settings), nullptr), "Zenoh open");
  }

  ~Session() { z_drop(z_move(session)); }
};

struct Sender : Publisher, Session {
  z_owned_publisher_t pub;

  Sender(const std::string& path, bool shared) : Session(path, shared, false) {
    check(z_declare_publisher(z_loan(session), &pub, z_loan(key), nullptr),
          "publisher");
  }

  ~Sender() override { z_drop(z_move(pub)); }

  void match(Deadline until) {
    while (Clock::now() < until) {
      z_matching_status_t status;
      check(z_publisher_get_matching_status(z_loan(pub), &status),
            "matching status");
      if (status.matching) return;
      std::this_thread::sleep_for(1ms);
    }
    throw std::runtime_error("Zenoh match timeout");
  }

  void publish(Header header, const Payload& data, Deadline until) override {
    if (Clock::now() >= until) throw std::runtime_error("publish timeout");
    const auto size = sizeof header + data.size();
    auto* frame = new uint8_t[size];
    std::memcpy(frame, &header, sizeof header);
    std::memcpy(frame + sizeof header, data.data(), data.size());
    z_owned_bytes_t bytes;
    check(z_bytes_from_buf(
              &bytes, frame, size,
              [](void* ptr, void*) { delete[] static_cast<uint8_t*>(ptr); },
              nullptr),
          "Zenoh bytes");
    check(z_publisher_put(z_loan(pub), z_move(bytes), nullptr), "Zenoh put");
    if (Clock::now() > until) throw std::runtime_error("publish timeout");
  }
};

struct Sample {
  z_owned_sample_t value;
  explicit Sample(z_loaned_sample_t* sample) { z_sample_clone(&value, sample); }
  ~Sample() { z_drop(z_move(value)); }
};

struct Receiver : Subscriber, Session {
  std::mutex mutex;
  std::condition_variable ready;
  std::deque<Sample> queue;
  bool overflow = false;
  const bool verify = std::getenv("IPC_CHECK_BYTES") != nullptr;
  z_owned_subscriber_t sub;
  Json link;
  std::vector<uint64_t> fallback;
  bool negotiated = false;
  bool last_shm = false;
  bool last_shared() const override { return last_shm; }
  size_t shm = 0, socket = 0, checked = 0;

  static void enqueue(z_loaned_sample_t* sample, void* context) noexcept {
    auto& self = *static_cast<Receiver*>(context);
    std::lock_guard lock(self.mutex);
    try {
      if (self.queue.size() == 64)
        self.overflow = true;
      else
        self.queue.emplace_back(sample);
    } catch (...) {
      self.overflow = true;
    }
    self.ready.notify_one();
  }

  Receiver(const std::string& path, bool shared) : Session(path, shared, true) {
    z_owned_closure_sample_t callback;
    z_closure_sample(&callback, enqueue, nullptr, this);
    check(z_declare_subscriber(z_loan(session), &sub, z_loan(key),
                               z_move(callback), nullptr),
          "subscriber");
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
    fallback.reserve(500);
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

  ~Receiver() override {
    z_drop(z_move(sub));
    if (link.size() == 1) {
      link[0].update({{"shm", shm},
                      {"socket", socket},
                      {"checked", checked},
                      {"negotiated_shm", negotiated},
                      {"socket_ids", fallback}});
      std::fprintf(stderr, "%s\n", link[0].dump().c_str());
    }
  }

  ReadResult receive_until(Header& header, Payload& data,
                           Deadline until) override {
    std::unique_lock lock(mutex);
    if (!ready.wait_until(lock, until,
                          [&] { return overflow || !queue.empty(); }))
      return ReadResult::timeout;
    if (overflow) throw std::runtime_error("Zenoh queue overflow");
    auto bytes = z_sample_payload(z_loan(queue.front().value));
    const z_loaned_shm_t* backing = nullptr;
    const bool shared = z_bytes_as_loaned_shm(bytes, &backing) == 0 && backing;
    auto reader = z_bytes_get_reader(bytes);
    if (z_bytes_reader_remaining(&reader) != sizeof header + data.size() ||
        z_bytes_reader_read(&reader, reinterpret_cast<uint8_t*>(&header),
                            sizeof header) != sizeof header ||
        z_bytes_reader_read(&reader, reinterpret_cast<uint8_t*>(data.data()),
                            data.size()) != data.size())
      throw std::runtime_error("invalid Zenoh frame");
    last_shm = shared;
    if (shared) {
      ++shm;
    } else {
      ++socket;
      if (negotiated) fallback.push_back(header.id);
    }
    queue.pop_front();
    if (verify) {
      if (data.size() == sizeof wheel_json - 1
              ? std::memcmp(data.data(), wheel_json, data.size()) != 0
              : !std::all_of(data.begin(), data.end(),
                             [](char c) { return c == 'x'; }))
        throw std::runtime_error("unexpected payload");
      ++checked;
    }
    return ReadResult::frame;
  }
};

struct Factory : TransportFactory {
  std::string mode, path;
  Channel listening = Channel::pipe_pair(), matched = Channel::pipe_pair();

  Factory(std::string_view name, uint16_t port) : mode(name) {
    if (mode == "zenoh_uds") {
      auto dir = "/tmp/homebot." + std::to_string(getpid()) + ".XXXXXX";
      if (!mkdtemp(dir.data())) throw std::runtime_error("mkdtemp");
      path = dir + "/bench.sock";
    } else if (mode == "zenoh_tcp" || mode == "zenoh_shm") {
      path = "tcp/127.0.0.1:" + std::to_string(port);
    } else {
      throw std::invalid_argument("unsupported transport");
    }
  }

  ~Factory() override {
    if (mode != "zenoh_uds") return;
    unlink(path.c_str());
    unlink((path + ".lock").c_str());
    rmdir(path.substr(0, path.rfind('/')).c_str());
  }

  std::string endpoint() const override {
    return mode == "zenoh_uds" ? "unixsock-stream/" + path : path;
  }
  const char* name() const override { return mode.c_str(); }

  static void wait(Channel& channel, Deadline until) {
    channel.writer.reset();
    size_t offset = 0;
    char signal;
    if (read_until(channel.reader.get(), &signal, 1, offset, until) !=
        ReadResult::frame)
      throw std::runtime_error("Zenoh setup failed");
  }

  std::unique_ptr<Publisher> publisher(Deadline until) override {
    matched.reader.reset();
    wait(listening, until);
    auto sender = std::make_unique<Sender>(path, mode == "zenoh_shm");
    sender->match(until);
    write_all(matched.writer.get(), "M", 1, until);
    return sender;
  }

  std::unique_ptr<Subscriber> subscriber(Deadline until) override {
    listening.reader.reset();
    auto receiver = std::make_unique<Receiver>(path, mode == "zenoh_shm");
    write_all(listening.writer.get(), "L", 1, until);
    wait(matched, until);
    receiver->inspect();
    return receiver;
  }
};
}  // namespace

void cleanup_zenoh_shm() { zc_cleanup_orphaned_shm_segments(); }

std::unique_ptr<TransportFactory> zenoh(std::string_view mode, uint16_t port) {
  return std::make_unique<Factory>(mode, port);
}
}  // namespace ipc

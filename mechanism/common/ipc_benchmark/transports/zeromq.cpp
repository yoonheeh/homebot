#include "zeromq.h"

#include <unistd.h>

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <stdexcept>
#include <system_error>
#include <zmq.hpp>

#include "mechanism/common/ipc_benchmark/stream_io.h"

namespace ipc {
namespace {
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;

struct Endpoint {
  zmq::context_t context;
  zmq::socket_t socket;

  explicit Endpoint(zmq::socket_type type) : socket(context, type) {
    socket.set(zmq::sockopt::linger, 0);
  }

  void send(const void* data, size_t size, Deadline until) {
    if (Clock::now() >= until ||
        !socket.send(zmq::const_buffer(data, size), zmq::send_flags::dontwait))
      throw std::runtime_error("ZeroMQ send timeout");
  }

  bool receive(zmq::message_t& message, Deadline until) {
    while (Clock::now() < until) {
      if (socket.recv(message, zmq::recv_flags::dontwait)) return true;
      auto remaining = until - Clock::now();
      if (remaining <= 0ns) break;
      zmq::pollitem_t item{socket.handle(), 0, ZMQ_POLLIN, 0};
      zmq::poll(&item, 1,
                std::chrono::ceil<std::chrono::milliseconds>(remaining));
    }
    return false;
  }
};

struct Pub : Publisher, Endpoint {
  Pub() : Endpoint(zmq::socket_type::pub) {}
  void publish(Header header, const Payload& data, Deadline until) override {
    zmq::message_t frame(sizeof header + data.size());
    std::memcpy(frame.data(), &header, sizeof header);
    std::memcpy(static_cast<char*>(frame.data()) + sizeof header, data.data(),
                data.size());
    if (Clock::now() >= until || !socket.send(frame, zmq::send_flags::dontwait))
      throw std::runtime_error("ZeroMQ publish timeout");
  }
};

struct Sub : Subscriber, Endpoint {
  Sub() : Endpoint(zmq::socket_type::sub) {}
  ReadResult receive_until(Header& header, Payload& data,
                           Deadline until) override {
    zmq::message_t frame;
    if (!receive(frame, until)) return ReadResult::timeout;
    if (frame.size() != sizeof header + data.size() || frame.more())
      throw std::runtime_error("invalid ZeroMQ frame");
    std::memcpy(&header, frame.data(), sizeof header);
    std::memcpy(data.data(), static_cast<char*>(frame.data()) + sizeof header,
                data.size());
    return ReadResult::frame;
  }
};

class Factory : public TransportFactory {
  Channel ack = Channel::pipe_pair();
  char directory[64];
  std::string path;

 public:
  Factory() {
    std::snprintf(directory, sizeof directory, "/tmp/homebot.%ld.XXXXXX",
                  static_cast<long>(getpid()));
    if (!mkdtemp(directory))
      throw std::system_error(errno, std::generic_category(), "mkdtemp");
    path = std::string(directory) + "/data";
  }
  ~Factory() override {
    unlink(path.c_str());
    rmdir(directory);
  }
  std::string endpoint() const override { return "ipc://" + path; }
  const char* name() const override { return "zeromq"; }

  std::unique_ptr<Publisher> publisher(Deadline until) override {
    auto pub = std::make_unique<Pub>();
    pub->socket.bind("ipc://" + path);
    char reply{};
    size_t offset = 0;
    while (Clock::now() < until) {
      pub->send("?", 1, until);
      auto state = read_until(ack.reader.get(), &reply, 1, offset,
                              std::min(until, Clock::now() + 10ms));
      if (state == ReadResult::frame && reply == 'Y') {
        // FIFO marker lets the subscriber drain any probes already in flight.
        pub->send("!", 1, until);
        return pub;
      }
    }
    throw std::runtime_error("ZeroMQ subscriber not ready");
  }

  std::unique_ptr<Subscriber> subscriber(Deadline until) override {
    auto sub = std::make_unique<Sub>();
    sub->socket.set(zmq::sockopt::subscribe, "");
    sub->socket.connect("ipc://" + path);
    bool acknowledged = false;
    zmq::message_t frame;
    while (sub->receive(frame, until)) {
      if (frame.size() != 1) break;
      char marker = *static_cast<char*>(frame.data());
      if (marker == '!' && acknowledged) return sub;
      if (marker != '?') break;
      if (!acknowledged) write_all(ack.writer.get(), "Y", 1, until);
      acknowledged = true;
    }
    throw std::runtime_error("ZeroMQ handshake failed");
  }
};
}  // namespace

std::unique_ptr<TransportFactory> zeromq() {
  return std::make_unique<Factory>();
}
}  // namespace ipc

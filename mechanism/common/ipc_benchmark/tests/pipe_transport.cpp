#include "pipe_transport.h"

#include <signal.h>
#include <unistd.h>

#include <algorithm>
#include <stdexcept>
#include <thread>

#include "mechanism/common/ipc_benchmark/stream_io.h"

namespace ipc {
namespace {
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;

class PipePublisher final : public StreamPublisher {
 public:
  PipePublisher(Fd fd, Scenario mode) : StreamPublisher(std::move(fd)), mode_(mode) {}

  void publish(Header h, const Payload& data, Deadline until) override {
    if (mode_ == Scenario::fail_send) throw std::runtime_error("injected send failure");
    if (mode_ == Scenario::drop_all || mode_ == Scenario::exit_early) return;
    if (mode_ == Scenario::reorder) {
      // Four publications produce 0, 2, 2, 1. The final message never arrives.
      if (h.id == 1) {
        held_ = h;
        held_data_ = data;
        return;
      }
      if (h.id == 3) return;
      if (h.id == 2) {
        StreamPublisher::publish(h, data, until);
        StreamPublisher::publish(h, data, until);
        StreamPublisher::publish(held_, held_data_, until);
        return;
      }
    }
    StreamPublisher::publish(h, data, until);
  }

 private:
  Scenario mode_;
  Header held_{};
  Payload held_data_;
};

class PipeSubscriber final : public StreamSubscriber {
 public:
  PipeSubscriber(Fd fd, Scenario mode) : StreamSubscriber(std::move(fd)), mode_(mode) {}
  ~PipeSubscriber() override {
    if (mode_ == Scenario::stall_exit) raise(SIGSTOP);
  }

  ReadResult receive_until(Header& h, Payload& data, Deadline until) override {
    if (mode_ == Scenario::exit_early) _exit(1);
    if (!delayed_) {
      auto result = StreamSubscriber::receive_until(h, data, until);
      if (result != ReadResult::frame) return result;
      if (mode_ != Scenario::delayed) return result;
      delayed_ = true;
      release_ = Clock::now() + 60ms;
      held_ = h;
    }
    // Return timeouts to let the runner process the independent completion pipe.
    std::this_thread::sleep_until(std::min(until, release_));
    if (Clock::now() < release_) return ReadResult::timeout;
    h = held_;
    delayed_ = false;
    return ReadResult::frame;
  }

 private:
  Scenario mode_;
  bool delayed_ = false;
  Deadline release_;
  Header held_{};
};

class PipeFactory final : public TransportFactory {
 public:
  explicit PipeFactory(Scenario mode) : mode_(mode) {}
  const char* name() const override { return "pipe"; }
  std::unique_ptr<Publisher> publisher(Deadline) override {
    data_.reader.reset();
    if (mode_ == Scenario::clean)
      return std::make_unique<StreamPublisher>(std::move(data_.writer));
    return std::make_unique<PipePublisher>(std::move(data_.writer), mode_);
  }
  std::unique_ptr<Subscriber> subscriber(Deadline) override {
    data_.writer.reset();
    if (mode_ == Scenario::clean)
      return std::make_unique<StreamSubscriber>(std::move(data_.reader));
    if (mode_ == Scenario::stall_setup) raise(SIGSTOP);
    return std::make_unique<PipeSubscriber>(std::move(data_.reader), mode_);
  }

 private:
  Scenario mode_;
  Channel data_ = Channel::pipe_pair();
};
}  // namespace

std::unique_ptr<TransportFactory> pipe_transport(Scenario scenario) {
  return std::make_unique<PipeFactory>(scenario);
}
}  // namespace ipc

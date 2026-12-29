#include <gtest/gtest.h>
#include <thread>
#include <unistd.h>
#include "mechanism/common/ipc_benchmark/benchmark_runner.h"
#include "mechanism/common/ipc_benchmark/stream_io.h"
#include "mechanism/common/ipc_benchmark/transports/zeromq.h"

namespace ipc {
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;

TEST(ZeroMQ, NoPublisherUntilSubscriptionWorks) {
  auto factory = zeromq();
  auto until = Clock::now() + 3s;
  auto earliest = Clock::now() + 100ms;
  std::thread receiver([&] {
    std::this_thread::sleep_until(earliest);
    auto sub = factory->subscriber(until);
    Header h{};
    Payload bytes(3);
    ASSERT_EQ(sub->receive_until(h, bytes, until), ReadResult::frame);
    EXPECT_EQ(h.id, 42);
    EXPECT_EQ(h.sent_ns, 17);
    EXPECT_EQ(bytes, Payload(3, 'z'));
  });
  auto pub = factory->publisher(until);
  EXPECT_GE(Clock::now(), earliest);
  pub->publish({42, 17}, Payload(3, 'z'), until);
  receiver.join();
}

TEST(ZeroMQ, NoPublisherWithoutSubscriber) {
  auto factory = zeromq();
  EXPECT_THROW(factory->publisher(Clock::now() + 100ms), std::runtime_error);
}
// Delay the runner's ready reply even after the ZeroMQ handshake succeeds.
struct Delayed : TransportFactory {
  struct Observed : Publisher {
    std::unique_ptr<Publisher> pub;
    Delayed& owner;
    Observed(std::unique_ptr<Publisher> pub, Delayed& owner)
        : pub(std::move(pub)), owner(owner) {}
    void publish(Header header, const Payload& bytes, Deadline until) override {
      ++owner.calls;
      char marker;
      EXPECT_EQ(read(owner.ready.reader.get(), &marker, 1), 1);
      pub->publish(header, bytes, until);
    }
  };

  Channel ready = Channel::pipe_pair();
  const char* name() const override { return "zeromq"; }
  std::unique_ptr<TransportFactory> transport = zeromq();
  int calls = 0;
  bool stall = false;

  std::unique_ptr<Publisher> publisher(Deadline until) override {
    return std::make_unique<Observed>(transport->publisher(until), *this);
  }
  std::unique_ptr<Subscriber> subscriber(Deadline until) override {
    auto sub = transport->subscriber(until);
    std::this_thread::sleep_for(stall ? 3s : 200ms);
    write_all(ready.writer.get(), "Y", 1, until);
    return sub;
  }
};

TEST(ZeroMQ, RunnerWaitsForReady) {
  Delayed factory;
  EXPECT_EQ(run_benchmark({41, 50, 1}, factory).at("received").get<int>(), 1);
  EXPECT_EQ(factory.calls, 1);
}

TEST(ZeroMQ, RunnerNeverSendsOnReadyTimeout) {
  Delayed factory;
  factory.stall = true;
  EXPECT_THROW(run_benchmark({41, 50, 1, 1s}, factory), std::runtime_error);
  EXPECT_EQ(factory.calls, 0);
}
}  // namespace ipc

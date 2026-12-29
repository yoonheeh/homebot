#include <gtest/gtest.h>
#include <thread>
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
}  // namespace ipc

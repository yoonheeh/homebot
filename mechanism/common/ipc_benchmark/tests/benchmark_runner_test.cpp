#include "pipe_transport.h"

#include <gtest/gtest.h>
#include <sys/wait.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <stdexcept>

#include "mechanism/common/ipc_benchmark/benchmark_runner.h"
#include "mechanism/common/ipc_benchmark/transports/unix_socket.h"

namespace ipc {
namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;

class RunnerTest : public ::testing::Test {
  void TearDown() override {
    int status;
    const auto child = waitpid(-1, &status, WNOHANG);
    const int error = errno;
    EXPECT_EQ(child, -1);
    EXPECT_EQ(error, ECHILD);
  }
};

TEST_F(RunnerTest, SameTwoProcessWorkloadAndReport) {
  for (Settings s : {Settings{64, 10, 4}, {64, 100, 4}, {1024, 10, 4},
                     {1024, 100, 4}, {614400, 10, 4}}) {
    SCOPED_TRACE(::testing::Message() << s.bytes << " bytes at " << s.hz << " Hz");
    for (bool pipe : {false, true}) {
      auto factory = pipe ? pipe_transport() : unix_socket();
      const auto start = Clock::now();
      const auto row = run_benchmark(s, *factory);
      EXPECT_GE(Clock::now() - start, 1s * (s.count - 1) / s.hz);
      EXPECT_EQ(row.at("transport"), pipe ? "pipe" : "unix_stream");
      EXPECT_EQ(row.at("sender_pid"), getpid());
      EXPECT_NE(row.at("receiver_pid"), getpid());
      EXPECT_EQ(row.at("payload_bytes"), s.bytes);
      EXPECT_EQ(row.at("rate_hz"), s.hz);
      EXPECT_EQ(row.at("sent"), s.count);
      EXPECT_EQ(row.at("received"), s.count);
      EXPECT_EQ(row.at("lost"), 0);
      EXPECT_EQ(row.at("loss_fraction"), 0);
      EXPECT_EQ(row.at("grace_ms"), 1000);
      EXPECT_GT(row.at("bytes_per_second").get<double>(), 0);
      EXPECT_GE(row.at("jitter_us").get<double>(), 0);
      EXPECT_GE(row.at("p50_us").get<double>(), 0);
      EXPECT_LE(row.at("p50_us"), row.at("p95_us"));
      EXPECT_LE(row.at("p95_us"), row.at("p99_us"));
      EXPECT_LE(row.at("p99_us"), row.at("max_us"));
    }
  }
}

// Verify bytes outside the timed comparison on both transports.
TEST_F(RunnerTest, PayloadContentsSurviveLargeTransfers) {
  for (bool pipe : {false, true}) {
    auto factory = pipe ? pipe_transport() : unix_socket();
    const auto deadline = Clock::now() + 5s;
    const auto child = fork();
    ASSERT_NE(child, -1);
    if (child == 0) {
      auto subscriber = factory->subscriber(deadline);
      Header header{};
      Payload data(614400);
      const auto status = subscriber->receive_until(header, data, deadline);
      _exit(status == ReadResult::frame && header.id == 42 && header.sent_ns == 123 &&
                    std::all_of(data.begin(), data.end(), [](char c) { return c == 'z'; })
                ? 0 : 1);
    }
    auto publisher = factory->publisher(deadline);
    publisher->publish({42, 123}, Payload(614400, 'z'), deadline);
    int status;
    ASSERT_EQ(waitpid(child, &status, 0), child);
    ASSERT_TRUE(WIFEXITED(status));
    EXPECT_EQ(WEXITSTATUS(status), 0);
  }
}

TEST_F(RunnerTest, CountsReorderedIdsOnceWhenLastMessageDrops) {
  const auto row = run_benchmark({64, 100, 4}, *pipe_transport(Scenario::reorder));
  EXPECT_EQ(row.at("received"), 3);
  EXPECT_EQ(row.at("lost"), 1);
  EXPECT_EQ(row.at("loss_fraction"), 0.25);
}

TEST_F(RunnerTest, CompletionWithoutAnyDataIsTotalLoss) {
  const auto row = run_benchmark({64, 100, 3}, *pipe_transport(Scenario::drop_all));
  EXPECT_EQ(row.at("received"), 0);
  EXPECT_EQ(row.at("loss_fraction"), 1);
  EXPECT_TRUE(row.at("p50_us").is_null());
  EXPECT_EQ(row.at("bytes_per_second"), 0);
}

TEST_F(RunnerTest, AcceptsDeliveryAfterPublisherFinishes) {
  const auto row = run_benchmark({64, 100, 1}, *pipe_transport(Scenario::delayed));
  EXPECT_EQ(row.at("received"), 1);
  EXPECT_GE(row.at("p50_us").get<double>(), 50000);
}

TEST_F(RunnerTest, SendErrorAndStalledPeersAreBounded) {
  for (auto scenario : {Scenario::fail_send, Scenario::stall_setup,
                        Scenario::stall_exit, Scenario::exit_early}) {
    SCOPED_TRACE(static_cast<int>(scenario));
    auto factory = pipe_transport(scenario);
    const auto start = Clock::now();
    EXPECT_THROW(run_benchmark({64, 10, scenario == Scenario::exit_early ? 50u : 1u, 300ms}, *factory), std::runtime_error);
    EXPECT_LT(Clock::now() - start, 3s);
  }
}
}  // namespace
}  // namespace ipc

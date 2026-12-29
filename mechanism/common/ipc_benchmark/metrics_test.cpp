#include "metrics.h"

#include <gtest/gtest.h>

namespace ipc {
TEST(Metrics, UsesReceiptOrderAndCountsEachIdOnceThroughCutoff) {
  // Nanoseconds. ID 2 never arrives and ID 5 arrives after close.
  const auto result = summarize(6, 64, 0, 44000,
                                {{0, 0, 1000}, {3, 30000, 32000},
                                 {3, 30000, 33000}, {1, 10000, 35000},
                                 {4, 40000, 44000}, {5, 42000, 44001}});
  EXPECT_EQ(result.at("received"), 4);
  EXPECT_EQ(result.at("lost"), 2);
  EXPECT_EQ(result.at("loss_fraction").get<double>(), 2.0 / 6);
  EXPECT_EQ(result.at("p50_us"), 2);
  EXPECT_EQ(result.at("max_us"), 25);
  EXPECT_EQ(result.at("jitter_us"), 15);
  EXPECT_EQ(result.at("bytes_per_second").get<double>(), 256e9 / 44000);
}

TEST(Metrics, NearestRankWithDistinctUpperPercentiles) {
  std::vector<Receipt> receipts;
  for (uint64_t i = 1; i <= 100; ++i)
    receipts.push_back({i - 1, 2000 * i, 3000 * i});
  const auto result = summarize(100, 1, 2000, 400000, receipts);
  EXPECT_EQ(result.at("p50_us"), 50);
  EXPECT_EQ(result.at("p95_us"), 95);
  EXPECT_EQ(result.at("p99_us"), 99);
  EXPECT_EQ(result.at("max_us"), 100);
  EXPECT_EQ(result.at("loss_fraction"), 0);
}

TEST(Metrics, ZeroElapsedTimeKeepsLatencyButHasNoRate) {
  const auto result = summarize(1, 64, 100, 500, {{0, 100, 100}});
  EXPECT_EQ(result.at("p50_us"), 0);
  EXPECT_TRUE(result.at("bytes_per_second").is_null());
}

TEST(Metrics, NoReceiptsOrOnlyOne) {
  const auto empty = summarize(2, 100, 100, 500, {});
  EXPECT_EQ(empty.at("loss_fraction"), 1);
  EXPECT_EQ(empty.at("bytes_per_second"), 0);
  for (auto key : {"p50_us", "p95_us", "p99_us", "max_us", "jitter_us"})
    EXPECT_TRUE(empty.at(key).is_null());
  const auto one = summarize(1, 100, 100, 500, {{0, 100, 350}});
  EXPECT_EQ(one.at("p50_us"), 0.25);
  EXPECT_TRUE(one.at("jitter_us").is_null());
}
}  // namespace ipc

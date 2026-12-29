#include "apps/zenoh_wheels/wheels.h"

#include <gtest/gtest.h>

TEST(Wheels, PreservesBothSides) {
  for (auto pair : {Wheels{1.5, -2.75}, Wheels{-0.25, 0.0}}) {
    auto received = decode(encode(pair));
    ASSERT_TRUE(received);
    EXPECT_DOUBLE_EQ(received->left, pair.left);
    EXPECT_DOUBLE_EQ(received->right, pair.right);
  }
}

TEST(Wheels, ReadsIndependentPayload) {
  auto received = decode(R"({"right":-2,"left":3.5})");
  ASSERT_TRUE(received);
  EXPECT_DOUBLE_EQ(received->left, 3.5);
  EXPECT_DOUBLE_EQ(received->right, -2);
  EXPECT_FALSE(decode("invalid"));
  EXPECT_FALSE(decode(R"({"left":4})"));
  EXPECT_FALSE(decode(R"({"left":true,"right":0})"));
}

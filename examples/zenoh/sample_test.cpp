#include "examples/zenoh/sample.h"

#include <gtest/gtest.h>

TEST(Sample, PreservesBothNumbers) {
  for (auto pair :
       {Sample{1.5, -2.75}, Sample{-3.25, 0.125}, Sample{-0.25, 0.0}}) {
    EXPECT_EQ(decode(encode(pair)), pair);
  }
  EXPECT_EQ(decode("[3.5,-2]"), (Sample{3.5, -2}));
}

TEST(Sample, RequiresExactlyTwoNumbersInOrder) {
  EXPECT_EQ(encode({1.5, -2.75}), "[1.5,-2.75]");
  EXPECT_TRUE(decode("[-3.25,0.125]"));
  for (const char* bad : {"invalid", "null", "{}", "[]", "[4]", "[1,2,3]",
                          "[true,0]", "[0,null]", "[0,\"1\"]", "[1e400,1]"}) {
    EXPECT_FALSE(decode(bad)) << bad;
  }
}

#include "examples/zenoh/socket_path.h"

#include <gtest/gtest.h>

#include <cstdlib>
#include <fstream>

#ifdef __APPLE__
#define TEST_PARENT "/private/tmp"
#else
#define TEST_PARENT "/tmp"
#endif

TEST(SocketPath, OnlyCreatorRemovesDirectory) {
  char root[] = TEST_PARENT "/zenoh-test-XXXXXX";
  ASSERT_NE(mkdtemp(root), nullptr);
  std::string dir =
      std::string(root) + "/homebot-zenoh-" + std::to_string(geteuid());
  struct stat st;
  {
    SocketPath first;
    ASSERT_TRUE(first.prepare(root, true));
    ASSERT_EQ(lstat(dir.c_str(), &st), 0);
    EXPECT_EQ(st.st_mode & 0777, 0700);
    // Simulate startup ending before Zenoh binds or removes its lock.
    EXPECT_EQ(lstat((first.path + ".lock").c_str(), &st), 0);
    EXPECT_TRUE(S_ISREG(st.st_mode));
    {
      SocketPath other;
      EXPECT_FALSE(other.prepare(root, true));
      SocketPath sender;
      EXPECT_FALSE(sender.prepare(root, false));  // No socket yet.
    }
    EXPECT_EQ(lstat(dir.c_str(), &st), 0);
  }
  EXPECT_NE(lstat(dir.c_str(), &st), 0);
  EXPECT_EQ(rmdir(root), 0);
}

TEST(SocketPath, RefusesForeignEntries) {
  char root[] = TEST_PARENT "/zenoh-test-XXXXXX";
  ASSERT_NE(mkdtemp(root), nullptr);
  const std::string dir =
      std::string(root) + "/homebot-zenoh-" + std::to_string(geteuid());
  ASSERT_EQ(symlink(root, dir.c_str()), 0);
  {
    SocketPath listener;
    EXPECT_FALSE(listener.prepare(root, true));
    SocketPath sender;
    EXPECT_FALSE(sender.prepare(root, false));
  }
  struct stat st;
  ASSERT_EQ(lstat(dir.c_str(), &st), 0);
  EXPECT_TRUE(S_ISLNK(st.st_mode));
  ASSERT_EQ(unlink(dir.c_str()), 0);
  ASSERT_EQ(mkdir(dir.c_str(), 0700), 0);
  const std::string file = dir + "/sample.sock";
  std::ofstream(file) << "keep";
  {
    SocketPath listener;
    EXPECT_FALSE(listener.prepare(root, true));
    SocketPath sender;
    EXPECT_FALSE(sender.prepare(root, false));
  }
  std::string value;
  std::ifstream(file) >> value;
  EXPECT_EQ(value, "keep");
  EXPECT_EQ(unlink(file.c_str()), 0);
  EXPECT_EQ(rmdir(dir.c_str()), 0);
  EXPECT_EQ(rmdir(root), 0);
}

TEST(SocketPath, LeavesReplacementsAlone) {
  char root[] = TEST_PARENT "/zenoh-test-XXXXXX";
  ASSERT_NE(mkdtemp(root), nullptr);
  std::string dir =
      std::string(root) + "/homebot-zenoh-" + std::to_string(geteuid());
  const auto saved = dir + ".saved";
  {
    SocketPath listener;
    ASSERT_TRUE(listener.prepare(root, true));
    ASSERT_EQ(rename(dir.c_str(), saved.c_str()), 0);
    ASSERT_EQ(mkdir(dir.c_str(), 0700), 0);
    std::ofstream(listener.path) << "keep";
    std::ofstream(listener.path + ".lock") << "keep";
  }
  for (auto suffix : {"/sample.sock", "/sample.sock.lock"}) {
    std::string value;
    std::ifstream(dir + suffix) >> value;
    EXPECT_EQ(value, "keep");
    unlink((dir + suffix).c_str());
  }
  rmdir(dir.c_str());
  unlink((saved + "/sample.sock.lock").c_str());
  rmdir(saved.c_str());
  EXPECT_EQ(rmdir(root), 0);
}

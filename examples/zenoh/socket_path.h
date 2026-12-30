#pragma once

#include <fcntl.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#include <cstdio>
#include <string>

// Only the subscriber that created the directory may clean it up.
class SocketPath {
 public:
  SocketPath() = default;
  SocketPath(const SocketPath&) = delete;
  SocketPath& operator=(const SocketPath&) = delete;

  bool prepare(std::string parent, bool listen) {
    if (owned_) return false;
    while (parent.size() > 1 && parent.back() == '/') parent.pop_back();
    // Keep endpoint syntax out of the path. Reject links and writable
    // ancestors.
    constexpr auto allowed =
        "/abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-";
    if (parent.empty() || parent.front() != '/' ||
        parent.find_first_not_of(allowed) != std::string::npos)
      return false;
    struct stat st;
    for (size_t start = 1; start <= parent.size();) {
      const auto end = parent.find('/', start);
      auto component = parent.substr(start, end - start);
      if (component.empty() || component == "." || component == "..")
        return false;
      auto dir = parent.substr(0, end);
      if (lstat(dir.c_str(), &st) || !S_ISDIR(st.st_mode) ||
          (st.st_uid != 0 && st.st_uid != geteuid()) ||
          ((st.st_mode & 0022) && !(st.st_mode & S_ISVTX)))
        return false;
      if (end == std::string::npos) break;
      start = end + 1;
    }

    directory_ = parent + "/homebot-zenoh-" + std::to_string(geteuid());
    path = directory_ + "/sample.sock";
    if (path.size() >= sizeof(sockaddr_un::sun_path)) return false;
    if (listen) {
      // Zenoh can unlink an existing socket before binding. Never reuse a
      // directory.
      if (mkdir(directory_.c_str(), 0700) != 0) return false;
      owned_ = lstat(directory_.c_str(), &created_) == 0 &&
               S_ISDIR(created_.st_mode) && created_.st_uid == geteuid();
      if (!owned_) return false;
      // Zenoh opens this file before bind and can leave it on bind failure.
      // Keep its identity without taking the advisory lock Zenoh needs.
      lock_ = open((path + ".lock").c_str(),
                   O_CREAT | O_EXCL | O_RDONLY | O_CLOEXEC, 0600);
      return lock_ >= 0;
    }
    return lstat(directory_.c_str(), &st) == 0 && S_ISDIR(st.st_mode) &&
           st.st_uid == geteuid() && !(st.st_mode & 0077) &&
           lstat(path.c_str(), &st) == 0 && S_ISSOCK(st.st_mode) &&
           st.st_uid == geteuid();
  }

  ~SocketPath() {
    if (!owned_) return;
    const bool original = sameFile(directory_, created_);
    if (lock_ >= 0) {
      struct stat lock;
      const auto name = path + ".lock";
      if (original && fstat(lock_, &lock) == 0 && sameFile(name, lock))
        unlink(name.c_str());
      close(lock_);
    }
    if (original && rmdir(directory_.c_str()) != 0)
      std::perror("Removing socket directory");
  }

  std::string path;

 private:
  static bool sameFile(const std::string& name, const struct stat& expected) {
    struct stat current;
    return lstat(name.c_str(), &current) == 0 &&
           current.st_dev == expected.st_dev &&
           current.st_ino == expected.st_ino;
  }

  int lock_ = -1;
  std::string directory_;
  struct stat created_ {};
  bool owned_ = false;
};

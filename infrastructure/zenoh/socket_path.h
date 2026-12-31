#pragma once

#include <fcntl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <string>

namespace homebot {

enum class Stream { Example, Wheel, Camera };

// Only the listener holding the directory lock may recover a crashed stream.
class SocketPath {
 public:
  SocketPath() = default;
  SocketPath(const SocketPath&) = delete;
  SocketPath& operator=(const SocketPath&) = delete;

  bool prepare(std::string parent, bool listen,
               Stream stream = Stream::Example) {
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

    const auto uid = std::to_string(geteuid());
    if (stream == Stream::Example) {
      directory_ = parent + "/homebot-zenoh-" + uid;
      path = directory_ + "/sample.sock";
    } else {
      directory_ = parent + "/homebot-" + uid +
                   (stream == Stream::Wheel ? "-wheel" : "-camera");
      path = directory_ + "/data.sock";
    }
    if (path.size() >= sizeof(sockaddr_un::sun_path)) return false;
    if (listen) {
      const bool fresh = mkdir(directory_.c_str(), 0700) == 0;
      if (!fresh && (errno != EEXIST || stream == Stream::Example))
        return false;
      dir_fd_ = open(directory_.c_str(),
                     O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
      if (dir_fd_ < 0 || fstat(dir_fd_, &created_) != 0 ||
          created_.st_uid != geteuid() || (created_.st_mode & 0077) ||
          flock(dir_fd_, LOCK_EX | LOCK_NB) != 0 ||
          !sameFile(directory_, created_))
        return false;
      if (!fresh && !recover()) return false;
      owned_ = true;
      // Zenoh unlinks its bind path unconditionally on close. Never give it
      // the public name, which another process could have replaced by then.
      bind_path_ = path;
      if (stream != Stream::Example) {
        auto tmp = directory_ + "/.XXXXXX";
        if (!mkdtemp(tmp.data())) return false;
        staging_ = tmp;
        bind_path_ = staging_ + "/s";
      }
      // Zenoh opens this file before bind and can leave it on bind failure.
      // Keep its identity without taking the advisory lock Zenoh needs.
      lock_ = open((bind_path_ + ".lock").c_str(),
                   O_CREAT | O_EXCL | O_RDONLY | O_CLOEXEC, 0600);
      return lock_ >= 0;
    }
    return lstat(directory_.c_str(), &st) == 0 && S_ISDIR(st.st_mode) &&
           st.st_uid == geteuid() && !(st.st_mode & 0077) &&
           lstat(path.c_str(), &peer_) == 0 && S_ISSOCK(peer_.st_mode) &&
           peer_.st_uid == geteuid();
  }

  const std::string& endpoint() const { return owned_ ? bind_path_ : path; }

  // Keep a second name for each inode while the listener is alive. After
  // SIGKILL these names distinguish our socket and lock from replacements,
  // even if an inode number would otherwise be reused.
  bool rememberListener() {
    struct stat lock;
    if (!owned_ || fstat(lock_, &lock) ||
        !sameFile(bind_path_ + ".lock", lock) ||
        lstat(bind_path_.c_str(), &peer_) || !S_ISSOCK(peer_.st_mode) ||
        peer_.st_uid != geteuid())
      return false;
    if (link(bind_path_.c_str(), (path + ".owner").c_str()) ||
        link((bind_path_ + ".lock").c_str(), (path + ".lock.owner").c_str()) ||
        link((bind_path_ + ".lock").c_str(), (path + ".lock").c_str()) ||
        link(bind_path_.c_str(), path.c_str()))
      return false;
    // The public links keep both inodes alive until cleanup or crash recovery.
    if (unlink(bind_path_.c_str()) || unlink((bind_path_ + ".lock").c_str()) ||
        rmdir(staging_.c_str()))
      return false;
    staging_.clear();
    return true;
  }

  bool samePeer() const { return sameFile(path, peer_); }

  ~SocketPath() {
    if (owned_) cleanup();
    if (dir_fd_ >= 0) close(dir_fd_);
  }

  std::string path;

 private:
  bool recover() {
    struct stat socket, lock;
    auto name = path + ".lock";
    if (lstat(path.c_str(), &socket) || !S_ISSOCK(socket.st_mode) ||
        socket.st_uid != geteuid() || !sameFile(path + ".owner", socket) ||
        lstat(name.c_str(), &lock) || !S_ISREG(lock.st_mode) ||
        lock.st_uid != geteuid() || !sameFile(name + ".owner", lock))
      return false;
    return unlink(path.c_str()) == 0 && unlink(name.c_str()) == 0 &&
           unlink((path + ".owner").c_str()) == 0 &&
           unlink((name + ".owner").c_str()) == 0;
  }

  void cleanup() {
    const bool original = sameFile(directory_, created_);
    if (lock_ >= 0) {
      struct stat lock;
      const auto name = path + ".lock";
      if (original && fstat(lock_, &lock) == 0) {
        if (!staging_.empty() && sameFile(bind_path_ + ".lock", lock))
          unlink((bind_path_ + ".lock").c_str());
        if (sameFile(path, peer_)) unlink(path.c_str());
        if (sameFile(name, lock)) unlink(name.c_str());
        if (sameFile(name + ".owner", lock)) unlink((name + ".owner").c_str());
        if (sameFile(path + ".owner", peer_)) unlink((path + ".owner").c_str());
      }
      close(lock_);
    }
    if (original && !staging_.empty()) rmdir(staging_.c_str());
    if (original && rmdir(directory_.c_str()) != 0)
      std::perror("Removing socket directory");
  }

  static bool sameFile(const std::string& name, const struct stat& expected) {
    struct stat current;
    return lstat(name.c_str(), &current) == 0 &&
           current.st_dev == expected.st_dev &&
           current.st_ino == expected.st_ino;
  }

  int dir_fd_ = -1;
  int lock_ = -1;
  std::string directory_, staging_, bind_path_;
  struct stat created_ {};
  struct stat peer_ {};
  bool owned_ = false;
};

}  // namespace homebot

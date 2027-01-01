#pragma once

#include <zenoh.h>

#include <cstdlib>
#include <nlohmann/json.hpp>

#include "infrastructure/zenoh/socket_path.h"

namespace homebot {
inline constexpr char kWheelKey[] = "homebot/control/wheels";

enum class Role { Publisher, Subscriber };

// One attempt per object. The publisher owns the listener. Destroy all Zenoh
// entities before dropping this session and its private socket directory.
class Session {
 public:
  bool open(Stream stream, Role role) {
    if (opened_) return false;
    const bool listen = role == Role::Publisher;
    const char* tmp = std::getenv("TMPDIR");
    std::string parent = tmp && *tmp ? tmp : "/tmp";
#ifdef __APPLE__
    // macOS supplies /var/folders/... as TMPDIR. Use the physical system
    // prefixes so SocketPath can still reject links in user-controlled paths.
    if (parent == "/tmp" || parent.rfind("/tmp/", 0) == 0 ||
        parent.rfind("/var/", 0) == 0)
      parent = "/private" + parent;
#endif
    if (!socket_.prepare(parent, listen, stream)) return false;

    nlohmann::json config;
    config["mode"] = listen ? "peer" : "client";
    config["scouting"]["multicast"]["enabled"] = false;
    config["scouting"]["gossip"]["enabled"] = false;
    config["transport"]["link"]["protocols"] = {"unixsock-stream"};
    config["transport"]["shared_memory"]["enabled"] = false;
    // Limit a stalled local handshake so a camera reader can still stop
    // within one second, including subscription and session cleanup.
    if (!listen && stream == Stream::Camera)
      config["transport"]["unicast"]["open_timeout"] = 250;
    auto& link = config[listen ? "listen" : "connect"];
    link["endpoints"] = {"unixsock-stream/" + socket_.endpoint()};
    link["timeout_ms"] = 0;
    link["exit_on_failure"] = true;

    z_owned_config_t settings;
    if (zc_config_from_str(&settings, config.dump().c_str()) != 0) return false;
    opened_ = z_open(&handle, z_move(settings), nullptr) == 0;
    return opened_ && (!listen || socket_.rememberListener());
  }

  // A client session can outlive a listener. Reconnect when its socket changes.
  bool connected() const {
    return opened_ && !z_session_is_closed(z_loan(handle)) &&
           socket_.samePeer();
  }

  ~Session() {
    if (opened_) z_drop(z_move(handle));
  }

  z_owned_session_t handle;

 private:
  SocketPath socket_;
  bool opened_ = false;
};
}  // namespace homebot

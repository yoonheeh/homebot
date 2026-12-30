#pragma once

#include <zenoh.h>

#include <cstdlib>
#include <iostream>
#include <nlohmann/json.hpp>
#include <string>

#include "examples/zenoh/socket_path.h"

class Peer {
 public:
  enum class Role { Publisher, Subscriber };

  bool open(Role role, bool tcp) {
    const bool listen = role == Role::Subscriber;
    std::string endpoint = "tcp/127.0.0.1:17447";
    if (!tcp) {
      const char* tmp = std::getenv("TMPDIR");
      if (!socket_.prepare(tmp ? tmp : "/tmp", listen)) {
        std::cerr << "Cannot prepare private Unix socket. Check TMPDIR and "
                     "subscriber state.\n";
        return false;
      }
      endpoint = "unixsock-stream/" + socket_.path;
    }

    // Only the subscriber listens. Neither role discovers other peers.
    nlohmann::json config;
    config["mode"] = listen ? "peer" : "client";
    config["scouting"]["multicast"]["enabled"] = false;
    config["scouting"]["gossip"]["enabled"] = false;
    config["transport"]["link"]["protocols"] = {tcp ? "tcp"
                                                    : "unixsock-stream"};
    config["transport"]["shared_memory"]["enabled"] = false;
    auto& link = config[listen ? "listen" : "connect"];
    link["endpoints"] = {endpoint};
    link["timeout_ms"] = 0;  // One attempt, no retries.
    link["exit_on_failure"] = true;

    z_owned_config_t settings;
    if (zc_config_from_str(&settings, config.dump().c_str()) != 0) {
      std::cerr << "Invalid Zenoh config\n";
      return false;
    }
    if (z_open(&session, z_move(settings), nullptr) != 0) {
      std::cerr << "Cannot open Zenoh session\n";
      return false;
    }
    opened_ = true;
    return z_view_keyexpr_from_str(&key, "homebot/examples/numbers") == 0;
  }

  ~Peer() {
    if (opened_) z_drop(z_move(session));
  }

  z_owned_session_t session;
  z_view_keyexpr_t key;

 private:
  SocketPath socket_;
  bool opened_ = false;
};

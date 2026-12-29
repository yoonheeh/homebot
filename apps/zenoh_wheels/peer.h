#pragma once

#include <zenoh.h>

#include <iostream>
#include <string>

class Peer {
 public:
  enum class Role { Publisher, Subscriber };

  Peer() = default;
  Peer(const Peer&) = delete;
  Peer& operator=(const Peer&) = delete;

  bool open(Role role) {
    const char* endpoints = role == Role::Subscriber
        ? R"(listen:{endpoints:["tcp/127.0.0.1:17447"]})"
        : R"(listen:{endpoints:["tcp/127.0.0.1:0"]},connect:{endpoints:["tcp/127.0.0.1:17447"]})";
    std::string config = R"({mode:"peer",scouting:{multicast:{enabled:false},gossip:{enabled:false}},)";
    config += endpoints;
    config += "}";
    z_owned_config_t settings;
    if (zc_config_from_str(&settings, config.c_str()) != 0) {
      std::cerr << "Invalid Zenoh config\n";
      return false;
    }
    if (z_open(&session, z_move(settings), nullptr) != 0) {
      std::cerr << "Cannot open Zenoh session\n";
      return false;
    }
    opened = true;
    return z_view_keyexpr_from_str(&key, "homebot/examples/synthetic/wheels") == 0;
  }

  ~Peer() {
    if (opened) z_drop(z_move(session));
  }

  z_owned_session_t session;
  z_view_keyexpr_t key;

 private:
  bool opened = false;
};

#pragma once
#include <cmath>

#include "../mechanism/common/pico_protocol.h"

// The timer interrupt and the main loop share this state. Main-loop callers
// mask interrupts only for state transitions and the corresponding GPIO writes.
class CommandState {
  uint64_t last_us = 0;

  // Only main updates these bins. Exclude disarmed time and count expirations
  // separately.
  uint32_t gaps[command_timeout_us / 1000 + 1]{};
  uint64_t samples = 0;

  void stop(StopReason reason) {
    health.armed = 0;
    health.last_stop = reason;
    ++health.session;
  }

 public:
  CommandHealth health{};
  CommandDiagnostics diagnostics{};
  VelocityTarget target{};

  bool expire(uint64_t now) {
    if (!health.armed || now - last_us < command_timeout_us) return false;
    ++diagnostics.timeouts;
    stop(StopReason::Timeout);
    return true;
  }

  CommandHealth snapshot(uint64_t now) const {
    auto copy = health;
    copy.sample_us = now;
    copy.age_us =
        !last_us || now - last_us > UINT32_MAX ? UINT32_MAX : now - last_us;
    return copy;
  }

  // Compute outside the interrupt-masked snapshot. Round up to whole ms.
  void percentiles(CommandDiagnostics& out) const {
    auto percentile = [&](unsigned per_thousand) -> uint8_t {
      uint64_t count = 0;
      for (unsigned i = 0; i < sizeof(gaps) / sizeof(gaps[0]); ++i) {
        count += gaps[i];
        if (count * 1000 >= samples * per_thousand) return i;
      }
      return 0;
    };
    out.p95_ms = percentile(950);
    out.p99_ms = percentile(990);
    out.p999_ms = percentile(999);
  }

  // Call expire first, even if the timer interrupt is pending.
  void receive(const VelocityTarget& cmd, uint64_t now) {
    if (health.armed && now - last_us >= command_timeout_us) return;
    if (!std::isfinite(cmd.left_rad_sec) || !std::isfinite(cmd.right_rad_sec)) {
      ++diagnostics.invalid;
      return;
    }
    if (cmd.boot_id != health.boot_id || cmd.session != health.session ||
        now - cmd.sample_us >= command_timeout_us) {
      ++diagnostics.stale;
      return;
    }
    if (cmd.op == Operation::Arm && !health.armed && cmd.left_rad_sec == 0 &&
        cmd.right_rad_sec == 0 && cmd.seq == 0) {
      health.armed = 1;
      health.applied = health.gap_us = 0;
    } else {
      uint32_t delta = cmd.seq - health.accepted;
      if (!health.armed || !delta || delta >= 0x80000000u ||
          (cmd.op != Operation::Drive && cmd.op != Operation::Disarm)) {
        ++diagnostics.stale;
        return;
      }
      diagnostics.missing += delta - 1;
      health.gap_us = now - last_us;
      ++gaps[(health.gap_us + 999) / 1000];
      ++samples;
      if (health.gap_us > diagnostics.max_gap_us)
        diagnostics.max_gap_us = health.gap_us;
      if (cmd.op == Operation::Disarm) stop(StopReason::Operator);
    }
    health.accepted = cmd.seq;
    last_us = now;
    target = cmd;
  }
};

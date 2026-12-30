#pragma once
#include <algorithm>
#include <chrono>

#include "hardware_interfaces.h"
#include "mechanism/common/telemetry.h"

class SerialMotorDriver : public IMotorDriver {
  using Clock = std::chrono::steady_clock;
  using Us = std::chrono::microseconds;
  int fd_;
  PacketReader<EncoderIMUTelemetry> reader_;
  CommandHealth health_{};
  Clock::time_point report_ = Clock::now(), received_ = report_, sent_{};
  bool online_ = false, requested_ = false;
  uint32_t seq_ = 0, generated_ = 0, writes_ = 0, failures_ = 0, frames_ = 0;
  uint32_t bad_frames_ = 0;
  int64_t max_send_gap_ = 0;

  void transmit(Operation op, float left, float right) {
    VelocityTarget cmd{health_.boot_id,
                       health_.sample_us,
                       health_.session,
                       op == Operation::Arm ? 0 : ++seq_,
                       op,
                       -left,
                       right,
                       0};
    uint8_t bytes[sizeof(cmd) + 2];
    auto size = encode_packet(cmd, bytes);
    auto now = Clock::now();
    if (sent_ != Clock::time_point{}) {
      auto gap = std::chrono::duration_cast<Us>(now - sent_).count();
      max_send_gap_ = std::max<int64_t>(max_send_gap_, gap);
      if (gap > 40000) std::cerr << "send_late gap_us=" << gap << '\n';
    }
    sent_ = now;
    ssize_t n = write(fd_, bytes, size);
    if (n != static_cast<ssize_t>(size)) {
      ++failures_;
      std::cerr << "command_write_failed seq=" << cmd.seq << " bytes=" << n
                << " expected=" << size << '\n';
    } else
      ++writes_;
  }

  void observe(CommandHealth h, Clock::time_point now) {
    bool changed = !online_ || h.boot_id != health_.boot_id ||
                   h.session != health_.session;
    if (changed) {
      requested_ = false;
      sent_ = {};
      std::cerr << "pico_session boot=" << h.boot_id << " session=" << h.session
                << '\n';
    }
    if (changed || h.armed != health_.armed) {
      std::cerr << "motor_state=" << (h.armed ? "ARMED" : "DISARMED")
                << " last_stop="
                << (h.last_stop == StopReason::Timeout    ? "timeout"
                    : h.last_stop == StopReason::Operator ? "operator"
                                                          : "boot")
                << " accepted=" << h.accepted << '\n';
    }
    if (h.accepted != health_.accepted && h.gap_us > 40000) {
      std::cerr << "command_late accepted=" << h.accepted
                << " gap_us=" << h.gap_us << '\n';
    }
    ++frames_;
    health_ = h;
    received_ = now;
    online_ = true;
  }

  // Diagnostics never refresh the last control sample or authorize motion.
  static void reportDiagnostics(const CommandDiagnostics& d) {
    std::cerr << "command_diagnostics boot=" << d.boot_id
              << " telemetry_dropped=" << d.telemetry_dropped
              << " diagnostics_dropped=" << d.diagnostics_dropped
              << " watchdog_reset=" << +d.watchdog_reset
              << " p95_ms=" << +d.p95_ms << " p99_ms=" << +d.p99_ms
              << " p999_ms=" << +d.p999_ms << " max_gap_us=" << d.max_gap_us
              << " missing=" << d.missing << " crc=" << d.crc_errors
              << " decode=" << d.decode_errors << " stale=" << d.stale
              << " invalid=" << d.invalid << " timeouts=" << d.timeouts << '\n';
  }

 public:
  explicit SerialMotorDriver(int fd) : fd_(fd) {}

  // Called once per control step with a nonblocking serial descriptor.
  void pollTelemetry(Clock::time_point now = Clock::now()) {
    if (online_ && now - received_ >= Us(command_timeout_us)) {
      online_ = requested_ = false;
      std::cerr << "telemetry_lost motor_state=UNKNOWN\n";
    }
    uint8_t bytes[1024];
    ssize_t n = read(fd_, bytes, sizeof(bytes));
    EncoderIMUTelemetry packet{};
    CommandDiagnostics diagnostics{};
    for (ssize_t i = 0; i < n; ++i) {
      auto result = reader_.feed(bytes[i], packet, &diagnostics);
      if (result == FrameResult::Valid)
        observe(packet.health, now);
      else if (result == FrameResult::Diagnostics)
        reportDiagnostics(diagnostics);
      else if (result != FrameResult::Pending)
        ++bad_frames_;
    }
    if (now - report_ >= std::chrono::seconds(1)) {
      double seconds = std::chrono::duration<double>(now - report_).count();
      std::cerr << "motor_state="
                << (!online_        ? "UNKNOWN"
                    : health_.armed ? "ARMED"
                                    : "DISARMED")
                << " generated=" << generated_
                << " send_hz=" << writes_ / seconds
                << " max_send_gap_us=" << max_send_gap_
                << " write_errors=" << failures_
                << " telemetry_hz=" << frames_ / seconds
                << " bad_frames=" << bad_frames_ << " telemetry_age_us="
                << std::chrono::duration_cast<Us>(now - received_).count()
                << " seq=" << seq_ << " accepted=" << health_.accepted
                << " applied=" << health_.applied
                << " age_us=" << health_.age_us << '\n';
      report_ = now;
      writes_ = frames_ = max_send_gap_ = 0;
    }
  }

  bool canArm() const { return online_ && !health_.armed; }
  void arm() {
    if (!canArm()) return;
    seq_ = 0;
    requested_ = true;
    transmit(Operation::Arm, 0, 0);
  }
  void disarm() {
    if (requested_) transmit(Operation::Disarm, 0, 0);
    requested_ = false;
  }
  void sendVelocityCommand(float left, float right) override {
    ++generated_;
    if (requested_ && health_.armed) transmit(Operation::Drive, left, right);
  }
};

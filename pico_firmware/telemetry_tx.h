#pragma once

#include "../mechanism/common/pico_protocol.h"

// Only the main loop touches this queue. A new sample replaces the unsent
// sample of its type. Bytes already accepted by USB cannot be recalled.
class TelemetryTx {
  EncoderIMUTelemetry control_{};
  CommandDiagnostics diagnostics_{};
  bool control_pending_ = false, diagnostics_pending_ = false;
  uint32_t control_drops_ = 0, diagnostic_drops_ = 0;

  // A short write commits the frame. Finish it before starting another.
  uint8_t active_[sizeof(EncoderIMUTelemetry) + 2];
  size_t offset_ = 0, length_ = 0;

  template <class Packet, class Usb>
  bool send(Packet& packet, bool& pending, Usb& usb) {
    if (!pending) return true;
    uint8_t bytes[sizeof(Packet) + 2];
    if (usb.available() < sizeof(bytes)) return false;
    size_t length = encode_packet(packet, bytes);
    size_t written = usb.write(bytes, length);
    if (!written) return false;
    pending = false;
    if (written == length) return true;
    length_ = length - written;
    offset_ = 0;
    memcpy(active_, bytes + written, length_);
    return false;
  }

 public:
  void offer(const EncoderIMUTelemetry& control) {
    if (control_pending_) ++control_drops_;
    control_ = control;
    control_pending_ = true;
  }

  void offer(const CommandDiagnostics& diagnostics) {
    if (diagnostics_pending_) ++diagnostic_drops_;
    diagnostics_ = diagnostics;
    diagnostics_pending_ = true;
  }

  template <class Usb>
  void pump(Usb& usb) {
    if (offset_ < length_) {
      if (usb.available() < length_ - offset_) return;
      offset_ += usb.write(active_ + offset_, length_ - offset_);
      if (offset_ < length_) return;
    }
    if (!send(control_, control_pending_, usb)) return;
    diagnostics_.telemetry_dropped = control_drops_;
    diagnostics_.diagnostics_dropped = diagnostic_drops_;
    send(diagnostics_, diagnostics_pending_, usb);
  }
};

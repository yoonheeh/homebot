#pragma once
#include <stddef.h>
#include <stdint.h>
#include <string.h>

constexpr uint64_t command_timeout_us = 100000;
enum class Operation : uint8_t { Arm = 1, Drive, Disarm };
enum class StopReason : uint8_t { Boot, Timeout, Operator };

struct __attribute__((packed)) CommandHealth {
  uint64_t boot_id;
  uint64_t sample_us;
  uint32_t session;
  uint32_t accepted, applied;
  uint32_t age_us, gap_us;
  StopReason last_stop;
  uint8_t armed;
};

struct __attribute__((packed)) CommandDiagnostics {
  uint64_t boot_id;
  uint32_t max_gap_us;
  uint8_t p95_ms, p99_ms, p999_ms;
  uint32_t missing, crc_errors, decode_errors, stale, invalid, timeouts;
  uint32_t telemetry_dropped, diagnostics_dropped;
  uint8_t watchdog_reset;
  uint16_t crc16;
};

struct __attribute__((packed)) VelocityTarget {
  uint64_t boot_id;
  uint64_t sample_us;  // Echo the Pico clock from the latest telemetry.
  uint32_t session;
  uint32_t seq;
  Operation op;
  float left_rad_sec;
  float right_rad_sec;
  uint16_t crc16;
};

struct __attribute__((packed)) EncoderIMUTelemetry {
  uint32_t timestamp_us;  // Hardware microsecond timestamp since boot
  int32_t count_fl;
  int32_t count_rl;
  int32_t count_fr;
  int32_t count_rr;
  float accel_x;
  float accel_y;
  float accel_z;
  float gyro_x;
  float gyro_y;
  float gyro_z;
  CommandHealth health;
  uint16_t crc16;
};

// The decoded length identifies each frame on this fixed-layout link.
static_assert(sizeof(VelocityTarget) == 35, "command layout");
static_assert(sizeof(EncoderIMUTelemetry) == 84, "control layout");
static_assert(sizeof(CommandDiagnostics) == 50, "diagnostics layout");

// Standard CRC16-CCITT helper
inline uint16_t calculate_crc16(const uint8_t* data, size_t length) {
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < length; ++i) {
    crc ^= data[i] << 8;
    for (uint8_t j = 0; j < 8; ++j) {
      if (crc & 0x8000)
        crc = (crc << 1) ^ 0x1021;
      else
        crc <<= 1;
    }
  }
  return crc;
}

// COBS Encoding Algorithm
inline size_t cobs_encode(const uint8_t* ptr, size_t length, uint8_t* dst) {
  size_t read_index = 0, write_index = 1, code_index = 0;
  uint8_t code = 1;

  while (read_index < length) {
    if (ptr[read_index] == 0) {
      dst[code_index] = code;
      code = 1;
      code_index = write_index++;
      read_index++;
    } else {
      dst[write_index++] = ptr[read_index++];
      code++;
      if (code == 0xFF) {
        dst[code_index] = code;
        code = 1;
        code_index = write_index++;
      }
    }
  }
  dst[code_index] = code;
  dst[write_index++] = 0x00;  // Frame delimiter
  return write_index;
}

// COBS Decoding Algorithm
// dst_capacity is the size of the caller-provided dst buffer; decoding aborts
// with 0 if the frame would overflow it.
inline size_t cobs_decode(const uint8_t* ptr, size_t length, uint8_t* dst,
                          size_t dst_capacity) {
  size_t read_index = 0, write_index = 0, code = 0, i = 0;
  while (read_index < length) {
    code = ptr[read_index];
    if (read_index + code > length && code != 1) return 0;  // Malformed
    read_index++;
    for (i = 1; i < code; i++) {
      if (write_index >= dst_capacity) return 0;
      dst[write_index++] = ptr[read_index++];
    }
    if (code != 0xFF && read_index != length) {
      if (write_index >= dst_capacity) return 0;
      dst[write_index++] = 0;
    }
  }
  return write_index;
}

template <class Packet>
inline size_t encode_packet(Packet& packet,
                            uint8_t (&bytes)[sizeof(Packet) + 2]) {
  static_assert(sizeof(Packet) < 254, "COBS buffer requires a short frame");
  auto* raw = reinterpret_cast<uint8_t*>(&packet);
  packet.crc16 = calculate_crc16(raw, sizeof(packet) - 2);
  return cobs_encode(raw, sizeof(packet), bytes);
}

enum class FrameResult { Pending, Malformed, BadCRC, Valid, Diagnostics };

template <class Packet>
class PacketReader {
  uint8_t bytes[sizeof(Packet) + 1];
  size_t used = 0;

 public:
  FrameResult feed(uint8_t byte, Packet& packet,
                   CommandDiagnostics* diagnostics = nullptr) {
    if (byte) {
      if (used < sizeof(bytes))
        bytes[used++] = byte;
      else
        used = sizeof(bytes) + 1;  // Discard through the next delimiter.
      return FrameResult::Pending;
    }
    size_t length = used;
    used = 0;
    if (length > sizeof(bytes)) return FrameResult::Malformed;
    uint8_t raw[sizeof(Packet)];
    size_t n = cobs_decode(bytes, length, raw, sizeof(raw));
    bool diagnostic = diagnostics && n == sizeof(CommandDiagnostics);
    if (!diagnostic && n != sizeof(Packet)) return FrameResult::Malformed;
    uint16_t crc;
    memcpy(&crc, raw + n - 2, 2);
    if (calculate_crc16(raw, n - 2) != crc) return FrameResult::BadCRC;
    if (diagnostic) {
      memcpy(diagnostics, raw, n);
      return FrameResult::Diagnostics;
    }
    memcpy(&packet, raw, n);
    return FrameResult::Valid;
  }
};

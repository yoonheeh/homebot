#include <sys/socket.h>

#include <cassert>
#include <vector>

#include "../command_state.h"
#include "../telemetry_tx.h"
#include "mechanism/hal/serial_motor_driver.h"

static void deadlines() {
  CommandState state;
  auto& h = state.health;
  h.boot_id = 7;
  VelocityTarget cmd{7, 100, 0, 1, Operation::Drive, 3, 3, 0};
  state.receive(cmd, 100);
  assert(!h.armed);
  cmd.op = Operation::Arm;
  cmd.seq = 0;
  state.receive(cmd, 100);
  assert(!h.armed);
  cmd.left_rad_sec = cmd.right_rad_sec = 0;
  state.receive(cmd, 100);
  assert(h.armed);
  auto old_arm = cmd;
  cmd.op = Operation::Drive;
  cmd.seq = 4;
  cmd.left_rad_sec = 5;
  state.receive(cmd, 20100);
  assert(h.accepted == 4 && state.diagnostics.missing == 3 &&
         state.diagnostics.max_gap_us == 20000);
  state.receive(cmd, 30100);
  cmd.seq = 3;
  state.receive(cmd, 40100);
  assert(state.diagnostics.stale == 4);
  auto stats = state.diagnostics;
  state.percentiles(stats);
  assert(stats.p95_ms == 20 && stats.p99_ms == 20 && stats.p999_ms == 20);
  cmd.seq = 5;
  cmd.left_rad_sec = NAN;
  state.receive(cmd, 50100);
  cmd.left_rad_sec = INFINITY;
  state.receive(cmd, 60100);
  assert(state.diagnostics.invalid == 2);
  cmd.left_rad_sec = 3;
  state.receive(cmd, 100100);  // Echoed telemetry is already 100 ms old.
  assert(h.accepted == 4);
  assert(!state.expire(120099));
  assert(state.expire(120100));
  assert(!state.expire(200000) && state.diagnostics.timeouts == 1 && !h.armed);
  old_arm.sample_us = cmd.sample_us = 200000;
  state.receive(old_arm, 200000);
  state.receive(cmd, 200000);
  assert(!h.armed);
  old_arm.session = h.session;
  state.receive(old_arm, 200001);
  assert(h.armed);
  h.accepted = UINT32_MAX;
  cmd.session = h.session;
  cmd.seq = 0;
  state.receive(cmd, 200002);
  assert(h.accepted == 0 && state.diagnostics.missing == 3);
  cmd.seq = 1;
  cmd.op = Operation::Disarm;
  state.receive(cmd, 200003);
  assert(!h.armed && h.last_stop == StopReason::Operator);
  CommandState reboot;
  reboot.health.boot_id = 8;
  old_arm.session = 0;
  reboot.receive(old_arm, 200004);
  assert(!reboot.health.armed);
}

static void frames() {
  PacketReader<VelocityTarget> reader;
  VelocityTarget packet{};
  for (int i = 0; i < 300; ++i) reader.feed(1, packet);
  assert(reader.feed(0, packet) == FrameResult::Malformed);
  reader.feed(255, packet);
  assert(reader.feed(0, packet) == FrameResult::Malformed);
  uint8_t bytes[sizeof(packet) + 2];
  auto length =
      cobs_encode(reinterpret_cast<uint8_t*>(&packet), sizeof(packet), bytes);
  for (size_t i = 0; i < length - 1; i++) reader.feed(bytes[i], packet);
  assert(reader.feed(0, packet) == FrameResult::BadCRC);
}

static void mixed_frames() {
  PacketReader<EncoderIMUTelemetry> reader;
  EncoderIMUTelemetry control{};
  CommandDiagnostics diagnostics{}, received{};
  diagnostics.missing = 7;
  uint8_t bytes[sizeof(diagnostics) + 2];
  auto n = encode_packet(diagnostics, bytes);
  auto feed = [&]() {
    for (size_t i = 0; i < n - 1; ++i)
      assert(reader.feed(bytes[i], control, &received) == FrameResult::Pending);
    return reader.feed(0, control, &received);
  };
  control.health.accepted = 54;
  assert(feed() == FrameResult::Diagnostics);
  assert(received.missing == 7 && control.health.accepted == 54);
  bytes[n - 2] ^= 0x80;
  assert(feed() == FrameResult::BadCRC);
  assert(control.health.accepted == 54);
}

struct FakeUsb {
  size_t space = 0;
  size_t limit = 256;
  std::vector<uint8_t> stream;

  size_t available() const { return space; }

  size_t write(const uint8_t* bytes, size_t length) {
    assert(length <= space);
    size_t count = std::min(length, limit);
    stream.insert(stream.end(), bytes, bytes + count);
    space -= count;
    return count;
  }
};

static void backpressure() {
  TelemetryTx tx;
  FakeUsb usb;
  EncoderIMUTelemetry sample{};
  CommandDiagnostics stats{};
  // No capacity for a minute. The producer must never wait.
  for (unsigned i = 1; i <= 3000; ++i) {
    sample.timestamp_us = i * 20000;
    tx.offer(sample);
    if (i % 50 == 0) {
      stats.missing = i / 50;
      tx.offer(stats);
    }
    tx.pump(usb);
  }
  assert(usb.stream.empty());
  usb.space = sizeof(sample) + 1;
  tx.pump(usb);
  assert(usb.stream.empty());
  usb.space = sizeof(sample) + 2;
  tx.pump(usb);
  assert(usb.space == 0);
  usb.space = 256;
  tx.pump(usb);

  PacketReader<EncoderIMUTelemetry> reader;
  EncoderIMUTelemetry control{};
  CommandDiagnostics received{};
  std::vector<FrameResult> results;
  for (auto byte : usb.stream) {
    auto result = reader.feed(byte, control, &received);
    if (result != FrameResult::Pending) results.push_back(result);
  }
  assert(results.size() == 2 && results[0] == FrameResult::Valid &&
         results[1] == FrameResult::Diagnostics);
  assert(control.timestamp_us == 60000000);
  assert(received.missing == 60 && received.telemetry_dropped == 2999 &&
         received.diagnostics_dropped == 59);
}

static void short_writes() {
  TelemetryTx tx;
  FakeUsb usb;
  usb.space = 256;
  usb.limit = 0;
  EncoderIMUTelemetry sample{};
  tx.offer(sample);
  tx.pump(usb);  // A zero write leaves the sample replaceable.
  sample.timestamp_us = 1;
  tx.offer(sample);
  usb.limit = 7;
  tx.pump(usb);
  assert(usb.stream.size() == 7);
  sample.timestamp_us = 2;
  tx.offer(sample);
  sample.timestamp_us = 3;
  tx.offer(sample);
  tx.offer(CommandDiagnostics{});
  for (int i = 0; i < 60; ++i) tx.pump(usb);
  PacketReader<EncoderIMUTelemetry> reader;
  CommandDiagnostics received{};
  std::vector<uint32_t> timestamps;
  int diagnostics = 0;
  for (auto byte : usb.stream) {
    auto result = reader.feed(byte, sample, &received);
    if (result == FrameResult::Valid)
      timestamps.push_back(static_cast<uint32_t>(sample.timestamp_us));
    else if (result == FrameResult::Diagnostics)
      ++diagnostics;
    else
      assert(result == FrameResult::Pending);
  }
  assert((timestamps == std::vector<uint32_t>{1, 3}));
  assert(diagnostics == 1 && received.telemetry_dropped == 2);
}

static void serial() {
  int fd[2];
  assert(socketpair(AF_UNIX, SOCK_STREAM, 0, fd) == 0);
  assert(fcntl(fd[0], F_SETFL, O_NONBLOCK) == 0);
  SerialMotorDriver host(fd[0]);
  EncoderIMUTelemetry packet{};
  auto write_packet = [&](auto& value) {
    uint8_t bytes[sizeof(value) + 2];
    auto length = encode_packet(value, bytes);
    assert(write(fd[1], bytes, length) == static_cast<ssize_t>(length));
  };
  auto send = [&]() {
    write_packet(packet);
    host.pollTelemetry();
  };
  auto read_cmd = [&]() {
    PacketReader<VelocityTarget> reader;
    VelocityTarget cmd{};
    uint8_t bytes[sizeof(cmd) + 2];
    auto n = recv(fd[1], bytes, sizeof(bytes), MSG_DONTWAIT);
    assert(n == sizeof(bytes));
    FrameResult result{};
    for (auto b : bytes) result = reader.feed(b, cmd);
    assert(result == FrameResult::Valid);
    return cmd;
  };
  auto silence = [&]() {
    host.sendVelocityCommand(2, 2);
    char byte;
    assert(recv(fd[1], &byte, 1, MSG_DONTWAIT) < 0 && errno == EAGAIN);
  };
  CommandDiagnostics diagnostics{};
  diagnostics.timeouts = 3;
  write_packet(diagnostics);
  host.pollTelemetry();
  assert(!host.canArm());
  packet.health.armed = 1;
  write_packet(diagnostics);
  send();
  silence();  // Host restart must not resume an existing session.
  packet.health.armed = 0;
  packet.health.session++;
  send();
  silence();
  host.arm();
  assert(read_cmd().op == Operation::Arm);
  silence();
  packet.health.armed = 1;
  send();
  host.sendVelocityCommand(2, 2);
  auto cmd = read_cmd();
  assert(cmd.op == Operation::Drive && cmd.seq == 1 && cmd.left_rad_sec == -2);
  packet.health.session++;
  packet.health.armed = 0;
  packet.health.last_stop = StopReason::Timeout;

  send();
  silence();
  host.arm();
  assert(read_cmd().op == Operation::Arm);
  packet.health.armed = 1;
  send();
  write_packet(diagnostics);
  host.pollTelemetry(std::chrono::steady_clock::now() +
                     std::chrono::milliseconds(101));
  silence();
  send();
  silence();
  close(fd[0]);
  close(fd[1]);
}

int main() {
  deadlines();
  frames();
  mixed_frames();
  backpressure();
  short_writes();
  serial();
}

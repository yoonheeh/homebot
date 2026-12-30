# Pico Firmware (4WD Encoder & IMU Feedback Chassis)

This repository contains high-performance, low-latency firmware for a 4WD robotic chassis driven by a Raspberry Pi Pico (RP2040) and dual H-bridge motor drivers. It features hardware-accelerated 4x quadrature encoder decoding via PIO, I2C IMU sensor querying, COBS-encoded full-duplex USB serial communication with CRC16-CCITT error checking, and microsecond hardware timestamping.

---

## 1. Electrical Components Used

1.  **Microcontroller:** Raspberry Pi Pico (RP2040)
2.  **Motor Drivers:** 2x TB6612FNG (or equivalent) H-Bridge Dual Motor Driver Boards:
    *   **Board L:** Left Side (Front-Left & Rear-Left Motors)
    *   **Board R:** Right Side (Front-Right & Rear-Right Motors)
3.  **Motors with Integrated Encoders:** 4x Yellow Plastic TT Gearbox Motors (1:48 ratio) with built-in Hall-effect Quadrature Encoders (12 PPR magnetic disc on the high-speed rear motor shaft, yielding 2,304 counts per output wheel revolution under 4x PIO decoding).
4.  **Inertial Measurement Unit (IMU):** 1x MPU-6050 / DZ-223 breakout board (6-axis Accelerometer & Gyroscope).
5.  **Power Supply:** 7.4V nominal rechargeable battery pack (e.g., 2S LiPo, dual 18650 Li-ion cells, or equivalent) with a physical slide/rocker power switch.
6.  **Prototyping:** Breadboard, terminal blocks, and miscellaneous jumper wires.

---

## 2. Verified Wiring Schema

### A. System Power & Common Ground Network

All ground lines (except the actual motor phase wires) must connect to a unified reference point (such as a shared breadboard rail) to complete the control logic circuit.

| Component / Pin | Connected to | Destination Pin / Wire | Purpose |
| :--- | :--- | :--- | :--- |
| **Battery Pack (+)** | Board L & Board R | `VM` | High-current motor supply (7.4V nominal) |
| **Battery Pack (-)** | Board L & Board R | `GND` | High-current motor ground return |
| **Pico 3V3 (Pin 36)** | Board L & Board R | `VCC` & `STBY` | Powers driver logic chips & wakes them from standby |
| **Pico 3V3 (Pin 36)** | All 4 Encoders & MPU-6050 | `VCC` (or Pin 2 on encoders) | 3.3V logic power for sensors |
| **Pico GND (e.g. Pin 3)** | Board L | Logic `gnd` | Establishes control signal reference pool |
| **Board L logic `gnd`** | Board R | Logic `gnd` | **Daisy-chained** ground reference between drivers |
| **Pico GND (e.g. Pin 3)** | All 4 Encoders & MPU-6050 | `GND` (or Pin 5 on encoders) | Ground return for sensor logic |

> ⚠️ **CRITICAL WARNING:** Do **not** connect the actual motor output terminal wires (e.g., `ao1`, `ao2`) to ground. Doing so will create an immediate short-circuit that will destroy the motor driver.

---

### B. Pico to Motor Drivers (Logic Control)

Small jumper wires are used on the driver boards to bridge the A and B channels together. This forces both channels to mirror the exact same Pico command, allowing one driver board to power both motors on its side of the robot.

*   **Board L (Left Driver):** Physically bridge `PWMA` ➔ `PWMB`, `AIN1` ➔ `BIN1`, and `AIN2` ➔ `BIN2`.
*   **Board R (Right Driver):** Physically bridge `PWMA` ➔ `PWMB`, `AIN1` ➔ `BIN1`, and `AIN2` ➔ `BIN2`.

| Pico Pin | Board L (Left Driver) | Board R (Right Driver) | Hardware Function | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| **GP12** | `PWMA` (bridged to `PWMB`) | -- | PWM Slice 6, Channel A | Left Side Speed Control |
| **GP10** | `AIN1` (bridged to `BIN1`) | -- | GPIO Output | Left Side Direction Pin 1 |
| **GP11** | `AIN2` (bridged to `BIN2`) | -- | GPIO Output | Left Side Direction Pin 2 |
| **GP13** | -- | `PWMA` (bridged to `PWMB`) | PWM Slice 6, Channel B | Right Side Speed Control |
| **GP14** | -- | `AIN1` (bridged to `BIN1`) | GPIO Output | Right Side Direction Pin 1 |
| **GP15** | -- | `AIN2` (bridged to `BIN2`) | GPIO Output | Right Side Direction Pin 2 |

---

### C. Motor Drivers to Motors (High Current Output)

These connections deliver raw power directly to the motors. If a motor turns backward relative to the other on its side, simply swap the order of the two wires in its green terminal block.

| Driver Board | Output Terminal | Connects to Motor | Motor Pin / Terminal | Default Polarity |
| :--- | :--- | :--- | :--- | :--- |
| **Board L** | `ao1` | Front-Left | Pin 6 | Positive (+) |
| **Board L** | `ao2` | Front-Left | Pin 1 | Negative (-) |
| **Board L** | `bo1` | Rear-Left | Pin 6 | Positive (+) |
| **Board L** | `bo2` | Rear-Left | Pin 1 | Negative (-) |
| **Board R** | `ao1` | Front-Right | Pin 6 | Positive (+) |
| **Board R** | `ao2` | Front-Right | Pin 1 | Negative (-) |
| **Board R** | `bo1` | Rear-Right | Pin 6 | Positive (+) |
| **Board R** | `bo2` | Rear-Right | Pin 1 | Negative (-) |

---

### D. Encoders & IMU to Pico (Sensor Inputs)

The PIO module utilizes consecutive pin pairs (`GP(X)` and `GP(X+1)`) for hardware state evaluation. The MPU-6050 communicates over standard hardware I2C0.

| Sensor / Location | Physical Connection | Pico Pin Number | Pico GPIO Designation | Assigned Driver Block |
| :--- | :--- | :--- | :--- | :--- |
| **Front-Left Encoder** | Phase A & Phase B | Pin 4 & Pin 5 | `GP2` & `GP3` | PIO0, State Machine 0 |
| **Rear-Left Encoder** | Phase A & Phase B | Pin 6 & Pin 7 | `GP4` & `GP5` | PIO0, State Machine 1 |
| **Front-Right Encoder** | Phase A & Phase B | Pin 9 & Pin 10 | `GP6` & `GP7` | PIO0, State Machine 2 |
| **Rear-Right Encoder** | Phase A & Phase B | Pin 11 & Pin 12 | `GP8` & `GP9` | PIO0, State Machine 3 |
| **MPU-6050 SDA** | I2C Serial Data | **Pin 21** | **`GP16`** | Hardware I2C0 Block |
| **MPU-6050 SCL** | I2C Serial Clock | **Pin 22** | **`GP17`** | Hardware I2C0 Block |

---

## 3. Communication Protocol

The host and Pico share [pico_protocol.h](../mechanism/common/pico_protocol.h). Each packed little-endian packet ends with CRC16-CCITT over all preceding fields. COBS encoding reserves zero for the frame delimiter. The receiver checks the decoded length and CRC before using the packet. Length identifies the packet type. There is no separate version or type byte.

| Packet | Direction | Target rate | Decoded bytes | Bytes including COBS and delimiter |
| --- | --- | ---: | ---: | ---: |
| `VelocityTarget` | Host to Pico | 50 Hz while driving | 35 | 37 |
| `EncoderIMUTelemetry` | Pico to host | 50 Hz | 84 | 86 |
| `CommandDiagnostics` | Pico to host | 1 Hz | 50 | 52 |

The Pico sends control feedback first, then diagnostics on the first loop and whenever at least one second has elapsed since the previous diagnostic sample. At nominal rates this uses 4,352 bytes/s from Pico to host, down from 5,900 bytes/s for the combined 116-byte packet. The command stream still uses 1,850 bytes/s at 50 Hz.

### Packet layouts

Offsets start at zero in the decoded packet. Each row lists fields in transmission order.

| Packet | Bytes | Fields |
| --- | --- | --- |
| Command | 0–23 | `boot_id` and echoed `sample_us` (64 bits each), `session` and `seq` (32 bits each) |
| Command | 24–34 | Operation (1 arm, 2 drive, 3 disarm), two 32-bit wheel speeds in rad/s, CRC |
| Control | 0–43 | 32-bit sensor timestamp, four signed encoder counts, three acceleration and three gyro floats |
| Control | 44–71 | `boot_id`, `sample_us`, `session`, last `accepted` and `applied` sequence numbers |
| Control | 72–83 | `age_us`, `gap_us`, last stop (0 boot, 1 timeout, 2 operator), armed flag, CRC |
| Diagnostics | 0–14 | 64-bit `boot_id`, 32-bit `max_gap_us`, three one-byte percentiles in ms (95, 99, 99.9) |
| Diagnostics | 15–38 | Six 32-bit counters (missing, CRC errors, decode errors, stale, invalid, timeouts) |
| Diagnostics | 39–49 | Two 32-bit counts of overwritten control and diagnostic packets, watchdog reset flag, CRC |

Only valid control feedback updates the host's view of motor state and supplies the timestamp echoed in commands. Diagnostics cannot authorize motion or extend the feedback deadline. The passive estimator queues only control packets. Use the logged boot ID to match diagnostics to a Pico boot.

### When the host stops reading

`TelemetryTx` in [telemetry_tx.h](telemetry_tx.h) holds one waiting control sample and one waiting diagnostic sample. Newer samples replace older waiting ones of the same type. Each USB service pass checks the available transmit space before starting a complete frame. If a write accepts only part of a frame, the Pico keeps its remaining bytes and sends them before starting another frame. The main loop keeps processing commands and feeding the watchdog without waiting for USB space.

Data already in USB or Linux buffers may still arrive first when reads resume. Check the Pico sample time and session before interpreting old feedback. A host pause can skip IMU measurements. Encoder counts are cumulative.

* `telemetry_dropped` and `diagnostics_dropped` count replaced control and diagnostic samples since boot, including periods with no open reader. Compare the change over the interval of interest. They do not count lost host commands or losses after the Pico handed bytes to USB.
* `watchdog_reset` uses `watchdog_enable_caused_reboot()` before enabling the new watchdog. This distinguishes watchdog expiry from an SDK-requested reboot.
* Hosts expecting 42-byte diagnostics must be rebuilt for the new 50-byte packet. Control feedback and commands retain their previous lengths.

### Command loss and rearming

Build the host and Pico together. Hosts expecting the previous combined packet cannot read this split stream. Use either `control` or `run_estimator` on the serial device. They take an exclusive lock because two readers would split the byte stream.

Real `control` requires a terminal. Wait for the disarmed prompt, type **!** followed by **Enter**, then wait for **ARMED** before using WASD. X quits. Arming sends zero speed. A restarted process ignores an existing armed session. Do not script the arming keys or have systemd replay them. Simulation keeps its existing controls.

Each command echoes the latest Pico boot ID, session and telemetry time. The Pico rejects old sessions, timestamps at least 100 ms old, duplicates, backwards sequences and non-finite velocities. An arm packet must have sequence zero and zero speeds. Drive and disarm packets advance the sequence. Timeout or disarm changes the session. Only a new arm can resume motion.

The Pico checks the **provisional 100 ms** deadline about every millisecond in a dedicated timer interrupt. It clears GP10, GP11, GP14 and GP15 and requests zero PWM on GP12 and GP13. Interrupt latency and the PWM cycle add delay. The separate 500 ms watchdog resets stalled firmware. A reset loses counters. Both STBY pins are documented as tied high, so these writes cannot put the drivers in standby. Verify the installed boards, reset pin levels and actual driver outputs before relying on them.

### Reading the logs

`control` writes state changes, failures and one-second summaries to stderr. A service capturing stderr can retain these in journald. Loss of valid control feedback for 100 ms clears local permission to drive. UNKNOWN means the host cannot establish motor state. Remaining Pico measurements are the last received values.

* `motor_state` and `last_stop` appear on state changes. The host prints `command_diagnostics` when a valid diagnostic packet arrives. Counters may lag the state change by about a second or longer if a packet is lost.
* Compare `generated` (host calls), `send_hz` (complete writes), `write_errors` and `max_send_gap_us` (last reporting interval) with `telemetry_hz` and `telemetry_age_us` for control feedback. `bad_frames` includes malformed or corrupt packets of either telemetry type.
* Compare `seq` (last attempted), `accepted` and `applied` (last sequence written to PWM). Multiple accepted commands can arrive during one loop. Only the newest reaches PWM. Applied does not confirm wheel movement.
* `missing` counts skipped sequence numbers when a later command arrives. A corrupt frame can count as both a CRC error and a subsequent gap. Trailing losses may only show up as a timeout. Check `crc`, `decode`, `invalid`, `stale` and `timeouts` separately. These Pico counters accumulate until reset.
* `age_us` is time since acceptance at the telemetry sample. UINT32_MAX means no command yet or saturated age. `p95_ms`, `p99_ms`, `p999_ms` (99.9th percentile) and `max_gap_us` cover intervals between accepted commands within armed sessions since boot. Percentiles round up to milliseconds. Expirations are excluded, so always inspect timeout counts too.

After a USB reset, Linux can assign a different device number. Run `ls -l /dev/serial/by-id/` and restart `control --mode real --port <path>` with the matching Pico symlink. The previous serial descriptor cannot follow a reconnect. The controller starts without permission to drive.

### Verification

See the [zero-speed Firefly results and remaining checks](bench-54.md).

Run from the repository root on a host with a C++17 compiler.

```sh
c++ -std=c++17 -I. -Wall -Wextra -Werror -fsanitize=address,undefined pico_firmware/tests/command_test.cpp -o /tmp/homebot-command-test
/tmp/homebot-command-test
bazel test //pico_firmware:command_test
bazel build //apps/manual_control:control //apps/manual_control:run_estimator
```

For a separately authorized bench test, first isolate motor power. Confirm board wiring and capture GP10–GP15, STBY and reset with a logic analyzer. Use a spare GPIO on a test build to mark each accepted command. Record the maximum delay from the last marker to both PWM outputs low and direction pins low across repeated trials at different PWM phases.

1. Record normal command intervals under representative load. Drop three frames, corrupt a CRC, replay a sequence and pause sending. Check each counter and confirm invalid frames cannot extend the deadline.
2. Kill and restart the host. Disconnect USB data while keeping the Pico powered. Restore the link and replay buffered frames. Verify no drive until fresh explicit arming.
3. Keep the serial port open and pause reads for at least three seconds. Drain buffered frames and verify a stable boot ID, rising drop counts, valid CRCs and a disarmed state after command loss. Stall I²C separately with interrupts running and confirm the timer stops drive before watchdog reset. Separately stall with interrupts masked to characterize watchdog-only behavior. Capture pin levels through reset and startup.
4. With separately authorized, restrained hardware, verify actual driver behavior and wheel stopping time. Record those separately from the GPIO timing. If outputs can drive during reset, resolve driver enable wiring before operation. Review measurements before accepting the timeout.

---

## 4. Grounding & Noise Isolation Best Practices

To protect the Pico and encoders from high-frequency electrical noise and voltage spikes generated by H-bridge switching:

1.  **Keep High-Current Grounds Separate:** Route the heavy battery negative line directly into the high-power `GND` terminal of the driver boards using thick wire.
2.  **Daisy-Chain Signal Grounds:** Connect the logic-level grounds using a neat daisy chain:
    `Pico GND` ➔ `Board L logic gnd` ➔ `Board R logic gnd`
    This provides a clean, noise-free voltage reference without exposing the Pico to high motor current return loops.

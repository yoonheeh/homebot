# Command loss on Firefly and Pico, 2026-12-30

Motor power was disconnected. Every valid drive command requested zero velocity. The tests used the RP2040 over USB serial, first with a test sender and then with the ARM64 build of `apps/manual_control:control`. The firmware ELF had SHA-256 `c81a67b26b2a44e838421930913e6e331fc9340300c3f63216c08a7bc1ffa7f2`.

## Original firmware with blocking writes

| Test | Pico feedback |
| --- | --- |
| Read two six-second captures, closing the serial port between them | Each contained 300 control and 6 diagnostic packets with valid CRCs. The boot ID stayed the same. |
| Freeze the sender with SIGSTOP after 50 acknowledged zero commands | First disarmed sample reported an age of 120.136 ms and a new session. |
| Kill the sender with SIGKILL after 50 acknowledged zero commands | First disarmed sample reported an age of 120.138 ms and a new session. |
| Replay previous arm and drive packets and send a drive without rearming | The Pico stayed disarmed. |
| Skip sequences 1–3, then send a bad CRC, NaN, duplicate, malformed and partial frames | Missing count increased by three. Sequence 4 remained the last accepted command. First disarmed sample reported 120.135 ms. |
| Send 35 malformed frames per feedback cycle for seven cycles | The Pico reported a timeout and decode errors while input continued. |
| Disable the Pico USB device in Linux for 500 ms, then restore it | Boot ID stayed the same. The session advanced and the Pico reported a timeout. Replayed commands failed. Fresh arming and explicit disarming succeeded. |
| Keep the serial port open and stop reading for three seconds | The USB device disconnected and enumerated again. The Pico reported a new boot ID, watchdog reset flag, cleared counters and disarmed state. |
| Kill the real controller after sequence 72 and immediately restart without arm input | The new process initially saw the old armed session, sent no commands and reported disarmed after expiry. |

The Pico samples control feedback about every 20 ms. The largest first disarmed age observed in the two sender interruption tests was 120.138 ms. These samples cannot establish the time of the GPIO transition. The USB interruption and read pause tests only establish the state observed after reconnection. The watchdog flag alone cannot distinguish a deliberate reboot from a firmware stall.

## Retest with nonblocking USB writes

The replacement firmware ELF had SHA-256 `4e3b7ab3f9a4996f8e15a9a5b449b2f1b7add333082ac1026996b20e0a62d09b`. Motor power remained disconnected. The Pico reported the same boot ID (`15274319656518733510`) throughout these tests and `watchdog_reset=0`.

For each pause, the sender armed at zero, verified ten zero-speed commands were applied, then left the port open without reading. It injected one bad CRC 250 ms before reads resumed. After draining buffered data, the host checked the current session, counters and CRCs. Each pause produced one timeout and one command CRC error. The Pico rejected replayed packets and accepted a fresh zero-speed arm and explicit disarm.

| Read pause | Control samples replaced | Diagnostics replaced | Invalid telemetry frames | Pico rebooted |
| --- | ---: | ---: | ---: | --- |
| 3 seconds | 84 | 1 | 0 | No |
| 10 seconds | 434 | 8 | 0 | No |

Counts are differences between diagnostic samples. They exclude the time before the port was opened. Both runs drained 66 control frames before reaching the first sample at or beyond the end of the pause. Firmware can replace its own waiting packets but cannot withdraw data already accepted by USB or buffered on Linux.

Repeated the SIGSTOP and SIGKILL tests after 50 zero-speed commands. The first disarmed reports showed command ages of 120.256 ms and 100.260 ms respectively. Invalid and continuous malformed traffic did not prevent expiry. A 500 ms USB data interruption advanced the session without a reset. After killing and restarting the updated ARM64 controller, the new process sent no commands and reported a timeout and disarmed state.

## Firefly installation and passive estimation

The installed `~/homebot/bin/control` and `~/homebot/bin/run_estimator` matched the ARM64 build checksums. Both opened the Pico via its `/dev/serial/by-id/` symlink. No arm or drive commands were sent during this check.

The estimator published 104 finite CSV rows in about five seconds. After the first four rows the reported pose age ranged from 0.325 to 19.973 ms, with a median of 9.988 ms. A concurrent controller failed to acquire the serial lock. The estimator exited cleanly on SIGINT. The controller then received control feedback and diagnostic packets, reported disarmed and sent zero commands.

There was no `data/robot_calibration.txt` on Firefly, so the estimator used its built-in wheel geometry. The final logged pose was x = 0, y = 0 and heading = −11.25°. There was no independent heading reference. These checks establish serial compatibility and pose updates only. [Encoder calibration rework](https://github.com/yoonheeh/homebot/issues/77) remains separate.

## Remaining verification

The 100 ms command deadline is provisional. Neither the maximum delay to removal of drive nor wheel stopping time was measured. The read pause exercised USB backpressure. There was no forced I²C stall, masked-interrupt test, physical USB cable removal or powered motor test. Follow the [bench procedure](README.md#verification) before accepting a physical stopping bound.

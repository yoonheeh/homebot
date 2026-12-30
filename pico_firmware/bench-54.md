# Command loss on Firefly and Pico, 2026-12-30

Motor power was disconnected. Every valid drive command requested zero velocity. The tests used the RP2040 over USB serial, first with a test sender and then with the ARM64 build of `apps/manual_control:control`. The firmware ELF had SHA-256 `c81a67b26b2a44e838421930913e6e331fc9340300c3f63216c08a7bc1ffa7f2`.

## Observations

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

## Remaining verification

The 100 ms command deadline is provisional. Neither the maximum delay to removal of drive nor wheel stopping time was measured. The read pause exercised USB backpressure. There was no forced I²C stall, masked-interrupt test, physical USB cable removal or powered motor test. Follow the [bench procedure](README.md#verification) before accepting a physical stopping bound.

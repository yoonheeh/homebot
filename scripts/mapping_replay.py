"""Move past a vertical wall at local Y=2 m with a simulated IMU."""

import argparse
import json
import math
import struct
import time
import uuid


def frame(stream, seq, generation=1):
    angle = seq * 0.004
    common = dict(
        version=1,
        stream_id=stream,
        generation=generation,
        seq=seq,
        device_s=1.0 + seq / 10,
    )
    pose = dict(
        common,
        source="replay",
        frame="openvins_local",
        child_frame="imu",
        position_m=[seq * 0.03, 0.0, 0.4],
        q_global_to_imu_jpl_xyzw=[0.0, 0.0, math.sin(angle / 2), math.cos(angle / 2)],
        initialized=True,
        tracking="unknown",
        position_variance_m2=None,
        orientation_variance_rad2=None,
    )
    width, height = 41, 9
    depth = dict(
        common,
        width=width,
        height=height,
        intrinsics=[40.0, 40.0, 20.0, 4.0],
        imu_to_camera=[[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0]],
    )
    # A pixel at normalized x has local Y direction cos(angle) + x sin(angle).
    row = [
        2 / (math.cos(angle) + (i - 20) / 40 * math.sin(angle)) for i in range(width)
    ]
    body = struct.pack(f"<{width}f", *row) * height
    return pose, json.dumps(depth, separators=(",", ":")).encode() + b"\n" + body


def replay(put, sleep, *, inject_delayed=False):
    def send(stream, seq, generation):
        pose, depth = frame(stream, seq, generation)
        put("homebot/openvins/pose/v1", json.dumps(pose).encode())
        put("homebot/openvins/depth/v1", depth)
        return pose

    first = uuid.uuid4().hex
    for generation, stream in enumerate((first, uuid.uuid4().hex), 1):
        for seq in range(100):
            send(stream, seq, generation)
            sleep(0.1)
            if inject_delayed and generation == 2 and seq in (30, 60):
                # A retired ID alone would only test the viewer's ID cache.
                old = first if seq == 30 else uuid.uuid4().hex
                pose = send(old, 5, 1)
                # A tiny old grid makes an accidental replacement visible in readback.
                header = {
                    key: pose[key]
                    for key in ("version", "stream_id", "generation", "seq", "device_s")
                }
                header.update(width=3, height=2, resolution_m=0.1, origin_xy_m=[0, 0])
                put(
                    "homebot/openvins/grid/v1",
                    json.dumps(header).encode() + b"\n\x00\x01\x02\x00\x01\x02",
                )
                sleep(0.15)
        sleep(2)


if __name__ == "__main__":
    import zenoh

    parser = argparse.ArgumentParser()
    parser.add_argument("--connect", required=True)
    parser.add_argument("--inject-delayed", action="store_true")
    args = parser.parse_args()
    endpoint = args.connect
    if (
        not endpoint.startswith("tcp/127.0.0.1:")
        or not endpoint.split(":")[1].isdecimal()
    ):
        parser.error("replay requires a loopback TCP port")
    config = zenoh.Config()
    config.insert_json5("mode", '"client"')
    config.insert_json5("connect/endpoints", json.dumps([endpoint]))
    config.insert_json5("scouting/multicast/enabled", "false")
    # Probe subscription matching without sending any grid messages.
    with (
        zenoh.open(config) as session,
        session.declare_publisher("homebot/openvins/grid/v1") as grid,
        session.declare_publisher("homebot/openvins/depth/v1") as depth,
    ):
        deadline = time.monotonic() + 45
        while not (grid.matching_status.matching and depth.matching_status.matching):
            if time.monotonic() >= deadline:
                raise SystemExit("Timed out waiting for the mapper and viewer")
            time.sleep(0.05)
        replay(session.put, time.sleep, inject_delayed=args.inject_delayed)

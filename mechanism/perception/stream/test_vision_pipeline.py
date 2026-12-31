from camera import CONFIG, Frames
import time
import sys
import numpy as np

MAX_JITTER_MS = 15.0  # Max acceptable standard deviation in frame delivery


def convert_to_np(val):
    npdict = {
        "uint8": np.uint8,
        "uint16": np.uint16,
    }
    converted = ""
    try:
        converted = npdict[val]
    except KeyError:
        print(f"{val} not valid data type")
    return converted


def run_diagnostics(key, stream_name, config, stop=None):
    print(f"\n[Auto-Test] Analyzing {stream_name} stream...")
    frames = Frames(key, stop)
    try:
        return measure(frames, config)
    except InterruptedError:
        return False
    except TimeoutError:
        print(f"❌ FAIL: {stream_name} hardware stall. No camera sample.")
        return False
    finally:
        frames.close()


def measure(frames, config):
    stream_name = frames.key
    expected_bytes = config["width"] * config["height"] * config["channels"]
    sample_frames = 3 * config["fps"]
    dtype = convert_to_np(config["dtype"])
    arrival_times = []
    generation = 0
    while len(arrival_times) < sample_frames:
        data = frames.recv(timeout=2)
        # A reconnect starts a new pacing measurement.
        if generation != frames.generation:
            generation = frames.generation
            arrival_times.clear()
        arrival_times.append(time.monotonic())
        if len(data) != expected_bytes:
            print(
                f"❌ FAIL: Payload mismatch! Expected {expected_bytes}, got {len(data)}"
            )
            return False
        if len(arrival_times) == 1 and not np.any(np.frombuffer(data, dtype=dtype)):
            print("❌ FAIL: Sensor buffer is dead (all zeros).")
            return False

    # 3. Jitter / Frame Pacing Check
    # Calculate time between consecutive frames in milliseconds
    intervals = np.diff(arrival_times) * 1000
    avg_interval = np.mean(intervals)
    jitter = np.std(intervals)
    actual_fps = 1000.0 / avg_interval

    target_fps = config["fps"]

    print(f"  -> Payload:  {expected_bytes} bytes [PASS]")
    print(f"  -> Data:     Non-zero buffer [PASS]")
    print(f"  -> FPS:      {actual_fps:.1f} (Target: {target_fps})")
    print(f"  -> Pacing:   {avg_interval:.1f}ms avg interval, {jitter:.1f}ms jitter")

    if abs(actual_fps - target_fps) > 2.0:
        print(f"❌ FAIL: {stream_name} FPS unstable.")
        return False

    if jitter > MAX_JITTER_MS:
        print(
            f"❌ FAIL: {stream_name} frame pacing is too erratic (Jitter: {jitter:.1f}ms)."
        )
        return False

    print(f"✅ PASS: {stream_name} stream is healthy.")
    return True


if __name__ == "__main__":
    print("Starting Advanced Vision Diagnostics...")
    print("Note: Make sure to start streaming")

    config = CONFIG
    rgb_key = config["pipeline"]["rgb_key"]
    depth_key = config["pipeline"]["depth_key"]

    success = True

    rgb_config = config["rgb"]
    depth_config = config["depth"]

    if not run_diagnostics(rgb_key, "RGB", rgb_config):
        success = False

    if not run_diagnostics(depth_key, "DEPTH", depth_config):
        success = False

    if success:
        print("\n✅ All streams passed. Vision subsystem is ML-ready.")
        sys.exit(0)
    else:
        print("\n❌ Vision subsystem failed diagnostics.")
        sys.exit(1)

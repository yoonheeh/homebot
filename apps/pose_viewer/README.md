# Watch the OpenVINS IMU trajectory

Run from this directory on a desktop with Python 3.12 and a graphical Matplotlib backend.

```sh
uv run --no-project --python 3.12 --with matplotlib viewer.py --csv demo.csv
uv run --no-project --python 3.12 --with matplotlib --with eclipse-zenoh viewer.py --zenoh
python3 -m unittest
```

Replace demo.csv with the pose CSV from [live.cpp](../../third_party/open_vins/live.cpp). Replay follows device time. The demo moves one metre along X, turns 90° and moves one metre along Y. During a 2.2 second gap the marker stays still and turns orange. The next point appears without a connecting line. When device time goes backwards the old path clears. Close the plot to exit.

Zenoh listens on `homebot/openvins/pose/v1` using discovery. To specify a peer, append `--connect tcp/localhost:7447` with the appropriate address. Use one #88 publisher per key. Start it again to see the reset count increase. A new stream ID clears the path. The viewer ignores retired streams and non-increasing timestamps or sequence numbers within a stream. Missing sequence numbers break the line.

Both axes use the same scale. The arrow shows the IMU +X axis projected onto local XY, counterclockwise from local +X. A vertical axis has no heading. Locating the chassis requires measured mounting geometry. The plot keeps up to 3,000 entries including gaps. Gray points precede visual initialization. Teal means OpenVINS has reported a full visual update at least once. Current tracking quality remains unknown.

After 0.5 seconds without an accepted pose the last estimate stays visible as stale. Live age measures time since local receipt and cannot detect transport delay. Replay age uses scheduled sample times. A gap of at least 0.5 seconds in arrival or device time breaks the line. A return to uninitialized state clears the path.

"""Exercise the viewer over a private loopback connection."""

import json
import sys, socket
from time import monotonic
from unittest.mock import patch

import matplotlib.pyplot as plt
import zenoh
import viewer
from test_map import grid, message

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    endpoint = f"tcp/127.0.0.1:{sock.getsockname()[1]}"
config = zenoh.Config()
config.insert_json5("listen/endpoints", json.dumps([endpoint]))
config.insert_json5("scouting/multicast/enabled", "false")
with zenoh.open(config) as publisher:
    print(endpoint)
    deadline = monotonic() + 10

    def tick(interval):
        if monotonic() > deadline:
            raise TimeoutError("No matched replay")
        ax = plt.gca()
        if ax.images:
            assert ax.images[0].get_array().tolist() == [[0, 1, 2], [1, 1, 2]]
            assert ax.lines[-1].get_xydata().tolist() == [[0.1, 0]]
            print(ax.get_title())
            plt.close("all")
        else:
            publisher.put(viewer.GRID_KEY, grid(1))
            publisher.put(viewer.KEY, message(1))

    with (
        patch.object(plt, "pause", tick),
        patch.object(
            sys, "argv", ["viewer.py", "--zenoh", "--map", "--connect", endpoint]
        ),
    ):
        viewer.main()

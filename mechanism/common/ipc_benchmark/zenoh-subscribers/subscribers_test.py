#!/usr/bin/env python3
import signal
import socket
import sys
import time
from pathlib import Path

from run import Trial, wait_for, darwin_size


def check(t, fault):
    with t:
        transport = t.transport
        t.start(["a", "b", "slow"])

        for i in range(12):
            if i == 1:
                wait_for(
                    lambda: all(t.rows(n, "receive") for n in ("a", "b", "slow")),
                    "initial delivery",
                )
                t.join("viewer")
                time.sleep(0.15)
            t.publish(i, corrupt=fault == "corrupt" and i == 3)
            if i == 4:
                wait_for(lambda: len(t.rows("viewer", "receive")) == 4, "viewer")
                t.leave("viewer")
            if i == 6 and fault == "block":
                t.command("pub", "block")
            if i == 6 and fault == "loss":
                t.command("b", "skip")
                wait_for(lambda: t.rows("b", "skipping"), "skip")
        # The slow consumer has not taken a frame yet.
        for name in ("a", "b", "slow"):
            wait_for(
                lambda: len(t.rows(name, "receive"))
                >= (11 if fault == "loss" and name == "b" else 12),
                "fast progress",
                3,
            )
            rows = t.rows(name, "receive")
            if not all(r["valid"] for r in rows):
                raise RuntimeError("corrupt")
            if [r["id"] for r in rows] != list(range(12)):
                raise RuntimeError("loss")
            if transport == "zenoh" and not any(r["path"] == "shm" for r in rows):
                raise RuntimeError("no SHM")
        for name in ("a", "b", "slow", "viewer"):
            link = t.rows(name, "link")[0]
            if transport == "zenoh":
                assert link["negotiated"] and link["links"][0]["dst"].startswith("tcp/")
                assert any(r["path"] == "shm" for r in t.rows(name, "receive"))
            else:
                assert link["endpoint"] == t.endpoint
        sent = {r["id"]: r["sent"] for r in t.rows("pub", "send")}
        assert len(sent) == 12
        for name in ("a", "b", "slow", "viewer"):
            assert all(r["sent"] == sent[r["id"]] for r in t.rows(name, "receive"))
        assert not t.rows("slow", "take")
        t.command("slow", "take")
        wait_for(lambda: t.rows("slow", "take"), "resume")
        assert t.rows("slow", "take")[0]["id"] == 11
        assert t.rows("slow", "take")[0]["pixel"] == ((16 * 31) ^ 11) % 256
        assert len(t.rows("slow", "drop")) == 11
        assert [r["id"] for r in t.rows("viewer", "receive") if r["valid"]] == list(
            range(1, 5)
        )
        if fault == "stall":
            t.command("b", "stall")
    assert not t.directory.exists()


if not __debug__:
    raise RuntimeError("subscriber tests require Python assertions")


for mode in ("zeromq", "zenoh"):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    for fault, reason in [
        ("loss", "loss"),
        ("corrupt", "corrupt"),
        ("block", "fast progress"),
        ("stall", "teardown"),
        (None, None),
    ]:
        trial = Trial(Path(sys.argv[1]).resolve(), mode, "rgb", port)
        try:
            check(trial, fault)
        except RuntimeError as exc:
            if not reason or str(exc) != reason:
                raise
            print(mode, "rejected", fault, exc, flush=True)
        else:
            assert not reason, fault
            print(mode, "healthy fanout, latest frame, cleanup and reuse passed")
        finally:
            assert not trial.directory.exists()
            if trial.darwin:
                assert any(size >= 16777216 for _, size in trial.live_objects.values())
                assert all(darwin_size(marker) is None for marker in trial.live_objects)
                print(
                    mode,
                    fault,
                    len(trial.live_objects),
                    "live SHM names verified absent after cleanup",
                )
            for name, child in trial.children.items():
                expected = -signal.SIGKILL if fault == "stall" and name == "b" else 0
                assert child.returncode == expected, (name, child.returncode, expected)

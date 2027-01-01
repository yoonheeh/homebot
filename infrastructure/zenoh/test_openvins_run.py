"""Check live run confirmation on an isolated local Zenoh router."""

import json
import socket
import time
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

import zenoh

from infrastructure.zenoh.openvins_run import CurrentRun, KEY
from third_party.open_vins.pose_stream import active_run, config

A = "a" * 32
B = "b" * 32


@contextmanager
def router():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        endpoint = f"tcp/127.0.0.1:{sock.getsockname()[1]}"
    options = zenoh.Config()
    options.insert_json5("mode", '"router"')
    options.insert_json5("scouting/multicast/enabled", "false")
    options.insert_json5("listen/endpoints", json.dumps([endpoint]))
    with zenoh.open(options):
        yield endpoint


class RunTest(unittest.TestCase):
    def test_loopback(self):
        with (
            router() as endpoint,
            zenoh.open(config(endpoint)) as tx,
            zenoh.open(config(endpoint)) as rx,
        ):
            self.assertFalse(CurrentRun(rx)(A, 1))
            with active_run(tx, B, 2):
                check = CurrentRun(rx)
                deadline = time.monotonic() + 5
                while not check(B, 2):
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.25)
                self.assertFalse(CurrentRun(rx)(A, 1))
                self.assertFalse(CurrentRun(rx)(A, 2))
                # Even identical replies are ambiguous.
                with active_run(tx, B, 2):
                    self.assertFalse(CurrentRun(rx)(B, 2))

    def test_invalid_slow_or_repeated_queries(self):
        session = Mock()
        check = CurrentRun(session)
        for invalid in (None, True, 0, 2**63):
            self.assertFalse(check(A, invalid))
        self.assertFalse(check("bad", 1))
        session.get.assert_not_called()
        sample = SimpleNamespace(key_expr=KEY)
        session.get.return_value = [SimpleNamespace(ok=sample)]
        for payload in (
            b"not json",
            b"[]",
            b" " * 257,
            json.dumps(dict(stream_id=A, generation=True)).encode(),
        ):
            sample.payload = payload
            self.assertFalse(CurrentRun(session)(A, 1))
        sample.payload = json.dumps(dict(stream_id=A, generation=1)).encode()
        with patch(
            "infrastructure.zenoh.openvins_run.monotonic",
            side_effect=[0, 0.05, 0.1, 0.3, 0.6],
        ):
            self.assertTrue(check(A, 1))
            self.assertFalse(check(B, 2))
            self.assertFalse(check(A, 1))
        self.assertEqual(session.get.call_count, 6)
        session.get.assert_called_with(
            KEY,
            target=zenoh.QueryTarget.ALL,
            consolidation=zenoh.ConsolidationMode.NONE,
            timeout=0.2,
        )
        session.get.return_value = [SimpleNamespace(ok=None)]
        self.assertFalse(CurrentRun(session)(A, 1))

"""Check a proposed OpenVINS run on the consumer thread before switching."""

import json
import re
from time import monotonic

import zenoh

KEY = "homebot/openvins/current/v1"


class CurrentRun:
    """Call on the first pose or a run change, outside Zenoh callbacks."""

    def __init__(self, session):
        self.session = session
        self.retry_at = 0.0

    def __call__(self, stream_id, generation):
        start = monotonic()
        if (
            start < self.retry_at
            or type(generation) is not int
            or not 1 <= generation < 2**63
            or not isinstance(stream_id, str)
            or not re.fullmatch("[0-9a-f]{32}", stream_id)
        ):
            return False
        self.retry_at = start + 0.25
        matched = False
        try:
            # Request every response. Consolidation would hide competing publishers.
            for reply in self.session.get(
                KEY,
                target=zenoh.QueryTarget.ALL,
                consolidation=zenoh.ConsolidationMode.NONE,
                timeout=0.2,
            ):
                sample = reply.ok
                if (
                    matched
                    or sample is None
                    or str(sample.key_expr) != KEY
                    or len(sample.payload) > 256
                ):
                    return False
                run = json.loads(bytes(sample.payload))
                if not (
                    isinstance(run, dict)
                    and type(run.get("generation")) is int
                    and run == {"stream_id": stream_id, "generation": generation}
                ):
                    return False
                matched = True
        except (zenoh.ZError, ValueError, RecursionError):
            return False
        return matched and monotonic() - start <= 0.25

#!/usr/bin/env python3
"""Analysis checks independent of any observed benchmark winners."""

import unittest

from report import project, phase_stats, retained, timing, viewer_events
from run import schedule, SECOND


class AnalysisTest(unittest.TestCase):
    def test_full_inventory(self):
        cases = list(schedule())
        self.assertEqual(len(cases), 60)
        self.assertEqual(len(set(cases)), 60)
        self.assertEqual(sum(row[2] == "both" for row in cases), 12)

    def test_loan_overlap(self):
        # Two readers hold frame 10 concurrently, then one holds a newer image.
        peak, trace = retained(
            [(0, 1, 10), (1, 1, 10), (2, -1, 10), (3, 1, 11), (4, -1, 10), (5, -1, 11)]
        )
        self.assertEqual(peak, 2)
        self.assertEqual([n for _, n in trace], [1, 1, 1, 2, 1, 0])

    def test_boundary_crossings(self):
        trial = {
            "hz": 10,
            "logs": {
                "viewer5": [
                    {"event": "receive", "arrival": 5 * SECOND + 100},
                    {"event": "exit", "time": 8 * SECOND},
                ]
            },
            "events": [
                dict(name="viewer5", event=k, time=t * SECOND)
                for k, t in (("launch", 5), ("disconnect", 7), ("reaped", 8))
            ],
        }
        changes = viewer_events(trial)

        def frame(offset, duration):
            return dict(sent=offset, arrival=offset + duration)

        rows = [
            frame(5 * SECOND - 100_000_000, 10_000_000),
            frame(5 * SECOND - 2, 10_000_001),
            frame(7 * SECOND, 20_000_000),
            frame(9 * SECOND, 30_000_000),
        ]
        phases = phase_stats(rows, changes)
        shifted = [
            dict(sent=r["sent"] + SECOND, arrival=r["arrival"] + SECOND) for r in rows
        ]
        self.assertEqual(project(shifted, changes, SECOND), phases)
        self.assertEqual(phases["viewer5_before_join"]["over10ms"], 0)
        self.assertEqual(phases["viewer5_join"]["over10ms"], 1)
        self.assertEqual(phases["viewer5_leave"]["over10ms"], 1)
        self.assertEqual(timing(rows)["over10ms"], 3)


if __name__ == "__main__":
    unittest.main()

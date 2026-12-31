"""Verify failures leave no recording that looks complete."""

import errno
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from infrastructure.tools.calibration.oakd import dataset


class DatasetTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "run"

    def partial(self):
        with self.assertRaisesRegex(ValueError, "partial"):
            dataset.validate(self.root)

    def test_interrupted(self):
        with self.assertRaises(KeyboardInterrupt), dataset.Writer(self.root):
            raise KeyboardInterrupt
        self.partial()

    def test_space(self):
        with patch.object(dataset.shutil, "disk_usage") as usage:
            usage.return_value.free = 1
            with self.assertRaisesRegex(OSError, "64 MiB"), dataset.Writer(self.root):
                self.fail()
        self.partial()

    def test_disk_full(self):
        error = OSError(errno.ENOSPC, "full")
        with (
            patch.object(dataset, "space", side_effect=[None, error]),
            self.assertRaisesRegex(OSError, "full"),
            dataset.Writer(self.root) as writer,
        ):
            writer.event("pair", images=(b"image",))
        self.partial()

    def test_queue(self):
        with (
            self.assertRaisesRegex(RuntimeError, "queue full"),
            dataset.Writer(self.root) as writer,
            patch.object(writer.queue, "put_nowait", side_effect=dataset.Full),
        ):
            writer.event("imu")
        self.partial()

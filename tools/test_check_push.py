"""Run with python3 tools/test_check_push.py. Only temporary repos are modified."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CHECK = Path(__file__).resolve().with_name("check_push.py")


class CheckPushTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.log = self.root / ".git" / "calls"
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        bazel = self.root / "bazel"
        bazel.write_text('#!/bin/sh\necho "$@" >> .git/calls\n[ "$1" != "$FAIL" ]\n')
        bazel.chmod(0o755)
        (self.root / "old.cpp").touch()
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True)

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")

    def check(self, fail=""):
        return subprocess.run(
            [sys.executable, CHECK],
            cwd=self.root,
            env=dict(os.environ, PATH=f"{self.root}:{os.environ['PATH']}", FAIL=fail),
            capture_output=True,
            text=True,
        )

    def test_clean_no_sources(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.log.read_text().splitlines()
        self.assertEqual([line.split()[0] for line in calls], ["test", "build"])
        self.assertIn("//...", calls[0])
        self.assertIn("//apps/...", calls[1])

    def test_changed_sources_and_failures(self):
        self.git("rm", "-q", "old.cpp")
        for path in ("new.py", "sample.h", "stub.pyi", "template.ipp", "README.md"):
            (self.root / path).touch()
        self.commit()
        for count, step in enumerate(("run", "test", "build"), 1):
            result = self.check(step)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("bazel " + step, result.stderr)
            calls = self.log.read_text().splitlines()
            self.assertEqual(len(calls), count)
            self.assertIn("format.check", calls[0])
            self.assertEqual(
                calls[0].split("-- ")[1],
                "./new.py ./sample.h ./stub.pyi ./template.ipp",
            )
            self.log.unlink()

    def test_ambiguous_formatter_path(self):
        (self.root / "module:bad.py").touch()
        self.commit()
        self.assertNotEqual(self.check().returncode, 0)
        self.assertFalse(self.log.exists())

    def test_dirty_or_missing_base(self):
        (self.root / "extra.py").touch()
        for stage in (False, True):
            if stage:
                self.git("add", ".")
            self.assertNotEqual(self.check().returncode, 0)
        self.commit()
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.assertNotEqual(self.check().returncode, 0)
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()

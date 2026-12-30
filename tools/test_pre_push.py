"""Exercise Git's actual pre-push invocation in disposable repositories."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parent


class PushTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "checkout"
        self.remote = self.root / "remote repo.git"
        self.log = self.root / "calls"
        self.env = dict(
            {k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
        )
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "test@example.invalid")
        self.git("init", "-q", "--bare", self.remote)
        self.git("remote", "add", "target", self.remote)
        self.git("lfs", "install", "--local")
        self.hook = self.repo / ".git/hooks/pre-push"
        self.original = self.hook.read_bytes(), self.hook.stat().st_mode
        (self.repo / "tools").mkdir()
        shutil.copy(TOOLS / "check_push.py", self.repo / "tools")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/main", self.base)
        self.env.update(
            PATH=f"{self.root}:{self.env['PATH']}",
            LOG=str(self.log),
            REAL_LFS=shutil.which("git-lfs"),
        )
        for name, script in {
            "bazel": 'echo "$1" >> "$LOG"\n[ "$1" != "$FAIL" ]',
            "git-lfs": '''if [ "$1" != pre-push ]; then exec "$REAL_LFS" "$@"; fi
printf '%s\\000' "$@" >> "$LOG"
cat >> "$LOG"
exit "${LFS_EXIT:-0}"''',
        }.items():
            path = self.root / name
            path.write_text("#!/bin/sh\n" + script + "\n")
            path.chmod(0o755)

    def call(self, *args, ok=True, data=None):
        result = subprocess.run(
            args, cwd=self.repo, env=self.env, input=data, capture_output=True
        )
        self.assertEqual(result.returncode == 0, ok, result.stderr.decode())
        return result

    def git(self, *args, ok=True):
        return self.call("git", *args, ok=ok).stdout.decode().strip()

    def manage(self, action, ok=True):
        self.call(sys.executable, TOOLS / "install_pre_push.py", action, ok=ok)

    def test_push_and_rollback(self):
        self.manage("install")
        self.manage("install")
        self.env["FAIL"] = "test"
        self.git("push", "target", "HEAD:refs/heads/check", ok=False)
        self.assertEqual(self.git("ls-remote", "target"), "")
        self.assertEqual(self.log.read_text(), "test\n")
        self.env.pop("FAIL")
        self.git("push", "target", "HEAD:refs/heads/check")
        self.assertIn(self.base, self.git("ls-remote", "target"))
        self.env["FAIL"] = "test"
        self.git("push", "target", ":refs/heads/check")
        self.assertEqual(self.git("ls-remote", "target"), "")
        self.manage("remove")
        self.assertEqual(
            self.original, (self.hook.read_bytes(), self.hook.stat().st_mode)
        )
        self.git("push", "target", "HEAD:refs/heads/again")

    def test_docs_push_still_runs_lfs(self):
        self.manage("install")
        (self.repo / "README.md").touch()
        self.git("add", "README.md")
        self.git("commit", "-qm", "docs")
        head = self.git("rev-parse", "HEAD")
        for code in (7, 0):
            self.log.write_bytes(b"")
            self.env["LFS_EXIT"] = str(code)
            self.git("push", "target", "HEAD:refs/heads/docs", ok=not code)
            self.assertEqual(
                self.log.read_bytes(),
                b"pre-push\0target\0"
                + bytes(self.remote)
                + b"\0"
                + f"HEAD {head} refs/heads/docs {'0' * len(head)}\n".encode(),
            )

    def test_linked_checkout(self):
        other = self.root / "linked"
        self.git("worktree", "add", "-q", "--detach", other)
        self.manage("install")
        self.repo = other
        self.git("commit", "--allow-empty", "-qm", "linked")
        head = self.git("rev-parse", "HEAD")
        line = f"HEAD {head} refs/heads/a {self.base}\n"
        data = (line + line.replace("heads/a", "heads/b")).encode()
        for code in (0, 7):
            self.log.write_bytes(b"")
            self.env["LFS_EXIT"] = str(code)
            result = self.call(self.hook, "target", self.remote, data=data, ok=not code)
            self.assertEqual(result.returncode, code)
            if code:
                self.assertIn(b"git lfs logs last", result.stderr)
            self.assertEqual(
                self.log.read_bytes(),
                b"test\nbuild\npre-push\0target\0" + bytes(self.remote) + b"\0" + data,
            )
        self.env.pop("LFS_EXIT")
        self.log.write_bytes(b"")
        self.git(
            "push",
            "target",
            f"{self.base}:refs/heads/old",
            "HEAD:refs/heads/new",
            ok=False,
        )
        self.assertEqual(self.git("ls-remote", "target"), "")
        self.assertEqual(self.log.read_bytes(), b"")
        self.git("push", "target", "HEAD:refs/heads/linked")
        self.assertIn(head, self.git("ls-remote", "target"))
        self.manage("remove")
        self.assertEqual(self.hook.read_bytes(), self.original[0])

    def test_changed_checker(self):
        self.manage("install")
        (self.repo / "tools/check_push.py").write_text("exit(0)")
        self.git("push", "target", "HEAD:refs/heads/dirty", ok=False)
        self.assertEqual(self.git("ls-remote", "target"), "")

    def test_symlinked_hooks_directory(self):
        directory = self.hook.parent
        shared = self.root / "shared"
        directory.rename(shared)
        directory.symlink_to(shared, target_is_directory=True)
        self.manage("install", ok=False)
        self.assertEqual(self.hook.read_bytes(), self.original[0])

    def test_custom_hooks_path(self):
        self.git("config", "core.hooksPath", str(self.hook.parent))
        self.manage("install", ok=False)
        self.assertEqual(self.hook.read_bytes(), self.original[0])

    def test_preserve_edits_on_removal(self):
        self.manage("install")
        self.hook.write_text("#!/bin/sh\nexit 8\n")
        self.manage("remove", ok=False)
        self.assertEqual(self.hook.read_text(), "#!/bin/sh\nexit 8\n")

    def test_refuse_custom_hook(self):
        self.hook.write_text("#!/bin/sh\nexit 9\n")
        self.manage("install", ok=False)
        self.assertEqual(self.hook.read_text(), "#!/bin/sh\nexit 9\n")


if __name__ == "__main__":
    unittest.main()

"""Opt this clone into Homebot checks, preserving the stock Git LFS script."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def stock_lfs(content):
    # Ask the installed LFS version for its script without changing any hooks.
    manual = subprocess.check_output(["git", "lfs", "update", "--manual"])
    return any(
        block.replace(b"\n\t", b"\n").strip() == content.strip()
        for block in manual.split(b"\n\n")
        if b'git lfs pre-push "$@"' in block
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "remove"])
    args = parser.parse_args()
    setting = subprocess.run(
        ["git", "config", "--get", "core.hooksPath"], capture_output=True
    )
    if setting.returncode != 1:
        sys.exit(
            "Cannot use the default hooks directory. Check git config --get core.hooksPath."
        )
    path = subprocess.check_output(["git", "rev-parse", "--git-path", "hooks/pre-push"])
    hook = Path(os.fsdecode(path.rstrip(b"\n")))
    saved = hook.with_name("pre-push.homebot-lfs")
    script = Path(__file__).with_name("pre-push").read_bytes()
    if hook.parent.is_symlink() or hook.is_symlink() or saved.is_symlink():
        sys.exit("Refusing to change a symlink in the hooks directory.")
    if not hook.is_file() or not os.access(hook, os.X_OK):
        sys.exit(
            "Expected an executable Git LFS pre-push script. Check git lfs install --local."
        )
    current = hook.read_bytes()
    if current == script:
        if not saved.is_file() or not os.access(saved, os.X_OK):
            sys.exit(
                f"Restore the missing or non-executable Git LFS script at {saved}."
            )
        if args.action == "remove":
            saved.replace(hook)
            print("Restored Git LFS for all worktrees in this clone.")
        else:
            print("Homebot checks are already installed.")
        return

    if saved.exists() or args.action == "remove" or not stock_lfs(current):
        sys.exit(
            f"Unrecognized script or existing backup. Inspect {hook} and {saved}. No changes made."
        )

    with tempfile.TemporaryDirectory(dir=hook.parent) as directory:
        new = Path(directory) / "pre-push"
        new.write_bytes(script)
        new.chmod(0o755)
        # A hard link saves the exact original and fails if a backup already exists.
        os.link(hook, saved)
        try:
            new.replace(hook)
        except OSError:
            saved.unlink()
            raise
    print("Installed Homebot checks for all worktrees in this clone.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Cannot manage pre-push checks: {error}")

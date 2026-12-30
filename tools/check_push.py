"""Check the current commit from the root of a Homebot checkout."""

import os
from pathlib import Path
import shlex
import subprocess
import sys

# Match the source extensions accepted by rules_lint's C++ and Python tools.
SOURCES = tuple(
    ".py .pyi .py3 .pyw .cpp .c++ .cc .cp .cppm .cxx .h .h++ .hh .hpp .hxx "
    ".inc .inl .ino .ipp .ixx .re .tcc .tpp .txx".split()
)


def git(*args):
    return subprocess.check_output(["git", *args])


def clean_head():
    head = git("rev-parse", "HEAD").strip().decode()
    if git("--no-optional-locks", "status", "--porcelain", "--untracked-files=all"):
        sys.exit(
            "Run git status and commit or stash changes (including untracked files)."
        )
    return head


def bazel(action, *args):
    cmd = ["bazel", action, "--lockfile_mode=off", *args]
    print("+", shlex.join(cmd), flush=True)
    if subprocess.run(cmd).returncode:
        sys.exit(f"Fix the errors above and retry: {shlex.join(cmd)}")


def run_bazel_checks(base, head):
    paths = git("diff", "--name-only", "-z", "--diff-filter=ACMRT", base, head, "--")
    sources = []
    for name in os.fsdecode(paths).split("\0"):
        if not name.endswith(SOURCES):
            continue
        # rules_lint expands paths in a shell before passing them to find.
        if (
            not name.isascii()
            or not name.isprintable()
            or any(c in name for c in ' *?[:\\"')
            or not Path(name).is_file()
            or Path(name).is_symlink()
        ):
            sys.exit(
                f"Cannot safely format {name!r}. Use a regular file and simple path."
            )
        sources.append("./" + name)

    if sources:
        bazel("run", "//tools/format:format.check", "--", *sources)
    bazel("test", "//...", "--build_tests_only", "--test_output=errors")
    bazel("build", "//apps/...")


def main():
    if git("rev-parse", "--show-prefix").strip():
        sys.exit("Run python3 tools/check_push.py from the repository root.")
    head = clean_head()
    try:
        base = git("merge-base", "refs/remotes/origin/main", head).strip().decode()
    except subprocess.CalledProcessError:
        sys.exit(
            "No common base with origin/main. Run git fetch origin main and retry."
        )

    print(f"Checking {head} against {base}", flush=True)
    # Include deletions and both sides of renames, even for code moved to .md.
    paths = git("diff", "--name-only", "-z", "--no-renames", base, head, "--")
    names = paths.rstrip(b"\0").split(b"\0")
    if paths and all(name.endswith(b".md") for name in names):
        print("Skipping Bazel because only Markdown files changed.")
    else:
        run_bazel_checks(base, head)
    if clean_head() != head:
        sys.exit("HEAD changed while checking. Run python3 tools/check_push.py again.")
    print(f"Checks passed for {head}")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"Failed to run {shlex.join(error.cmd)}. Check your Git checkout.")
    except OSError as error:
        sys.exit(f"Cannot run checks: {error}. Check Git, Bazel and file permissions.")

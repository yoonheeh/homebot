#!/usr/bin/env python3
import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

ROOT = Path(
    os.getenv("FIREFLY_BOARD_DIR", "~/.local/state/agents/firefly-board")
).expanduser()
STATE = ROOT / "board.json"
RESOURCES = ["npu", "camera", "serial", "motors", "checkout", "network"]
SSH_CONFIG = Path(__file__).resolve().parents[3] / "config/firefly.ssh"
SSH = ["ssh", "-F", str(SSH_CONFIG)]
BOARD = "homebot-firefly"


def save(board):
    with tempfile.NamedTemporaryFile("w", dir=ROOT, delete=False) as out:
        json.dump(board, out, indent=2)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, STATE)


def conflict(a, b):
    if "exclusive" in (a["mode"], b["mode"]):
        return "exclusive access"
    common = set(a["resources"]) & set(b["resources"])
    if a["checkout"] == b["checkout"] == "read":
        common.discard("checkout")
    return ", ".join(sorted(common))


def describe(s):
    def minutes(key):
        return int(
            (
                datetime.now(timezone.utc)
                - datetime.fromisoformat(s[key].replace("Z", "+00:00"))
            ).total_seconds()
            // 60
        )

    idle = minutes("last_seen")
    stale = " STALE?" if idle >= 720 else ""
    resources = (
        ", ".join(
            r if r != "checkout" else "checkout:" + s["checkout"]
            for r in s["resources"]
        )
        or "-"
    )
    return (
        f"{s['agent']} {s['id']} | {s['worktree']} | {s['mode']} | {resources} | "
        f"{minutes('since')}m | {s['task']} | {s['note']} (seen {idle}m ago){stale}"
    )


def status(board, local):
    sessions = board["sessions"]
    host = BOARD
    reach = "SSH unchecked"
    try:
        settings = subprocess.check_output([*SSH, "-T", "-G", BOARD], text=True)
        options = dict(line.partition(" ")[::2] for line in settings.splitlines())
        host = f"{options['user']}@{options['hostname']}"
    except (OSError, subprocess.CalledProcessError, KeyError) as exc:
        reach = f"SSH configuration unavailable: {exc}"
    else:
        if not local:
            try:
                result = subprocess.run(
                    [*SSH, BOARD, "true"],
                    timeout=8,
                    capture_output=True,
                    text=True,
                )
                reach = (
                    "Online"
                    if not result.returncode
                    else "SSH failed: " + result.stderr.strip()
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                reach = f"SSH unavailable: {exc}"
    mode = (
        "Free"
        if not sessions
        else "Exclusive"
        if sessions[0]["mode"] == "exclusive"
        else "Shared"
    )
    print(f"Firefly ITX-3588J · {host} · {mode} · {reach}")
    for s in sessions:
        print(describe(s))

    def free(resource, checkout="none"):
        req = dict(mode="shared", resources=[resource], checkout=checkout)
        return not any(conflict(req, s) for s in sessions)

    available = [r for r in RESOURCES if r != "checkout" and free(r)]
    if free("checkout", "read"):
        available.append(
            "checkout (read/write)"
            if free("checkout", "write")
            else "checkout (read only)"
        )
    print("Available resources:", ", ".join(available) or "none")
    print("Exclusive access:", "unavailable" if sessions else "available")


def update(args, board):
    sessions = board["sessions"]
    now = (
        datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    )
    if args.action == "claim":
        resources = sorted(set(args.resources))
        if "checkout" in resources:
            raise SystemExit("Use --checkout read/write for checkout access")
        if args.mode == "read" and (resources or args.checkout == "write"):
            raise SystemExit("Use shared or exclusive for hardware or writes")
        if args.mode == "shared" and not resources and args.checkout != "write":
            raise SystemExit("Name a shared resource or use read mode")
        if args.checkout != "none":
            resources.append("checkout")
        new = dict(
            id=args.id or uuid.uuid4().hex,
            agent=args.agent,
            worktree=Path.cwd().name,
            task=args.task,
            mode=args.mode,
            resources=resources,
            checkout=args.checkout,
            since=now,
            last_seen=now,
            note=args.note,
        )
        for s in sessions:
            reason = "existing claim" if s["id"] == new["id"] else conflict(new, s)
            if reason:
                raise SystemExit(f"Blocked by {reason}: {describe(s)}")
        sessions.append(new)
        message = "Claimed " + describe(new)
    else:
        s = next((s for s in sessions if s["id"] == args.id), None)
        if not s:
            raise SystemExit("No matching claim")
        if args.action == "release":
            sessions.remove(s)
            message = "Released " + args.id
        else:
            s["last_seen"] = now
            if args.note is not None:
                s["note"] = args.note
            message = describe(s)
    save(board)
    print(message)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("status").add_argument("--local", action="store_true")
    claim = sub.add_parser("claim")
    claim.add_argument("mode", choices=["read", "shared", "exclusive"])
    claim.add_argument("resources", nargs="*")
    claim.add_argument("--task", required=True)
    claim.add_argument("--note", default="")
    claim.add_argument("--checkout", choices=["none", "read", "write"], default="read")
    thread = os.getenv("CODEX_THREAD_ID") or os.getenv("CLAUDE_SESSION_ID")
    claim.add_argument(
        "--agent",
        default="codex"
        if os.getenv("CODEX_THREAD_ID")
        else "claude"
        if thread
        else "unknown",
    )
    claim.add_argument("--id", default=thread)
    for action in ("touch", "release"):
        command = sub.add_parser(action)
        command.add_argument("--id", default=thread, required=not thread)
        if action == "touch":
            command.add_argument("--note")
    args = parser.parse_args()
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Lock a separate file because replacing board.json changes its inode.
    with (ROOT / "board.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not STATE.exists():
            save(dict(board="firefly", sessions=[]))
        board = json.loads(STATE.read_text())
        if args.action != "status":
            return update(args, board)
    status(board, args.local)


if __name__ == "__main__":
    main()

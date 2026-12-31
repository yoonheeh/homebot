---
name: firefly-board
description: Show who is using Homebot’s Firefly ITX-3588J, reserve or release resources, and connect over SSH. Use before any Firefly board work, including status, tests, deployment and checkout changes.
---

# Check availability

Each worktree needs its own ignored `config/firefly.ssh` for SSH access. If missing, run `cp -n config/firefly.ssh.example config/firefly.ssh` from the repository root and set the verified host, login and path to the external private key. Check the resolved settings with `ssh -G -F config/firefly.ssh homebot-firefly` and verify the host key before connecting. Never guess the connection details or commit the local file. You can still inspect reservations with `status --local`.

For /firefly-board alone, run status and report the SSH result, current tasks, available resources and exclusive availability. Run these commands from the Homebot checkout root so claims show the correct worktree name.

```sh
B="$(git rev-parse --show-toplevel)/.agents/skills/firefly-board/board.py"
python3 "$B" status --local
# Skip this probe if another session holds exclusive access or the address differs.
python3 "$B" status
```

Status runs `ssh -F config/firefly.ssh homebot-firefly true` with host key checking. Read the printed SSH result even if the command exits successfully. Use `python3 "$B" status --local` to skip the network probe, including when another session has exclusive access. A free board can still be unreachable. If SSH fails, report the error and resolve it before starting work. Never bypass a host key mismatch.

# Reserve before using SSH for work

Choose ONE claim covering the entire task. Only proceed if it succeeds. Examples:

```sh
python3 "$B" claim read --task "Inspect git status"
python3 "$B" claim shared npu --checkout write --task "Check inference output"
python3 "$B" claim shared camera serial motors --task "Test camera-guided driving"
python3 "$B" claim shared --checkout write --task "Update remote checkout"
python3 "$B" claim exclusive --checkout write --task "Benchmark YOLO and save results"
```

- Use read for observation only. Use shared for disjoint resources. Use the exact names npu, camera, serial, motors, network and any agreed additional names. Claim serial too when driving motors over serial.
- Every claim defaults to reading the checkout. Use --checkout none for independent work such as reading system logs. Use --checkout write for git pull, builds or changes to shared files or the Python environment. Readers can overlap. Writes exclude other checkout users.
- Use exclusive for reboots, network changes, package installs, performance measurements or work that may disrupt other tasks. It blocks even read claims.
- If blocked, report the conflicting session and task. Never remove another claim without explicit user direction. A claim marked STALE? after 12 hours without an update still holds its resources.

The script uses CODEX_THREAD_ID or CLAUDE_SESSION_ID. Without either, supply --agent on claim and keep the generated ID for --id on touch and release. If agents share a thread ID, each must supply its own unique --id on all three commands.

```sh
python3 "$B" touch --note "Running inference"
python3 "$B" release
```

Refresh with touch during long work and when the task changes phase. Release on completion or failure once remote work has stopped. If a process might still be running, keep the claim and update its note. Only release a claim you successfully acquired.

All participating sessions on this Mac share ~/.local/state/agents/firefly-board/board.json. Use board.py for changes. FIREFLY_BOARD_DIR is for isolated tests only.

# Access the Homebot Firefly

The local `config/firefly.ssh` defines the board address, login, key path and SSH options. Check the destination printed by `status --local` before connecting. It reads the configuration with `ssh -G` without contacting the board. Older addresses in the reservation file are ignored. If the destination differs from the intended board or a benchmark runner uses another address, stop and resolve the mismatch first.

After claiming the board, check the connection from the repository root.

```sh
ssh -F config/firefly.ssh homebot-firefly 'hostname && uname -m && cd ~/homebot && pwd && ~/.local/bin/uv --version'
```

Expect aarch64 and the homebot checkout under the remote user's home directory. For authorized transfers use `scp -F config/firefly.ssh` with the same `homebot-firefly:` destination. If SSH times out, report the address and ask whether the board is online or its address changed. If the host key differs, stop and ask for verification. Keep host key checking enabled.

For subsequent commands keep the same SSH options and replace the quoted command. Start each project command with `cd ~/homebot &&` and use `~/.local/bin/uv` because noninteractive SSH may omit it from PATH.

To check which code is on the board, run `git status --short --branch && git rev-parse --short HEAD` in that checkout. Local edits do not appear there automatically. Only sync code, deploy, or start hardware tests when requested. For a requested inference test, `scripts/test_inference.py` writes `data/result.jpg`. Reserve the NPU and checkout write access for a functional check, or exclusive access with `--checkout write` for timing. Run `~/.local/bin/uv run scripts/test_inference.py` from the remote checkout.

# Before timing a benchmark

An exclusive claim blocks other participating sessions on this Mac. It cannot detect jobs already running on the Firefly or people connecting from elsewhere.

1. Claim exclusive access and finish setup first. Follow the benchmark's build and warm-up instructions. For IPC tests see [the archived benchmark instructions](../../../docs/decisions/002-communication-layer.md#reproduce-the-measurements). If the development host participates in the measurement, check its workload too, as described in [Shared resources](../../../AGENTS.md#shared-resources).
2. Immediately before each timed batch, run the following **on the Firefly** using the SSH options above. Let the checks finish before timing starts.

```sh
uptime
ps -eo pid,user,etime,stat,pcpu,comm --sort=-pcpu
vmstat 1 5
```

3. Look for other benchmarks, builds, inference, camera streams and transfers, even if their CPU use is low. Check who is using any device the test needs. For example, inspect `fuser /dev/video0` for a camera test if that is the actual device. An empty result with limited permissions cannot rule out other users.
4. Ignore the first `vmstat` data row, which includes averages since boot. In the following samples look for mostly idle CPU (`id`), little I/O wait (`wa`) and no sustained swapping (`si`, `so`). Normal idle services can stay. If another workload is active, load remains unexplained, or you cannot verify the required resources, defer timing. Report the PID and owner if known, coordinate, then repeat the checks. Never stop another session's jobs or disable services to get a quiet board. Release your claim if deferring after your work stops.
5. Record the board, tested revision or binary, and observed idle conditions alongside the results. Recheck after the batch. If interference occurred, keep the affected samples marked as unreliable and repeat the batch after the board is quiet. Follow the release instructions above.

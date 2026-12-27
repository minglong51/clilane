#!/usr/bin/env python3
"""Measure isolated tmux-server crash recovery through the public clilane CLI."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CLILANE = ROOT / "bin" / "clilane"
MARKER = "crash-recovery-marker"
TASK_NAME = "crash-probe"
FAILED_OUTCOMES = {"unreadable"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Kill an isolated clilane tmux server and measure orphan discovery, "
            "log retrieval, recorded outcome, and cleanup."
        )
    )
    parser.add_argument(
        "--trials",
        type=int,
        default=20,
        help="number of isolated kill -9 trials (default: 20)",
    )
    parser.add_argument(
        "--clilane",
        type=Path,
        default=DEFAULT_CLILANE,
        help="clilane executable (default: bin/clilane)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="seconds to wait for the marker and post-crash CLI (default: 10)",
    )
    return parser.parse_args(argv)


def run_cli(
    clilane: Path,
    arguments: list[str],
    environment: dict[str, str],
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(clilane), *arguments],
        env=environment,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def wait_for_marker(
    clilane: Path,
    environment: dict[str, str],
    timeout: float,
) -> str:
    deadline = time.monotonic() + timeout
    last_error = "marker not observed"
    while time.monotonic() < deadline:
        status = run_cli(clilane, ["status", TASK_NAME, "--json"], environment, timeout)
        if status.returncode == 0:
            payload = json.loads(status.stdout)
            log_path = Path(str(payload["log"]))
            if log_path.is_file() and MARKER in log_path.read_text(errors="replace"):
                return str(payload["id"])
            last_error = "task started but marker is not in the log yet"
        else:
            last_error = status.stderr.strip() or status.stdout.strip() or last_error
        time.sleep(0.05)
    raise RuntimeError(last_error)


def tmux_server_pid(environment: dict[str, str], timeout: float) -> int:
    completed = subprocess.run(
        [
            "tmux",
            "-L",
            environment["CLILANE_TMUX_SOCKET"],
            "-f",
            "/dev/null",
            "display-message",
            "-p",
            "#{pid}",
        ],
        env=environment,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or "could not read tmux server pid")
    return int(completed.stdout.strip())


def kill_isolated_server(pid: int) -> None:
    os.kill(pid, signal.SIGKILL)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.05)
    raise RuntimeError(f"isolated tmux server pid {pid} stayed alive after kill -9")


def list_orphans(
    clilane: Path,
    environment: dict[str, str],
    timeout: float,
) -> list[dict[str, object]]:
    listed = run_cli(clilane, ["orphans", "--json"], environment, timeout)
    if listed.returncode != 0:
        detail = listed.stderr.strip() or listed.stdout.strip() or "orphans query failed"
        raise RuntimeError(detail)
    try:
        payload = json.loads(listed.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"orphans query returned invalid JSON: {error}") from error
    orphans = payload.get("orphans")
    if not isinstance(orphans, list):
        raise RuntimeError("orphans query returned no orphans list")
    return orphans


def find_orphan_id(
    clilane: Path,
    environment: dict[str, str],
    timeout: float,
) -> str | None:
    for orphan in list_orphans(clilane, environment, timeout):
        if orphan.get("name") == TASK_NAME:
            return str(orphan["id"])
    return None


def recorded_outcome(
    clilane: Path,
    task_id: str,
    environment: dict[str, str],
    timeout: float,
) -> str:
    status = run_cli(clilane, ["status", task_id, "--json"], environment, timeout)
    if status.returncode != 0:
        detail = status.stderr.strip() or status.stdout.strip() or "status query failed"
        raise RuntimeError(detail)
    try:
        payload = json.loads(status.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"status query returned invalid JSON: {error}") from error
    state = str(payload.get("state") or "unknown")
    signal_name = payload.get("signal")
    if signal_name:
        return f"{state}/{signal_name}"
    return state


def kill_tmux_socket(socket: str, environment: dict[str, str]) -> None:
    subprocess.run(
        ["tmux", "-L", socket, "-f", "/dev/null", "kill-server"],
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    )


def trial(
    clilane: Path,
    timeout: float,
) -> dict[str, str]:
    root = Path(tempfile.mkdtemp(prefix="clilane-crash-", dir="/tmp"))
    socket = f"clc-{uuid.uuid4().hex[:12]}"
    tmux_root = root / "tmux"
    tmux_root.mkdir(mode=0o700)
    environment = {
        key: value
        for key, value in os.environ.items()
        if key in {"HOME", "PATH", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "TMPDIR"}
    }
    environment.update(
        CLILANE_STATE_HOME=str(root / "state"),
        CLILANE_TMUX_SOCKET=socket,
        TMUX_TMPDIR=str(tmux_root),
        XDG_CONFIG_HOME=str(root / "config"),
        TERM="xterm-256color",
        CLILANE_CONFIRM="yes",
    )
    result = {
        "orphans": "fail",
        "log": "fail",
        "outcome": "unreadable",
        "cleanup": "fail",
    }
    server_pid: int | None = None
    server_confirmed_dead = False
    try:
        launched = run_cli(
            clilane,
            ["run", TASK_NAME, "--", "sh", "-c", f"echo {MARKER}; sleep 300"],
            environment,
            timeout,
        )
        if launched.returncode != 0:
            raise RuntimeError(launched.stderr.strip() or "run failed")
        task_id = wait_for_marker(clilane, environment, timeout)
        server_pid = tmux_server_pid(environment, timeout)
        kill_isolated_server(server_pid)
        server_confirmed_dead = True
        time.sleep(0.2)

        orphan_id = find_orphan_id(clilane, environment, timeout)
        if orphan_id == task_id:
            result["orphans"] = "pass"
            log = run_cli(clilane, ["log", orphan_id, "--lines", "20"], environment, timeout)
            if log.returncode == 0 and MARKER in log.stdout:
                result["log"] = "pass"
            result["outcome"] = recorded_outcome(clilane, orphan_id, environment, timeout)
        cleaned = run_cli(clilane, ["clean", "--orphans"], environment, timeout)
        leftover = find_orphan_id(clilane, environment, timeout)
        log_path = Path(environment["CLILANE_STATE_HOME"]) / "logs" / f"{task_id}.log"
        if cleaned.returncode == 0 and leftover is None and not log_path.exists():
            result["cleanup"] = "pass"
        return result
    finally:
        try:
            run_cli(clilane, ["rm", TASK_NAME, "--force", "--grace", "0"], environment, 5)
        except Exception:
            pass
        try:
            run_cli(clilane, ["clean", "--orphans"], environment, 5)
        except Exception:
            pass
        try:
            # Never SIGKILL server_pid here: after the crash it may already be
            # gone and later reused. kill-server targets this isolated socket.
            # server_confirmed_dead records that the crash kill already observed
            # the original server exit.
            kill_tmux_socket(socket, environment)
        except Exception:
            pass
        try:
            shutil.rmtree(root, ignore_errors=True)
        except Exception:
            pass


def trial_failed(row: dict[str, str]) -> bool:
    if row["orphans"] != "pass" or row["log"] != "pass" or row["cleanup"] != "pass":
        return True
    outcome = row["outcome"]
    return outcome in FAILED_OUTCOMES or outcome.startswith("error:")


def print_table(rows: list[dict[str, str]]) -> None:
    print(
        f"{'trial':>5}  {'orphans':<8}  {'log':<8}  {'outcome':<16}  {'cleanup':<8}"
    )
    print(f"{'-' * 5}  {'-' * 8}  {'-' * 8}  {'-' * 16}  {'-' * 8}")
    for index, row in enumerate(rows, start=1):
        print(
            f"{index:5d}  {row['orphans']:<8}  {row['log']:<8}  "
            f"{row['outcome']:<16}  {row['cleanup']:<8}"
        )
    counts = {
        "orphans": sum(row["orphans"] == "pass" for row in rows),
        "log": sum(row["log"] == "pass" for row in rows),
        "cleanup": sum(row["cleanup"] == "pass" for row in rows),
    }
    outcomes: dict[str, int] = {}
    for row in rows:
        outcomes[row["outcome"]] = outcomes.get(row["outcome"], 0) + 1
    outcome_summary = ", ".join(
        f"{name}={count}" for name, count in sorted(outcomes.items())
    )
    total = len(rows)
    print()
    print(
        f"summary: trials={total} orphans={counts['orphans']}/{total} "
        f"log={counts['log']}/{total} cleanup={counts['cleanup']}/{total} "
        f"outcomes: {outcome_summary}"
    )
    print(
        "note: recorded outcome can remain unknown if the supervisor dies "
        "before storing an exit; a recovered log is not uninterrupted execution."
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.trials < 1:
        print("trials must be at least 1", file=sys.stderr)
        return 2
    clilane = args.clilane.resolve()
    if not clilane.is_file():
        print(f"clilane executable not found: {clilane}", file=sys.stderr)
        return 2
    if shutil.which("tmux") is None:
        print("tmux is required", file=sys.stderr)
        return 2

    rows: list[dict[str, str]] = []
    failed = False
    for _ in range(args.trials):
        try:
            row = trial(clilane, args.timeout)
        except Exception as error:  # noqa: BLE001 - measurement must record the trial
            row = {
                "orphans": "fail",
                "log": "fail",
                "outcome": f"error:{error}",
                "cleanup": "fail",
            }
        rows.append(row)
        if trial_failed(row):
            failed = True
    print_table(rows)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

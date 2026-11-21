"""Fleet coordinator: parallel worker sub-agents.

`python -m applybot fleet jobs/*.yaml --workers 3 [--submit]`

Each job runs in its own worker subprocess (`agent` CLI) with an
ISOLATED Playwright user-data-dir: when a base --profile is given, each
worker gets `<base>-fleet-<i>` — never shared, so no two workers
contend for one profile lock. Without --profile, each worker launches
an ephemeral browser, which is already process-isolated.

Every worker keeps the existing hard guards: park-by-default, no
submit without the explicit per-run --submit, sensitive fields never
guessed, password fields never filled. The supervisor streams
per-worker status and writes runs/fleet-<timestamp>/summary.json with
per-job outcomes (submitted / parked / rejected / failed + reason),
aggregating policy rejections (sponsorship gate, blocklist)
alongside form outcomes.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

import yaml

OUTCOME_ORDER = ("submitted", "duplicate", "parked", "rejected", "failed")


def partition(jobs: list[str], workers: int) -> list[list[str]]:
    """Round-robin partition of job paths across `workers` buckets.
    Empty buckets are dropped."""
    if workers < 1:
        raise ValueError("workers must be >= 1")
    if not jobs:
        raise ValueError("no jobs given")
    buckets: list[list[str]] = [[] for _ in range(workers)]
    for i, job in enumerate(jobs):
        buckets[i % workers].append(job)
    return [b for b in buckets if b]


def worker_profile_dir(base: str | None, index: int) -> str | None:
    """Isolated per-worker profile dir derived from the base profile.
    Returns None when no base profile is given (ephemeral browsers are
    already process-isolated)."""
    if not base:
        return None
    return f"{base.rstrip('/')}-fleet-{index}"


def build_worker_args(job: str, profile_dir: str | None = None,
                      submit: bool = False, apply_anyway: bool = False,
                      max_steps: int = 12, headed: bool = False,
                      auto_signin: bool = True) -> list[str]:
    """argv for one worker subprocess. --submit and --apply-anyway are
    passed through only when explicitly given on the fleet command.
    --no-auto-signin is passed through when auto_signin is False."""
    argv = [sys.executable, "-m", "applybot", "agent",
            "--job", str(job), "--max-steps", str(max_steps)]
    if profile_dir:
        argv += ["--profile", profile_dir]
    if headed:
        argv += ["--headed"]
    if submit:
        argv += ["--submit"]
    if apply_anyway:
        argv += ["--apply-anyway"]
    if not auto_signin:
        argv += ["--no-auto-signin"]
    return argv


def _job_id(job_path: str) -> str:
    data = yaml.safe_load(Path(job_path).read_text(encoding="utf-8")) or {}
    return str(data.get("id", Path(job_path).stem))


def _job_meta(job_path: str) -> dict:
    data = yaml.safe_load(Path(job_path).read_text(encoding="utf-8")) or {}
    return {
        "job_id": str(data.get("id", Path(job_path).stem)),
        "company": str(data.get("company", "")),
        "role": str(data.get("role", "")),
    }


def outcome_for_state(state: str) -> str:
    """Map a terminal job state to a fleet outcome."""
    if state == "submitted":
        return "submitted"
    if state == "duplicate":
        return "duplicate"
    if state in ("needs_input", "ready_for_review"):
        return "parked"
    if state == "rejected":
        return "rejected"
    return "failed"


def read_outcome(job_path: str, cwd: str | Path = ".") -> dict:
    """Read one job's outcome from state/<job_id>.json."""
    meta = _job_meta(job_path)
    sp = Path(cwd) / "state" / f"{meta['job_id']}.json"
    if not sp.exists():
        return {**meta, "job": str(job_path), "outcome": "failed",
                "state": "unknown", "reason": "no state file after run"}
    data = json.loads(sp.read_text(encoding="utf-8"))
    state = data.get("state", "unknown")
    history = data.get("history") or []
    reason = history[-1].get("note", "") if history else ""
    return {**meta, "job": str(job_path),
            "outcome": outcome_for_state(state),
            "state": state, "reason": reason[:300]}


def _run_worker(tag: str, argv: list[str], cwd: str | Path) -> int:
    """Run one worker subprocess, streaming its output with a tag prefix.
    Returns the exit code."""
    proc = subprocess.Popen(
        argv, cwd=str(cwd), stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, bufsize=1)
    assert proc.stdout is not None
    for line in proc.stdout:
        print(f"[{tag}] {line.rstrip()}", flush=True)
    return proc.wait()


def run_fleet(jobs: list[str], workers: int = 2, submit: bool = False,
              apply_anyway: bool = False, profile: str | None = None,
              max_steps: int = 12, headed: bool = False,
              auto_signin: bool = True,
              cwd: str | Path = ".") -> dict:
    """Run the fleet: partition jobs, launch worker threads, stream
    status, and write runs/fleet-<timestamp>/summary.json. Returns the
    summary dict."""
    cwd = Path(cwd)
    buckets = partition(list(jobs), workers)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    fleet_dir = cwd / "runs" / f"fleet-{ts}"
    fleet_dir.mkdir(parents=True, exist_ok=True)

    print(f"fleet: {len(jobs)} job(s) across {len(buckets)} worker(s)"
          + (" [SUBMIT ENABLED]" if submit else " [park by default]"))
    results: dict[str, int] = {}
    lock = threading.Lock()

    def work(tag: str, bucket: list[str], pdir: str | None):
        for job in bucket:
            print(f"[{tag}] starting {job}", flush=True)
            code = _run_worker(
                tag,
                build_worker_args(job, pdir, submit=submit,
                                  apply_anyway=apply_anyway,
                                  max_steps=max_steps, headed=headed,
                                  auto_signin=auto_signin),
                cwd)
            with lock:
                results[job] = code
            print(f"[{tag}] finished {job} (exit {code})", flush=True)

    threads = []
    for i, bucket in enumerate(buckets):
        t = threading.Thread(
            target=work,
            args=(f"w{i}", bucket, worker_profile_dir(profile, i)),
            daemon=True)
        threads.append(t)
        t.start()
    for t in threads:
        t.join()

    outcomes = [read_outcome(j, cwd) for j in jobs]
    counts: dict[str, int] = {}
    for o in outcomes:
        counts[o["outcome"]] = counts.get(o["outcome"], 0) + 1
    summary = {
        "started_at": ts,
        "workers": len(buckets),
        "submit_enabled": submit,
        "apply_anyway": apply_anyway,
        "auto_signin": auto_signin,
        "counts": counts,
        "jobs": outcomes,
    }
    (fleet_dir / "summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8")
    print(f"fleet done: {counts} -> {fleet_dir / 'summary.json'}")
    return summary

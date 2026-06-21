"""In-memory job runner for backtest/validation subprocesses.

Jobs spawn `run.py` (via the running interpreter) as a subprocess, streaming
stdout/stderr to a per-job log file under reports/_jobs/{job_id}.log. State is
tracked in an in-memory dict and a background polling thread.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timezone
from typing import Optional

# Repo root = parent of this api/ package directory.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOBS_DIR = os.path.join(REPO_ROOT, "reports", "_jobs")


def build_command(params: dict) -> list[str]:
    """Map a request dict to the exact run.py arg list.

    params keys: strategy (required), mode (required), days?, start_date?,
    end_date?, pairs?, quick_test?.

    Date precedence: if start_date/end_date present, use them and omit --days;
    otherwise use --days when present. --save-reports is always appended.
    """
    strategy = params["strategy"]
    mode = params["mode"]

    cmd: list[str] = [
        sys.executable,
        "run.py",
        "--strategy",
        str(strategy),
        "--mode",
        str(mode),
    ]

    start_date = params.get("start_date")
    end_date = params.get("end_date")
    if start_date or end_date:
        if start_date:
            cmd += ["--start-date", str(start_date)]
        if end_date:
            cmd += ["--end-date", str(end_date)]
    else:
        days = params.get("days")
        if days is not None:
            cmd += ["--days", str(days)]

    pairs = params.get("pairs")
    if pairs:
        cmd += ["--pairs", *[str(p) for p in pairs]]

    if params.get("quick_test"):
        cmd += ["--quick-test"]

    cmd += ["--save-reports"]
    return cmd


class JobRunner:
    """Tracks subprocess-backed jobs in memory with log files on disk."""

    def __init__(self, jobs_dir: str = JOBS_DIR):
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._jobs_dir = jobs_dir
        os.makedirs(self._jobs_dir, exist_ok=True)

    def _log_path(self, job_id: str) -> str:
        return os.path.join(self._jobs_dir, f"{job_id}.log")

    def start(self, params: dict, _command: Optional[list[str]] = None) -> str:
        """Spawn a job. Returns its job_id.

        _command lets tests bypass build_command with a trivial deterministic
        command; production callers omit it and the command is derived from
        params via build_command.
        """
        job_id = uuid.uuid4().hex
        command = _command if _command is not None else build_command(params)
        log_path = self._log_path(job_id)

        record = {
            "status": "queued",
            "returncode": None,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "params": params,
            "log_path": log_path,
            "command": command,
        }
        with self._lock:
            self._jobs[job_id] = record

        thread = threading.Thread(
            target=self._run, args=(job_id, command, log_path), daemon=True
        )
        thread.start()
        return job_id

    def _run(self, job_id: str, command: list[str], log_path: str) -> None:
        try:
            with open(log_path, "w", encoding="utf-8") as log_file:
                proc = subprocess.Popen(
                    command,
                    cwd=REPO_ROOT,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                )
                with self._lock:
                    self._jobs[job_id]["status"] = "running"
                returncode = proc.wait()
            with self._lock:
                self._jobs[job_id]["returncode"] = returncode
                self._jobs[job_id]["status"] = "done" if returncode == 0 else "error"
        except Exception as exc:  # pragma: no cover - defensive
            with self._lock:
                self._jobs[job_id]["status"] = "error"
                self._jobs[job_id]["returncode"] = -1
                self._jobs[job_id]["error"] = str(exc)

    def _log_tail(self, log_path: str, max_chars: int = 8000) -> str:
        try:
            with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
                data = fh.read()
        except FileNotFoundError:
            return ""
        return data[-max_chars:]

    def get(self, job_id: str) -> Optional[dict]:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return None
            snapshot = dict(record)
        return {
            "status": snapshot["status"],
            "returncode": snapshot["returncode"],
            "log_tail": self._log_tail(snapshot["log_path"]),
            "started_at": snapshot["started_at"],
            "params": snapshot["params"],
        }

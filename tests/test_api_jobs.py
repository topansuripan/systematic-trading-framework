"""Tests for api.jobs.JobRunner: pure build_command + deterministic spawn."""

import sys
import time

import pytest

from api.jobs import JobRunner, build_command


def test_build_command_basic_days():
    cmd = build_command(
        {"strategy": "vwap_reclaim", "mode": "backtest", "days": 30}
    )
    assert cmd[0] == sys.executable
    assert cmd[1] == "run.py"
    assert "--strategy" in cmd and cmd[cmd.index("--strategy") + 1] == "vwap_reclaim"
    assert "--mode" in cmd and cmd[cmd.index("--mode") + 1] == "backtest"
    assert "--days" in cmd and cmd[cmd.index("--days") + 1] == "30"
    assert "--save-reports" in cmd
    # No date range flags when using days
    assert "--start-date" not in cmd
    assert "--end-date" not in cmd


def test_build_command_date_range_precedence_omits_days():
    cmd = build_command(
        {
            "strategy": "vwap_reclaim",
            "mode": "validate",
            "days": 30,
            "start_date": "2024-01-01",
            "end_date": "2024-06-30",
        }
    )
    # Date range present -> use it, omit --days
    assert "--days" not in cmd
    assert "--start-date" in cmd and cmd[cmd.index("--start-date") + 1] == "2024-01-01"
    assert "--end-date" in cmd and cmd[cmd.index("--end-date") + 1] == "2024-06-30"
    assert "--save-reports" in cmd


def test_build_command_pairs_and_quick_test():
    cmd = build_command(
        {
            "strategy": "vwap_reclaim",
            "mode": "full",
            "days": 90,
            "pairs": ["BTC/USDT:USDT", "ETH/USDT:USDT"],
            "quick_test": True,
        }
    )
    assert "--pairs" in cmd
    pidx = cmd.index("--pairs")
    assert cmd[pidx + 1] == "BTC/USDT:USDT"
    assert cmd[pidx + 2] == "ETH/USDT:USDT"
    assert "--quick-test" in cmd


def test_build_command_no_dates_uses_nothing_optional():
    cmd = build_command({"strategy": "ema_crossover_rsi", "mode": "backtest"})
    assert "--days" not in cmd
    assert "--start-date" not in cmd
    assert "--save-reports" in cmd


def test_start_and_get_lifecycle_with_trivial_command():
    runner = JobRunner()
    # Bypass build_command: run a fast trivial command deterministically.
    trivial = [sys.executable, "-c", "print('hi')"]
    job_id = runner.start({"strategy": "x", "mode": "backtest"}, _command=trivial)
    assert isinstance(job_id, str) and job_id

    # Poll until done (trivial command finishes fast)
    deadline = time.time() + 30
    state = runner.get(job_id)
    while state["status"] in ("queued", "running") and time.time() < deadline:
        time.sleep(0.05)
        state = runner.get(job_id)

    assert state["status"] == "done"
    assert state["returncode"] == 0
    assert "hi" in state["log_tail"]
    assert state["params"] == {"strategy": "x", "mode": "backtest"}
    assert state["started_at"] is not None


def test_start_error_command_reports_error_status():
    runner = JobRunner()
    bad = [sys.executable, "-c", "import sys; sys.exit(3)"]
    job_id = runner.start({"strategy": "x", "mode": "backtest"}, _command=bad)
    deadline = time.time() + 30
    state = runner.get(job_id)
    while state["status"] in ("queued", "running") and time.time() < deadline:
        time.sleep(0.05)
        state = runner.get(job_id)
    assert state["status"] == "error"
    assert state["returncode"] == 3


def test_get_unknown_job_returns_none():
    runner = JobRunner()
    assert runner.get("does-not-exist") is None

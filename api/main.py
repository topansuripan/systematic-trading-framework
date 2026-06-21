"""FastAPI backend for the trading dashboard (Phase 3).

Wires strategies, backtest jobs, reports, VWAP charts, and presets. Live-trading
routes are stubs returning {"status": "not_implemented"} (Phase 5 builds these).
"""

from __future__ import annotations

import csv
import json
import os
from typing import Any, Optional

import polars as pl
import yaml
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from api import charts, presets
from api.jobs import JobRunner

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STRATEGIES_DIR = os.path.join(REPO_ROOT, "strategies")
DATA_DIR = os.path.join(REPO_ROOT, "data", "raw")
REPORTS_DIR = os.path.join(REPO_ROOT, "reports")
PRESETS_DIR = os.path.join(REPO_ROOT, "config", "presets")

_SKIP_DIRS = {"_template", "__pycache__"}
TIMEFRAMES = ["15m", "1h", "4h"]
DEFAULT_SYMBOL = "BTC/USDT:USDT"

# ---------------------------------------------------------------------------
# App + middleware
# ---------------------------------------------------------------------------
app = FastAPI(title="Systematic Trading Dashboard API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

job_runner = JobRunner()


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------
class StrategyConfigBody(BaseModel):
    config: dict[str, Any]


class BacktestRequest(BaseModel):
    strategy: str
    mode: str = Field(..., description="backtest|validate|full|optimize_sizing")
    days: Optional[int] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    pairs: Optional[list[str]] = None
    quick_test: bool = False


class PresetBody(BaseModel):
    name: str
    strategy: str
    timeframe: str
    date_range: dict[str, Any] = Field(default_factory=dict)
    params: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _strategy_dirs() -> list[str]:
    if not os.path.isdir(STRATEGIES_DIR):
        return []
    out = []
    for name in sorted(os.listdir(STRATEGIES_DIR)):
        if name in _SKIP_DIRS or name.startswith("__") or name.startswith("."):
            continue
        cfg = os.path.join(STRATEGIES_DIR, name, "config.yaml")
        if os.path.isfile(cfg):
            out.append(name)
    return out


def _config_path(name: str) -> str:
    return os.path.join(STRATEGIES_DIR, name, "config.yaml")


def _load_config(name: str) -> dict:
    path = _config_path(name)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail=f"Strategy '{name}' not found")
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------
@app.get("/strategies")
def list_strategies() -> list[dict]:
    result = []
    for name in _strategy_dirs():
        try:
            cfg = _load_config(name)
        except HTTPException:
            continue
        result.append(
            {
                "name": cfg.get("name", name),
                "description": cfg.get("description", ""),
                "timeframe": cfg.get("timeframe"),
                "pairs": cfg.get("pairs", []),
            }
        )
    return result


@app.get("/strategies/{name}/config")
def get_strategy_config(name: str) -> dict:
    return _load_config(name)


@app.put("/strategies/{name}/config")
def put_strategy_config(name: str, body: StrategyConfigBody) -> dict:
    path = _config_path(name)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail=f"Strategy '{name}' not found")
    # Validate the payload serializes as YAML and parses back.
    try:
        dumped = yaml.safe_dump(body.config, sort_keys=False, allow_unicode=True)
        yaml.safe_load(dumped)
    except yaml.YAMLError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid config: {exc}")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(dumped)
    return {"status": "ok", "name": name}


# ---------------------------------------------------------------------------
# Data status
# ---------------------------------------------------------------------------
@app.get("/data/status")
def data_status() -> list[dict]:
    out = []
    for tf in TIMEFRAMES:
        filename = f"{DEFAULT_SYMBOL.replace('/', '_').replace(':', '_')}_{tf}.parquet"
        path = os.path.join(DATA_DIR, filename)
        entry: dict[str, Any] = {
            "timeframe": tf,
            "symbol": DEFAULT_SYMBOL,
            "file": filename,
            "exists": os.path.exists(path),
            "rows": None,
            "first_timestamp": None,
            "last_timestamp": None,
        }
        if entry["exists"]:
            try:
                df = pl.read_parquet(path, columns=["timestamp"])
                entry["rows"] = df.height
                if df.height:
                    ts = df["timestamp"]
                    entry["first_timestamp"] = ts.min().isoformat()
                    entry["last_timestamp"] = ts.max().isoformat()
            except Exception as exc:  # pragma: no cover - defensive
                entry["error"] = str(exc)
        out.append(entry)
    return out


# ---------------------------------------------------------------------------
# Backtests (jobs)
# ---------------------------------------------------------------------------
@app.post("/backtests")
def create_backtest(req: BacktestRequest) -> dict:
    job_id = job_runner.start(req.model_dump())
    return {"job_id": job_id}


@app.get("/backtests/{job_id}")
def get_backtest(job_id: str) -> dict:
    state = job_runner.get(job_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return state


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
def _report_root(strategy: str) -> str:
    return os.path.join(REPORTS_DIR, strategy)


def _list_report_timestamps(strategy: str) -> list[str]:
    root = _report_root(strategy)
    if not os.path.isdir(root):
        return []
    timestamps: set[str] = set()
    for date_dir in os.listdir(root):
        date_path = os.path.join(root, date_dir)
        if not os.path.isdir(date_path):
            continue
        for fname in os.listdir(date_path):
            if fname.startswith("summary_") and fname.endswith(".json"):
                timestamps.add(fname[len("summary_") : -len(".json")])
    return sorted(timestamps, reverse=True)


def _find_report_files(strategy: str, ts: str) -> dict[str, str]:
    root = _report_root(strategy)
    found: dict[str, str] = {}
    if not os.path.isdir(root):
        return found
    for date_dir in os.listdir(root):
        date_path = os.path.join(root, date_dir)
        if not os.path.isdir(date_path):
            continue
        for kind, ext in (("summary", "json"), ("trades", "csv"), ("equity", "csv")):
            candidate = os.path.join(date_path, f"{kind}_{ts}.{ext}")
            if os.path.isfile(candidate):
                found[kind] = candidate
    return found


def _read_csv_dicts(path: str) -> list[dict]:
    rows: list[dict] = []
    with open(path, "r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            rows.append(dict(row))
    return rows


@app.get("/reports/{strategy}")
def list_reports(strategy: str) -> list[str]:
    return _list_report_timestamps(strategy)


@app.get("/reports/{strategy}/{ts}")
def get_report(strategy: str, ts: str) -> dict:
    files = _find_report_files(strategy, ts)
    if "summary" not in files:
        raise HTTPException(status_code=404, detail="Report not found")
    with open(files["summary"], "r", encoding="utf-8") as fh:
        summary = json.load(fh)
    trades = _read_csv_dicts(files["trades"]) if "trades" in files else []
    equity = _read_csv_dicts(files["equity"]) if "equity" in files else []
    return {"summary": summary, "trades": trades, "equity": equity}


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------
@app.get("/charts/vwap")
def charts_vwap(
    symbol: str = DEFAULT_SYMBOL,
    timeframe: str = "1h",
    anchor: str = "weekly",
    n_std: float = 2.0,
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> dict:
    try:
        return charts.vwap_series(
            symbol=symbol,
            timeframe=timeframe,
            anchor=anchor,
            n_std=n_std,
            start=start,
            end=end,
            storage_path=DATA_DIR,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------
@app.get("/presets")
def get_presets() -> list[dict]:
    return presets.list_presets(PRESETS_DIR)


@app.post("/presets")
def create_preset(body: PresetBody) -> dict:
    return presets.save_preset(body.model_dump(), PRESETS_DIR)


@app.get("/presets/{name}")
def get_one_preset(name: str) -> dict:
    preset = presets.get_preset(name, PRESETS_DIR)
    if preset is None:
        raise HTTPException(status_code=404, detail="Preset not found")
    return preset


@app.delete("/presets/{name}")
def remove_preset(name: str) -> dict:
    removed = presets.delete_preset(name, PRESETS_DIR)
    if not removed:
        raise HTTPException(status_code=404, detail="Preset not found")
    return {"status": "deleted", "name": name}


# ---------------------------------------------------------------------------
# Live (Phase 5 — PAPER-ONLY executor; real money hard-gated off)
# ---------------------------------------------------------------------------
from live.service import get_service  # noqa: E402


class LiveModeBody(BaseModel):
    mode: str = Field(..., description="paper|real")
    confirm: Optional[str] = None


class RiskCapsBody(BaseModel):
    per_trade_risk_pct: Optional[float] = None
    max_position_notional: Optional[float] = None
    max_leverage: Optional[float] = None
    daily_loss_limit_pct: Optional[float] = None
    max_concurrent: Optional[int] = None


@app.get("/live/status")
def live_status() -> dict:
    return get_service().status()


@app.post("/live/start")
def live_start() -> dict:
    return get_service().start()


@app.post("/live/stop")
def live_stop() -> dict:
    return get_service().stop()


@app.post("/live/mode")
def live_mode(body: LiveModeBody) -> dict:
    ok, reason = get_service().set_mode(body.mode, confirm=body.confirm)
    if not ok:
        # 403 for the real-money gate, 400 for an unknown mode.
        status = 400 if body.mode not in ("paper", "real") else 403
        raise HTTPException(status_code=status, detail=reason)
    return {"status": "ok", "mode": body.mode, "detail": reason}


@app.get("/live/positions")
def live_positions() -> list[dict]:
    return get_service().positions()


@app.get("/live/trades")
def live_trades(limit: int = 100) -> list[dict]:
    return get_service().trades(limit=limit)


@app.put("/live/risk-caps")
def live_risk_caps(body: RiskCapsBody) -> dict:
    caps = get_service().set_caps(body.model_dump(exclude_none=True))
    from dataclasses import asdict
    return {"status": "ok", "caps": asdict(caps)}


@app.post("/live/kill")
def live_kill() -> dict:
    return get_service().kill()

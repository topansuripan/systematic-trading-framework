"""Singleton live-executor service backing the /live API routes.

Holds the StateStore, RiskCaps, and the active (paper) broker, and manages an
optional background stepping thread. The running loop is kept OUT of the
request thread: /live/start spawns a daemon thread that steps on a timer using
the InternalPaperBroker fed by the latest committed parquet bar.

REAL MONEY IS HARD-GATED. set_mode('real') requires ALL of:
    - typed confirmation == "ENABLE REAL TRADING", AND
    - env LIVE_ALLOW_REAL true, AND
    - real API keys present.
Even when allowed, switching mode only records intent; it NEVER auto-starts a
real broker or places real orders. The default mode is 'paper' everywhere.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import asdict
from typing import Optional

import polars as pl

from live import config as live_config
from live.broker import InternalPaperBroker, make_broker
from live.risk import RiskCaps
from live.runner import step
from live.state import StateStore

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DATA = os.path.join(REPO_ROOT, "data", "raw", "BTC_USDT_USDT_1h.parquet")
DEFAULT_SYMBOL = "BTC/USDT:USDT"

CONFIRM_PHRASE = "ENABLE REAL TRADING"


class LiveService:
    """Process-wide live executor state. One instance per API process."""

    def __init__(
        self,
        db_path: str = ":memory:",
        params: Optional[dict] = None,
        data_path: str = DEFAULT_DATA,
        poll_seconds: float = 1.0,
        starting_cash: float = 10_000.0,
    ):
        self.state = StateStore(db_path)
        self.caps = RiskCaps()
        self.params = params or self._load_params()
        self.data_path = data_path
        self.poll_seconds = poll_seconds
        self.symbol = DEFAULT_SYMBOL
        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        # Default broker is always the paper simulator. Real is never built here.
        self.broker = InternalPaperBroker(starting_cash=starting_cash,
                                          ohlcv=self._load_ohlcv(),
                                          symbol=self.symbol)
        self.state.set_mode("paper")
        self.state.set_running(False)
        self.state.set_kv("day_start_equity", starting_cash)

    # ------------------------------------------------------------------
    def _load_params(self) -> dict:
        import yaml
        cfg_path = os.path.join(REPO_ROOT, "strategies", "vwap_reclaim", "config.yaml")
        if not os.path.exists(cfg_path):
            return {}
        with open(cfg_path, "r", encoding="utf-8") as fh:
            return (yaml.safe_load(fh) or {}).get("params", {})

    def _load_ohlcv(self) -> Optional[pl.DataFrame]:
        if os.path.exists(self.data_path):
            return pl.read_parquet(self.data_path).tail(600)
        return None

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------
    def status(self) -> dict:
        with self._lock:
            meta = self.state.get_meta()
            return {
                "mode": meta["mode"],
                "running": meta["running"],
                "heartbeat": meta["heartbeat"],
                "position": self.broker.position(),
                "equity": self.broker.equity(),
                "realized_pnl_today": float(self.state.get_kv("realized_pnl_today", 0.0)),
                "caps": asdict(self.caps),
            }

    # ------------------------------------------------------------------
    # Mode switching — REAL MONEY GATE
    # ------------------------------------------------------------------
    def set_mode(self, mode: str, confirm: Optional[str] = None) -> tuple[bool, str]:
        """Returns (ok, reason). Real requires typed confirm + env + keys."""
        if mode == "paper":
            with self._lock:
                self.state.set_mode("paper")
            return True, "OK"

        if mode == "real":
            if confirm != CONFIRM_PHRASE:
                return False, f"Confirmation required: type exactly '{CONFIRM_PHRASE}'."
            if not live_config.allow_real():
                return False, "Real trading disabled: env LIVE_ALLOW_REAL is not true."
            if not live_config.has_real_keys():
                return False, "Real trading disabled: real BYBIT_API_KEY/SECRET not present."
            # Allowed to RECORD intent only. Never auto-builds a real broker or
            # starts a loop — that still requires an explicit, separate action.
            with self._lock:
                self.state.set_mode("real")
            return True, "OK (mode recorded; real broker NOT started)"

        return False, f"Unknown mode: {mode!r}"

    # ------------------------------------------------------------------
    # Start / stop background paper loop
    # ------------------------------------------------------------------
    def start(self) -> dict:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return {"status": "already_running"}
            self._stop_event.clear()
            self.state.set_running(True)
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()
        return {"status": "started"}

    def stop(self) -> dict:
        self._stop_event.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=5.0)
        with self._lock:
            self._thread = None
            self.state.set_running(False)
        return {"status": "stopped"}

    def kill(self) -> dict:
        """Flatten any position and stop. Paper-only flatten."""
        self.stop()
        with self._lock:
            self.broker.close_position()
            self.state.upsert_position(self.symbol, qty=0.0, entry_price=0.0,
                                       ts=time.time())
        return {"status": "killed", "position": self.broker.position()}

    def set_caps(self, updates: dict) -> RiskCaps:
        with self._lock:
            current = asdict(self.caps)
            for k, v in updates.items():
                if k in current and v is not None:
                    current[k] = v
            self.caps = RiskCaps(**current)
        return self.caps

    def positions(self) -> list[dict]:
        with self._lock:
            pos = self.state.get_position(self.symbol)
        return [pos] if pos["qty"] != 0.0 else []

    def trades(self, limit: int = 100) -> list[dict]:
        with self._lock:
            return self.state.list_trades(limit=limit)

    # ------------------------------------------------------------------
    def _loop(self) -> None:  # pragma: no cover - background thread timing
        while not self._stop_event.is_set():
            with self._lock:
                # Paper-only loop: never touches a real broker.
                df = self.broker.fetch_latest_ohlcv("1h", limit=400)
                if df is not None and df.height:
                    price = float(df["close"][-1])
                    self.broker.set_price(price)
                    step(self.broker, self.state, self.params, self.caps,
                         price=price, df=df, symbol=self.symbol, ts=time.time())
            self._stop_event.wait(self.poll_seconds)


_service: Optional[LiveService] = None
_service_lock = threading.Lock()


def get_service() -> LiveService:
    """Lazily-constructed process singleton. Paper mode, NOT auto-started."""
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = LiveService()
    return _service

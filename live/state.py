"""SQLite-backed state store for the live executor.

Tables:
    positions(symbol PK, qty, entry_price, ts)
    orders(id PK, symbol, side, qty, price, ts, status)
    trades(id PK, symbol, side, qty, price, pnl, ts)
    meta(key PK, value)   -- kv store: mode, running, heartbeat,
                             day_start_equity, realized_pnl_today, ...

The store keeps NO clock state: timestamps are always supplied by the caller,
so the persistence layer is fully deterministic and unit-testable. Values in
the kv/meta table are JSON-encoded so any scalar round-trips faithfully.
"""

from __future__ import annotations

import json
import os
import sqlite3
from typing import Any, Optional

_DEFAULT_META = {
    "mode": "paper",
    "running": False,
    "heartbeat": None,
    "day_start_equity": 0.0,
    "realized_pnl_today": 0.0,
}


class StateStore:
    def __init__(self, path: str = ":memory:"):
        self.path = path
        if path != ":memory:":
            parent = os.path.dirname(os.path.abspath(path))
            os.makedirs(parent, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._seed_defaults()

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------
    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS positions (
                symbol      TEXT PRIMARY KEY,
                qty         REAL NOT NULL,
                entry_price REAL NOT NULL,
                ts          REAL
            );
            CREATE TABLE IF NOT EXISTS orders (
                id     INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                side   TEXT NOT NULL,
                qty    REAL NOT NULL,
                price  REAL,
                ts     REAL,
                status TEXT
            );
            CREATE TABLE IF NOT EXISTS trades (
                id     INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                side   TEXT NOT NULL,
                qty    REAL NOT NULL,
                price  REAL,
                pnl    REAL,
                ts     REAL
            );
            CREATE TABLE IF NOT EXISTS meta (
                key   TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )
        self._conn.commit()

    def _seed_defaults(self) -> None:
        cur = self._conn.cursor()
        for key, value in _DEFAULT_META.items():
            cur.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES (?, ?)",
                (key, json.dumps(value)),
            )
        self._conn.commit()

    # ------------------------------------------------------------------
    # kv / meta
    # ------------------------------------------------------------------
    def set_kv(self, key: str, value: Any) -> None:
        self._conn.execute(
            "INSERT INTO meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )
        self._conn.commit()

    def get_kv(self, key: str, default: Any = None) -> Any:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            return default
        return json.loads(row["value"])

    def get_meta(self) -> dict:
        return {
            "mode": self.get_kv("mode", "paper"),
            "running": bool(self.get_kv("running", False)),
            "heartbeat": self.get_kv("heartbeat", None),
            "day_start_equity": self.get_kv("day_start_equity", 0.0),
            "realized_pnl_today": self.get_kv("realized_pnl_today", 0.0),
        }

    def set_mode(self, mode: str) -> None:
        if mode not in ("paper", "real"):
            raise ValueError(f"invalid mode: {mode!r}")
        self.set_kv("mode", mode)

    def set_running(self, running: bool) -> None:
        self.set_kv("running", bool(running))

    def set_heartbeat(self, ts: float) -> None:
        self.set_kv("heartbeat", ts)

    # ------------------------------------------------------------------
    # Positions
    # ------------------------------------------------------------------
    def upsert_position(self, symbol: str, qty: float, entry_price: float,
                        ts: Optional[float] = None) -> None:
        self._conn.execute(
            "INSERT INTO positions(symbol, qty, entry_price, ts) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(symbol) DO UPDATE SET "
            "qty = excluded.qty, entry_price = excluded.entry_price, ts = excluded.ts",
            (symbol, float(qty), float(entry_price), ts),
        )
        self._conn.commit()

    def get_position(self, symbol: str) -> dict:
        row = self._conn.execute(
            "SELECT symbol, qty, entry_price, ts FROM positions WHERE symbol = ?",
            (symbol,),
        ).fetchone()
        if row is None:
            return {"symbol": symbol, "qty": 0.0, "entry_price": 0.0, "ts": None}
        return dict(row)

    def open_positions_count(self) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS c FROM positions WHERE qty != 0"
        ).fetchone()
        return int(row["c"])

    # ------------------------------------------------------------------
    # Orders
    # ------------------------------------------------------------------
    def record_order(self, symbol: str, side: str, qty: float,
                     price: Optional[float] = None, ts: Optional[float] = None,
                     status: str = "filled") -> int:
        cur = self._conn.execute(
            "INSERT INTO orders(symbol, side, qty, price, ts, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (symbol, side, float(qty), price, ts, status),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def list_orders(self, limit: Optional[int] = None) -> list[dict]:
        sql = "SELECT * FROM orders ORDER BY id DESC"
        params: tuple = ()
        if limit is not None:
            sql += " LIMIT ?"
            params = (limit,)
        rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Trades
    # ------------------------------------------------------------------
    def record_trade(self, symbol: str, side: str, qty: float,
                     price: Optional[float] = None, pnl: float = 0.0,
                     ts: Optional[float] = None) -> int:
        cur = self._conn.execute(
            "INSERT INTO trades(symbol, side, qty, price, pnl, ts) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (symbol, side, float(qty), price, float(pnl), ts),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def list_trades(self, limit: Optional[int] = None) -> list[dict]:
        sql = "SELECT * FROM trades ORDER BY id DESC"
        params: tuple = ()
        if limit is not None:
            sql += " LIMIT ?"
            params = (limit,)
        rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    def close(self) -> None:
        self._conn.close()

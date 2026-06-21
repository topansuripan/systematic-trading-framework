"""Unit tests for live/state.py — SQLite-backed state store.

Uses a tmp file path; round-trips positions, orders, trades, and kv/meta.
Timestamps are passed in explicitly (no clock dependence in the store).
"""

import os

import pytest

from live.state import StateStore


@pytest.fixture
def store(tmp_path):
    db = StateStore(str(tmp_path / "state.db"))
    yield db
    db.close()


# ---------------------------------------------------------------------------
# Meta / kv
# ---------------------------------------------------------------------------
def test_default_meta_is_paper_and_not_running(store):
    meta = store.get_meta()
    assert meta["mode"] == "paper"
    assert meta["running"] is False
    assert meta["realized_pnl_today"] == 0.0


def test_set_and_get_mode(store):
    store.set_mode("real")
    assert store.get_meta()["mode"] == "real"
    store.set_mode("paper")
    assert store.get_meta()["mode"] == "paper"


def test_set_running_and_heartbeat(store):
    store.set_running(True)
    store.set_heartbeat(1234567890.0)
    meta = store.get_meta()
    assert meta["running"] is True
    assert meta["heartbeat"] == 1234567890.0


def test_kv_round_trip(store):
    store.set_kv("day_start_equity", 10_000.0)
    assert store.get_kv("day_start_equity") == 10_000.0
    store.set_kv("realized_pnl_today", -42.5)
    assert store.get_kv("realized_pnl_today") == -42.5


def test_kv_missing_returns_default(store):
    assert store.get_kv("nope", default=99) == 99


def test_meta_persists_across_reopen(tmp_path):
    path = str(tmp_path / "persist.db")
    s1 = StateStore(path)
    s1.set_mode("real")
    s1.set_kv("day_start_equity", 5000.0)
    s1.close()

    s2 = StateStore(path)
    assert s2.get_meta()["mode"] == "real"
    assert s2.get_kv("day_start_equity") == 5000.0
    s2.close()


# ---------------------------------------------------------------------------
# Positions
# ---------------------------------------------------------------------------
def test_upsert_and_get_position(store):
    store.upsert_position("BTC/USDT:USDT", qty=0.5, entry_price=60000.0, ts=1000.0)
    pos = store.get_position("BTC/USDT:USDT")
    assert pos["symbol"] == "BTC/USDT:USDT"
    assert pos["qty"] == 0.5
    assert pos["entry_price"] == 60000.0
    assert pos["ts"] == 1000.0


def test_upsert_position_overwrites(store):
    store.upsert_position("BTC/USDT:USDT", qty=0.5, entry_price=60000.0, ts=1000.0)
    store.upsert_position("BTC/USDT:USDT", qty=-0.3, entry_price=61000.0, ts=2000.0)
    pos = store.get_position("BTC/USDT:USDT")
    assert pos["qty"] == -0.3
    assert pos["entry_price"] == 61000.0


def test_get_position_missing_returns_flat(store):
    pos = store.get_position("ETH/USDT:USDT")
    assert pos["qty"] == 0.0


def test_open_positions_count(store):
    assert store.open_positions_count() == 0
    store.upsert_position("BTC/USDT:USDT", qty=0.5, entry_price=60000.0, ts=1.0)
    assert store.open_positions_count() == 1
    store.upsert_position("BTC/USDT:USDT", qty=0.0, entry_price=0.0, ts=2.0)
    assert store.open_positions_count() == 0


# ---------------------------------------------------------------------------
# Orders & trades
# ---------------------------------------------------------------------------
def test_record_order_and_list(store):
    oid = store.record_order(symbol="BTC/USDT:USDT", side="buy", qty=0.5,
                             price=60000.0, ts=1000.0, status="filled")
    assert oid is not None
    orders = store.list_orders()
    assert len(orders) == 1
    assert orders[0]["side"] == "buy"
    assert orders[0]["qty"] == 0.5
    assert orders[0]["status"] == "filled"


def test_record_trade_and_list(store):
    store.record_trade(symbol="BTC/USDT:USDT", side="sell", qty=0.5,
                       price=61000.0, pnl=500.0, ts=2000.0)
    trades = store.list_trades()
    assert len(trades) == 1
    assert trades[0]["pnl"] == 500.0
    assert trades[0]["side"] == "sell"


def test_list_trades_limit(store):
    for i in range(5):
        store.record_trade(symbol="BTC/USDT:USDT", side="buy", qty=0.1,
                           price=100.0 + i, pnl=float(i), ts=float(i))
    assert len(store.list_trades(limit=3)) == 3
    assert len(store.list_trades()) == 5


def test_db_file_is_created(tmp_path):
    path = str(tmp_path / "created.db")
    s = StateStore(path)
    assert os.path.exists(path)
    s.close()


def test_in_memory_store_works():
    s = StateStore(":memory:")
    s.set_mode("paper")
    assert s.get_meta()["mode"] == "paper"
    s.close()

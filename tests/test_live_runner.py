"""Unit tests for live/runner.py — decision/reconcile core.

Uses InternalPaperBroker + real OHLCV slices that the VWAPReclaim strategy
produces a known last-bar signal on. No sleeps, no infinite loops, no network.
Timestamps are explicit. Falls back to skip only if the data file is absent.
"""

import os

import polars as pl
import pytest
import yaml

from live.broker import InternalPaperBroker
from live.risk import RiskCaps
from live.runner import desired_position, step
from live.state import StateStore

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_1H = os.path.join(REPO_ROOT, "data", "raw", "BTC_USDT_USDT_1h.parquet")
CONFIG = os.path.join(REPO_ROOT, "strategies", "vwap_reclaim", "config.yaml")

# Slice end-indices (inclusive) that yield the named last-bar signal on the
# committed 1h parquet with the committed config params. Found by replaying the
# strategy over the full series. Robust because the signal is strictly causal.
LONG_END_IDX = 1617
SHORT_END_IDX = 250


def _params() -> dict:
    with open(CONFIG, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)["params"]


def _slice(end_idx_inclusive: int) -> pl.DataFrame:
    df = pl.read_parquet(REAL_1H)
    return df.head(end_idx_inclusive + 1)


def _require_data():
    if not os.path.exists(REAL_1H):
        pytest.skip("real 1h data file not present")


PARAMS = None  # populated per-test from config


# ---------------------------------------------------------------------------
# desired_position
# ---------------------------------------------------------------------------
def test_desired_position_empty_df_is_flat():
    empty = pl.DataFrame(schema={
        "timestamp": pl.Datetime, "open": pl.Float64, "high": pl.Float64,
        "low": pl.Float64, "close": pl.Float64, "volume": pl.Float64,
    })
    assert desired_position(empty, _params() if os.path.exists(CONFIG) else {}) == 0


def test_desired_position_long_slice():
    _require_data()
    df = _slice(LONG_END_IDX)
    assert desired_position(df, _params()) == 1


def test_desired_position_short_slice():
    _require_data()
    df = _slice(SHORT_END_IDX)
    assert desired_position(df, _params()) == -1


def test_desired_position_matches_last_signal_column():
    _require_data()
    from strategies.vwap_reclaim.signals import VWAPReclaim
    df = _slice(LONG_END_IDX)
    out = VWAPReclaim(_params()).generate_signals(df)
    assert desired_position(df, _params()) == int(out["signal"][-1])


# ---------------------------------------------------------------------------
# step — reconcile current vs desired
# ---------------------------------------------------------------------------
@pytest.fixture
def store():
    s = StateStore(":memory:")
    yield s
    s.close()


def test_step_long_signal_opens_long(store):
    _require_data()
    df = _slice(LONG_END_IDX)
    broker = InternalPaperBroker(starting_cash=10_000.0)
    caps = RiskCaps(max_position_notional=1_000_000.0, max_leverage=100.0)
    res = step(broker, store, _params(), caps, price=100.0, df=df)
    assert res["desired"] == 1
    assert res["action"] == "open_long"
    assert broker.position() > 0


def test_step_short_signal_opens_short(store):
    _require_data()
    df = _slice(SHORT_END_IDX)
    broker = InternalPaperBroker(starting_cash=10_000.0)
    caps = RiskCaps(max_position_notional=1_000_000.0, max_leverage=100.0)
    res = step(broker, store, _params(), caps, price=100.0, df=df)
    assert res["desired"] == -1
    assert res["action"] == "open_short"
    assert broker.position() < 0


def test_step_flat_signal_closes_open_long(store):
    _require_data()
    broker = InternalPaperBroker(starting_cash=10_000.0)
    broker.set_price(100.0)
    broker.place_market("buy", 5.0)  # pre-existing long
    store.upsert_position("BTC/USDT:USDT", qty=5.0, entry_price=100.0, ts=1.0)
    # A slice whose last signal is flat: use the long slice but trim to where
    # signal is 0. Index 382 on the committed series is flat.
    df = pl.read_parquet(REAL_1H).head(383)
    assert desired_position(df, _params()) == 0  # guard: this slice is flat
    caps = RiskCaps(max_position_notional=1_000_000.0, max_leverage=100.0)
    res = step(broker, store, _params(), caps, price=105.0, df=df)
    assert res["desired"] == 0
    assert res["action"] == "close"
    assert broker.position() == pytest.approx(0.0)


def test_step_cap_breach_blocks_open(store):
    _require_data()
    df = _slice(LONG_END_IDX)
    broker = InternalPaperBroker(starting_cash=10_000.0)
    caps = RiskCaps(max_position_notional=1.0, max_leverage=0.0001)
    res = step(broker, store, _params(), caps, price=100.0, df=df)
    assert res["action"] == "blocked"
    assert "reason" in res
    assert broker.position() == pytest.approx(0.0)


def test_step_daily_loss_halt_flattens_and_blocks(store):
    _require_data()
    broker = InternalPaperBroker(starting_cash=10_000.0)
    broker.set_price(100.0)
    broker.place_market("buy", 5.0)  # open long
    store.upsert_position("BTC/USDT:USDT", qty=5.0, entry_price=100.0, ts=1.0)
    store.set_kv("realized_pnl_today", -400.0)  # <= -0.03*10000 = -300 → halt
    store.set_kv("day_start_equity", 10_000.0)
    df = _slice(LONG_END_IDX)  # even a long desire must be blocked
    caps = RiskCaps(daily_loss_limit_pct=0.03)
    res = step(broker, store, _params(), caps, price=100.0, df=df)
    assert res["action"] == "halt_flatten"
    assert res["reason"] == "DAILY_LOSS_HALT"
    assert broker.position() == pytest.approx(0.0)


def test_step_persists_position_to_state(store):
    _require_data()
    df = _slice(LONG_END_IDX)
    broker = InternalPaperBroker(starting_cash=10_000.0)
    caps = RiskCaps(max_position_notional=1_000_000.0, max_leverage=100.0)
    step(broker, store, _params(), caps, price=100.0, df=df)
    pos = store.get_position("BTC/USDT:USDT")
    assert pos["qty"] == pytest.approx(broker.position())


def test_step_hold_when_already_flat_and_desired_flat(store):
    _require_data()
    broker = InternalPaperBroker(starting_cash=10_000.0)
    df = pl.read_parquet(REAL_1H).head(383)
    assert desired_position(df, _params()) == 0
    caps = RiskCaps()
    res = step(broker, store, _params(), caps, price=100.0, df=df)
    assert res["desired"] == 0
    assert res["action"] == "hold"
    assert broker.position() == pytest.approx(0.0)

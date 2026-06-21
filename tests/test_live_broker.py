"""Unit tests for live/broker.py and live/config.py.

InternalPaperBroker is exercised deterministically (no network). BybitBroker is
only constructed/inspected; its network methods are NEVER called. make_broker's
real-money gate is verified to RAISE without explicit opt-in + keys.
"""

import polars as pl
import pytest

from live import config as live_config
from live.broker import (
    BybitBroker,
    InternalPaperBroker,
    make_broker,
)


# ---------------------------------------------------------------------------
# InternalPaperBroker — deterministic simulator
# ---------------------------------------------------------------------------
def test_paper_broker_starts_flat_with_equity():
    b = InternalPaperBroker(starting_cash=10_000.0)
    assert b.equity() == 10_000.0
    assert b.position() == 0.0


def test_paper_broker_buy_then_equity_unchanged_at_same_price():
    b = InternalPaperBroker(starting_cash=10_000.0)
    b.set_price(100.0)
    b.place_market("buy", 10.0)  # spend 1000 cash, hold 10 units
    assert b.position() == pytest.approx(10.0)
    # mark-to-market at same price: equity == starting cash
    assert b.equity() == pytest.approx(10_000.0)


def test_paper_broker_realizes_pnl_on_close():
    b = InternalPaperBroker(starting_cash=10_000.0)
    b.set_price(100.0)
    b.place_market("buy", 10.0)
    b.set_price(110.0)
    b.close_position()  # sell 10 @ 110 → +100 realized
    assert b.position() == pytest.approx(0.0)
    assert b.realized_pnl() == pytest.approx(100.0)
    assert b.equity() == pytest.approx(10_100.0)


def test_paper_broker_short_then_cover_profit():
    b = InternalPaperBroker(starting_cash=10_000.0)
    b.set_price(100.0)
    b.place_market("sell", 5.0)  # short 5
    assert b.position() == pytest.approx(-5.0)
    b.set_price(90.0)
    b.close_position()  # cover 5 @ 90 → +50 realized
    assert b.realized_pnl() == pytest.approx(50.0)
    assert b.equity() == pytest.approx(10_050.0)


def test_paper_broker_fetch_latest_ohlcv_returns_polars():
    df = pl.DataFrame({
        "timestamp": [1, 2, 3],
        "open": [1.0, 2.0, 3.0],
        "high": [1.0, 2.0, 3.0],
        "low": [1.0, 2.0, 3.0],
        "close": [1.0, 2.0, 3.0],
        "volume": [1.0, 1.0, 1.0],
    })
    b = InternalPaperBroker(starting_cash=10_000.0, ohlcv=df)
    out = b.fetch_latest_ohlcv("1h", limit=2)
    assert isinstance(out, pl.DataFrame)
    assert out.height == 2
    # most recent rows
    assert out["close"].to_list() == [2.0, 3.0]


def test_paper_broker_cancel_all_is_noop():
    b = InternalPaperBroker(starting_cash=10_000.0)
    b.cancel_all()  # must not raise


# ---------------------------------------------------------------------------
# BybitBroker — constructed only, no network
# ---------------------------------------------------------------------------
def test_bybit_broker_testnet_sets_sandbox(monkeypatch):
    # Provide fake testnet keys so construction doesn't fail on missing creds.
    monkeypatch.setenv("BYBIT_TESTNET_API_KEY", "fake_key")
    monkeypatch.setenv("BYBIT_TESTNET_SECRET", "fake_secret")
    live_config.reload()
    b = BybitBroker(testnet=True)
    assert b.testnet is True
    # ccxt client exists and sandbox flag toggled (no network call made)
    assert b._client is not None


def test_bybit_broker_protocol_methods_exist():
    b = BybitBroker.__new__(BybitBroker)  # don't construct/connect
    for m in ("equity", "position", "fetch_latest_ohlcv", "place_market",
              "close_position", "cancel_all"):
        assert hasattr(b, m)


# ---------------------------------------------------------------------------
# make_broker factory — real money GATED OFF
# ---------------------------------------------------------------------------
def test_make_broker_paper_is_default_internal():
    b = make_broker("paper")
    assert isinstance(b, InternalPaperBroker)


def test_make_broker_real_raises_without_allow_real(monkeypatch):
    monkeypatch.setenv("LIVE_ALLOW_REAL", "false")
    monkeypatch.setenv("BYBIT_API_KEY", "k")
    monkeypatch.setenv("BYBIT_SECRET", "s")
    live_config.reload()
    with pytest.raises(PermissionError):
        make_broker("real")


def test_make_broker_real_raises_when_allow_real_but_no_keys(monkeypatch):
    monkeypatch.setenv("LIVE_ALLOW_REAL", "true")
    monkeypatch.delenv("BYBIT_API_KEY", raising=False)
    monkeypatch.delenv("BYBIT_SECRET", raising=False)
    live_config.reload()
    with pytest.raises(PermissionError):
        make_broker("real", allow_real=True)


def test_make_broker_real_requires_explicit_allow_real_flag(monkeypatch):
    # Even with env LIVE_ALLOW_REAL true and keys present, the call argument
    # allow_real defaults False → must still raise.
    monkeypatch.setenv("LIVE_ALLOW_REAL", "true")
    monkeypatch.setenv("BYBIT_API_KEY", "k")
    monkeypatch.setenv("BYBIT_SECRET", "s")
    live_config.reload()
    with pytest.raises(PermissionError):
        make_broker("real")  # allow_real not passed


def test_make_broker_invalid_mode_raises():
    with pytest.raises(ValueError):
        make_broker("banana")


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------
def test_config_allow_real_defaults_false(monkeypatch):
    monkeypatch.delenv("LIVE_ALLOW_REAL", raising=False)
    live_config.reload()
    assert live_config.allow_real() is False


def test_config_allow_real_parses_true(monkeypatch):
    monkeypatch.setenv("LIVE_ALLOW_REAL", "true")
    live_config.reload()
    assert live_config.allow_real() is True
    monkeypatch.setenv("LIVE_ALLOW_REAL", "1")
    live_config.reload()
    assert live_config.allow_real() is True
    monkeypatch.setenv("LIVE_ALLOW_REAL", "no")
    live_config.reload()
    assert live_config.allow_real() is False

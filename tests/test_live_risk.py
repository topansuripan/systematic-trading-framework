"""Unit tests for live/risk.py — pure risk-sizing and cap-enforcement logic.

No network, no time-dependence: every input is passed explicitly.
"""

import pytest

from live.risk import RiskCaps, check_caps, size_for_trade


# ---------------------------------------------------------------------------
# RiskCaps defaults
# ---------------------------------------------------------------------------
def test_riskcaps_conservative_defaults():
    caps = RiskCaps()
    assert caps.per_trade_risk_pct == 0.01
    assert caps.daily_loss_limit_pct == 0.03
    assert caps.max_concurrent == 1
    # max_position_notional present and a positive number
    assert caps.max_position_notional > 0
    assert caps.max_leverage >= 1


# ---------------------------------------------------------------------------
# size_for_trade
# ---------------------------------------------------------------------------
def test_size_for_trade_risk_based():
    # risk 1% of 10_000 = 100 risk budget; stop distance 5% of price → qty = 100 / (0.05*price)
    equity = 10_000.0
    price = 100.0
    qty = size_for_trade(equity, price, per_trade_risk_pct=0.01, stop_distance_frac=0.05)
    # risk_amount = 100, risk_per_unit = price*stop_frac = 5 → 20 units
    assert qty == pytest.approx(20.0)


def test_size_for_trade_falls_back_to_fixed_fraction_when_no_stop():
    equity = 10_000.0
    price = 100.0
    # stop_distance_frac <= 0 → fixed fraction of equity (per_trade_risk_pct treated as equity fraction)
    qty = size_for_trade(equity, price, per_trade_risk_pct=0.01, stop_distance_frac=0.0)
    # fallback notional = equity * per_trade_risk_pct = 100 → qty = 100/price = 1.0
    assert qty == pytest.approx(1.0)


def test_size_for_trade_zero_price_returns_zero():
    assert size_for_trade(10_000.0, 0.0, 0.01, 0.05) == 0.0


def test_size_for_trade_zero_equity_returns_zero():
    assert size_for_trade(0.0, 100.0, 0.01, 0.05) == 0.0


# ---------------------------------------------------------------------------
# check_caps
# ---------------------------------------------------------------------------
def _state(equity=10_000.0, position_qty=0.0, realized_pnl_today=0.0,
           unrealized_pnl=0.0, open_positions=0):
    return {
        "equity": equity,
        "position_qty": position_qty,
        "realized_pnl_today": realized_pnl_today,
        "unrealized_pnl": unrealized_pnl,
        "open_positions": open_positions,
    }


def test_check_caps_ok_within_limits():
    caps = RiskCaps(max_position_notional=5_000.0, daily_loss_limit_pct=0.03)
    ok, reason = check_caps(_state(), proposed_qty=10.0, price=100.0, caps=caps)
    assert ok is True
    assert reason == "OK"


def test_check_caps_blocks_on_max_position_notional():
    caps = RiskCaps(max_position_notional=500.0)
    ok, reason = check_caps(_state(), proposed_qty=10.0, price=100.0, caps=caps)
    assert ok is False
    assert "NOTIONAL" in reason.upper()


def test_check_caps_blocks_on_max_leverage():
    # notional 9000 on equity 1000 → leverage 9 > max_leverage 3
    caps = RiskCaps(max_position_notional=1_000_000.0, max_leverage=3.0)
    ok, reason = check_caps(_state(equity=1_000.0), proposed_qty=90.0, price=100.0, caps=caps)
    assert ok is False
    assert "LEVERAGE" in reason.upper()


def test_check_caps_blocks_on_max_concurrent():
    caps = RiskCaps(max_concurrent=1)
    # already 1 open position, trying to open another distinct one
    ok, reason = check_caps(_state(open_positions=1), proposed_qty=1.0, price=100.0, caps=caps)
    assert ok is False
    assert "CONCURRENT" in reason.upper()


def test_check_caps_daily_loss_halt():
    # realized+unrealized = -350 <= -0.03*10000 = -300 → halt
    caps = RiskCaps(daily_loss_limit_pct=0.03)
    ok, reason = check_caps(
        _state(realized_pnl_today=-300.0, unrealized_pnl=-50.0),
        proposed_qty=1.0,
        price=100.0,
        caps=caps,
    )
    assert ok is False
    assert reason == "DAILY_LOSS_HALT"


def test_check_caps_daily_loss_not_triggered_above_threshold():
    caps = RiskCaps(daily_loss_limit_pct=0.03, max_position_notional=1_000_000.0,
                    max_leverage=100.0)
    # loss of 100 only, threshold is 300 → not halted
    ok, reason = check_caps(
        _state(realized_pnl_today=-100.0),
        proposed_qty=1.0,
        price=100.0,
        caps=caps,
    )
    assert ok is True


def test_check_caps_zero_proposed_qty_always_ok():
    # Closing / flat reconciliation must never be blocked by notional/leverage.
    caps = RiskCaps(max_position_notional=1.0, max_leverage=1.0)
    ok, reason = check_caps(_state(open_positions=1), proposed_qty=0.0, price=100.0, caps=caps)
    assert ok is True

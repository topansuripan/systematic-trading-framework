"""Pure risk-management functions for the live executor.

Everything here is deterministic and time-free: callers pass equity, prices,
and a `state` dict explicitly. No network, no clock, no I/O. This makes the
risk layer trivially unit-testable and identical between paper and (gated) real.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class RiskCaps:
    """Conservative hard limits enforced before every order.

    Attributes:
        per_trade_risk_pct: Fraction of equity risked per trade (default 1%).
        max_position_notional: Absolute cap on a single position's notional value.
        max_leverage: Max notional / equity ratio.
        daily_loss_limit_pct: If realized+unrealized PnL today <= -pct*equity, halt.
        max_concurrent: Max simultaneous open positions (BTC-only ⇒ 1).
    """

    per_trade_risk_pct: float = 0.01
    max_position_notional: float = 10_000.0
    max_leverage: float = 3.0
    daily_loss_limit_pct: float = 0.03
    max_concurrent: int = 1


def size_for_trade(
    equity: float,
    price: float,
    per_trade_risk_pct: float,
    stop_distance_frac: float,
) -> float:
    """Risk-based position sizing.

    With a valid stop, size so that hitting the stop loses exactly
    `per_trade_risk_pct * equity`:
        qty = (equity * per_trade_risk_pct) / (price * stop_distance_frac)

    If `stop_distance_frac <= 0` (no usable stop), fall back to a fixed
    fraction of equity as notional:
        qty = (equity * per_trade_risk_pct) / price

    Returns 0.0 for non-positive price or equity.
    """
    if price <= 0 or equity <= 0:
        return 0.0

    risk_amount = equity * per_trade_risk_pct
    if stop_distance_frac <= 0:
        # Fixed-fraction fallback: risk_amount is treated as target notional.
        return risk_amount / price

    risk_per_unit = price * stop_distance_frac
    return risk_amount / risk_per_unit


def check_caps(
    state: dict,
    proposed_qty: float,
    price: float,
    caps: RiskCaps,
) -> tuple[bool, str]:
    """Enforce the hard caps. Returns (ok, reason).

    `state` keys used (all optional, default to safe zeros):
        equity, realized_pnl_today, unrealized_pnl, open_positions.

    Order of checks:
        1. DAILY_LOSS_HALT — checked first; trumps everything, even closes.
        2. (for non-zero proposed_qty) notional, leverage, concurrent caps.

    A zero `proposed_qty` (flatten / no-op reconciliation) is never blocked by
    notional/leverage/concurrency — only by the daily-loss halt.
    """
    equity = float(state.get("equity", 0.0))
    realized = float(state.get("realized_pnl_today", 0.0))
    unrealized = float(state.get("unrealized_pnl", 0.0))
    open_positions = int(state.get("open_positions", 0))

    # 1. Daily loss halt (applies regardless of proposed_qty direction).
    if equity > 0:
        loss_floor = -caps.daily_loss_limit_pct * equity
        if (realized + unrealized) <= loss_floor:
            return False, "DAILY_LOSS_HALT"

    # Reducing/flattening is always permitted past the halt check.
    if proposed_qty == 0.0:
        return True, "OK"

    notional = abs(proposed_qty) * price

    # 2. Max position notional.
    if notional > caps.max_position_notional:
        return False, f"MAX_POSITION_NOTIONAL ({notional:.2f} > {caps.max_position_notional:.2f})"

    # 3. Max leverage.
    if equity > 0 and (notional / equity) > caps.max_leverage:
        return False, f"MAX_LEVERAGE ({notional / equity:.2f}x > {caps.max_leverage:.2f}x)"

    # 4. Max concurrent positions (BTC-only ⇒ 1).
    if open_positions >= caps.max_concurrent:
        return False, f"MAX_CONCURRENT ({open_positions} >= {caps.max_concurrent})"

    return True, "OK"

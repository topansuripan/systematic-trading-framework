"""Decision / reconcile core for the live executor.

`desired_position(df, params)` — the single source of truth for "what should we
hold right now": the last row's signal from VWAPReclaim (1 long / -1 short / 0).

`step(...)` — one reconciliation tick: compute desired vs current, run the risk
caps, place/close orders to reconcile, persist to the SQLite state, and return
an action summary. Pure-ish: no sleeps, no infinite loop, no clock dependence
(the caller supplies `price` and an optional `ts`).

`run_forever(...)` — a thin import-safe loop (fetch latest bar → step → sleep).
Default mode is paper. Never unit-tested; it just wraps `step`.
"""

from __future__ import annotations

import time
from typing import Optional

import polars as pl

from live.broker import Broker, InternalPaperBroker
from live.risk import RiskCaps, check_caps, size_for_trade
from live.state import StateStore
from strategies.vwap_reclaim.signals import VWAPReclaim

DEFAULT_SYMBOL = "BTC/USDT:USDT"


def desired_position(df: pl.DataFrame, params: dict) -> int:
    """Target position from the strategy's last-bar signal (1 / -1 / 0)."""
    if df is None or df.height == 0:
        return 0
    out = VWAPReclaim(params).generate_signals(df)
    return int(out["signal"][-1])


def _stop_distance_frac(params: dict) -> float:
    """Rough stop distance as a fraction of price for risk-based sizing.

    The strategy stops at sl_band_mult * sigma from VWAP; we approximate the
    distance with a small fixed fraction so sizing is deterministic and never
    look-ahead-dependent. (Conservative: larger stop ⇒ smaller size.)
    """
    sl_band_mult = float(params.get("sl_band_mult", 3.0))
    # Heuristic: ~1% of price per band multiple.
    return max(0.0, 0.01 * sl_band_mult)


def step(
    broker: Broker,
    state: StateStore,
    params: dict,
    caps: RiskCaps,
    price: float,
    df: pl.DataFrame,
    symbol: str = DEFAULT_SYMBOL,
    ts: Optional[float] = None,
) -> dict:
    """Reconcile current position toward the desired one, enforcing risk caps.

    Returns a summary dict: {desired, current, action, reason, qty, position, equity}.
    Action is one of: hold, open_long, open_short, close, blocked, halt_flatten.
    """
    desired = desired_position(df, params)
    current = broker.position()
    current_sign = 1 if current > 0 else (-1 if current < 0 else 0)

    equity = broker.equity()
    realized_today = float(state.get_kv("realized_pnl_today", 0.0))
    unrealized = _unrealized_pnl(state, broker, symbol, price)
    open_positions = state.open_positions_count()

    risk_state = {
        "equity": equity,
        "realized_pnl_today": realized_today,
        "unrealized_pnl": float(unrealized),
        "open_positions": open_positions,
    }

    summary = {
        "desired": desired,
        "current": current,
        "action": "hold",
        "reason": "OK",
        "qty": 0.0,
        "position": current,
        "equity": equity,
    }

    # ---- 1. Daily-loss halt: flatten any position and block, regardless. ----
    halt_ok, halt_reason = check_caps(risk_state, proposed_qty=0.0, price=price, caps=caps)
    if not halt_ok and halt_reason == "DAILY_LOSS_HALT":
        if current != 0:
            broker.close_position()
        state.upsert_position(symbol, qty=0.0, entry_price=0.0, ts=ts)
        summary.update(action="halt_flatten", reason="DAILY_LOSS_HALT",
                       position=broker.position(), equity=broker.equity())
        _persist_meta(state, broker, ts)
        return summary

    # ---- 2. Already aligned → hold. ----
    if desired == current_sign:
        summary.update(action="hold", position=current)
        _persist_meta(state, broker, ts)
        return summary

    # ---- 3. Desired flat (or flip) while holding → close first. ----
    if current_sign != 0 and desired != current_sign:
        broker.close_position()
        state.upsert_position(symbol, qty=0.0, entry_price=0.0, ts=ts)
        state.record_order(symbol=symbol, side="close", qty=abs(current),
                           price=price, ts=ts, status="filled")
        # Mirror the broker's realized PnL into the day tally (paper only).
        _sync_realized(state, broker)
        if desired == 0:
            summary.update(action="close", reason="OK",
                           qty=abs(current), position=broker.position(),
                           equity=broker.equity())
            _persist_meta(state, broker, ts)
            return summary
        # else fall through to open the new direction
        current = broker.position()
        current_sign = 0

    # ---- 4. Desired open (long/short) from flat → size + cap-check + place. ----
    if desired != 0 and current_sign == 0:
        qty = size_for_trade(
            equity=broker.equity(),
            price=price,
            per_trade_risk_pct=caps.per_trade_risk_pct,
            stop_distance_frac=_stop_distance_frac(params),
        )
        ok, reason = check_caps(risk_state, proposed_qty=qty, price=price, caps=caps)
        if not ok or qty <= 0:
            summary.update(action="blocked", reason=reason if not ok else "ZERO_QTY",
                           qty=qty, position=broker.position(), equity=broker.equity())
            _persist_meta(state, broker, ts)
            return summary

        side = "buy" if desired == 1 else "sell"
        broker.place_market(side, qty)
        new_pos = broker.position()
        state.upsert_position(symbol, qty=new_pos, entry_price=price, ts=ts)
        state.record_order(symbol=symbol, side=side, qty=qty, price=price,
                           ts=ts, status="filled")
        _sync_realized(state, broker)
        summary.update(
            action="open_long" if desired == 1 else "open_short",
            reason="OK", qty=qty, position=new_pos, equity=broker.equity(),
        )
        _persist_meta(state, broker, ts)
        return summary

    _persist_meta(state, broker, ts)
    return summary


def _unrealized_pnl(state: StateStore, broker: Broker, symbol: str, price: float) -> float:
    """Mark-to-market PnL of the open position vs its stored entry price."""
    qty = broker.position()
    if qty == 0.0:
        return 0.0
    entry = float(state.get_position(symbol).get("entry_price", 0.0))
    if entry <= 0:
        return 0.0
    return qty * (price - entry)


def _sync_realized(state: StateStore, broker: Broker) -> None:
    """Mirror the paper broker's realized PnL into the day tally (paper only)."""
    if isinstance(broker, InternalPaperBroker):
        state.set_kv("realized_pnl_today", broker.realized_pnl())


def _persist_meta(state: StateStore, broker: Broker, ts: Optional[float]) -> None:
    state.set_kv("last_equity", broker.equity())
    if ts is not None:
        state.set_heartbeat(ts)


def run_forever(
    broker: Optional[Broker] = None,
    state: Optional[StateStore] = None,
    params: Optional[dict] = None,
    caps: Optional[RiskCaps] = None,
    timeframe: str = "1h",
    poll_seconds: float = 60.0,
    symbol: str = DEFAULT_SYMBOL,
    stop_flag=None,
) -> None:  # pragma: no cover - thin loop, not unit-tested
    """Thin paper loop: fetch latest closed bar → step → sleep. Import-safe.

    Default broker is the InternalPaperBroker (paper mode). `stop_flag` is an
    optional callable returning True to break the loop (used by the API).
    """
    broker = broker or InternalPaperBroker()
    state = state or StateStore(":memory:")
    params = params or {}
    caps = caps or RiskCaps()

    while True:
        if stop_flag is not None and stop_flag():
            break
        df = broker.fetch_latest_ohlcv(timeframe, limit=400)
        if df is not None and df.height:
            price = float(df["close"][-1])
            step(broker, state, params, caps, price=price, df=df,
                 symbol=symbol, ts=time.time())
        time.sleep(poll_seconds)

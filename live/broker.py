"""Broker abstraction for the live executor.

`Broker` is a runtime-checkable Protocol. Two implementations:

  * InternalPaperBroker — deterministic in-memory simulator. DEFAULT broker.
    Fills at a price set via `set_price()` (or supplied per call), tracks cash,
    a single net position, and realized PnL. No network, no clock.

  * BybitBroker — ccxt-based. Methods are implemented but the network is never
    touched in tests (construction only). Sandbox/testnet enabled by default.

`make_broker(mode, ...)` is the factory. Real money is HARD-GATED: mode='real'
RAISES PermissionError unless BOTH an explicit `allow_real=True` argument is
passed AND env `LIVE_ALLOW_REAL` is true AND real keys are present — and even
then the broker is only constructed, never auto-started.
"""

from __future__ import annotations

from typing import Optional, Protocol, runtime_checkable

import polars as pl

from live import config as live_config

DEFAULT_SYMBOL = "BTC/USDT:USDT"


@runtime_checkable
class Broker(Protocol):
    def equity(self) -> float: ...
    def position(self) -> float: ...
    def fetch_latest_ohlcv(self, timeframe: str, limit: int) -> pl.DataFrame: ...
    def place_market(self, side: str, qty: float) -> dict: ...
    def close_position(self) -> dict: ...
    def cancel_all(self) -> None: ...


# ---------------------------------------------------------------------------
# Internal paper broker (default)
# ---------------------------------------------------------------------------
class InternalPaperBroker:
    """In-memory paper simulator. Single net position, cash-settled."""

    def __init__(
        self,
        starting_cash: float = 10_000.0,
        ohlcv: Optional[pl.DataFrame] = None,
        symbol: str = DEFAULT_SYMBOL,
    ):
        self.symbol = symbol
        self._cash = float(starting_cash)
        self._qty = 0.0
        self._avg_price = 0.0
        self._realized = 0.0
        self._price = 0.0
        self._ohlcv = ohlcv

    # --- market data plumbing ---
    def set_price(self, price: float) -> None:
        self._price = float(price)

    def set_ohlcv(self, df: pl.DataFrame) -> None:
        self._ohlcv = df
        if df is not None and df.height:
            self._price = float(df["close"][-1])

    def last_price(self) -> float:
        return self._price

    # --- Broker protocol ---
    def equity(self) -> float:
        # cash + mark-to-market value of the open position
        return self._cash + self._qty * self._price

    def position(self) -> float:
        return self._qty

    def realized_pnl(self) -> float:
        return self._realized

    def fetch_latest_ohlcv(self, timeframe: str, limit: int) -> pl.DataFrame:
        if self._ohlcv is None:
            return pl.DataFrame(
                schema={
                    "timestamp": pl.Int64,
                    "open": pl.Float64,
                    "high": pl.Float64,
                    "low": pl.Float64,
                    "close": pl.Float64,
                    "volume": pl.Float64,
                }
            )
        return self._ohlcv.tail(limit)

    def place_market(self, side: str, qty: float, price: Optional[float] = None) -> dict:
        """Fill `qty` units `side` at `price` (defaults to current price)."""
        if price is not None:
            self._price = float(price)
        fill_price = self._price
        signed = qty if side == "buy" else -qty
        self._apply_fill(signed, fill_price)
        return {
            "side": side,
            "qty": qty,
            "price": fill_price,
            "position": self._qty,
            "realized_pnl": self._realized,
        }

    def close_position(self, price: Optional[float] = None) -> dict:
        if self._qty == 0.0:
            return {"side": "none", "qty": 0.0, "price": self._price,
                    "position": 0.0, "realized_pnl": self._realized}
        side = "sell" if self._qty > 0 else "buy"
        qty = abs(self._qty)
        return self.place_market(side, qty, price=price)

    def cancel_all(self) -> None:
        # Market-only paper broker has no resting orders.
        return None

    # --- internal fill accounting ---
    def _apply_fill(self, signed_qty: float, price: float) -> None:
        prev_qty = self._qty
        new_qty = prev_qty + signed_qty

        # Cash moves opposite to the position change (buy spends, sell receives).
        self._cash -= signed_qty * price

        if prev_qty == 0 or (prev_qty > 0) == (signed_qty > 0):
            # Opening or adding in the same direction: update weighted avg.
            total = abs(prev_qty) + abs(signed_qty)
            if total > 0:
                self._avg_price = (
                    abs(prev_qty) * self._avg_price + abs(signed_qty) * price
                ) / total
        else:
            # Reducing / flipping: realize PnL on the closed portion.
            closed = min(abs(signed_qty), abs(prev_qty))
            direction = 1.0 if prev_qty > 0 else -1.0
            self._realized += direction * closed * (price - self._avg_price)
            if (new_qty > 0) != (prev_qty > 0) and new_qty != 0:
                # Flipped through zero: remainder opens at fill price.
                self._avg_price = price
            elif new_qty == 0:
                self._avg_price = 0.0

        self._qty = new_qty


# ---------------------------------------------------------------------------
# Bybit broker (ccxt) — built but never networked in tests
# ---------------------------------------------------------------------------
class BybitBroker:
    """ccxt.bybit-backed broker. Testnet/sandbox on by default.

    Constructed from env keys via live.config. Network methods are real but are
    NOT invoked by the test suite (integration-only).
    """

    def __init__(self, testnet: bool = True, symbol: str = DEFAULT_SYMBOL):
        import ccxt  # local import keeps module import cheap

        self.testnet = testnet
        self.symbol = symbol

        if testnet:
            api_key, secret = live_config.testnet_keys()
        else:
            api_key, secret = live_config.real_keys()

        if not (api_key and secret):
            raise PermissionError(
                "BybitBroker: missing API keys "
                f"({'testnet' if testnet else 'real'})."
            )

        self._client = ccxt.bybit({
            "apiKey": api_key,
            "secret": secret,
            "enableRateLimit": True,
            "options": {"defaultType": "swap"},
        })
        if testnet:
            self._client.set_sandbox_mode(True)

    def equity(self) -> float:  # pragma: no cover - network
        bal = self._client.fetch_balance()
        return float(bal.get("total", {}).get("USDT", 0.0))

    def position(self) -> float:  # pragma: no cover - network
        positions = self._client.fetch_positions([self.symbol])
        for p in positions:
            if p.get("symbol") == self.symbol:
                contracts = float(p.get("contracts") or 0.0)
                side = p.get("side")
                return -contracts if side == "short" else contracts
        return 0.0

    def fetch_latest_ohlcv(self, timeframe: str, limit: int) -> pl.DataFrame:  # pragma: no cover - network
        raw = self._client.fetch_ohlcv(self.symbol, timeframe=timeframe, limit=limit)
        return pl.DataFrame(
            {
                "timestamp": [r[0] for r in raw],
                "open": [float(r[1]) for r in raw],
                "high": [float(r[2]) for r in raw],
                "low": [float(r[3]) for r in raw],
                "close": [float(r[4]) for r in raw],
                "volume": [float(r[5]) for r in raw],
            }
        )

    def place_market(self, side: str, qty: float) -> dict:  # pragma: no cover - network
        return self._client.create_order(self.symbol, "market", side, qty)

    def close_position(self) -> dict:  # pragma: no cover - network
        pos = self.position()
        if pos == 0.0:
            return {"side": "none", "qty": 0.0}
        side = "sell" if pos > 0 else "buy"
        return self._client.create_order(
            self.symbol, "market", side, abs(pos), None, {"reduceOnly": True}
        )

    def cancel_all(self) -> None:  # pragma: no cover - network
        self._client.cancel_all_orders(self.symbol)


# ---------------------------------------------------------------------------
# Factory — REAL MONEY HARD GATE
# ---------------------------------------------------------------------------
def make_broker(mode: str, testnet: bool = True, allow_real: bool = False,
                use_bybit_testnet: bool = False, **kwargs) -> Broker:
    """Construct a broker for `mode`.

    mode='paper' (default everywhere): returns InternalPaperBroker, UNLESS
        `use_bybit_testnet=True` is explicitly requested AND testnet keys exist
        — then a sandboxed BybitBroker(testnet=True).

    mode='real': RAISES PermissionError unless ALL of:
        - explicit argument allow_real=True, AND
        - env LIVE_ALLOW_REAL is true, AND
        - real API keys present.
        Even when allowed, it is only CONSTRUCTED, never auto-started.
    """
    if mode == "paper":
        if use_bybit_testnet and live_config.has_testnet_keys():
            return BybitBroker(testnet=True, **kwargs)
        return InternalPaperBroker(**kwargs)

    if mode == "real":
        if not allow_real:
            raise PermissionError(
                "Real-money trading is disabled: make_broker requires explicit "
                "allow_real=True."
            )
        if not live_config.allow_real():
            raise PermissionError(
                "Real-money trading is disabled: env LIVE_ALLOW_REAL is not true."
            )
        if not live_config.has_real_keys():
            raise PermissionError(
                "Real-money trading is disabled: real BYBIT_API_KEY/SECRET not present."
            )
        # Constructed only — caller must still explicitly start the loop.
        return BybitBroker(testnet=False, **kwargs)

    raise ValueError(f"unknown broker mode: {mode!r}")

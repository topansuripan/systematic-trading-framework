"""Parity check: live decisions vs backtest signals.

The live executor's `desired_position(df)` returns the last-bar signal of
VWAPReclaim. Replaying it bar-by-bar over expanding prefixes of `df` must
reproduce the backtest `signal` column computed on the full `df`. This holds
iff the strategy is strictly causal (no look-ahead) — making it a useful
guard against live/backtest divergence.
"""

from __future__ import annotations

import polars as pl

from live.runner import desired_position
from strategies.vwap_reclaim.signals import VWAPReclaim


def decisions_match_backtest(df: pl.DataFrame, params: dict, min_history: int = 1) -> bool:
    """Return True iff bar-by-bar `desired_position` equals the backtest signal.

    For each bar i (>= min_history), compute desired_position on df[:i+1] and
    compare to signal[i] from the full-series backtest. Returns False on the
    first mismatch.
    """
    full = VWAPReclaim(params).generate_signals(df)
    expected = full["signal"].to_list()

    for i in range(min_history - 1, df.height):
        prefix = df.head(i + 1)
        if desired_position(prefix, params) != int(expected[i]):
            return False
    return True

"""Chart data builders. Polars-only OHLCV + anchored VWAP series."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Optional

import polars as pl

from engine.indicators.vwap import add_anchored_vwap


def _symbol_to_filename(symbol: str) -> str:
    """BTC/USDT:USDT -> BTC_USDT_USDT."""
    return symbol.replace("/", "_").replace(":", "_")


def vwap_series(
    symbol: str,
    timeframe: str,
    anchor: str,
    n_std: float,
    start: Optional[str],
    end: Optional[str],
    storage_path: str = "data/raw",
) -> dict:
    """Load OHLCV parquet, compute anchored VWAP, return JSON-serializable dict.

    The returned dict has equal-length arrays: time (ISO strings), open, high,
    low, close, volume, vwap, vwap_upper, vwap_lower, prev_vwap.
    """
    filename = f"{_symbol_to_filename(symbol)}_{timeframe}.parquet"
    path = os.path.join(storage_path, filename)
    if not os.path.exists(path):
        raise FileNotFoundError(f"Data file not found: {path}")

    df = pl.read_parquet(path).sort("timestamp")

    if start:
        start_dt = datetime.fromisoformat(start)
        df = df.filter(pl.col("timestamp") >= start_dt)
    if end:
        end_dt = datetime.fromisoformat(end)
        # Inclusive end: include the whole end day if only a date was given.
        if len(end) == 10:  # YYYY-MM-DD
            end_dt = datetime(end_dt.year, end_dt.month, end_dt.day, 23, 59, 59, 999999)
        df = df.filter(pl.col("timestamp") <= end_dt)

    df = add_anchored_vwap(df, anchor=anchor, n_std=float(n_std))

    time_iso = [t.isoformat() for t in df["timestamp"].to_list()]

    def col(name: str) -> list:
        return [None if v is None else float(v) for v in df[name].to_list()]

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "anchor": anchor,
        "n_std": float(n_std),
        "time": time_iso,
        "open": col("open"),
        "high": col("high"),
        "low": col("low"),
        "close": col("close"),
        "volume": col("volume"),
        "vwap": col("vwap"),
        "vwap_upper": col("vwap_upper"),
        "vwap_lower": col("vwap_lower"),
        "prev_vwap": col("prev_vwap"),
    }

"""Unit test for live/parity.py — replaying desired_position bar-by-bar must
equal the backtest signal column on the same df."""

import os

import polars as pl
import pytest
import yaml

from live.parity import decisions_match_backtest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_1H = os.path.join(REPO_ROOT, "data", "raw", "BTC_USDT_USDT_1h.parquet")
CONFIG = os.path.join(REPO_ROOT, "strategies", "vwap_reclaim", "config.yaml")


def _params():
    with open(CONFIG, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)["params"]


def test_decisions_match_backtest_on_real_slice():
    if not os.path.exists(REAL_1H):
        pytest.skip("real 1h data file not present")
    # Use a modest slice so the bar-by-bar replay stays fast but exercises
    # multiple signal transitions.
    df = pl.read_parquet(REAL_1H).slice(300, 250)
    assert decisions_match_backtest(df, _params()) is True

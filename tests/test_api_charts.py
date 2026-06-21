"""Tests for api.charts.vwap_series on a tiny synthetic parquet."""

from datetime import datetime, timedelta

import polars as pl
import pytest

from api.charts import vwap_series


def _write_synthetic(path, n=200):
    base = datetime(2024, 1, 1)
    rows = {
        "timestamp": [base + timedelta(hours=i) for i in range(n)],
        "open": [100.0 + i for i in range(n)],
        "high": [101.0 + i for i in range(n)],
        "low": [99.0 + i for i in range(n)],
        "close": [100.5 + i for i in range(n)],
        "volume": [10.0 + i for i in range(n)],
    }
    df = pl.DataFrame(rows)
    df.write_parquet(path)


def test_vwap_series_returns_aligned_arrays(tmp_path):
    storage = tmp_path
    _write_synthetic(storage / "BTC_USDT_USDT_1h.parquet", n=100)
    out = vwap_series(
        symbol="BTC/USDT:USDT",
        timeframe="1h",
        anchor="weekly",
        n_std=2.0,
        start=None,
        end=None,
        storage_path=str(storage),
    )
    keys = [
        "time",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "vwap",
        "vwap_upper",
        "vwap_lower",
        "prev_vwap",
    ]
    for k in keys:
        assert k in out, f"missing {k}"
    lengths = {k: len(out[k]) for k in keys}
    assert len(set(lengths.values())) == 1, lengths
    assert lengths["time"] == 100


def test_vwap_series_date_filter_inclusive(tmp_path):
    storage = tmp_path
    _write_synthetic(storage / "BTC_USDT_USDT_1h.parquet", n=240)  # 10 days
    out = vwap_series(
        symbol="BTC/USDT:USDT",
        timeframe="1h",
        anchor="weekly",
        n_std=2.0,
        start="2024-01-02",
        end="2024-01-03",
        storage_path=str(storage),
    )
    # 2 inclusive days of hourly bars = 48 rows
    assert len(out["time"]) == 48


def test_vwap_series_is_json_serializable(tmp_path):
    import json

    storage = tmp_path
    _write_synthetic(storage / "BTC_USDT_USDT_1h.parquet", n=50)
    out = vwap_series(
        symbol="BTC/USDT:USDT",
        timeframe="1h",
        anchor="monthly",
        n_std=2.0,
        start=None,
        end=None,
        storage_path=str(storage),
    )
    json.dumps(out)  # must not raise


def test_vwap_series_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        vwap_series(
            symbol="BTC/USDT:USDT",
            timeframe="1h",
            anchor="weekly",
            n_std=2.0,
            start=None,
            end=None,
            storage_path=str(tmp_path),
        )

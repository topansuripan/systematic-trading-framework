import polars as pl
from datetime import datetime, timedelta
from strategies.vwap_trend.signals import VWAPTrend


def _df(closes, vol=100.0, start=datetime(2024, 1, 2, 0)):
    ts = [start + timedelta(hours=i) for i in range(len(closes))]
    closes = [float(c) for c in closes]
    return pl.DataFrame({
        "timestamp": ts,
        "open": closes,
        "high": [c * 1.001 for c in closes],
        "low": [c * 0.999 for c in closes],
        "close": closes,
        "volume": [vol] * len(closes),
    })


def _params(**over):
    p = {"anchor": "weekly", "band_mult": 2.0, "direction": "both",
         "use_trend_filter": 1, "ema_period": 200, "trend_slope_lookback": 50}
    p.update(over)
    return p


def test_long_entry_on_upper_band_breakout():
    closes = [100, 100, 100, 100, 100, 100] + [101, 103, 106, 110, 113]
    out = VWAPTrend(_params()).generate_signals(_df(closes))
    assert 1 in out["signal"].to_list()


def test_exit_when_price_loses_vwap():
    closes = [100, 100, 100, 100, 100, 100] + [101, 103, 106, 110, 113] + [108, 100, 95, 93, 92]
    out = VWAPTrend(_params()).generate_signals(_df(closes))
    sig = out["signal"].to_list()
    assert 1 in sig
    assert sig[-1] == 0  # breakdown back through VWAP flattens the long


def test_short_on_lower_band_breakout():
    closes = [100, 100, 100, 100, 100, 100] + [99, 97, 94, 90, 87]
    out = VWAPTrend(_params()).generate_signals(_df(closes))
    assert -1 in out["signal"].to_list()


def test_direction_long_only_suppresses_shorts():
    closes = [100, 100, 100, 100, 100, 100] + [99, 97, 94, 90, 87]
    out = VWAPTrend(_params(direction="long")).generate_signals(_df(closes))
    assert -1 not in out["signal"].to_list()


def test_signal_is_int8_and_only_valid_values():
    closes = [100, 100, 100, 110, 113, 90, 88]
    out = VWAPTrend(_params()).generate_signals(_df(closes))
    assert out["signal"].dtype == pl.Int8
    assert set(out["signal"].to_list()).issubset({-1, 0, 1})


def test_returns_original_columns_plus_signal():
    out = VWAPTrend(_params()).generate_signals(_df([100, 100, 100]))
    assert set(out.columns) == {"timestamp", "open", "high", "low", "close", "volume", "signal"}


def test_no_entry_when_price_stays_within_bands():
    closes = [100] * 20
    out = VWAPTrend(_params()).generate_signals(_df(closes))
    assert set(out["signal"].to_list()) == {0}

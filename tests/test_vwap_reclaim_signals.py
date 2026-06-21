import polars as pl
from datetime import datetime, timedelta
from strategies.vwap_reclaim.signals import VWAPReclaim


def _df(closes, vol=100.0, start=datetime(2024, 1, 2, 0)):
    ts = [start + timedelta(hours=i) for i in range(len(closes))]
    return pl.DataFrame({
        "timestamp": ts,
        "open": closes,
        "high": [c * 1.001 for c in closes],
        "low": [c * 0.999 for c in closes],
        "close": closes,
        "volume": [vol] * len(closes),
    })


def _params(**over):
    p = {
        "anchor": "weekly", "band_mult": 2.0, "reclaim_window_hours": 4,
        "tp_target": "vwap", "sl_band_mult": 3.0, "direction": "both",
    }
    p.update(over)
    return p


def test_long_entry_on_reclaim_within_window():
    # Flat, sharp dip below the lower band, then reclaim into range. 1h bars => window = 4 bars.
    # Breach occurs at bar 7; the volume-weighted band widens so the reclaim is detected at
    # bar 8, and the entry is shifted to bar 9 (proves the +1 look-ahead-prevention shift).
    closes = [100, 100, 100, 100, 100, 100, 100, 80, 80, 100, 100, 100]
    out = VWAPReclaim(_params()).generate_signals(_df(closes))
    sig = out["signal"].to_list()
    assert 1 in sig                 # a long position is taken
    assert sig.index(1) >= 9        # entry is shifted to AFTER the reclaim bar (no look-ahead)


def test_short_entry_on_spike_and_failback():
    closes = [100] * 6 + [130, 130] + [100] * 4
    out = VWAPReclaim(_params()).generate_signals(_df(closes))
    assert -1 in out["signal"].to_list()


def test_direction_long_only_suppresses_shorts():
    closes = [100] * 6 + [130, 130] + [100] * 4
    out = VWAPReclaim(_params(direction="long")).generate_signals(_df(closes))
    assert -1 not in out["signal"].to_list()


def test_direction_short_only_suppresses_longs():
    closes = [100, 100, 100, 100, 100, 100, 100, 80, 80, 100, 100, 100]
    out = VWAPReclaim(_params(direction="short")).generate_signals(_df(closes))
    assert 1 not in out["signal"].to_list()


def test_signal_is_int8_and_only_valid_values():
    closes = [100, 100, 90, 80, 100, 100]
    out = VWAPReclaim(_params()).generate_signals(_df(closes))
    assert out["signal"].dtype == pl.Int8
    assert set(out["signal"].to_list()).issubset({-1, 0, 1})


def test_returns_original_columns_plus_signal():
    closes = [100, 100, 100]
    out = VWAPReclaim(_params()).generate_signals(_df(closes))
    assert set(out.columns) == {"timestamp", "open", "high", "low", "close", "volume", "signal"}


def test_trend_filter_suppresses_counter_trend_longs():
    # A clear downtrend with a sharp dip + reclaim. Filter ON should suppress the
    # counter-trend long (you don't buy dips in a downtrend); filter OFF allows it.
    down = [130 - i for i in range(22)]      # 130..109 declining
    dip_reclaim = [95, 108, 106, 104, 102]   # sharp dip below band, then reclaim, resume down
    closes = down + dip_reclaim
    on = VWAPReclaim(_params(use_trend_filter=1, ema_period=5, trend_slope_lookback=3))
    off = VWAPReclaim(_params(use_trend_filter=0, ema_period=5, trend_slope_lookback=3))
    longs_on = on.generate_signals(_df([float(c) for c in closes]))["signal"].to_list().count(1)
    longs_off = off.generate_signals(_df([float(c) for c in closes]))["signal"].to_list().count(1)
    assert longs_off >= 1            # without the filter, the counter-trend long is taken
    assert longs_on < longs_off      # the filter removes counter-trend longs


def test_vol_filter_suppresses_entries_when_bands_too_wide():
    # The sharp dip makes the volume-weighted band very wide; a tiny width ceiling
    # should filter the entry out entirely, while the filter-off case still enters.
    closes = [100, 100, 100, 100, 100, 100, 100, 80, 80, 100, 100, 100]
    off = VWAPReclaim(_params(use_vol_filter=0)).generate_signals(_df([float(c) for c in closes]))
    on = VWAPReclaim(_params(use_vol_filter=1, max_band_width_pct=0.001)).generate_signals(_df([float(c) for c in closes]))
    assert 1 in off["signal"].to_list()
    assert on["signal"].to_list().count(1) == 0


def test_confluence_is_stricter_or_equal():
    # Requiring weekly+monthly agreement can only reduce (never increase) entries.
    closes = [100, 100, 100, 100, 100, 100, 100, 80, 80, 100, 100, 100]
    base = VWAPReclaim(_params(require_confluence=0)).generate_signals(_df([float(c) for c in closes]))["signal"].to_list().count(1)
    conf = VWAPReclaim(_params(require_confluence=1)).generate_signals(_df([float(c) for c in closes]))["signal"].to_list().count(1)
    assert conf <= base


def test_no_entry_when_breach_never_happens():
    # Perfectly flat: no band breach, so no entries at all.
    closes = [100] * 20
    out = VWAPReclaim(_params()).generate_signals(_df(closes))
    assert set(out["signal"].to_list()) == {0}

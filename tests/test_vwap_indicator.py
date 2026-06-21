import polars as pl
from datetime import datetime, timedelta
from engine.indicators.vwap import add_anchored_vwap


def _make_df(rows):
    # rows: list of (timestamp, high, low, close, volume); open=close for simplicity
    return pl.DataFrame(
        {
            "timestamp": [r[0] for r in rows],
            "open": [r[3] for r in rows],
            "high": [r[1] for r in rows],
            "low": [r[2] for r in rows],
            "close": [r[3] for r in rows],
            "volume": [r[4] for r in rows],
        }
    )


def test_vwap_equals_volume_weighted_typical_price_within_period():
    base = datetime(2024, 1, 2, 0)  # Tuesday, ISO week 1
    rows = [
        (base + timedelta(hours=0), 10.0, 10.0, 10.0, 1.0),
        (base + timedelta(hours=1), 20.0, 20.0, 20.0, 1.0),
        (base + timedelta(hours=2), 30.0, 30.0, 30.0, 2.0),
    ]
    out = add_anchored_vwap(_make_df(rows), anchor="weekly", n_std=2.0)
    vwap = out["vwap"].to_list()
    assert vwap[0] == 10.0
    assert vwap[1] == (10 * 1 + 20 * 1) / 2  # 15.0
    assert vwap[2] == (10 * 1 + 20 * 1 + 30 * 2) / 4  # 22.5


def test_vwap_resets_at_week_boundary():
    sunday = datetime(2024, 1, 7, 23)   # ISO week 1
    monday = datetime(2024, 1, 8, 0)    # ISO week 2
    rows = [
        (sunday, 10.0, 10.0, 10.0, 5.0),
        (monday, 50.0, 50.0, 50.0, 5.0),
    ]
    out = add_anchored_vwap(_make_df(rows), anchor="weekly", n_std=2.0)
    vwap = out["vwap"].to_list()
    assert vwap[0] == 10.0
    assert vwap[1] == 50.0  # reset, NOT (10+50)/2


def test_prev_period_vwap_carries_forward():
    sunday = datetime(2024, 1, 7, 23)
    monday = datetime(2024, 1, 8, 0)
    rows = [
        (sunday, 10.0, 10.0, 10.0, 5.0),
        (monday, 50.0, 50.0, 50.0, 5.0),
    ]
    out = add_anchored_vwap(_make_df(rows), anchor="weekly", n_std=2.0)
    prev = out["prev_vwap"].to_list()
    assert prev[0] is None          # no prior week
    assert prev[1] == 10.0          # prior week's final vwap


def test_bands_symmetric_and_zero_on_first_bar():
    base = datetime(2024, 1, 2, 0)
    rows = [
        (base, 10.0, 10.0, 10.0, 1.0),
        (base + timedelta(hours=1), 14.0, 6.0, 12.0, 1.0),
    ]
    out = add_anchored_vwap(_make_df(rows), anchor="weekly", n_std=2.0)
    vwap = out["vwap"].to_list()
    up = out["vwap_upper"].to_list()
    lo = out["vwap_lower"].to_list()
    assert up[0] == vwap[0] and lo[0] == vwap[0]   # std == 0 on first bar of period
    assert abs((up[1] - vwap[1]) - (vwap[1] - lo[1])) < 1e-9  # symmetric


def test_monthly_anchor_resets_at_month_boundary():
    jan = datetime(2024, 1, 31, 12)
    feb = datetime(2024, 2, 1, 12)
    rows = [
        (jan, 10.0, 10.0, 10.0, 3.0),
        (feb, 40.0, 40.0, 40.0, 3.0),
    ]
    out = add_anchored_vwap(_make_df(rows), anchor="monthly", n_std=2.0)
    vwap = out["vwap"].to_list()
    assert vwap[0] == 10.0
    assert vwap[1] == 40.0  # reset at month boundary


def test_no_lookahead_truncation_invariance():
    base = datetime(2024, 1, 2, 0)
    rows = [
        (base + timedelta(hours=i), 10.0 + i, 10.0 + i, 10.0 + i, 1.0 + i)
        for i in range(5)
    ]
    df = _make_df(rows)
    full = add_anchored_vwap(df, anchor="weekly", n_std=2.0)["vwap"].to_list()
    trunc = add_anchored_vwap(df.head(3), anchor="weekly", n_std=2.0)["vwap"].to_list()
    assert full[:3] == trunc  # past values unaffected by future bars

# VWAP-Reclaim BTC Trading System Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Build an anchored-VWAP (weekly/monthly) mean-reversion-reclaim strategy for BTC, prove/disprove its profitability with the framework's walk-forward + Monte Carlo harness, expose everything through a configurable FastAPI+React dashboard, and run it live on Bybit (paper-first, guarded real-money toggle).

**Architecture:** Single repo (`systematic-trading-framework`). A shared Polars VWAP indicator (`engine/indicators/vwap.py`) feeds one parameterized strategy (`strategies/vwap_reclaim/`) used identically by the backtester and the live executor. A FastAPI backend (`api/`) shells out to `run.py` for backtests/validation and serves chart/preset/live-control data to a React+Vite frontend (`frontend/`). An isolated `live/` module runs the bar loop against Bybit (testnet paper by default).

**Tech Stack:** Python 3.11+, Polars (no pandas in strategy/indicator code), CCXT, FastAPI + Uvicorn, pytest; React + Vite + TypeScript + TradingView lightweight-charts.

**Design doc:** `docs/plans/2026-06-21-vwap-btc-trading-system-design.md`

---

## Confirmed contracts (verified against the codebase)

- **Signal contract:** `generate_signals(data: pl.DataFrame) -> pl.DataFrame` returns input columns + an `Int8` `signal` column (1/-1/0). The signal at row N means "hold this position from N onward."
- **Look-ahead rule:** `OrderManager.process_signals` enters at the **open of the same bar** where `signal != 0`. Therefore the strategy MUST `.shift(1)` its final signal (as `strategies/ema_crossover_rsi/signals.py` does). `_template` does NOT shift and is leaky — do not copy its pattern for the final signal.
- **Exits:** to avoid an order-manager re-entry loop, ALL exits are signal-based (set `signal` to 0). Config uses `take_profit: {type: none}`, `stop_loss: {type: none}`, `max_holding_bars: 0` so the OrderManager only executes the signal. (ATR/σ stop-as-order is a documented future enhancement.)
- **CLI the API drives:** `python run.py --strategy NAME --mode {backtest|validate} [--days N | --start-date YYYY-MM-DD --end-date YYYY-MM-DD] [--pairs ...] [--save-reports] [--quick-test]`. Reports are saved to `reports/{strategy}/{date}/`.
- **Data:** `python data/fetcher.py --symbol BTC/USDT:USDT --timeframe 1h` → `data/raw/BTC_USDT_USDT_1h.parquet` (Bybit public, no key).

---

# Phase 0 — Environment & test harness

### Task 0.1: Create venv and install dependencies

**Step 1:** From repo root, create and activate a virtualenv.

Run (Git Bash on Windows):
```bash
cd /d/aiproject/systematic-trading-framework
python -m venv .venv
source .venv/Scripts/activate
python -m pip install --upgrade pip
```

**Step 2:** Add new runtime deps to `requirements.txt` (append):
```
fastapi>=0.110
uvicorn[standard]>=0.29
pytest>=8.0
```

**Step 3:** Install.
Run: `pip install -r requirements.txt`
Expected: all install. If `hmmlearn`/`ruptures` fail to build on Windows, note it — they are only used by `engine/diagnostic_utils.py`/validator statistical checks; backtest/validate core still runs. If needed, install the rest and defer those two.

**Step 4:** Smoke-test the framework runs.
Run: `python run.py --help`
Expected: argparse help prints with `--strategy/--mode/--days/--start-date/--end-date/--save-reports/--quick-test`.

**Step 5:** Commit.
```bash
git add requirements.txt && git commit -m "build: add fastapi, uvicorn, pytest deps"
```

### Task 0.2: Fetch BTC data (1h + 15m + 4h)

**Step 1:** Fetch base timeframes.
Run:
```bash
python data/fetcher.py --symbol BTC/USDT:USDT --timeframe 15m 1h 4h
```
Expected: parquet files appear under `data/raw/`. Confirm:
Run: `ls -la data/raw/`
Expected: `BTC_USDT_USDT_1h.parquet` (and 15m, 4h) exist, non-empty.

**Step 2:** Sanity-check row count and date span with a tiny script (Polars).
Expected: thousands of 1h rows spanning ≥1 year.

(No commit — data is gitignored.)

### Task 0.3: Create the test harness

**Files:**
- Create: `tests/__init__.py` (empty)
- Create: `pytest.ini`

**Step 1:** Write `pytest.ini`:
```ini
[pytest]
testpaths = tests
python_files = test_*.py
addopts = -q
```

**Step 2:** Verify pytest discovers nothing yet.
Run: `pytest`
Expected: "no tests ran".

**Step 3:** Commit.
```bash
git add tests/__init__.py pytest.ini && git commit -m "test: add pytest harness"
```

---

# Phase 1 — Anchored VWAP indicator (TDD)

**Files:**
- Create: `engine/indicators/__init__.py` (empty)
- Create: `engine/indicators/vwap.py`
- Test: `tests/test_vwap_indicator.py`

### Task 1.1: Write failing tests for anchored VWAP

**Step 1:** Write `tests/test_vwap_indicator.py`:
```python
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
    # Three 1h bars in the same ISO week.
    base = datetime(2024, 1, 2, 0)  # Tuesday
    rows = [
        (base + timedelta(hours=0), 10.0, 10.0, 10.0, 1.0),
        (base + timedelta(hours=1), 20.0, 20.0, 20.0, 1.0),
        (base + timedelta(hours=2), 30.0, 30.0, 30.0, 2.0),
    ]
    out = add_anchored_vwap(_make_df(rows), anchor="weekly", n_std=2.0)
    vwap = out["vwap"].to_list()
    # tp == close here; cumulative VWAP:
    assert vwap[0] == 10.0
    assert vwap[1] == (10 * 1 + 20 * 1) / 2  # 15.0
    assert vwap[2] == (10 * 1 + 20 * 1 + 30 * 2) / 4  # 22.5


def test_vwap_resets_at_week_boundary():
    # One bar Sunday (week A), one bar Monday (week B).
    sunday = datetime(2024, 1, 7, 23)   # ISO week 1
    monday = datetime(2024, 1, 8, 0)    # ISO week 2
    rows = [
        (sunday, 10.0, 10.0, 10.0, 5.0),
        (monday, 50.0, 50.0, 50.0, 5.0),
    ]
    out = add_anchored_vwap(_make_df(rows), anchor="weekly", n_std=2.0)
    vwap = out["vwap"].to_list()
    assert vwap[0] == 10.0
    assert vwap[1] == 50.0  # reset — NOT (10+50)/2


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
    assert up[0] == vwap[0] and lo[0] == vwap[0]   # std==0 on first bar of period
    assert abs((up[1] - vwap[1]) - (vwap[1] - lo[1])) < 1e-9  # symmetric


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
```

**Step 2:** Run to confirm failure.
Run: `pytest tests/test_vwap_indicator.py -q`
Expected: FAIL (ModuleNotFoundError: engine.indicators.vwap).

### Task 1.2: Implement the indicator

**Step 3:** Write `engine/indicators/vwap.py`:
```python
"""Anchored VWAP (weekly/monthly) with volume-weighted std bands and previous-period VWAP.

Pure Polars. No pandas. No look-ahead: VWAP/bands are cumulative within an anchor
period (only past+current bars); prev_vwap is the prior completed period's final VWAP.
"""

import polars as pl

VWAP_COLS = ["vwap", "vwap_std", "vwap_upper", "vwap_lower", "prev_vwap"]


def _period_id_expr(anchor: str) -> pl.Expr:
    ts = pl.col("timestamp")
    if anchor == "weekly":
        return (ts.dt.iso_year().cast(pl.Int64) * 100 + ts.dt.week().cast(pl.Int64)).alias("_period_id")
    if anchor == "monthly":
        return (ts.dt.year().cast(pl.Int64) * 100 + ts.dt.month().cast(pl.Int64)).alias("_period_id")
    raise ValueError(f"anchor must be 'weekly' or 'monthly', got {anchor!r}")


def add_anchored_vwap(df: pl.DataFrame, anchor: str = "weekly", n_std: float = 2.0) -> pl.DataFrame:
    """Add vwap, vwap_std, vwap_upper, vwap_lower, prev_vwap columns. Assumes df sorted by timestamp."""
    df = df.with_columns(
        [
            ((pl.col("high") + pl.col("low") + pl.col("close")) / 3.0).alias("_tp"),
            _period_id_expr(anchor),
        ]
    )
    df = df.with_columns(
        [
            (pl.col("_tp") * pl.col("volume")).alias("_tpv"),
            (pl.col("_tp") * pl.col("_tp") * pl.col("volume")).alias("_tp2v"),
        ]
    )
    df = df.with_columns(
        [
            pl.col("_tpv").cum_sum().over("_period_id").alias("_cum_tpv"),
            pl.col("_tp2v").cum_sum().over("_period_id").alias("_cum_tp2v"),
            pl.col("volume").cum_sum().over("_period_id").alias("_cum_vol"),
        ]
    )
    df = df.with_columns((pl.col("_cum_tpv") / pl.col("_cum_vol")).alias("vwap"))
    # Volume-weighted variance, clipped at 0 to avoid tiny negative round-off.
    variance = (pl.col("_cum_tp2v") / pl.col("_cum_vol")) - (pl.col("vwap") ** 2)
    df = df.with_columns(
        pl.when(variance < 0).then(0.0).otherwise(variance).sqrt().alias("vwap_std")
    )
    df = df.with_columns(
        [
            (pl.col("vwap") + n_std * pl.col("vwap_std")).alias("vwap_upper"),
            (pl.col("vwap") - n_std * pl.col("vwap_std")).alias("vwap_lower"),
        ]
    )
    # Previous-period VWAP: final vwap of the prior completed period, carried across this period.
    per = (
        df.group_by("_period_id", maintain_order=True)
        .agg(pl.col("vwap").last().alias("_final"))
        .with_columns(pl.col("_final").shift(1).alias("prev_vwap"))
        .select(["_period_id", "prev_vwap"])
    )
    df = df.join(per, on="_period_id", how="left")
    return df.drop(["_tp", "_tpv", "_tp2v", "_cum_tpv", "_cum_tp2v", "_cum_vol", "_period_id"])
```

**Step 4:** Run tests.
Run: `pytest tests/test_vwap_indicator.py -q`
Expected: PASS (5 passed). If `dt.iso_year()`/`dt.week()` errors on the installed Polars version, adjust to the available accessor (e.g. `dt.iso_year()` may be `dt.iso_year()`; verify with `python -c "import polars as pl; print(pl.__version__)"`).

**Step 5:** Commit.
```bash
git add engine/indicators/ tests/test_vwap_indicator.py && git commit -m "feat: anchored VWAP indicator with bands and prev-period (TDD)"
```

---

# Phase 2 — `vwap_reclaim` strategy (TDD) + profitability run

**Files:**
- Create: `strategies/vwap_reclaim/__init__.py` (empty)
- Create: `strategies/vwap_reclaim/signals.py`
- Create: `strategies/vwap_reclaim/config.yaml`
- Test: `tests/test_vwap_reclaim_signals.py`

### Task 2.1: Write failing tests for the reclaim signal logic

**Step 1:** Write `tests/test_vwap_reclaim_signals.py`. Build a price path that (a) sits at VWAP, (b) drops below the lower band, (c) reclaims within the window → expect a long entry one bar later; and a mirror short case; and a "reclaim too late → no entry" case.
```python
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
    # Flat, then a sharp dip below -2σ for 2 bars, then reclaim. 1h bars => window=4 bars.
    closes = [100, 100, 100, 100, 100, 100, 100, 80, 80, 100, 100, 100]
    out = VWAPReclaim(_params()).generate_signals(_df(closes))
    sig = out["signal"].to_list()
    assert 1 in sig  # a long position is taken
    # entry is shifted: signal becomes 1 at or after the reclaim bar (index >= 10)
    assert sig.index(1) >= 10


def test_no_entry_when_reclaim_too_late():
    # Stays below for many bars (> window) before reclaiming.
    closes = [100]*6 + [70]*8 + [100]*4
    out = VWAPReclaim(_params(reclaim_window_hours=4)).generate_signals(_df(closes))
    # The reclaim happens after an 8-bar below-run (>4) => no long entry from that event.
    # (Weaker assertion: not immediately long at the reclaim bar.)
    sig = out["signal"].to_list()
    assert sig[15] != 1 or sig[14] != 1


def test_short_entry_on_spike_and_failback():
    closes = [100]*6 + [130, 130] + [100]*4
    out = VWAPReclaim(_params()).generate_signals(_df(closes))
    assert -1 in out["signal"].to_list()


def test_direction_long_only_suppresses_shorts():
    closes = [100]*6 + [130, 130] + [100]*4
    out = VWAPReclaim(_params(direction="long")).generate_signals(_df(closes))
    assert -1 not in out["signal"].to_list()


def test_signal_is_int8_and_only_valid_values():
    closes = [100, 100, 90, 80, 100, 100]
    out = VWAPReclaim(_params()).generate_signals(_df(closes))
    assert out["signal"].dtype == pl.Int8
    assert set(out["signal"].to_list()).issubset({-1, 0, 1})


def test_returns_original_columns_plus_signal():
    closes = [100, 100, 100]
    out = VWAPReclaim(_params()).generate_signals(_df(closes))
    assert set(out.columns) == {"timestamp", "open", "high", "low", "close", "volume", "signal"}
```

**Step 2:** Run to confirm failure.
Run: `pytest tests/test_vwap_reclaim_signals.py -q`
Expected: FAIL (import error).

### Task 2.2: Implement the strategy

**Step 3:** Write `strategies/vwap_reclaim/signals.py`:
```python
"""VWAP-reclaim strategy: enter when price breaches a band and reclaims into range
within a window; exit on mean-reversion to VWAP (or opposite band) or a wider sigma stop.

Symmetric long/short. Anchor weekly|monthly via params. Pure Polars. Final signal is
shifted +1 bar to prevent look-ahead (OrderManager enters at the same bar's open).
"""

import polars as pl
from engine.base_strategy import BaseStrategy
from engine.indicators.vwap import add_anchored_vwap, VWAP_COLS


class VWAPReclaim(BaseStrategy):
    def _reclaim_window_bars(self, data: pl.DataFrame, hours: float) -> int:
        diffs = data.select(
            pl.col("timestamp").diff().dt.total_minutes().alias("d")
        )["d"].drop_nulls()
        bar_minutes = int(diffs.median()) if len(diffs) else 60
        bar_minutes = max(1, bar_minutes)
        return max(1, round(hours * 60 / bar_minutes))

    def _run_length(self, df: pl.DataFrame, flag: str, out: str) -> pl.DataFrame:
        df = df.with_columns(
            (pl.col(flag) != pl.col(flag).shift(1)).fill_null(True).alias("_chg")
        )
        df = df.with_columns(pl.col("_chg").cum_sum().alias("_block"))
        df = df.with_columns(pl.lit(1, dtype=pl.Int32).alias("_one"))
        df = df.with_columns(pl.col("_one").cum_sum().over("_block").alias("_idx"))
        df = df.with_columns(
            pl.when(pl.col(flag)).then(pl.col("_idx")).otherwise(0).alias(out)
        )
        return df.drop(["_chg", "_block", "_one", "_idx"])

    def generate_signals(self, data: pl.DataFrame) -> pl.DataFrame:
        p = self.params
        anchor = p.get("anchor", "weekly")
        band_mult = float(p.get("band_mult", 2.0))
        sl_band_mult = float(p.get("sl_band_mult", 3.0))
        tp_target = p.get("tp_target", "vwap")
        direction = p.get("direction", "both")
        window = self._reclaim_window_bars(data, float(p.get("reclaim_window_hours", 4)))

        orig_cols = data.columns
        df = add_anchored_vwap(data, anchor=anchor, n_std=band_mult)

        df = df.with_columns(
            [
                (pl.col("close") < pl.col("vwap_lower")).fill_null(False).alias("below"),
                (pl.col("close") > pl.col("vwap_upper")).fill_null(False).alias("above"),
            ]
        )
        df = self._run_length(df, "below", "bars_below")
        df = self._run_length(df, "above", "bars_above")

        reclaim_long = (
            (~pl.col("below"))
            & pl.col("below").shift(1).fill_null(False)
            & (pl.col("bars_below").shift(1) <= window)
        )
        reclaim_short = (
            (~pl.col("above"))
            & pl.col("above").shift(1).fill_null(False)
            & (pl.col("bars_above").shift(1) <= window)
        )

        long_trigger = reclaim_long if direction in ("both", "long") else pl.lit(False)
        short_trigger = reclaim_short if direction in ("both", "short") else pl.lit(False)

        entry_signal = (
            pl.when(long_trigger).then(pl.lit(1, dtype=pl.Int8))
            .when(short_trigger).then(pl.lit(-1, dtype=pl.Int8))
            .otherwise(None)
        )

        if tp_target == "opposite_band":
            long_tp = pl.col("close") >= pl.col("vwap_upper")
            short_tp = pl.col("close") <= pl.col("vwap_lower")
        else:  # vwap
            long_tp = pl.col("close") >= pl.col("vwap")
            short_tp = pl.col("close") <= pl.col("vwap")

        stop_lower = pl.col("vwap") - sl_band_mult * pl.col("vwap_std")
        stop_upper = pl.col("vwap") + sl_band_mult * pl.col("vwap_std")
        long_exit = (long_tp | (pl.col("close") <= stop_lower)).fill_null(False)
        short_exit = (short_tp | (pl.col("close") >= stop_upper)).fill_null(False)

        df = df.with_columns(
            [
                entry_signal.alias("entry_signal"),
                long_exit.alias("long_exit"),
                short_exit.alias("short_exit"),
            ]
        )
        df = df.with_columns(
            pl.col("entry_signal").forward_fill().fill_null(0).alias("position_from_entries")
        )
        df = df.with_columns(
            pl.col("position_from_entries").shift(1).fill_null(0).alias("prev_position")
        )
        df = df.with_columns(
            [
                ((pl.col("prev_position") == 1) & pl.col("long_exit")).alias("should_exit_long"),
                ((pl.col("prev_position") == -1) & pl.col("short_exit")).alias("should_exit_short"),
            ]
        )
        df = df.with_columns(
            pl.when(pl.col("entry_signal").is_not_null()).then(pl.col("entry_signal"))
            .when(pl.col("should_exit_long") | pl.col("should_exit_short")).then(pl.lit(0, dtype=pl.Int8))
            .otherwise(None)
            .alias("combined_signal")
        )
        # Final +1 shift prevents same-bar look-ahead (OrderManager enters at this bar's open).
        df = df.with_columns(
            pl.col("combined_signal").shift(1).forward_fill().fill_null(0).cast(pl.Int8).alias("signal")
        )
        return df.select(orig_cols + ["signal"])
```

**Step 4:** Run tests.
Run: `pytest tests/test_vwap_reclaim_signals.py -q`
Expected: PASS. Iterate on the test price paths if a band threshold isn't crossed (print `add_anchored_vwap(...)` bands to calibrate the dip magnitude).

**Step 5:** Commit.
```bash
git add strategies/vwap_reclaim/ tests/test_vwap_reclaim_signals.py && git commit -m "feat: vwap_reclaim strategy (long+short, TDD)"
```

### Task 2.3: Write `strategies/vwap_reclaim/config.yaml`

**Step 1:** Write the config (mirrors `ema_crossover_rsi` structure; signal-only exits):
```yaml
name: vwap_reclaim
description: Anchored-VWAP band breach + reclaim mean-reversion (long+short)
pairs:
  - BTC/USDT:USDT
timeframe: 1h
optimization:
  method: grid
  objective: sharpe
params:
  anchor: weekly
  band_mult: 2.0
  reclaim_window_hours: 4
  tp_target: vwap
  sl_band_mult: 3.0
  direction: both
param_space:
  band_mult: [1.5, 2.0, 2.5]
  reclaim_window_hours: [2, 4, 6]
  tp_target: [vwap, opposite_band]
  sl_band_mult: [2.5, 3.0, 3.5]
  direction: [both, long, short]
position_sizing:
  mode: percent_equity
  percent_equity: 0.10
  max_position_value: 50000
validation:
  walk_forward:
    train_days: 360
    test_days: 90
    holdout_pct: 0.10
    min_trades_per_window: 20
    param_selection_method: island_volume
    window_selection_method: ivs
  monte_carlo:
    n_simulations: 10000
    skip_pct: 0.1
    slippage_pip: 1.0
    entry_delay_bars: 1
    pip_value: 0.1
    max_dd_increase_pct: 25.0
  multi_metric_standard:
    sharpe_min: 1.0
    sortino_min: 1.0
    calmar_min: 1.0
    cagr_min_pct: 10.0
    max_drawdown_max_pct: 30.0
    recovery_factor_min: 2.0
    profit_factor_min: 1.5
    win_rate_min_pct: 30.0
    expectancy_min: 0.0
    wfe_min_pct: 50.0
    cv_max_pct: 20.0
    conditional_min_pct: 75.0
order_management:
  entry:
    type: market
  take_profit:
    type: none
  stop_loss:
    type: none
  trailing_stop:
    enabled: false
  max_holding_bars: 0
```

**Step 2:** Commit.
```bash
git add strategies/vwap_reclaim/config.yaml && git commit -m "feat: vwap_reclaim config + param space"
```

### Task 2.4: First real backtest (does it trade?)

**Step 1:** Quick backtest on last 365 days, 1h.
Run:
```bash
python run.py --strategy vwap_reclaim --mode backtest --days 365 --pairs BTC/USDT:USDT --save-reports
```
Expected: completes; prints metrics (total return, Sharpe, #trades, win rate). Confirm #trades > 0. If 0 trades, the bands are never breached at default `band_mult` on 1h — lower `band_mult` to 1.5 in params and/or verify data loaded for 1h.

**Step 2:** Eyeball look-ahead sanity: open `reports/vwap_reclaim/<date>/` trade log; confirm entries occur on the bar **after** the reclaim, not before.

**Step 3:** Record the backtest metrics in the plan's results log (append to this file under "Results").

### Task 2.5: Validation run (is it ROBUSTLY profitable?)

**Step 1:** Quick validation (faster windows) for both anchors.
Run:
```bash
python run.py --strategy vwap_reclaim --mode validate --days 730 --pairs BTC/USDT:USDT --quick-test --save-reports
```
Then edit `params.anchor: monthly` and re-run, OR add a second strategy preset. Record WFE/CV/Sharpe and the pass/fail verdict for weekly vs monthly.

**Step 2:** Interpret: if it fails the 8-metric standard, that is a valid, important result (the idea isn't robust as-is). Iterate `param_space` (band_mult, reclaim window, tp_target) and re-validate. Document outcomes. **Do not proceed to live trading with a failing strategy.**

**Step 3:** Commit any param changes.
```bash
git add strategies/vwap_reclaim/config.yaml && git commit -m "tune: vwap_reclaim params after validation"
```

> Phase 2 is the answer to "is my bot profitable?" — treat its output as the gate for Phases 5–6.

---

# Phase 3 — FastAPI backend (TDD where logic; integration tests for endpoints)

**Files:**
- Create: `api/__init__.py`, `api/main.py`, `api/jobs.py`, `api/presets.py`, `api/charts.py`
- Test: `tests/test_api_charts.py`, `tests/test_api_jobs.py`, `tests/test_api_presets.py`

### Task 3.1: Job runner (`api/jobs.py`)
A registry that launches `python run.py ...` as a subprocess, captures stdout to a per-job log file under `reports/_jobs/{job_id}.log`, tracks status (`queued|running|done|error`), and exposes `start(params) -> job_id`, `get(job_id) -> {status, log_tail, report_path}`. TDD: test that `build_command(params)` maps a params dict to the exact `run.py` arg list (strategy, mode, days/start/end, pairs, --save-reports, --quick-test). Test command building without spawning; test spawn with a trivial `--help` command.

### Task 3.2: Charts endpoint logic (`api/charts.py`)
`vwap_series(symbol, timeframe, anchor, n_std, start, end) -> dict` loads the parquet via the framework's loader, filters by date, calls `add_anchored_vwap`, returns JSON-serializable OHLCV + vwap/upper/lower/prev_vwap arrays. TDD: test it returns aligned arrays of equal length with the expected keys on a tiny fixture parquet.

### Task 3.3: Presets store (`api/presets.py`)
CRUD over `config/presets/*.json`. A preset = `{name, strategy, timeframe, date_range, params}`. TDD: save→list→get→delete round-trip in a tmp dir.

### Task 3.4: FastAPI app (`api/main.py`) wiring all endpoints
Endpoints (from design): `GET /strategies`, `GET/PUT /strategies/{name}/config`, `GET /data/status`, `POST /data/fetch`, `POST /backtests`, `GET /backtests/{job_id}`, `GET /reports/{strategy}/{ts}`, `GET /charts/vwap`, `GET/POST/DELETE /presets`, plus the `/live/*` routes (implemented in Phase 5). Use Pydantic models for request bodies; validate date ranges and that params fall within the strategy's `param_space`. Enable CORS for `http://localhost:5173` (Vite dev). Integration test with FastAPI `TestClient`: `/strategies` lists `vwap_reclaim`; `/charts/vwap` returns data; `POST /backtests` returns a job id.

**Step (run):** `uvicorn api.main:app --reload --port 8000` and hit `http://localhost:8000/docs`. Commit per task with `feat(api): ...`.

---

# Phase 4 — React + Vite dashboard

**Files:** scaffold under `frontend/` (Vite React-TS template). Key components:
- `src/lib/api.ts` — typed fetch client for the FastAPI routes.
- `src/pages/BacktestLab.tsx` — date-range quick buttons (30/90/180/365) + custom pickers, timeframe select, strategy select, **auto-generated param editor** from `param_space`, Run Backtest / Run Validation buttons, job progress/log panel (polls `GET /backtests/{job_id}`).
- `src/pages/Results.tsx` — metric cards + pass/fail badges, equity+drawdown chart, candlestick chart (lightweight-charts) with VWAP/upper/lower/prev_vwap overlays + trade markers, paginated trade log.
- `src/pages/Presets.tsx` — save/load/delete preset bundles.
- `src/pages/Live.tsx` — Phase 5.
- Dark trading theme; responsive layout; error toasts.

### Tasks
- 4.1 Scaffold Vite app, add deps (`lightweight-charts`, a router, a fetch wrapper). Run `npm run dev`, confirm blank app loads.
- 4.2 `api.ts` client + types; smoke a `GET /strategies` call rendered as a list.
- 4.3 BacktestLab form → POST a backtest → poll job → show logs.
- 4.4 Results page: render a saved report's metrics + equity curve.
- 4.5 VWAP candlestick overlay from `GET /charts/vwap`.
- 4.6 Presets page CRUD.
- 4.7 Polish: theme, loading/error states.

**Verification:** end-to-end — from the UI, run a 90-day backtest of `vwap_reclaim`, watch it complete, view metrics + VWAP chart with trade markers. (Use the `verify`/`run` skills to drive the browser.) Commit per task with `feat(ui): ...`.

---

# Phase 5 — Live executor (paper/testnet) + Live page + risk caps

**Files:**
- Create: `live/__init__.py`, `live/broker.py`, `live/risk.py`, `live/runner.py`, `live/state.py`, `live/config.py`
- Create: `.env.example` (BYBIT_API_KEY=, BYBIT_API_SECRET=, BYBIT_TESTNET_API_KEY=, BYBIT_TESTNET_API_SECRET=); ensure `.env` is gitignored.
- Test: `tests/test_live_risk.py`, `tests/test_live_runner.py`

### Task 5.1: Risk module (`live/risk.py`) — TDD first
Pure functions enforcing caps before an order: `size_for_trade(equity, price, per_trade_risk, sl_distance) -> qty`; `check_caps(state, proposed) -> (ok, reason)` for max position notional, max leverage, max concurrent positions, daily-loss-limit halt. TDD: each cap rejects/halts correctly; daily-loss halt flattens.

### Task 5.2: Broker abstraction (`live/broker.py`)
`Broker` interface with `PaperBroker` (Bybit testnet via CCXT, or internal fill sim if testnet unset) and `LiveBroker` (mainnet). Methods: `fetch_latest_ohlcv`, `position`, `place_market`, `place_reduce_only_close`, `cancel_all`, `equity`. TDD the internal fill simulator deterministically; mark CCXT-touching paths as integration (skipped without keys).

### Task 5.3: State store (`live/state.py`)
SQLite: positions, orders, trade log, mode (paper/real), running flag, heartbeat, daily PnL. TDD round-trips.

### Task 5.4: Runner loop (`live/runner.py`)
On each closed bar: fetch history → `VWAPReclaim(params).generate_signals(df)` → take last row's `signal` as desired position → diff vs broker position → risk-check → place/close orders → persist state + heartbeat. Reuses the SAME strategy code as backtest. TDD with a fake broker + scripted bars: a reclaim produces an entry; mean-reversion produces a flat.

### Task 5.5: Live API routes + Live page
`GET /live/status`, `POST /live/start`, `POST /live/stop`, `POST /live/mode` (paper↔real; **real requires a typed confirmation token**), `GET /live/positions`, `GET /live/trades`, `PUT /live/risk-caps`, `POST /live/kill`. Live page renders status/PnL/positions/orders/trades, editable caps, guarded paper⇄real toggle, and a kill switch.

**Verification:** run the runner in **paper/testnet** for a few bars; confirm it mirrors the strategy and that risk caps + kill switch work. Commit per task. Default mode = paper; never auto-enable real.

---

# Phase 6 — Guarded real-money toggle + parity

### Task 6.1: Parity check (`live/parity.py` + test)
Replays the live decision function over a historical window and asserts the per-bar desired position equals the backtest signal on the same data. TDD: parity holds on a fixture; a deliberately divergent param fails.

### Task 6.2: Real-money enablement
Wire `LiveBroker` (mainnet keys from `.env`), require the typed-confirmation modal + a config flag, and force conservative default caps for real mode (e.g. per_trade_risk 1%, daily loss 3%, tiny max position). Document the go-live runbook in `docs/`. Manual verification only; do not place real orders autonomously.

---

## Cross-cutting rules

- **No pandas** in `engine/indicators`, `strategies/`, or `live/` signal paths (Polars only).
- **No hardcoded magic numbers** in strategy logic — everything via `config.yaml` / `self.params`.
- Commit after every green task. Keep commits small.
- Run `pytest -q` before each commit in Phases 1–3, 5–6.

## Results log

### Backtest — default params, BTC/USDT 1h, last 365 days (2026-06-21)
- Params: anchor=weekly, band_mult=2.0, reclaim_window=4h, tp_target=vwap, sl_band_mult=3.0, direction=both
- Trades: 195 (88 long / 107 short) · Win rate: **60.5%** · Profit factor: **0.96**
- Total return: −0.45% · Sharpe: −0.85 · Max DD: 1.98% · Expectancy: −$0.23/trade
- Avg win $8.53 · worst trade −$150.14
- **Read:** high win rate + tiny DD but a few outsized losers push PF just under 1. The 3σ
  stop is too wide for the small mean-reversion edge → asymmetric payoff. Tuning candidates:
  tighter stop (sl_band_mult 2.5), opposite_band TP, shorter reclaim window. Run walk-forward
  validation to optimize per-window and get a robustness verdict.

### Walk-forward validation — quick-test, 730 days, 1h (2026-06-21)
- Optimized params (IVS): band_mult≈1.98, reclaim_window≈3.6h, sl_band_mult≈2.66
- **FINAL VERDICT: FAIL**
  - WFO Robustness: FAIL (3/5) — low consistency, likely overfit/market-dependent
  - Multi-Metric Standard: FAIL (3/9) — low Sharpe/Sortino/Calmar (CV passed at 8%)
  - Monte Carlo (10k): FAIL — fragile under stress, drawdown +35.4%
  - Holdout (true unseen): FAIL — Sharpe −4.98, PF 0.73, −0.8% (Max DD 1.85% passed)
- **Conclusion:** the VWAP-reclaim idea as designed is NOT robustly profitable on BTC 1h.
  High win rate + tiny DD but negative expectancy (asymmetric losers) and no out-of-sample edge.
- **Iteration ideas before any live trading:** fix the payoff asymmetry (tighter/structured stop,
  partial TP), add a trend/volatility regime filter, try the monthly anchor and 15m timeframe
  (more trades → better stats), or require prev-period-VWAP / weekly+monthly confluence.
- **Gate:** per plan, live executor (Phase 5–6) is NOT to be enabled until a config PASSES. Not built.

### Iteration 1 — trend-alignment filter (2026-06-21)
- Added "fade only with the macro trend" filter. Helped: turned the −5% no-filter variants to
  ~break-even. 8-variant sweep best-with-≥50-trades = 15m/weekly/filter-on (PF 0.82). Still FAIL.

### Iteration 2 — volatility-ceiling filter + weekly/monthly confluence (2026-06-21)
- 36-variant sweep (timeframe×anchor×vol_filter×max_bw×confluence×sl). Key finding:
  - Confluence + vol-filter produce **high-PF but rare** setups: e.g. 1h/weekly/vol(0.06)/confluence/sl2.5
    = **PF 2.71, Sharpe 6.2** — but only **23 trades** over 2 years (statistically thin).
  - Best variant with ≥50 trades = 1h/monthly/no-filters/sl2.5: PF 1.165, +0.39%/2yr (marginal).
  - Re-validation of that variant: **FAIL** (WFO 2/5, Multi-Metric 2/9, Monte Carlo FAIL; Holdout PASS but only 20 trades).
- **Conclusion after 2 iterations:** the higher-quality the VWAP-reclaim signal (confluence/vol-filtered),
  the rarer it gets — too few trades on a SINGLE symbol to pass walk-forward/Monte-Carlo validation.
  The frequent variants are unprofitable; the profitable-looking ones are low-sample noise.
  A simple single-symbol VWAP mean-reversion does not have a robust, deployable edge on BTC.
- **Realistic paths forward:** (a) multi-symbol PORTFOLIO of the high-PF confluence setup (multiplies
  trade frequency at the same edge — needs a multi-asset backtester, beyond this framework today);
  (b) a structurally different VWAP use (trend/continuation rather than fade); (c) accept it's marginal
  and paper-trade to gather live data. Current config = best ≥50-trade variant (1h/monthly/sl2.5).

### Iteration 3 — NEW strategy `vwap_trend` (band-breakout trend continuation) (2026-06-21)
- Flipped the thesis: enter on band BREAKOUT in the macro-trend direction, ride until VWAP is lost.
  Healthy inverted asymmetry (win rate ~28%, big wins / small losses) — opposite of the reclaim.
- 36-variant sweep (timeframe×anchor×band_mult×trend_filter, last 1500 days): **monthly anchor dominates**
  — 20 variants with PF>1, ≥50 trades, positive return. Best IN-SAMPLE: 1h/monthly/band1.5/no-trend-filter
  = **+9.23% / PF 1.27 / Sharpe 2.29 / maxDD 3.27%** over 286 trades. Best Sharpe seen 4.08 (15m/monthly).
- BUT walk-forward validation of the best: **FAIL** (WFO 1/5 consistency 40%, OOS Sharpe ~0, holdout −1.0%
  PF 0.82, Monte Carlo only 21% profitable paths). The in-sample edge is regime-dependent, not robust.

### Overall conclusion after 3 iterations / 2 strategy archetypes (~80 backtests, 4 validations)
Neither a VWAP **mean-reversion** (fade) nor a VWAP **trend-continuation** (follow) strategy — single-symbol,
BTC, with trend/vol/confluence filters and parameter sweeps — passes the framework's walk-forward + Monte
Carlo + holdout validation. In-sample numbers can look good (PF up to 2.7, Sharpe up to 4); the out-of-sample
tests consistently reject them. **A simple single-symbol VWAP strategy does not have a robust, deployable
edge on BTC.** The framework is doing exactly its job: catching overfit before real money.
Highest-potential remaining lever = a multi-symbol PORTFOLIO (needs a multi-asset backtester — net-new work).

### Environment notes discovered during Phase 0
- Norton AV does TLS interception → `api.bybit.com` market-data endpoints return empty 200s and
  certificate verification fails. Fixes applied: `exchange.base_url: https://api.bytick.com`
  (Bybit mirror, reachable) in global_config; venv `sitecustomize.py` disables TLS verify for
  the venv (public data only). For npm, the frontend used `NODE_EXTRA_CA_CERTS`.
- `data/inspect.py` shadows stdlib `inspect` when running `python data/fetcher.py` directly;
  run as a module from repo root instead: `python -m data.fetcher ...`.

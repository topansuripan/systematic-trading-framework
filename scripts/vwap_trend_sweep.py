"""VWAP-Trend variant sweep.

Evaluates the vwap_trend (band-breakout trend CONTINUATION) strategy across a
36-cell variant matrix over the last 1500 days (to span bull/bear/chop regimes),
and prints TWO ranked tables: one sorted by total_return_pct desc (then
profit_factor desc), and one sorted by profit_factor desc (then total_return_pct).

Matrix (direction=both, ema_period=200, trend_slope_lookback=50 fixed):
  - timeframe  in {15m, 1h, 4h}
  - anchor     in {weekly, monthly}
  - band_mult  in {1.0, 1.5, 2.0}
  - use_trend_filter in {0, 1}
=> 3 x 2 x 3 x 2 = 36 backtests.

Mirrors run.py's run_backtest_mode / scripts/vwap_sweep.py: loads data via
data.storage.load_ohlcv (sorts asc, Datetime timestamps), builds the config the SAME
way (_merge_configs over global + strategy YAML, with position_sizing +
order_management + backtest fees), runs engine.backtester.run_backtest, and computes
metrics via engine.metrics. Polars only. Continues past any erroring / 0-trade variant.
"""

import sys
from datetime import timedelta
from pathlib import Path

import polars as pl
import yaml

# Make project root importable when run as a script.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from data.storage import load_ohlcv
from engine.backtester import run_backtest
from engine.metrics import (
    calculate_sharpe,
    calculate_max_drawdown,
    calculate_win_rate,
    calculate_profit_factor,
)
from strategies.vwap_trend.signals import VWAPTrend

GLOBAL_CONFIG_PATH = PROJECT_ROOT / "config" / "global_config.yaml"
STRATEGY_CONFIG_PATH = PROJECT_ROOT / "strategies" / "vwap_trend" / "config.yaml"
STORAGE_PATH = str(PROJECT_ROOT / "data" / "raw")

PAIR = "BTC/USDT:USDT"
LOOKBACK_DAYS = 1500

# Fixed across the whole matrix.
DIRECTION = "both"
EMA_PERIOD = 200
TREND_SLOPE_LOOKBACK = 50

# Swept dimensions.
TIMEFRAMES = ["15m", "1h", "4h"]
ANCHORS = ["weekly", "monthly"]
BAND_MULTS = [1.0, 1.5, 2.0]
TREND_FILTERS = [0, 1]


def _merge_configs(strategy_config: dict, global_config: dict) -> dict:
    """Replicate run.py._merge_configs (flatten backtest + position_sizing, keep
    order_management / validation nested, attach params + timeframe)."""
    merged: dict = {}

    if "backtest" in global_config:
        merged.update(global_config["backtest"])
    if "position_sizing" in global_config:
        merged.update(global_config["position_sizing"])
    if "validation" in global_config:
        merged["validation"] = global_config["validation"].copy()
    if "order_management" in global_config:
        merged["order_management"] = global_config["order_management"].copy()

    if "position_sizing" in strategy_config:
        merged.update(strategy_config["position_sizing"])

    if "validation" in strategy_config:
        merged.setdefault("validation", {})
        for section, values in strategy_config["validation"].items():
            if section in merged["validation"] and isinstance(values, dict):
                merged["validation"][section].update(values)
            else:
                merged["validation"][section] = values

    if "order_management" in strategy_config:
        merged.setdefault("order_management", {})
        merged["order_management"].update(strategy_config["order_management"])

    merged["params"] = strategy_config.get("params", {})
    merged["param_space"] = strategy_config.get("param_space", {})
    merged["timeframe"] = strategy_config.get("timeframe", "1h")
    return merged


def _filter_last_days(df: pl.DataFrame, days: int) -> pl.DataFrame:
    latest_ts = df["timestamp"].max()
    if latest_ts is None:
        return df
    cutoff = latest_ts - timedelta(days=days)
    return df.filter(pl.col("timestamp") >= cutoff)


def _load_data(timeframe: str) -> pl.DataFrame:
    """Load like run.py: load_ohlcv (sorts asc, Datetime timestamps), add symbol col,
    filter to last LOOKBACK_DAYS."""
    df = load_ohlcv(PAIR, timeframe, STORAGE_PATH)
    df = df.with_columns(pl.lit(PAIR).alias("symbol"))
    df = _filter_last_days(df, LOOKBACK_DAYS)
    if df["timestamp"].dtype != pl.Datetime:
        df = df.with_columns(pl.col("timestamp").cast(pl.Datetime))
    return df


def evaluate_variant(
    timeframe: str,
    anchor: str,
    band_mult: float,
    use_trend_filter: int,
    global_config: dict,
    base_strategy_config: dict,
    data_cache: dict,
) -> dict:
    record = {
        "timeframe": timeframe,
        "anchor": anchor,
        "band_mult": band_mult,
        "use_trend_filter": use_trend_filter,
        "total_trades": 0,
        "win_rate": float("nan"),
        "profit_factor": float("nan"),
        "sharpe_ratio": float("nan"),
        "total_return_pct": float("nan"),
        "max_drawdown": float("nan"),
        "status": "ok",
    }

    try:
        if timeframe not in data_cache:
            data_cache[timeframe] = _load_data(timeframe)
        data = data_cache[timeframe]

        strat_cfg = {
            **base_strategy_config,
            "timeframe": timeframe,
        }
        params = dict(base_strategy_config.get("params", {}))
        params["anchor"] = anchor
        params["band_mult"] = band_mult
        params["direction"] = DIRECTION
        params["use_trend_filter"] = use_trend_filter
        params["ema_period"] = EMA_PERIOD
        params["trend_slope_lookback"] = TREND_SLOPE_LOOKBACK
        strat_cfg["params"] = params

        merged = _merge_configs(strat_cfg, global_config)

        signals = VWAPTrend(merged["params"]).generate_signals(data)
        trade_log, equity_curve = run_backtest(signals, merged, show_progress=False)

        record["total_trades"] = int(trade_log.height)
        if trade_log.height == 0 or equity_curve.height == 0:
            record["status"] = "no_trades"
            return record

        record["win_rate"] = calculate_win_rate(trade_log)
        record["profit_factor"] = calculate_profit_factor(trade_log)
        record["sharpe_ratio"] = calculate_sharpe(equity_curve)
        max_dd, _ = calculate_max_drawdown(equity_curve)
        record["max_drawdown"] = max_dd * 100.0  # percent

        initial_capital = merged.get("initial_capital", 10000)
        final_equity = equity_curve["equity"][-1]
        record["total_return_pct"] = (
            (final_equity - initial_capital) / initial_capital
        ) * 100.0
    except Exception as exc:  # noqa: BLE001 - record and continue per task rules
        record["status"] = f"error: {type(exc).__name__}: {exc}"

    return record


def _num(value, neg_inf_for_nan=True):
    """Coerce to float, mapping None/NaN to -inf (so they sink in desc sorts)."""
    if value is None:
        return float("-inf") if neg_inf_for_nan else float("nan")
    if isinstance(value, float) and value != value:  # NaN
        return float("-inf") if neg_inf_for_nan else float("nan")
    return float(value)


def _sort_by_return(rec: dict):
    """Sort by total_return_pct desc, then profit_factor desc."""
    return (-_num(rec["total_return_pct"]), -_num(rec["profit_factor"]))


def _sort_by_pf(rec: dict):
    """Sort by profit_factor desc, then total_return_pct desc."""
    return (-_num(rec["profit_factor"]), -_num(rec["total_return_pct"]))


def _fmt(value, fmt: str) -> str:
    if value is None:
        return "-"
    if isinstance(value, float) and value != value:  # NaN
        return "n/a"
    return format(value, fmt)


def _print_table(results, title, sort_key, top=None):
    rows = sorted(results, key=sort_key)
    if top is not None:
        rows = rows[:top]

    header = (
        f"{'tf':>4} {'anchor':>8} {'band':>5} {'tfilt':>5} "
        f"{'trades':>7} {'win%':>6} {'PF':>7} {'Sharpe':>8} "
        f"{'return%':>10} {'maxDD%':>8}  status"
    )
    line = "=" * len(header)
    print("\n" + line)
    print(title)
    print(line)
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f"{r['timeframe']:>4} {r['anchor']:>8} "
            f"{_fmt(r['band_mult'], '.1f'):>5} {r['use_trend_filter']:>5} "
            f"{r['total_trades']:>7} "
            f"{_fmt(r['win_rate'], '.1f'):>6} "
            f"{_fmt(r['profit_factor'], '.3f'):>7} "
            f"{_fmt(r['sharpe_ratio'], '.3f'):>8} "
            f"{_fmt(r['total_return_pct'], '.2f'):>10} "
            f"{_fmt(r['max_drawdown'], '.2f'):>8}  "
            f"{r['status']}"
        )
    print(line)


def main() -> None:
    with open(GLOBAL_CONFIG_PATH, "r") as f:
        global_config = yaml.safe_load(f)
    with open(STRATEGY_CONFIG_PATH, "r") as f:
        base_strategy_config = yaml.safe_load(f)

    data_cache: dict = {}
    results = []
    for timeframe in TIMEFRAMES:
        for anchor in ANCHORS:
            for band_mult in BAND_MULTS:
                for use_trend_filter in TREND_FILTERS:
                    print(
                        f"Evaluating tf={timeframe} anchor={anchor} "
                        f"band_mult={band_mult} trend_filter={use_trend_filter} ...",
                        flush=True,
                    )
                    rec = evaluate_variant(
                        timeframe,
                        anchor,
                        band_mult,
                        use_trend_filter,
                        global_config,
                        base_strategy_config,
                        data_cache,
                    )
                    if rec["status"] != "ok":
                        print(f"  -> {rec['status']} (trades={rec['total_trades']})")
                    results.append(rec)

    _print_table(
        results,
        "VWAP-TREND VARIANT SWEEP  (last 1500d, BTC/USDT:USDT, direction=both, "
        "ema=200, slope_lb=50)\nSorted by total_return_pct desc, then profit_factor desc",
        _sort_by_return,
    )
    _print_table(
        results,
        "VWAP-TREND VARIANT SWEEP  (last 1500d, BTC/USDT:USDT, direction=both, "
        "ema=200, slope_lb=50)\nSorted by profit_factor desc, then total_return_pct desc",
        _sort_by_pf,
    )

    # Best-variant selection: highest total_return_pct among variants with
    # total_trades >= 50 AND profit_factor > 1 (trend-following: prioritize total
    # return + PF>1). If none qualify, fall back to highest return with >=50 trades.
    ok = [r for r in results if r["status"] == "ok"]
    enough_trades = [r for r in ok if r["total_trades"] >= 50]
    qualified = [
        r
        for r in enough_trades
        if r["profit_factor"] == r["profit_factor"]  # not NaN
        and r["profit_factor"] > 1.0
        and r["total_return_pct"] == r["total_return_pct"]
        and r["total_return_pct"] > 0.0
    ]

    any_qualifies = len(qualified) > 0
    best_sharpe = max((_num(r["sharpe_ratio"]) for r in ok), default=float("-inf"))
    best_return = max((_num(r["total_return_pct"]) for r in ok), default=float("-inf"))

    print("\n" + "=" * 80)
    print("SELECTION")
    print("=" * 80)
    print(
        f"Variants with PF>1 AND >=50 trades AND positive return: "
        f"{'YES (' + str(len(qualified)) + ')' if any_qualifies else 'NO'}"
    )
    print(f"Best Sharpe seen (any ok variant):  {best_sharpe:.3f}")
    print(f"Best return% seen (any ok variant): {best_return:.2f}")

    if qualified:
        best = max(qualified, key=lambda r: r["total_return_pct"])
        basis = "highest total_return_pct among (>=50 trades AND PF>1 AND positive return)"
    elif enough_trades:
        best = max(enough_trades, key=lambda r: _num(r["total_return_pct"]))
        basis = (
            "FALLBACK: no variant met PF>1 + positive return with >=50 trades; "
            "picked highest total_return_pct among >=50-trade variants"
        )
    else:
        best = None
        basis = "NONE: no variant reached >=50 trades"

    if best is not None:
        print(f"\nBEST VARIANT ({basis}):")
        print(
            f"  tf={best['timeframe']} anchor={best['anchor']} "
            f"band_mult={best['band_mult']} trend_filter={best['use_trend_filter']}"
        )
        print(
            f"  trades={best['total_trades']} win%={_fmt(best['win_rate'], '.1f')} "
            f"PF={_fmt(best['profit_factor'], '.3f')} "
            f"Sharpe={_fmt(best['sharpe_ratio'], '.3f')} "
            f"return%={_fmt(best['total_return_pct'], '.2f')} "
            f"maxDD%={_fmt(best['max_drawdown'], '.2f')}"
        )
    else:
        print("\nNo variant reached >=50 trades; nothing to select.")
    print("=" * 80)


if __name__ == "__main__":
    main()

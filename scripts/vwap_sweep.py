"""VWAP-Reclaim variant sweep.

Evaluates an 8-variant matrix (timeframe x anchor x use_trend_filter, direction=both)
over the last 730 days and prints a ranked table (by profit_factor desc, then sharpe).

Mirrors run.py's run_backtest_mode: it loads data via data.storage.load_ohlcv, builds the
config dict the SAME way (_merge_configs over global + strategy YAML, with position_sizing
+ order_management + backtest fees), runs engine.backtester.run_backtest, and computes
metrics via engine.metrics. Polars only.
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
from strategies.vwap_reclaim.signals import VWAPReclaim

GLOBAL_CONFIG_PATH = PROJECT_ROOT / "config" / "global_config.yaml"
STRATEGY_CONFIG_PATH = PROJECT_ROOT / "strategies" / "vwap_reclaim" / "config.yaml"
STORAGE_PATH = str(PROJECT_ROOT / "data" / "raw")

PAIR = "BTC/USDT:USDT"
LOOKBACK_DAYS = 730

TIMEFRAMES = ["15m", "1h"]
ANCHORS = ["weekly", "monthly"]
TREND_FILTERS = [0, 1]
DIRECTION = "both"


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
    merged["timeframe"] = strategy_config.get("timeframe", "15m")
    return merged


def _filter_last_days(df: pl.DataFrame, days: int) -> pl.DataFrame:
    latest_ts = df["timestamp"].max()
    if latest_ts is None:
        return df
    cutoff = latest_ts - timedelta(days=days)
    return df.filter(pl.col("timestamp") >= cutoff)


def _load_data(timeframe: str) -> pl.DataFrame:
    """Load like run.py: load_ohlcv (sorts asc, Datetime timestamps), add symbol col,
    filter to last LOOKBACK_DAYS. timestamp already Datetime(us) so generate_signals'
    diff().dt.total_minutes() works directly."""
    df = load_ohlcv(PAIR, timeframe, STORAGE_PATH)
    df = df.with_columns(pl.lit(PAIR).alias("symbol"))
    df = _filter_last_days(df, LOOKBACK_DAYS)
    if df["timestamp"].dtype != pl.Datetime:
        df = df.with_columns(pl.col("timestamp").cast(pl.Datetime))
    return df


def evaluate_variant(
    timeframe: str,
    anchor: str,
    use_trend_filter: int,
    global_config: dict,
    base_strategy_config: dict,
    data_cache: dict,
) -> dict:
    record = {
        "timeframe": timeframe,
        "anchor": anchor,
        "trend_filter": use_trend_filter,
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

        # Build a per-variant strategy config (defaults from config.yaml, override
        # anchor / use_trend_filter / direction; keep all other params at defaults).
        strat_cfg = {
            **base_strategy_config,
            "timeframe": timeframe,
        }
        params = dict(base_strategy_config.get("params", {}))
        params["anchor"] = anchor
        params["use_trend_filter"] = use_trend_filter
        params["direction"] = DIRECTION
        strat_cfg["params"] = params

        merged = _merge_configs(strat_cfg, global_config)

        signals = VWAPReclaim(merged["params"]).generate_signals(data)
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


def _sort_key(rec: dict):
    """Sort by profit_factor desc, then sharpe desc. NaN/missing sink to the bottom."""
    pf = rec["profit_factor"]
    sh = rec["sharpe_ratio"]
    pf = pf if pf == pf else float("-inf")  # NaN check
    sh = sh if sh == sh else float("-inf")
    return (-pf, -sh)


def _fmt(value: float, fmt: str) -> str:
    if value != value:  # NaN
        return "n/a"
    return format(value, fmt)


def main() -> None:
    with open(GLOBAL_CONFIG_PATH, "r") as f:
        global_config = yaml.safe_load(f)
    with open(STRATEGY_CONFIG_PATH, "r") as f:
        base_strategy_config = yaml.safe_load(f)

    data_cache: dict = {}
    results = []
    for timeframe in TIMEFRAMES:
        for anchor in ANCHORS:
            for trend_filter in TREND_FILTERS:
                print(
                    f"Evaluating tf={timeframe} anchor={anchor} "
                    f"trend_filter={trend_filter} ...",
                    flush=True,
                )
                rec = evaluate_variant(
                    timeframe,
                    anchor,
                    trend_filter,
                    global_config,
                    base_strategy_config,
                    data_cache,
                )
                if rec["status"] != "ok":
                    print(f"  -> {rec['status']} (trades={rec['total_trades']})")
                results.append(rec)

    results.sort(key=_sort_key)

    header = (
        f"{'timeframe':<10} {'anchor':<8} {'trend':<6} {'trades':>7} "
        f"{'win%':>7} {'PF':>7} {'Sharpe':>8} {'return%':>9} {'maxDD%':>8}  status"
    )
    line = "=" * len(header)
    print("\n" + line)
    print("VWAP-RECLAIM VARIANT SWEEP  (last 730d, BTC/USDT:USDT, direction=both)")
    print("Sorted by profit_factor desc, then sharpe desc")
    print(line)
    print(header)
    print("-" * len(header))
    for r in results:
        print(
            f"{r['timeframe']:<10} {r['anchor']:<8} {r['trend_filter']:<6} "
            f"{r['total_trades']:>7} "
            f"{_fmt(r['win_rate'], '.1f'):>7} "
            f"{_fmt(r['profit_factor'], '.3f'):>7} "
            f"{_fmt(r['sharpe_ratio'], '.3f'):>8} "
            f"{_fmt(r['total_return_pct'], '.2f'):>9} "
            f"{_fmt(r['max_drawdown'], '.2f'):>8}  "
            f"{r['status']}"
        )
    print(line)

    # Best variant pick: profit_factor desc, require total_trades >= 50.
    qualified = [
        r
        for r in results
        if r["status"] == "ok"
        and r["total_trades"] >= 50
        and r["profit_factor"] == r["profit_factor"]  # not NaN
    ]
    if qualified:
        best = max(
            qualified,
            key=lambda r: (
                r["profit_factor"],
                r["sharpe_ratio"] if r["sharpe_ratio"] == r["sharpe_ratio"] else float("-inf"),
            ),
        )
        print(
            f"\nBEST (>=50 trades, by PF): tf={best['timeframe']} "
            f"anchor={best['anchor']} trend_filter={best['trend_filter']} "
            f"| PF={best['profit_factor']:.3f} Sharpe={best['sharpe_ratio']:.3f} "
            f"trades={best['total_trades']} return%={best['total_return_pct']:.2f}"
        )
    else:
        print("\nNo variant has >=50 trades. Inspect table above for the closest candidates.")


if __name__ == "__main__":
    main()

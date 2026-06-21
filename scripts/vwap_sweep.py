"""VWAP-Reclaim variant sweep.

Evaluates an expanded variant matrix over the last 730 days and prints a ranked
table (by profit_factor desc, then sharpe desc).

Matrix (direction=both, use_trend_filter=1, band_mult=2.0, reclaim_window_hours=4,
tp_target=vwap):
  - base (timeframe, anchor) in {(15m, weekly), (1h, weekly), (1h, monthly)}
  - use_vol_filter in {0, 1}; when 1, max_band_width_pct in {0.03, 0.06}
    (when 0, a single run with vol filter off)
  - require_confluence in {0, 1}
  - sl_band_mult in {2.5, 3.0}
=> 3 bases x 3 (vol settings) x 2 (confluence) x 2 (sl) = 36 backtests.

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

# Fixed across the whole matrix.
DIRECTION = "both"
USE_TREND_FILTER = 1
BAND_MULT = 2.0
RECLAIM_WINDOW_HOURS = 4
TP_TARGET = "vwap"

# Swept dimensions.
BASES = [("15m", "weekly"), ("1h", "weekly"), ("1h", "monthly")]
# (use_vol_filter, max_band_width_pct). When the filter is off, max_bw is irrelevant.
VOL_SETTINGS = [(0, None), (1, 0.03), (1, 0.06)]
CONFLUENCE = [0, 1]
SL_BAND_MULTS = [2.5, 3.0]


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
    use_vol_filter: int,
    max_band_width_pct,
    require_confluence: int,
    sl_band_mult: float,
    global_config: dict,
    base_strategy_config: dict,
    data_cache: dict,
) -> dict:
    record = {
        "timeframe": timeframe,
        "anchor": anchor,
        "use_vol_filter": use_vol_filter,
        "max_band_width_pct": max_band_width_pct,
        "require_confluence": require_confluence,
        "sl_band_mult": sl_band_mult,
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

        # Build a per-variant strategy config (defaults from config.yaml, override the
        # swept dimensions; keep all other params at the fixed values).
        strat_cfg = {
            **base_strategy_config,
            "timeframe": timeframe,
        }
        params = dict(base_strategy_config.get("params", {}))
        params["anchor"] = anchor
        params["direction"] = DIRECTION
        params["use_trend_filter"] = USE_TREND_FILTER
        params["band_mult"] = BAND_MULT
        params["reclaim_window_hours"] = RECLAIM_WINDOW_HOURS
        params["tp_target"] = TP_TARGET
        params["use_vol_filter"] = use_vol_filter
        if use_vol_filter and max_band_width_pct is not None:
            params["max_band_width_pct"] = max_band_width_pct
        params["require_confluence"] = require_confluence
        params["sl_band_mult"] = sl_band_mult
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


def _fmt(value, fmt: str) -> str:
    if value is None:
        return "-"
    if isinstance(value, float) and value != value:  # NaN
        return "n/a"
    return format(value, fmt)


def main() -> None:
    with open(GLOBAL_CONFIG_PATH, "r") as f:
        global_config = yaml.safe_load(f)
    with open(STRATEGY_CONFIG_PATH, "r") as f:
        base_strategy_config = yaml.safe_load(f)

    data_cache: dict = {}
    results = []
    for timeframe, anchor in BASES:
        for use_vol_filter, max_bw in VOL_SETTINGS:
            for require_confluence in CONFLUENCE:
                for sl_band_mult in SL_BAND_MULTS:
                    print(
                        f"Evaluating tf={timeframe} anchor={anchor} "
                        f"vol={use_vol_filter} max_bw={max_bw} "
                        f"conf={require_confluence} sl={sl_band_mult} ...",
                        flush=True,
                    )
                    rec = evaluate_variant(
                        timeframe,
                        anchor,
                        use_vol_filter,
                        max_bw,
                        require_confluence,
                        sl_band_mult,
                        global_config,
                        base_strategy_config,
                        data_cache,
                    )
                    if rec["status"] != "ok":
                        print(f"  -> {rec['status']} (trades={rec['total_trades']})")
                    results.append(rec)

    results.sort(key=_sort_key)

    header = (
        f"{'base':<13} {'vol':>3} {'max_bw':>7} {'conf':>4} {'sl':>4} "
        f"{'trades':>7} {'win%':>6} {'PF':>7} {'Sharpe':>8} "
        f"{'return%':>9} {'maxDD%':>8}  status"
    )
    line = "=" * len(header)
    print("\n" + line)
    print("VWAP-RECLAIM EXPANDED VARIANT SWEEP  (last 730d, BTC/USDT:USDT, direction=both)")
    print("Fixed: use_trend_filter=1, band_mult=2.0, reclaim_window_hours=4, tp_target=vwap")
    print("Sorted by profit_factor desc, then sharpe desc")
    print(line)
    print(header)
    print("-" * len(header))
    for r in results:
        base = f"{r['timeframe']}/{r['anchor']}"
        print(
            f"{base:<13} {r['use_vol_filter']:>3} "
            f"{_fmt(r['max_band_width_pct'], '.2f'):>7} "
            f"{r['require_confluence']:>4} {r['sl_band_mult']:>4} "
            f"{r['total_trades']:>7} "
            f"{_fmt(r['win_rate'], '.1f'):>6} "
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
        any_pf_gt_1 = any(r["profit_factor"] > 1.0 for r in qualified)
        note = "" if best["profit_factor"] > 1.0 else "  (WARNING: PF<=1 — not profitable)"
        print(
            f"\nBEST (>=50 trades, by PF): tf={best['timeframe']} "
            f"anchor={best['anchor']} vol={best['use_vol_filter']} "
            f"max_bw={_fmt(best['max_band_width_pct'], '.2f')} "
            f"conf={best['require_confluence']} sl={best['sl_band_mult']} "
            f"| PF={best['profit_factor']:.3f} Sharpe={_fmt(best['sharpe_ratio'], '.3f')} "
            f"trades={best['total_trades']} return%={best['total_return_pct']:.2f}{note}"
        )
        print(
            f"Any qualifying variant (>=50 trades) with PF>1: "
            f"{'YES' if any_pf_gt_1 else 'NO'}"
        )
    else:
        print("\nNo variant has >=50 trades. Inspect table above for the closest candidates.")


if __name__ == "__main__":
    main()

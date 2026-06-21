"""VWAP-reclaim strategy: enter when price breaches a band and reclaims into range
within a window; exit on mean-reversion to VWAP (or opposite band) or a wider sigma stop.

Symmetric long/short. Anchor weekly|monthly via params. Pure Polars. The final signal is
shifted +1 bar to prevent look-ahead (the OrderManager enters at the same bar's open).
"""

import polars as pl
from engine.base_strategy import BaseStrategy
from engine.indicators.vwap import add_anchored_vwap


class VWAPReclaim(BaseStrategy):
    def _reclaim_window_bars(self, data: pl.DataFrame, hours: float) -> int:
        diffs = data.select(
            pl.col("timestamp").diff().dt.total_minutes().alias("d")
        )["d"].drop_nulls()
        bar_minutes = int(diffs.median()) if len(diffs) else 60
        bar_minutes = max(1, bar_minutes)
        return max(1, round(hours * 60 / bar_minutes))

    def _ema(self, period: int) -> pl.Expr:
        return pl.col("close").ewm_mean(alpha=2.0 / (period + 1), adjust=False)

    def _run_length(self, df: pl.DataFrame, flag: str, out: str) -> pl.DataFrame:
        """Add `out` = consecutive count of True in boolean column `flag` (0 where False)."""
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
        use_trend_filter = int(p.get("use_trend_filter", 1))
        ema_period = int(p.get("ema_period", 200))
        trend_slope_lookback = int(p.get("trend_slope_lookback", 50))
        use_vol_filter = int(p.get("use_vol_filter", 0))
        max_band_width_pct = float(p.get("max_band_width_pct", 0.05))
        require_confluence = int(p.get("require_confluence", 0))
        window = self._reclaim_window_bars(data, float(p.get("reclaim_window_hours", 4)))

        orig_cols = data.columns
        df = add_anchored_vwap(data, anchor=anchor, n_std=band_mult)

        # Confluence: confirm the band breach on the OTHER anchor too (weekly+monthly
        # must agree) — fewer, higher-conviction entries.
        if require_confluence:
            other = "monthly" if anchor == "weekly" else "weekly"
            df2 = add_anchored_vwap(data, anchor=other, n_std=band_mult)
            df = df.with_columns(
                [
                    df2["vwap_lower"].alias("_conf_lower"),
                    df2["vwap_upper"].alias("_conf_upper"),
                ]
            )
            conf_below = pl.col("close") < pl.col("_conf_lower")
            conf_above = pl.col("close") > pl.col("_conf_upper")
        else:
            conf_below = pl.lit(True)
            conf_above = pl.lit(True)

        # Volatility-ceiling filter: skip entries when the band half-width relative to
        # price is extreme (high-vol regimes) — that is where the σ-stop becomes a huge
        # dollar move and produces the fat-tail losers. Null width => not allowed.
        band_width = (band_mult * pl.col("vwap_std")) / pl.col("vwap")
        if use_vol_filter:
            vol_ok = (band_width <= max_band_width_pct).fill_null(False)
        else:
            vol_ok = pl.lit(True)

        # Trend-alignment filter: only fade extremes WITH the macro trend
        # (buy dips in an uptrend, sell rips in a downtrend). Avoids fading strong
        # trends, which is the source of the big losers. Null slope (insufficient
        # history) is treated as "allowed" so it never blocks on short data.
        ema = self._ema(ema_period)
        df = df.with_columns(ema.alias("_ema"))
        df = df.with_columns((pl.col("_ema") - pl.col("_ema").shift(trend_slope_lookback)).alias("_ema_slope"))
        if use_trend_filter:
            uptrend_ok = (pl.col("_ema_slope") >= 0).fill_null(True)
            downtrend_ok = (pl.col("_ema_slope") <= 0).fill_null(True)
        else:
            uptrend_ok = pl.lit(True)
            downtrend_ok = pl.lit(True)

        df = df.with_columns(
            [
                ((pl.col("close") < pl.col("vwap_lower")) & conf_below).fill_null(False).alias("below"),
                ((pl.col("close") > pl.col("vwap_upper")) & conf_above).fill_null(False).alias("above"),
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

        long_trigger = (reclaim_long & uptrend_ok & vol_ok) if direction in ("both", "long") else pl.lit(False)
        short_trigger = (reclaim_short & downtrend_ok & vol_ok) if direction in ("both", "short") else pl.lit(False)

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

"""VWAP-trend strategy: momentum CONTINUATION (the opposite of vwap_reclaim).

Enter on a band BREAKOUT in the macro-trend direction (close crosses beyond the
±band, i.e. strong momentum), then RIDE the move until price loses VWAP control
(close crosses back through the anchored VWAP). This gives a trend-following payoff:
failed breakouts are cut cheaply at VWAP (small losses), winners ride (large wins) —
the inverse of the asymmetry that sinks mean-reversion.

Symmetric long/short. Anchor weekly|monthly via params. Pure Polars. The final signal
is shifted +1 bar to prevent look-ahead (OrderManager enters at the same bar's open).
"""

import polars as pl
from engine.base_strategy import BaseStrategy
from engine.indicators.vwap import add_anchored_vwap


class VWAPTrend(BaseStrategy):
    def _ema(self, period: int) -> pl.Expr:
        return pl.col("close").ewm_mean(alpha=2.0 / (period + 1), adjust=False)

    def generate_signals(self, data: pl.DataFrame) -> pl.DataFrame:
        p = self.params
        anchor = p.get("anchor", "weekly")
        band_mult = float(p.get("band_mult", 2.0))
        direction = p.get("direction", "both")
        use_trend_filter = int(p.get("use_trend_filter", 1))
        ema_period = int(p.get("ema_period", 200))
        trend_slope_lookback = int(p.get("trend_slope_lookback", 50))

        orig_cols = data.columns
        df = add_anchored_vwap(data, anchor=anchor, n_std=band_mult)

        # Macro-trend filter: only take breakouts WITH the trend. Null slope
        # (insufficient history) is treated as allowed so it never blocks short data.
        ema = self._ema(ema_period)
        df = df.with_columns(ema.alias("_ema"))
        df = df.with_columns((pl.col("_ema") - pl.col("_ema").shift(trend_slope_lookback)).alias("_ema_slope"))
        if use_trend_filter:
            uptrend_ok = (pl.col("_ema_slope") >= 0).fill_null(True)
            downtrend_ok = (pl.col("_ema_slope") <= 0).fill_null(True)
        else:
            uptrend_ok = pl.lit(True)
            downtrend_ok = pl.lit(True)

        # Breakout entries: close crosses beyond the band (momentum), not from inside.
        cross_up = (pl.col("close") > pl.col("vwap_upper")) & (
            pl.col("close").shift(1) <= pl.col("vwap_upper").shift(1)
        )
        cross_dn = (pl.col("close") < pl.col("vwap_lower")) & (
            pl.col("close").shift(1) >= pl.col("vwap_lower").shift(1)
        )

        long_trigger = (cross_up & uptrend_ok).fill_null(False) if direction in ("both", "long") else pl.lit(False)
        short_trigger = (cross_dn & downtrend_ok).fill_null(False) if direction in ("both", "short") else pl.lit(False)

        entry_signal = (
            pl.when(long_trigger).then(pl.lit(1, dtype=pl.Int8))
            .when(short_trigger).then(pl.lit(-1, dtype=pl.Int8))
            .otherwise(None)
        )

        # Trend-control exits: a long is over when close falls back through VWAP; a
        # short is over when close rises back through VWAP.
        long_exit = (pl.col("close") < pl.col("vwap")).fill_null(False)
        short_exit = (pl.col("close") > pl.col("vwap")).fill_null(False)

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

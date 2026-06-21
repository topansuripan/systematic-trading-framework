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
    """Add vwap, vwap_std, vwap_upper, vwap_lower, prev_vwap columns.

    Assumes df is sorted ascending by timestamp.
    """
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
        pl.when(variance < 0).then(pl.lit(0.0)).otherwise(variance).sqrt().alias("vwap_std")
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

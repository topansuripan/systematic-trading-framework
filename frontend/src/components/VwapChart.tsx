import { useEffect, useRef } from "react";
import {
  createChart,
  ColorType,
  type IChartApi,
  type UTCTimestamp,
} from "lightweight-charts";
import type { VwapSeries } from "../lib/api";

function toUtc(ts: string): UTCTimestamp {
  return Math.floor(new Date(ts).getTime() / 1000) as UTCTimestamp;
}

// Build a {time, value} line series, dropping null gaps and dupes.
function lineData(
  times: UTCTimestamp[],
  values: (number | null)[],
  seenGuard: boolean[]
) {
  const out: { time: UTCTimestamp; value: number }[] = [];
  for (let i = 0; i < times.length; i++) {
    if (!seenGuard[i]) continue;
    const v = values[i];
    if (v == null || !Number.isFinite(v)) continue;
    out.push({ time: times[i], value: v });
  }
  return out;
}

export default function VwapChart({ data }: { data: VwapSeries }) {
  const hostRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);

  useEffect(() => {
    if (!hostRef.current) return;
    const chart = createChart(hostRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: "#131722" },
        textColor: "#d1d4dc",
      },
      grid: {
        vertLines: { color: "#1f2632" },
        horzLines: { color: "#1f2632" },
      },
      rightPriceScale: { borderColor: "#2a3242" },
      timeScale: { borderColor: "#2a3242", timeVisible: true },
      autoSize: true,
    });
    chartRef.current = chart;

    // Precompute timestamps and a strictly-ascending guard (drop dupes).
    const times = data.time.map(toUtc);
    const guard: boolean[] = [];
    let last = -Infinity;
    for (let i = 0; i < times.length; i++) {
      const t = times[i];
      const ok = Number.isFinite(t) && t > last;
      guard.push(ok);
      if (ok) last = t;
    }

    const candles = chart.addCandlestickSeries({
      upColor: "#26a69a",
      downColor: "#ef5350",
      borderUpColor: "#26a69a",
      borderDownColor: "#ef5350",
      wickUpColor: "#26a69a",
      wickDownColor: "#ef5350",
    });

    const candleData: {
      time: UTCTimestamp;
      open: number;
      high: number;
      low: number;
      close: number;
    }[] = [];
    for (let i = 0; i < times.length; i++) {
      if (!guard[i]) continue;
      const o = data.open[i];
      const h = data.high[i];
      const l = data.low[i];
      const c = data.close[i];
      if ([o, h, l, c].some((x) => x == null || !Number.isFinite(x as number)))
        continue;
      candleData.push({
        time: times[i],
        open: o as number,
        high: h as number,
        low: l as number,
        close: c as number,
      });
    }
    if (candleData.length) candles.setData(candleData);

    const overlays: { key: keyof VwapSeries; color: string; width: 1 | 2; dashed?: boolean }[] = [
      { key: "vwap", color: "#f0b90b", width: 2 },
      { key: "vwap_upper", color: "#787b86", width: 1 },
      { key: "vwap_lower", color: "#787b86", width: 1 },
      { key: "prev_vwap", color: "#9c5cff", width: 1, dashed: true },
    ];

    for (const ov of overlays) {
      const series = chart.addLineSeries({
        color: ov.color,
        lineWidth: ov.width,
        priceLineVisible: false,
        lastValueVisible: false,
        lineStyle: ov.dashed ? 2 : 0,
      });
      const arr = data[ov.key] as (number | null)[];
      const ld = lineData(times, arr, guard);
      if (ld.length) series.setData(ld);
    }

    chart.timeScale().fitContent();

    return () => {
      chart.remove();
      chartRef.current = null;
    };
  }, [data]);

  return (
    <div>
      <div className="chart-host" ref={hostRef} style={{ height: 440 }} />
      <div style={{ marginTop: 8 }}>
        <span className="tag" style={{ color: "#f0b90b" }}>— VWAP</span>
        <span className="tag" style={{ color: "#787b86" }}>— Upper / Lower band</span>
        <span className="tag" style={{ color: "#9c5cff" }}>-- Prev VWAP</span>
      </div>
    </div>
  );
}

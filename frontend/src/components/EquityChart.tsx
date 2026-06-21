import { useEffect, useRef } from "react";
import {
  createChart,
  ColorType,
  type IChartApi,
  type UTCTimestamp,
} from "lightweight-charts";
import type { EquityPoint } from "../lib/api";

// Convert an ISO timestamp string to a lightweight-charts UTCTimestamp (seconds).
function toUtc(ts: string): UTCTimestamp {
  return Math.floor(new Date(ts).getTime() / 1000) as UTCTimestamp;
}

export default function EquityChart({ equity }: { equity: EquityPoint[] }) {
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
      width: hostRef.current.clientWidth,
      height: hostRef.current.clientHeight,
      autoSize: true,
    });
    chartRef.current = chart;

    const series = chart.addAreaSeries({
      lineColor: "#2962ff",
      topColor: "rgba(41,98,255,0.30)",
      bottomColor: "rgba(41,98,255,0.02)",
      lineWidth: 2,
      priceLineVisible: false,
    });

    // Dedupe by timestamp (lightweight-charts requires strictly ascending time).
    const seen = new Set<number>();
    const data = equity
      .map((p) => {
        const time = toUtc(p.timestamp);
        const value = typeof p.equity === "number" ? p.equity : Number(p.equity);
        return { time, value };
      })
      .filter((p) => Number.isFinite(p.time) && Number.isFinite(p.value))
      .filter((p) => {
        if (seen.has(p.time)) return false;
        seen.add(p.time);
        return true;
      });

    if (data.length) {
      series.setData(data);
      chart.timeScale().fitContent();
    }

    return () => {
      chart.remove();
      chartRef.current = null;
    };
  }, [equity]);

  return <div className="chart-host" ref={hostRef} />;
}

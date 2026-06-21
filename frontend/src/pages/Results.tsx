import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  api,
  ApiError,
  type StrategySummary,
  type ReportDetail,
  type VwapSeries,
} from "../lib/api";
import MetricCard from "../components/MetricCard";
import EquityChart from "../components/EquityChart";
import VwapChart from "../components/VwapChart";
import TradesTable from "../components/TradesTable";
import ErrorBanner from "../components/ErrorBanner";

// metric key -> {label, formatter, tone}
type Fmt = (n: number) => string;
const pct: Fmt = (n) => `${n.toFixed(2)}%`;
const num2: Fmt = (n) => n.toFixed(2);
const int: Fmt = (n) => Math.round(n).toString();
const pctOfFraction: Fmt = (n) => `${(n * 100).toFixed(2)}%`;

interface MetricDef {
  key: string;
  label: string;
  fmt: Fmt;
  tone: "auto" | "neg" | "none";
}

// max_drawdown is stored as a fraction (e.g. 0.0198); show as %, always "bad".
const METRIC_DEFS: MetricDef[] = [
  { key: "total_return_pct", label: "Total Return", fmt: pct, tone: "auto" },
  { key: "sharpe_ratio", label: "Sharpe", fmt: num2, tone: "auto" },
  { key: "sortino_ratio", label: "Sortino", fmt: num2, tone: "auto" },
  { key: "win_rate", label: "Win Rate", fmt: pct, tone: "none" },
  { key: "profit_factor", label: "Profit Factor", fmt: num2, tone: "auto" },
  { key: "max_drawdown", label: "Max Drawdown", fmt: pctOfFraction, tone: "neg" },
  { key: "total_trades", label: "Trades", fmt: int, tone: "none" },
  { key: "expectancy", label: "Expectancy", fmt: num2, tone: "auto" },
  { key: "calmar_ratio", label: "Calmar", fmt: num2, tone: "auto" },
  { key: "cagr", label: "CAGR", fmt: pctOfFraction, tone: "auto" },
  { key: "recovery_factor", label: "Recovery Factor", fmt: num2, tone: "auto" },
  { key: "final_equity", label: "Final Equity", fmt: num2, tone: "none" },
];

function describe(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  if (e instanceof Error) return e.message;
  return String(e);
}

export default function Results() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [strategies, setStrategies] = useState<StrategySummary[]>([]);
  const [strategy, setStrategy] = useState<string>(
    searchParams.get("strategy") ?? ""
  );
  const [timestamps, setTimestamps] = useState<string[]>([]);
  const [ts, setTs] = useState<string>("");
  const [report, setReport] = useState<ReportDetail | null>(null);
  const [vwap, setVwap] = useState<VwapSeries | null>(null);
  const [vwapError, setVwapError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    api
      .listStrategies()
      .then((list) => {
        setStrategies(list);
        if (!strategy && list.length) setStrategy(list[0].name);
      })
      .catch((e) => setError(describe(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Load report timestamps when strategy changes; newest is last in the array.
  useEffect(() => {
    if (!strategy) return;
    setError(null);
    setTimestamps([]);
    setTs("");
    setReport(null);
    setVwap(null);
    api
      .listReports(strategy)
      .then((list) => {
        setTimestamps(list);
        if (list.length) setTs(list[list.length - 1]);
      })
      .catch((e) => setError(describe(e)));
    setSearchParams(strategy ? { strategy } : {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [strategy]);

  // Load the selected report + its VWAP chart.
  useEffect(() => {
    if (!strategy || !ts) return;
    setLoading(true);
    setError(null);
    setVwapError(null);
    setReport(null);
    setVwap(null);

    api
      .getReport(strategy, ts)
      .then((detail) => {
        setReport(detail);
        // Build VWAP chart over the report's own date window, when present.
        const summary = detail.summary ?? {};
        const tf = (summary.timeframe as string) || "1h";
        const start = toDate(summary.data_start as string | undefined);
        const end = toDate(summary.data_end as string | undefined);
        const symbol =
          (summary.pairs && summary.pairs[0]) || "BTC/USDT:USDT";
        const cfgParams = (summary.config?.params ?? {}) as Record<string, unknown>;
        const anchor = (cfgParams.anchor as string) || "weekly";
        const nStd = Number(cfgParams.band_mult ?? 2.0) || 2.0;

        api
          .vwapChart({ symbol, timeframe: tf, anchor, n_std: nStd, start, end })
          .then(setVwap)
          .catch((e) => setVwapError(describe(e)));
      })
      .catch((e) => setError(describe(e)))
      .finally(() => setLoading(false));
  }, [strategy, ts]);

  const metrics = report?.summary?.metrics ?? {};

  return (
    <div>
      <h1>Results</h1>
      <ErrorBanner message={error} />

      <div className="panel">
        <div className="row">
          <div className="field">
            <label>Strategy</label>
            <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
              {strategies.length === 0 && <option value="">(none)</option>}
              {strategies.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Report (newest first)</label>
            <select
              value={ts}
              onChange={(e) => setTs(e.target.value)}
              disabled={!timestamps.length}
            >
              {timestamps.length === 0 && <option value="">(no reports)</option>}
              {[...timestamps].reverse().map((t) => (
                <option key={t} value={t}>
                  {formatTs(t)}
                </option>
              ))}
            </select>
          </div>
          {loading && <span className="spinner" style={{ paddingBottom: 8 }}>Loading…</span>}
        </div>
      </div>

      {report && (
        <>
          <div className="panel">
            <h2>Metrics</h2>
            <div className="grid grid-auto">
              {METRIC_DEFS.map((def) => {
                const raw = metrics[def.key];
                if (raw == null || raw === "") return null;
                const n = Number(raw);
                const value = Number.isNaN(n) ? String(raw) : def.fmt(n);
                return (
                  <MetricCard
                    key={def.key}
                    label={def.label}
                    value={value}
                    tone={def.tone}
                    numericValue={Number.isNaN(n) ? null : n}
                  />
                );
              })}
            </div>
            {report.summary?.config?.params && (
              <div style={{ marginTop: 14 }}>
                <h3>Params used</h3>
                {Object.entries(report.summary.config.params).map(([k, v]) => (
                  <span className="tag" key={k}>
                    {k}={String(v)}
                  </span>
                ))}
              </div>
            )}
          </div>

          <div className="panel">
            <h2>Equity Curve</h2>
            {report.equity.length ? (
              <EquityChart equity={report.equity} />
            ) : (
              <p className="muted">No equity series in this report.</p>
            )}
          </div>

          <div className="panel">
            <h2>Price & VWAP</h2>
            <ErrorBanner message={vwapError} />
            {vwap ? (
              <VwapChart data={vwap} />
            ) : !vwapError ? (
              <p className="spinner">Loading chart…</p>
            ) : null}
          </div>

          <div className="panel">
            <h2>Trades</h2>
            <TradesTable trades={report.trades} />
          </div>
        </>
      )}
    </div>
  );
}

// data_start like "2025-06-21 20:00:00" -> "2025-06-21" for the chart query.
function toDate(s: string | undefined): string | undefined {
  if (!s) return undefined;
  return s.slice(0, 10);
}

// "20260621_202711" -> "2026-06-21 20:27:11"
function formatTs(t: string): string {
  const m = /^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})$/.exec(t);
  if (!m) return t;
  return `${m[1]}-${m[2]}-${m[3]} ${m[4]}:${m[5]}:${m[6]}`;
}

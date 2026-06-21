// Typed API client for the Systematic Trading Dashboard backend.
// Base URL comes from VITE_API_BASE, defaulting to the local FastAPI dev server.

export const API_BASE =
  (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, "") ||
  "http://127.0.0.1:8000";

// ---------------------------------------------------------------------------
// Types (deliberately loose where the backend shape is dynamic)
// ---------------------------------------------------------------------------
export interface StrategySummary {
  name: string;
  description: string;
  timeframe: string | null;
  pairs: string[];
}

export interface StrategyConfig {
  name?: string;
  description?: string;
  timeframe?: string;
  pairs?: string[];
  params?: Record<string, unknown>;
  param_space?: Record<string, unknown[]>;
  [key: string]: unknown;
}

export interface DataStatus {
  timeframe: string;
  symbol: string;
  file: string;
  exists: boolean;
  rows: number | null;
  first_timestamp: string | null;
  last_timestamp: string | null;
  error?: string;
}

export type BacktestMode = "backtest" | "validate" | "full" | "optimize_sizing";

export interface BacktestRequest {
  strategy: string;
  mode: BacktestMode;
  days?: number;
  start_date?: string;
  end_date?: string;
  pairs?: string[];
  quick_test?: boolean;
}

export type JobStatus = "queued" | "running" | "done" | "error";

export interface JobState {
  status: JobStatus;
  returncode: number | null;
  log_tail: string;
  started_at: string;
  params: Record<string, unknown>;
  error?: string;
}

// Reports come back with dynamic metric keys; keep them as records.
export interface ReportMetrics {
  [key: string]: number | string | null | undefined;
}

export interface ReportSummary {
  strategy?: string;
  pairs?: string[];
  timeframe?: string;
  timestamp?: string;
  data_start?: string;
  data_end?: string;
  duration_days?: number;
  metrics?: ReportMetrics;
  config?: { params?: Record<string, unknown>; [key: string]: unknown };
  [key: string]: unknown;
}

export type TradeRow = Record<string, string>;
export interface EquityPoint {
  timestamp: string;
  equity: string | number;
  drawdown: string | number;
  [key: string]: unknown;
}

export interface ReportDetail {
  summary: ReportSummary;
  trades: TradeRow[];
  equity: EquityPoint[];
}

export interface VwapSeries {
  symbol: string;
  timeframe: string;
  anchor: string;
  n_std: number;
  time: string[];
  open: (number | null)[];
  high: (number | null)[];
  low: (number | null)[];
  close: (number | null)[];
  volume: (number | null)[];
  vwap: (number | null)[];
  vwap_upper: (number | null)[];
  vwap_lower: (number | null)[];
  prev_vwap: (number | null)[];
}

export interface Preset {
  name: string;
  strategy: string;
  timeframe: string;
  date_range: Record<string, unknown>;
  params: Record<string, unknown>;
}

export type LiveMode = "paper" | "real";

export interface RiskCaps {
  per_trade_risk_pct?: number;
  daily_loss_limit_pct?: number;
  max_position_notional?: number;
  max_leverage?: number;
  max_concurrent?: number;
  [key: string]: number | undefined;
}

// Position / equity shapes are intentionally loose: the backend may return a
// scalar, an object, or null depending on engine state. The UI renders them
// defensively.
export interface LiveStatus {
  mode?: LiveMode;
  running?: boolean;
  heartbeat?: string | number | null;
  position?: unknown;
  equity?: number | string | null;
  realized_pnl_today?: number | string | null;
  caps?: RiskCaps;
  // Legacy placeholder field; kept optional for forward/backward compat.
  status?: string;
  [key: string]: unknown;
}

export type LivePositionRow = Record<string, string | number | null>;
export type LiveTradeRow = Record<string, string | number | null>;

export interface LiveActionResult {
  // Backends vary: some echo {status}, {message}, {ok}, or the full status.
  status?: string;
  message?: string;
  ok?: boolean;
  [key: string]: unknown;
}

// ---------------------------------------------------------------------------
// Core fetch wrapper
// ---------------------------------------------------------------------------
export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      headers: { "Content-Type": "application/json" },
      ...init,
    });
  } catch (err) {
    throw new ApiError(
      `Network error contacting API at ${API_BASE}. Is the backend running?`,
      0
    );
  }
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body && typeof body.detail === "string") detail = body.detail;
    } catch {
      // ignore non-JSON error bodies
    }
    throw new ApiError(detail, res.status);
  }
  // Some endpoints (DELETE) may return small JSON; all our routes return JSON.
  return (await res.json()) as T;
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------
export const api = {
  listStrategies: () => request<StrategySummary[]>("/strategies"),

  getStrategyConfig: (name: string) =>
    request<StrategyConfig>(`/strategies/${encodeURIComponent(name)}/config`),

  dataStatus: () => request<DataStatus[]>("/data/status"),

  createBacktest: (body: BacktestRequest) =>
    request<{ job_id: string }>("/backtests", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  getBacktest: (jobId: string) =>
    request<JobState>(`/backtests/${encodeURIComponent(jobId)}`),

  listReports: (strategy: string) =>
    request<string[]>(`/reports/${encodeURIComponent(strategy)}`),

  getReport: (strategy: string, ts: string) =>
    request<ReportDetail>(
      `/reports/${encodeURIComponent(strategy)}/${encodeURIComponent(ts)}`
    ),

  vwapChart: (params: {
    symbol?: string;
    timeframe?: string;
    anchor?: string;
    n_std?: number;
    start?: string;
    end?: string;
  }) => {
    const q = new URLSearchParams();
    if (params.symbol) q.set("symbol", params.symbol);
    if (params.timeframe) q.set("timeframe", params.timeframe);
    if (params.anchor) q.set("anchor", params.anchor);
    if (params.n_std != null) q.set("n_std", String(params.n_std));
    if (params.start) q.set("start", params.start);
    if (params.end) q.set("end", params.end);
    return request<VwapSeries>(`/charts/vwap?${q.toString()}`);
  },

  listPresets: () => request<Preset[]>("/presets"),

  savePreset: (body: Preset) =>
    request<Preset>("/presets", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  getPreset: (name: string) =>
    request<Preset>(`/presets/${encodeURIComponent(name)}`),

  deletePreset: (name: string) =>
    request<{ status: string; name: string }>(
      `/presets/${encodeURIComponent(name)}`,
      { method: "DELETE" }
    ),

  // ---- Live trading control ----
  liveStatus: () => request<LiveStatus>("/live/status"),

  liveStart: () =>
    request<LiveActionResult>("/live/start", { method: "POST" }),

  liveStop: () =>
    request<LiveActionResult>("/live/stop", { method: "POST" }),

  liveKill: () =>
    request<LiveActionResult>("/live/kill", { method: "POST" }),

  liveSetMode: (mode: LiveMode, confirm?: string) =>
    request<LiveActionResult>("/live/mode", {
      method: "POST",
      body: JSON.stringify(confirm != null ? { mode, confirm } : { mode }),
    }),

  livePositions: () => request<LivePositionRow[]>("/live/positions"),

  liveTrades: () => request<LiveTradeRow[]>("/live/trades"),

  liveSetRiskCaps: (caps: RiskCaps) =>
    request<LiveActionResult>("/live/risk-caps", {
      method: "PUT",
      body: JSON.stringify(caps),
    }),
};

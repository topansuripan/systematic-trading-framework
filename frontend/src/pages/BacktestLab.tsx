import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  api,
  ApiError,
  type StrategySummary,
  type StrategyConfig,
  type JobState,
  type BacktestRequest,
} from "../lib/api";
import ParamEditor, { type ParamValues } from "../components/ParamEditor";
import ErrorBanner from "../components/ErrorBanner";

const TIMEFRAMES = ["15m", "1h", "4h"];
const QUICK_DAYS = [30, 90, 180, 365];
const POLL_MS = 1500;

export default function BacktestLab() {
  const [strategies, setStrategies] = useState<StrategySummary[]>([]);
  const [strategy, setStrategy] = useState<string>("");
  const [timeframe, setTimeframe] = useState<string>("1h");
  const [config, setConfig] = useState<StrategyConfig | null>(null);
  const [paramValues, setParamValues] = useState<ParamValues>({});

  // Date selection: either `days` (quick button) OR custom start/end.
  const [useCustom, setUseCustom] = useState(false);
  const [days, setDays] = useState<number>(365);
  const [startDate, setStartDate] = useState<string>("");
  const [endDate, setEndDate] = useState<string>("");

  const [error, setError] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [job, setJob] = useState<JobState | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const pollRef = useRef<number | null>(null);
  const logRef = useRef<HTMLPreElement>(null);

  // Load strategies on mount.
  useEffect(() => {
    api
      .listStrategies()
      .then((list) => {
        setStrategies(list);
        if (list.length && !strategy) {
          setStrategy(list[0].name);
        }
      })
      .catch((e) => setError(describe(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Load config when strategy changes.
  useEffect(() => {
    if (!strategy) return;
    setConfig(null);
    api
      .getStrategyConfig(strategy)
      .then((cfg) => {
        setConfig(cfg);
        const params = (cfg.params ?? {}) as Record<string, unknown>;
        const init: ParamValues = {};
        for (const [k, v] of Object.entries(params)) {
          init[k] = v as string | number | boolean;
        }
        setParamValues(init);
        if (cfg.timeframe && TIMEFRAMES.includes(cfg.timeframe)) {
          setTimeframe(cfg.timeframe);
        }
      })
      .catch((e) => setError(describe(e)));
  }, [strategy]);

  // Poll the active job.
  useEffect(() => {
    if (!jobId) return;
    let cancelled = false;
    const tick = async () => {
      try {
        const state = await api.getBacktest(jobId);
        if (cancelled) return;
        setJob(state);
        if (state.status === "done" || state.status === "error") {
          stopPoll();
        }
      } catch (e) {
        if (cancelled) return;
        setError(describe(e));
        stopPoll();
      }
    };
    tick();
    pollRef.current = window.setInterval(tick, POLL_MS);
    return () => {
      cancelled = true;
      stopPoll();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);

  // Auto-scroll the log panel as it grows.
  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [job?.log_tail]);

  function stopPoll() {
    if (pollRef.current != null) {
      window.clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }

  function buildRequest(mode: BacktestRequest["mode"]): BacktestRequest {
    const req: BacktestRequest = { strategy, mode };
    if (useCustom) {
      if (startDate) req.start_date = startDate;
      if (endDate) req.end_date = endDate;
    } else {
      req.days = days;
    }
    if (mode === "validate") req.quick_test = true;
    return req;
  }

  async function run(mode: BacktestRequest["mode"]) {
    if (!strategy) return;
    setError(null);
    setJob(null);
    setSubmitting(true);
    try {
      const { job_id } = await api.createBacktest(buildRequest(mode));
      setJobId(job_id);
    } catch (e) {
      setError(describe(e));
    } finally {
      setSubmitting(false);
    }
  }

  const running = job?.status === "queued" || job?.status === "running";
  const selectedStrategy = strategies.find((s) => s.name === strategy);

  return (
    <div>
      <h1>Backtest Lab</h1>
      <p className="muted">
        Configure a run, launch it, and watch the live log. API:{" "}
        <span className="kv">{import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8000"}</span>
      </p>

      <ErrorBanner message={error} />

      <div className="panel">
        <h2>Configuration</h2>
        <div className="row" style={{ marginBottom: 16 }}>
          <div className="field">
            <label>Strategy</label>
            <select
              value={strategy}
              onChange={(e) => setStrategy(e.target.value)}
            >
              {strategies.length === 0 && <option value="">(none)</option>}
              {strategies.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Timeframe</label>
            <select
              value={timeframe}
              onChange={(e) => setTimeframe(e.target.value)}
            >
              {TIMEFRAMES.map((tf) => (
                <option key={tf} value={tf}>
                  {tf}
                </option>
              ))}
            </select>
          </div>
          {selectedStrategy?.description && (
            <div className="field" style={{ flex: 1, minWidth: 220 }}>
              <label>Description</label>
              <span className="muted" style={{ paddingTop: 6 }}>
                {selectedStrategy.description}
              </span>
            </div>
          )}
        </div>

        <h3>Date Range</h3>
        <div className="row" style={{ marginBottom: 12 }}>
          <div className="btn-group">
            {QUICK_DAYS.map((d) => (
              <button
                key={d}
                className={!useCustom && days === d ? "active" : "ghost"}
                onClick={() => {
                  setUseCustom(false);
                  setDays(d);
                }}
              >
                {d}d
              </button>
            ))}
            <button
              className={useCustom ? "active" : "ghost"}
              onClick={() => setUseCustom(true)}
            >
              Custom
            </button>
          </div>
        </div>
        <div className="row">
          <div className="field">
            <label>Start date</label>
            <input
              type="date"
              value={startDate}
              disabled={!useCustom}
              onChange={(e) => setStartDate(e.target.value)}
            />
          </div>
          <div className="field">
            <label>End date</label>
            <input
              type="date"
              value={endDate}
              disabled={!useCustom}
              onChange={(e) => setEndDate(e.target.value)}
            />
          </div>
          {!useCustom && (
            <span className="muted" style={{ paddingBottom: 8 }}>
              Using last <strong>{days}</strong> days.
            </span>
          )}
        </div>
      </div>

      <div className="panel">
        <h2>Parameters</h2>
        {config ? (
          <ParamEditor
            params={(config.params ?? {}) as Record<string, unknown>}
            paramSpace={config.param_space as Record<string, unknown[]> | undefined}
            values={paramValues}
            onChange={setParamValues}
            disabled={running}
          />
        ) : (
          <p className="spinner">Loading config…</p>
        )}
        <p className="muted" style={{ marginTop: 10, fontSize: 12 }}>
          Note: the backend launches <span className="kv">run.py</span> from the
          strategy's saved config. Param edits here are persisted via presets;
          dropdowns reflect each knob's allowed <span className="kv">param_space</span>.
        </p>
      </div>

      <div className="panel">
        <div className="row" style={{ alignItems: "center" }}>
          <button
            className="primary"
            disabled={!strategy || submitting || running}
            onClick={() => run("backtest")}
          >
            ▶ Run Backtest
          </button>
          <button
            disabled={!strategy || submitting || running}
            onClick={() => run("validate")}
          >
            ✓ Run Validation (quick)
          </button>
          {job && (
            <span className={`badge ${job.status}`}>{job.status}</span>
          )}
          {jobId && (
            <span className="muted kv" style={{ fontSize: 11 }}>
              job {jobId.slice(0, 12)}…
            </span>
          )}
          {job?.status === "done" && (
            <Link to={`/results?strategy=${encodeURIComponent(strategy)}`}>
              → View results
            </Link>
          )}
        </div>

        {job && (
          <div style={{ marginTop: 14 }}>
            <h3>
              Log{" "}
              {job.returncode != null && (
                <span className="muted">(exit {job.returncode})</span>
              )}
            </h3>
            <pre className="log" ref={logRef}>
              {job.log_tail || "(waiting for output…)"}
            </pre>
          </div>
        )}
      </div>
    </div>
  );
}

function describe(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  if (e instanceof Error) return e.message;
  return String(e);
}

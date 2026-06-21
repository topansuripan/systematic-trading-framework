import { useEffect, useState } from "react";
import {
  api,
  ApiError,
  type Preset,
  type StrategySummary,
  type StrategyConfig,
} from "../lib/api";
import ParamEditor, { type ParamValues } from "../components/ParamEditor";
import ErrorBanner from "../components/ErrorBanner";

const TIMEFRAMES = ["15m", "1h", "4h"];

function describe(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  if (e instanceof Error) return e.message;
  return String(e);
}

export default function Presets() {
  const [presets, setPresets] = useState<Preset[]>([]);
  const [strategies, setStrategies] = useState<StrategySummary[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Form state for saving a new preset.
  const [name, setName] = useState("");
  const [strategy, setStrategy] = useState("");
  const [timeframe, setTimeframe] = useState("1h");
  const [days, setDays] = useState<number>(365);
  const [config, setConfig] = useState<StrategyConfig | null>(null);
  const [paramValues, setParamValues] = useState<ParamValues>({});
  const [saving, setSaving] = useState(false);

  function refresh() {
    api
      .listPresets()
      .then(setPresets)
      .catch((e) => setError(describe(e)));
  }

  useEffect(() => {
    refresh();
    api
      .listStrategies()
      .then((list) => {
        setStrategies(list);
        if (list.length && !strategy) setStrategy(list[0].name);
      })
      .catch((e) => setError(describe(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!strategy) return;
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

  async function save() {
    setError(null);
    setNotice(null);
    if (!name.trim()) {
      setError("Preset name is required.");
      return;
    }
    if (!strategy) {
      setError("Pick a strategy.");
      return;
    }
    setSaving(true);
    try {
      const body: Preset = {
        name: name.trim(),
        strategy,
        timeframe,
        date_range: { days },
        params: { ...paramValues },
      };
      await api.savePreset(body);
      setNotice(`Saved preset "${body.name}".`);
      setName("");
      refresh();
    } catch (e) {
      setError(describe(e));
    } finally {
      setSaving(false);
    }
  }

  async function remove(presetName: string) {
    setError(null);
    setNotice(null);
    try {
      await api.deletePreset(presetName);
      setNotice(`Deleted "${presetName}".`);
      refresh();
    } catch (e) {
      setError(describe(e));
    }
  }

  return (
    <div>
      <h1>Presets</h1>
      <ErrorBanner message={error} />
      {notice && (
        <div className="error-box" style={{ background: "rgba(38,166,154,0.12)", borderColor: "var(--green)", color: "var(--green-bright)" }}>
          {notice}
        </div>
      )}

      <div className="panel">
        <h2>Save Current Configuration</h2>
        <div className="row" style={{ marginBottom: 14 }}>
          <div className="field">
            <label>Preset name</label>
            <input
              value={name}
              placeholder="e.g. vwap_weekly_tight"
              onChange={(e) => setName(e.target.value)}
            />
          </div>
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
            <label>Timeframe</label>
            <select value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
              {TIMEFRAMES.map((tf) => (
                <option key={tf} value={tf}>
                  {tf}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Days</label>
            <input
              type="number"
              value={days}
              onChange={(e) => setDays(Number(e.target.value))}
            />
          </div>
        </div>

        <h3>Params</h3>
        {config ? (
          <ParamEditor
            params={(config.params ?? {}) as Record<string, unknown>}
            paramSpace={config.param_space as Record<string, unknown[]> | undefined}
            values={paramValues}
            onChange={setParamValues}
          />
        ) : (
          <p className="spinner">Loading config…</p>
        )}

        <div style={{ marginTop: 16 }}>
          <button className="primary" onClick={save} disabled={saving}>
            {saving ? "Saving…" : "Save Preset"}
          </button>
        </div>
      </div>

      <div className="panel">
        <h2>Saved Presets ({presets.length})</h2>
        {presets.length === 0 ? (
          <p className="muted">No presets saved yet.</p>
        ) : (
          <div className="grid grid-2">
            {presets.map((p) => (
              <div className="metric-card" key={p.name}>
                <div className="row" style={{ justifyContent: "space-between", alignItems: "flex-start" }}>
                  <div>
                    <div style={{ fontWeight: 700, color: "var(--text-bright)" }}>
                      {p.name}
                    </div>
                    <div className="muted" style={{ fontSize: 12 }}>
                      {p.strategy} · {p.timeframe}
                    </div>
                  </div>
                  <button className="danger" onClick={() => remove(p.name)}>
                    Delete
                  </button>
                </div>
                <div style={{ marginTop: 8 }}>
                  {Object.entries(p.params ?? {}).map(([k, v]) => (
                    <span className="tag" key={k}>
                      {k}={String(v)}
                    </span>
                  ))}
                </div>
                {p.date_range && Object.keys(p.date_range).length > 0 && (
                  <div className="muted kv" style={{ marginTop: 6, fontSize: 11 }}>
                    range: {JSON.stringify(p.date_range)}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

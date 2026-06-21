import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  api,
  ApiError,
  type LiveStatus,
  type LiveMode,
  type RiskCaps,
  type LivePositionRow,
  type LiveTradeRow,
} from "../lib/api";
import ErrorBanner from "../components/ErrorBanner";

const POLL_MS = 2000;
const CONFIRM_PHRASE = "ENABLE REAL TRADING";

// Risk-cap fields rendered in the editable form, with friendly labels.
const RISK_FIELDS: { key: keyof RiskCaps; label: string; step?: string }[] = [
  { key: "per_trade_risk_pct", label: "Per-trade risk %", step: "0.01" },
  { key: "daily_loss_limit_pct", label: "Daily loss limit %", step: "0.01" },
  { key: "max_position_notional", label: "Max position notional", step: "1" },
  { key: "max_leverage", label: "Max leverage", step: "0.1" },
  { key: "max_concurrent", label: "Max concurrent", step: "1" },
];

function describe(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  if (e instanceof Error) return e.message;
  return String(e);
}

// Render any value (scalar / object / null) as a short, safe string.
function fmtValue(v: unknown): string {
  if (v == null) return "—";
  if (typeof v === "number") {
    return Number.isFinite(v) ? v.toLocaleString(undefined, { maximumFractionDigits: 8 }) : String(v);
  }
  if (typeof v === "string") return v === "" ? "—" : v;
  if (typeof v === "boolean") return v ? "yes" : "no";
  try {
    return JSON.stringify(v);
  } catch {
    return String(v);
  }
}

// Coerce equity/pnl-ish values to a number when possible (for sign coloring).
function asNumber(v: unknown): number | null {
  if (v == null) return null;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : null;
}

function signClass(n: number | null): string {
  if (n == null) return "";
  return n > 0 ? "pos" : n < 0 ? "neg" : "";
}

export default function Live() {
  const [status, setStatus] = useState<LiveStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [positions, setPositions] = useState<LivePositionRow[]>([]);
  const [trades, setTrades] = useState<LiveTradeRow[]>([]);

  // Risk-caps form is a local draft synced from status when not being edited.
  const [capsDraft, setCapsDraft] = useState<RiskCaps>({});
  const [capsDirty, setCapsDirty] = useState(false);
  const [savingCaps, setSavingCaps] = useState(false);

  // Real-trading confirmation modal.
  const [showRealModal, setShowRealModal] = useState(false);
  const [confirmText, setConfirmText] = useState("");
  const [confirmBusy, setConfirmBusy] = useState(false);

  // Kill confirmation modal.
  const [showKillModal, setShowKillModal] = useState(false);
  const [killBusy, setKillBusy] = useState(false);

  // Track in-flight start/stop so buttons disable.
  const [busy, setBusy] = useState(false);

  const pollRef = useRef<number | null>(null);
  // Track capsDirty in a ref so the polling closure reads the latest value
  // without re-subscribing the interval.
  const capsDirtyRef = useRef(false);
  useEffect(() => {
    capsDirtyRef.current = capsDirty;
  }, [capsDirty]);

  const refreshTables = useCallback(async () => {
    try {
      const [pos, trd] = await Promise.all([
        api.livePositions().catch(() => [] as LivePositionRow[]),
        api.liveTrades().catch(() => [] as LiveTradeRow[]),
      ]);
      setPositions(Array.isArray(pos) ? pos : []);
      setTrades(Array.isArray(trd) ? trd : []);
    } catch {
      // tables are best-effort; status drives the primary error banner
    }
  }, []);

  const poll = useCallback(async () => {
    try {
      const s = await api.liveStatus();
      setStatus(s ?? {});
      setError(null);
      // Sync caps draft from server unless the user is mid-edit.
      if (s && s.caps && typeof s.caps === "object") {
        const serverCaps = s.caps;
        setCapsDraft((prev) => (capsDirtyRef.current ? prev : { ...serverCaps }));
      }
    } catch (e) {
      setError(describe(e));
    }
  }, []);

  useEffect(() => {
    poll();
    refreshTables();
    pollRef.current = window.setInterval(() => {
      poll();
      refreshTables();
    }, POLL_MS);
    return () => {
      if (pollRef.current != null) window.clearInterval(pollRef.current);
    };
  }, [poll, refreshTables]);

  const mode: LiveMode = status?.mode === "real" ? "real" : "paper";
  const running = status?.running === true;

  // ---- Actions ------------------------------------------------------------
  async function doAction(
    fn: () => Promise<unknown>,
    successMsg: string
  ) {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await fn();
      setNotice(successMsg);
      await poll();
      await refreshTables();
    } catch (e) {
      setError(describe(e));
    } finally {
      setBusy(false);
    }
  }

  async function switchToPaper() {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const res = await api.liveSetMode("paper");
      setNotice(res.message || "Switched to paper mode.");
      await poll();
    } catch (e) {
      setError(describe(e));
    } finally {
      setBusy(false);
    }
  }

  async function submitRealMode() {
    setError(null);
    setNotice(null);
    setConfirmBusy(true);
    try {
      const res = await api.liveSetMode("real", confirmText);
      // If the backend accepted it, surface the message and refresh.
      setNotice(res.message || "Real trading enabled.");
      setShowRealModal(false);
      setConfirmText("");
      await poll();
    } catch (e) {
      // Expected path when server is not configured for real money.
      setError(describe(e));
    } finally {
      setConfirmBusy(false);
    }
  }

  async function submitKill() {
    setKillBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.liveKill();
      setNotice(res.message || "Kill switch engaged — positions flattened, engine stopped.");
      setShowKillModal(false);
      await poll();
      await refreshTables();
    } catch (e) {
      setError(describe(e));
    } finally {
      setKillBusy(false);
    }
  }

  async function saveCaps() {
    setError(null);
    setNotice(null);
    setSavingCaps(true);
    try {
      // Only send numeric fields that have a value.
      const payload: RiskCaps = {};
      for (const f of RISK_FIELDS) {
        const v = capsDraft[f.key];
        if (v != null && Number.isFinite(Number(v))) {
          payload[f.key] = Number(v);
        }
      }
      const res = await api.liveSetRiskCaps(payload);
      setNotice(res.message || "Risk caps updated.");
      setCapsDirty(false);
      await poll();
    } catch (e) {
      setError(describe(e));
    } finally {
      setSavingCaps(false);
    }
  }

  function updateCap(key: keyof RiskCaps, raw: string) {
    setCapsDirty(true);
    setCapsDraft((prev) => ({
      ...prev,
      [key]: raw === "" ? undefined : Number(raw),
    }));
  }

  const equityNum = asNumber(status?.equity);
  const pnlNum = asNumber(status?.realized_pnl_today);
  const positionColumns = positions.length ? Object.keys(positions[0]) : [];
  const tradeColumns = trades.length ? Object.keys(trades[0]) : [];

  return (
    <div>
      <h1>Live Trading</h1>
      <p className="muted">
        Control panel for the live engine. API:{" "}
        <span className="kv">
          {import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8000"}
        </span>
      </p>

      <ErrorBanner message={error} />
      {notice && (
        <div
          className="error-box"
          style={{
            background: "rgba(38,166,154,0.12)",
            borderColor: "var(--green)",
            color: "var(--green-bright)",
          }}
        >
          {notice}
        </div>
      )}

      {/* ---- Status & controls ---- */}
      <div className="panel">
        <div
          className="row"
          style={{ justifyContent: "space-between", alignItems: "center" }}
        >
          <h2 style={{ margin: 0 }}>Engine Status</h2>
          <div className="row" style={{ alignItems: "center" }}>
            <span
              className="badge"
              style={
                mode === "real"
                  ? { background: "rgba(239,83,80,0.18)", color: "var(--red-bright)" }
                  : { background: "rgba(38,166,154,0.18)", color: "var(--green-bright)" }
              }
            >
              {mode}
            </span>
            <span className={`badge ${running ? "running" : "queued"}`}>
              {running ? "running" : "stopped"}
            </span>
          </div>
        </div>

        <div className="grid grid-auto" style={{ marginTop: 16 }}>
          <div className="metric-card">
            <div className="label">Heartbeat</div>
            <div className="value" style={{ fontSize: 15 }}>
              {fmtValue(status?.heartbeat)}
            </div>
          </div>
          <div className="metric-card">
            <div className="label">Equity</div>
            <div className={`value ${signClass(equityNum)}`}>
              {fmtValue(status?.equity)}
            </div>
          </div>
          <div className="metric-card">
            <div className="label">Realized PnL (today)</div>
            <div className={`value ${signClass(pnlNum)}`}>
              {fmtValue(status?.realized_pnl_today)}
            </div>
          </div>
          <div className="metric-card">
            <div className="label">Position</div>
            <div className="value" style={{ fontSize: 14, fontWeight: 600 }}>
              {fmtValue(status?.position)}
            </div>
          </div>
        </div>

        <div className="row" style={{ marginTop: 18, alignItems: "center" }}>
          <button
            className="primary"
            disabled={busy || running}
            onClick={() => doAction(api.liveStart, "Engine started.")}
          >
            ▶ Start
          </button>
          <button
            disabled={busy || !running}
            onClick={() => doAction(api.liveStop, "Engine stopped.")}
          >
            ■ Stop
          </button>

          <div style={{ flex: 1 }} />

          <div className="field">
            <label>Mode</label>
            <div className="btn-group">
              <button
                className={mode === "paper" ? "active" : "ghost"}
                disabled={busy || mode === "paper"}
                onClick={switchToPaper}
              >
                Paper
              </button>
              <button
                className={mode === "real" ? "active" : "ghost"}
                disabled={busy || mode === "real"}
                onClick={() => {
                  setConfirmText("");
                  setShowRealModal(true);
                }}
                style={mode === "real" ? { background: "var(--red)", borderColor: "var(--red)" } : undefined}
              >
                Real
              </button>
            </div>
          </div>

          <div className="field">
            <label>Emergency</label>
            <button
              className="danger"
              disabled={busy}
              onClick={() => setShowKillModal(true)}
              style={{
                background: "rgba(239,83,80,0.18)",
                borderColor: "var(--red)",
                color: "var(--red-bright)",
                fontWeight: 800,
              }}
            >
              ⛔ KILL
            </button>
          </div>
        </div>
      </div>

      {/* ---- Risk caps ---- */}
      <div className="panel">
        <h2>Risk Caps</h2>
        <div className="row">
          {RISK_FIELDS.map((f) => (
            <div className="field" key={String(f.key)}>
              <label>{f.label}</label>
              <input
                type="number"
                step={f.step}
                value={capsDraft[f.key] ?? ""}
                onChange={(e) => updateCap(f.key, e.target.value)}
              />
            </div>
          ))}
        </div>
        <div className="row" style={{ marginTop: 14, alignItems: "center" }}>
          <button className="primary" onClick={saveCaps} disabled={savingCaps}>
            {savingCaps ? "Saving…" : "Update Risk Caps"}
          </button>
          {capsDirty && (
            <span className="muted" style={{ fontSize: 12 }}>
              Unsaved changes.
            </span>
          )}
        </div>
      </div>

      {/* ---- Positions ---- */}
      <div className="panel">
        <h2>Open Positions ({positions.length})</h2>
        {positions.length === 0 ? (
          <p className="muted">No open positions.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  {positionColumns.map((c) => (
                    <th key={c}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {positions.map((row, i) => (
                  <tr key={i}>
                    {positionColumns.map((c) => (
                      <td key={c}>
                        <span className={"value " + signClass(asNumber(row[c]))}>
                          {fmtValue(row[c])}
                        </span>
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* ---- Recent trades ---- */}
      <div className="panel">
        <h2>Recent Trades ({trades.length})</h2>
        {trades.length === 0 ? (
          <p className="muted">No trades yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  {tradeColumns.map((c) => (
                    <th key={c}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {trades.map((row, i) => (
                  <tr key={i}>
                    {tradeColumns.map((c) => (
                      <td key={c}>
                        <span
                          className={
                            "value " +
                            (c.includes("pnl") ? signClass(asNumber(row[c])) : "")
                          }
                        >
                          {fmtValue(row[c])}
                        </span>
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* ---- Real-mode confirmation modal ---- */}
      {showRealModal && (
        <ModalOverlay onClose={() => !confirmBusy && setShowRealModal(false)}>
          <h2 style={{ color: "var(--red-bright)" }}>⚠ Enable REAL Trading</h2>
          <p className="muted">
            This will switch the engine from paper to <strong>real money</strong>{" "}
            trading. To proceed, type the phrase below exactly. The server may
            still reject this if it is not configured for real trading.
          </p>
          <p className="kv" style={{ fontSize: 13, color: "var(--text-bright)" }}>
            {CONFIRM_PHRASE}
          </p>
          <input
            autoFocus
            value={confirmText}
            placeholder="Type the confirmation phrase"
            onChange={(e) => setConfirmText(e.target.value)}
            style={{ width: "100%", marginTop: 4 }}
          />
          <div className="row" style={{ marginTop: 16, justifyContent: "flex-end" }}>
            <button
              className="ghost"
              disabled={confirmBusy}
              onClick={() => setShowRealModal(false)}
            >
              Cancel
            </button>
            <button
              className="danger"
              disabled={confirmBusy || confirmText !== CONFIRM_PHRASE}
              onClick={submitRealMode}
            >
              {confirmBusy ? "Submitting…" : "Enable Real Trading"}
            </button>
          </div>
        </ModalOverlay>
      )}

      {/* ---- Kill confirmation modal ---- */}
      {showKillModal && (
        <ModalOverlay onClose={() => !killBusy && setShowKillModal(false)}>
          <h2 style={{ color: "var(--red-bright)" }}>⛔ Kill Switch</h2>
          <p className="muted">
            This will <strong>flatten all positions</strong> and stop the
            engine immediately. This action cannot be undone.
          </p>
          <div className="row" style={{ marginTop: 16, justifyContent: "flex-end" }}>
            <button
              className="ghost"
              disabled={killBusy}
              onClick={() => setShowKillModal(false)}
            >
              Cancel
            </button>
            <button className="danger" disabled={killBusy} onClick={submitKill}>
              {killBusy ? "Killing…" : "Confirm Kill"}
            </button>
          </div>
        </ModalOverlay>
      )}
    </div>
  );
}

// Lightweight modal overlay using inline styles (no dedicated CSS class exists).
function ModalOverlay({
  children,
  onClose,
}: {
  children: ReactNode;
  onClose: () => void;
}) {
  return (
    <div
      onClick={onClose}
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(0,0,0,0.6)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        zIndex: 1000,
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="panel"
        style={{
          maxWidth: 480,
          width: "90%",
          marginBottom: 0,
          boxShadow: "0 10px 40px rgba(0,0,0,0.5)",
        }}
      >
        {children}
      </div>
    </div>
  );
}

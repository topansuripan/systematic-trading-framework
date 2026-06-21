import { useEffect, useState } from "react";
import { api, ApiError } from "../lib/api";
import ErrorBanner from "../components/ErrorBanner";

export default function Live() {
  const [status, setStatus] = useState<string>("…");
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<"paper" | "real">("paper");

  useEffect(() => {
    api
      .liveStatus()
      .then((s) => setStatus(s.status))
      .catch((e) =>
        setError(e instanceof ApiError ? e.message : String(e))
      );
  }, []);

  return (
    <div>
      <h1>Live Trading</h1>
      <ErrorBanner message={error} />

      <div className="panel">
        <h2>Status</h2>
        <p>
          <span className="badge queued">{status}</span>
        </p>
        <p className="muted">
          Live trading — not yet implemented (Phase 5). The controls below are a
          disabled mockup so the eventual layout exists.
        </p>
      </div>

      <div className="panel">
        <h2>Controls (mockup — disabled)</h2>
        <div className="row" style={{ alignItems: "center" }}>
          <div className="field">
            <label>Mode</label>
            <div className="btn-group">
              <button
                className={mode === "paper" ? "active" : "ghost"}
                disabled
                onClick={() => setMode("paper")}
              >
                Paper
              </button>
              <button
                className={mode === "real" ? "active" : "ghost"}
                disabled
                onClick={() => setMode("real")}
              >
                Real
              </button>
            </div>
          </div>

          <div className="field">
            <label>Engine</label>
            <button className="primary" disabled>
              ▶ Start
            </button>
          </div>

          <div className="field">
            <label>Emergency</label>
            <button className="danger" disabled>
              ⛔ Kill Switch
            </button>
          </div>
        </div>

        <div className="grid grid-auto" style={{ marginTop: 16 }}>
          <div className="metric-card">
            <div className="label">Open Positions</div>
            <div className="value">—</div>
          </div>
          <div className="metric-card">
            <div className="label">Daily PnL</div>
            <div className="value">—</div>
          </div>
          <div className="metric-card">
            <div className="label">Account Equity</div>
            <div className="value">—</div>
          </div>
          <div className="metric-card">
            <div className="label">Connection</div>
            <div className="value">—</div>
          </div>
        </div>
      </div>
    </div>
  );
}

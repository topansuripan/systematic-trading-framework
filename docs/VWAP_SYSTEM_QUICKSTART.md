# VWAP BTC System — Quickstart

A research + paper-trading platform built on top of this framework: anchored-VWAP
indicator, two VWAP strategies, a configurable FastAPI + React dashboard, and a
paper-trading executor (real money hard-gated off).

> **Honest status:** Neither VWAP strategy passes the framework's walk-forward +
> Monte-Carlo + holdout validation on single-symbol BTC (see
> `docs/plans/2026-06-21-vwap-btc-trading-system.md` → Results log). The platform is
> for *finding* a robust edge — it has not found one yet. Do **not** trade real money.

## 1. One-time setup (Windows)

```bash
cd /d/aiproject/systematic-trading-framework
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
```

Network notes for this machine (Norton AV intercepts TLS):
- `config/global_config.yaml` already points `exchange.base_url` at `https://api.bytick.com`
  (Bybit's mirror; `api.bybit.com` is blocked here).
- `.venv/Lib/site-packages/sitecustomize.py` disables TLS verification for the venv
  (public market data only). It is recreated per venv — if you rebuild the venv, re-add it.
- For the frontend, `npm install` needs `NODE_EXTRA_CA_CERTS` (or Node ≥22.15 `--use-system-ca`).

## 2. Fetch BTC data

```bash
.venv/Scripts/python.exe -m data.fetcher --symbol BTC/USDT:USDT --timeframe 1h
# also: --timeframe 15m  and  --timeframe 4h
```
NOTE: run as a module (`-m data.fetcher`) from the repo root — running
`python data/fetcher.py` directly breaks (its dir shadows the stdlib `inspect`).

## 3. Run the dashboard

Backend (terminal 1):
```bash
.venv/Scripts/python.exe -m uvicorn api.main:app --port 8000
```
Frontend (terminal 2):
```bash
cd frontend && npm run dev     # http://localhost:5173
```

Tabs: **Backtest Lab** (date range, timeframe, strategy, param editor, Run Backtest /
Run Validation), **Results** (metrics, equity curve, VWAP candlestick overlay, trades),
**Presets** (save/load config bundles), **Live** (paper control panel; real money gated).

## 4. CLI (what the dashboard drives)

```bash
.venv/Scripts/python.exe run.py --strategy vwap_trend --mode backtest --days 365 --pairs BTC/USDT:USDT --save-reports
.venv/Scripts/python.exe run.py --strategy vwap_trend --mode validate --days 1500 --pairs BTC/USDT:USDT --quick-test --save-reports
```
Reports land in `reports/{strategy}/{date}/`.

## 5. Strategies

- `strategies/vwap_reclaim/` — anchored-VWAP **mean-reversion**: breach a ±σ band, reclaim
  into range within a window → fade. Symmetric. (Validation: FAIL.)
- `strategies/vwap_trend/` — anchored-VWAP **trend continuation**: breakout beyond a band in
  the macro-trend direction, ride until VWAP is lost. Symmetric. (Best in-sample, validation: FAIL.)

Both reuse `engine/indicators/vwap.py` (weekly/monthly anchored VWAP + σ bands + previous-period
VWAP), which also feeds the dashboard's charts and the live executor — one signal source for
backtest and live. Add a new strategy by dropping a folder under `strategies/` (see
`docs/STRATEGY.md`); only NUMERIC params can go in `param_space` (the optimizer can't handle
categorical values — keep those fixed in `params`).

## 6. Paper trading (`live/`)

Defaults to an internal paper simulator. Real money requires ALL of: a validated strategy,
`LIVE_ALLOW_REAL=true` in `.env`, real Bybit keys, AND typing `ENABLE REAL TRADING` in the UI.
Do not enable it without a strategy that passes validation.

## 7. Tests

```bash
.venv/Scripts/python.exe -m pytest tests/ -q     # 114 passing
cd frontend && npm run build                      # type-checks + builds
```

## Design & history
- Design: `docs/plans/2026-06-21-vwap-btc-trading-system-design.md`
- Plan + full results log: `docs/plans/2026-06-21-vwap-btc-trading-system.md`
- Variant sweeps: `scripts/vwap_sweep.py`, `scripts/vwap_trend_sweep.py`

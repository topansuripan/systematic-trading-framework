# Design: VWAP-Reclaim BTC Trading System + Configurable Dashboard + Live Executor

**Date:** 2026-06-21
**Status:** Approved (brainstorming complete)
**Repo:** `systematic-trading-framework` (single-repo / "Approach A")

## Goal

Three connected goals on top of the existing `systematic-trading-framework`:

1. **A profitable automated BTC trading system**, with profitability *validated* by the framework's existing backtest + walk-forward + Monte Carlo harness before any real money is risked.
2. **A configurable dashboard** (good UI/UX) where everything is set from the UI: backtest date range (quick 30/90/180/365-day buttons + custom range), strategy selection, parameter editing, and saved indicator/calculation config presets.
3. **An anchored VWAP indicator** — weekly and monthly, with previous-period VWAP and ±σ bands — and a trading system built on it: price closes beyond a band (±2σ), reclaims back into range within a time window (default 4h), → entry. Symmetric long **and** short.

## Confirmed decisions

- **Direction:** symmetric **long + short** (long = dip below −2σ then reclaim; short = spike above +2σ then fail back).
- **Weekly vs monthly VWAP:** the **same** strategy code parameterized by `anchor` (`weekly`|`monthly`); surfaced in the UI as two presets ("VWAP Weekly" / "VWAP Monthly") = separate, toggleable, independently-optimizable systems.
- **Reclaim threshold:** close back **above the lower band** (re-enter channel) for longs / below the upper band for shorts. Parameterized; default = back-above-band.
- **Take profit:** default = exit at **VWAP** (mean reversion). Optional stretch target = opposite band.
- **Dashboard tech:** **FastAPI** backend + **React + Vite + TypeScript** frontend (TradingView lightweight-charts).
- **Base timeframe:** **configurable in the dashboard**, default **1h** (the 4h reclaim window converts to bars by timeframe).
- **Live execution:** **inside the same repo** (Approach A), in an isolated `live/` module; defaults to **paper** (Bybit testnet / internal sim), with a **guarded "Go Real" button** to switch to real funds. Hard risk caps + kill switch.
- **Deployment:** local on the user's Windows PC.
- This intentionally **overrides** the upstream framework's "NO live trading code" rule (documented deviation; user's fork).

## Architecture & repo layout

```
systematic-trading-framework/
├── engine/
│   └── indicators/
│       └── vwap.py          ★ anchored VWAP + bands + prev-period (Polars, shared)
├── strategies/
│   └── vwap_reclaim/        ★ strategy (long+short, weekly|monthly via param)
│       ├── signals.py          generate_signals() — reclaim state machine
│       └── config.yaml          params + param_space for walk-forward
├── api/                     ★ FastAPI backend (drives run.py)
│   ├── main.py
│   └── jobs.py                 async job runner + progress/log streaming
├── frontend/                ★ React + Vite + TypeScript dashboard
│   └── src/ (Backtest Lab · Results · Presets · Live)
├── live/                    ★ ISOLATED live executor (Bybit via CCXT)
│   ├── runner.py               bar loop → same generate_signals() → orders
│   ├── risk.py                 risk caps + kill switch
│   └── broker.py               paper(testnet)/real order placement
├── config/
│   ├── global_config.yaml      (extend: live block, base timeframe)
│   └── presets/             ★ saved config bundles
├── .env                     ★ Bybit keys (real + testnet) — gitignored
└── run.py / data/ / visualization/   (existing, reused)
```

**Single source of truth:** `strategies/vwap_reclaim/signals.py` generates signals for **both** the backtester and the live executor — what is validated is exactly what trades. A parity check replays live decisions against the backtest to confirm no drift.

## Component design

### 1. Anchored VWAP indicator (`engine/indicators/vwap.py`, pure Polars)

- Typical price `TP = (high + low + close) / 3`.
- Anchor key: weekly = `(year, iso_week)`, monthly = `(year, month)` from timestamp.
- Within each period: `VWAP = cumsum(TP × volume) / cumsum(volume)`.
- Bands (volume-weighted std, reset per period):
  `variance = cumsum(volume × TP²)/cumsum(volume) − VWAP²`; `band = VWAP ± n·√variance`.
- Previous-period VWAP: final VWAP of the prior completed period, carried forward (last-per-group → shift → forward-fill) as a flat reference line.
- No look-ahead: cumulative within period uses only past+current bar; previous-period uses only completed periods; backtester shifts signals +1 bar. Verified by unit tests.

### 2. Strategy (`strategies/vwap_reclaim/`)

`generate_signals(data: pl.DataFrame) -> pl.DataFrame` returns the `signal` column (1/-1/0), per `BaseStrategy` contract.

Reclaim state machine (vectorized, forward-fill state per `docs/STRATEGY.md`, no cumsum bugs):
- **Long:** close < lower band (breach, arm) → within `reclaim_window_hours` close back above lower band → signal +1 (enters next bar). Window expiry without reclaim → disarm.
- **Short:** mirror with upper band → signal −1.

Exits via existing `engine/order_manager.py`:
- TP: return to VWAP (default) | opposite band.
- SL: `VWAP − sl_band_mult·σ` (long) / `+` (short), default 3σ; ATR alternative.
- Time stop: `max_hold_hours` (default 24h).

Parameters & `param_space` (walk-forward):

| Param | Default | Optimized over |
|---|---|---|
| `anchor` | weekly | weekly / monthly (separate runs) |
| `band_mult` | 2.0 | 1.5 / 2.0 / 2.5 |
| `reclaim_window_hours` | 4 | 2 / 4 / 6 |
| `reclaim_target` | band | band / vwap |
| `tp_target` | vwap | vwap / opposite_band |
| `sl_band_mult` | 3.0 | 2.5 / 3.0 / 3.5 |
| `max_hold_hours` | 24 | 12 / 24 / 48 |
| `direction` | both | both / long / short |

### 3. Dashboard

**FastAPI backend (`api/`)** — thin layer over `run.py`:
- `GET /strategies`, `GET/PUT /strategies/{name}/config`
- `GET /data/status`, `POST /data/fetch`
- `POST /backtests` (strategy, mode backtest|validate, date range, timeframe, param overrides → `job_id`), `GET /backtests/{job_id}` (status + logs + progress)
- `GET /reports/{strategy}/{ts}` (metrics, equity, trades)
- `GET /charts/vwap` (OHLCV + VWAP + bands + prev-period VWAP)
- `GET/POST/DELETE /presets`
- `GET /live/*`, `POST /live/{start,stop,mode,kill}`
- Long runs (`validate` = WFO + 10k Monte Carlo) execute as async background jobs with a registry; UI polls for progress/logs.

**React frontend (`frontend/`)** — Vite + TS, dark theme, TradingView lightweight-charts. Tabs:
- **Backtest Lab:** date range (30/90/180/365 + custom), timeframe (default 1h), strategy selector, auto-generated param editor (from `param_space`), Run Backtest / Run Validation + progress/log panel.
- **Results:** metric cards (return, Sharpe, Sortino, max DD, win rate, profit factor, expectancy; + WFE/CV and pass/fail vs the 8-metric standard for validation); equity + drawdown; candlestick chart with VWAP + ±σ bands + prev-period VWAP + trade markers; paginated trade log.
- **Presets:** save/load/delete named bundles `{strategy, params, timeframe, date range, band/anchor settings}` → `config/presets/`.
- **Live:** see below.

### 4. Live executor (`live/`)

- Loop keyed to closed bars: fetch latest candle → compute signals via the **same** `signals.py` → desired position → reconcile vs actual → place/cancel entry + TP/SL/time-stop orders → persist state (SQLite) for the dashboard.
- **Paper (default):** Bybit testnet (real mechanics, fake money); internal fill simulator fallback. **Real:** mainnet with `.env` keys.
- Switching to real: guarded "Go Real" button (confirm modal + typed confirmation); mode persisted across restarts.
- Risk rails (`live/risk.py`), enforced before every order:

  | Rail | Default | On breach |
  |---|---|---|
  | Per-trade risk | 1% equity | reject/resize |
  | Max position notional / leverage | configurable | reject |
  | Daily loss limit | 3% equity | halt + flatten |
  | Max concurrent positions | 1 | reject new entries |
  | Kill switch | — | flatten + stop |

- Reconnect/retry on network drops; order failures logged & surfaced, never swallowed.
- **Live tab:** status (paper/real, running, heartbeat), position & live PnL, open orders, recent trades, editable caps, guarded paper⇄real toggle, kill switch.

## Data flow

`data/fetcher.py` → Parquet (`data/raw/`) → consumed by: (a) backtester via `run.py`; (b) charts via `GET /charts/vwap`; (c) live executor incrementally each bar. Signals come from one place (`signals.py`) for backtest and live.

## Error handling

- API validates inputs (date ranges, params within `param_space` bounds), surfaces `run.py` errors/logs to the UI.
- Live executor: reconnection/retry, explicit order-failure handling, daily-loss halt and kill switch.
- No silent failures anywhere.

## Testing

- VWAP indicator: unit tests on fixtures (per-period cumulative reset at week/month boundaries, band math, prev-period carry-forward, no look-ahead).
- Reclaim state machine: unit/property tests (long & short, window edge cases, disarm).
- Strategy: backtest smoke test on a fixed BTC data slice.
- API: endpoint tests.
- Live executor: tested against Bybit testnet + deterministic paper-sim fixtures; live-vs-backtest parity test.
- Framework rules respected: **Polars only (no pandas)**, no hardcoded values, no leftover TODOs.

## Phasing

| Phase | Deliverable | Proves |
|---|---|---|
| 1 | VWAP indicator module + unit tests | math correct, no look-ahead |
| 2 | `vwap_reclaim` strategy + backtest/validation | **is it profitable?** |
| 3 | FastAPI backend | UI can drive backtests |
| 4 | React dashboard | configurable UI (Goal 2) |
| 5 | Live executor (paper/testnet) + Live page + risk caps | safe live behavior |
| 6 | Guarded "Go Real" + parity check | real money, carefully |

## Risks & unknowns

- **Profitability is an outcome, not a feature.** The harness can *reject* a non-robust VWAP strategy (WFE/CV/Monte Carlo). It may take iterations; profitability on BTC perps after fees is not guaranteed and must be empirically discovered.
- Anchored-VWAP correctness in Polars (per-period reset, volume-weighted std, prev-period carry) is the hard technical part — must avoid look-ahead leak.
- "Within 4 hours" only makes sense on a sub-4h base timeframe; bar math is timeframe-dependent and parameterized.
- Dashboard-triggers-backtest turns the read-only viewer into an executor — handled via async jobs.
- Live trading carries real-money risk; mitigated by paper-first, guarded real toggle, and hard caps.

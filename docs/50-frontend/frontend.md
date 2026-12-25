---
title: Frontend
area: frontend
type: spec
status: locked
tags: [area/frontend, type/spec, status/locked]
up: "[[Frontend-MOC]]"
related: ["[[websocket-protocol]]", "[[live-data-pipeline]]", "[[historical-data]]"]
---

# Frontend

A Next.js/TypeScript app reusing `algo_engine/frontend_stack` components, plus a new
**Capture Monitor** dashboard that visualizes what is being saved to disk. Everything
tied to execution, strategies, and risk is dropped.

## Stack (from algo_engine)

- Next.js 16, React 19, TypeScript 5
- Tailwind CSS 4
- `@tanstack/react-virtual` (virtualized tables)

## Pages

- **`/monitor` — Capture Monitor (new, the "data saving" view).** Per-underlying status,
  global panels, and continuously refreshed capture history across live + archive storage.
- **`/login` — Downloader initialization.** Read-only token retrieval/validation
  and automatic capture-readiness progress; no broker credentials or TOTP input (the
  risk-free rate is fetched daily). A panel of its own shows the Dhan token (when it came,
  until when it holds, when the next is due), what the candle job does now, and its hours.
- `/option-chain` — live option-chain table + status panel (reused).
- `/stocks` — live stock board and index-futures board (spot + 3 futures, live spread
  computed on read).
- `/candles` — the nightly Dhan candle job: what it downloads now, the evening step by step,
  the token and the day's hours, the week, and what needs a look. It asks `/api/candles` every 3 seconds while the job works.
- `/calendar` — holidays, special sessions and a manual token fetch.

## Capture Monitor (interactive data-saving dashboard)

Driven by a `capture-status` WS topic ([[websocket-protocol]]). Shows:

- **Per-underlying cards** (each index + the stock file): WS connected?, last tick
  time, frames written today, current file size, 1 Hz heartbeat (green if a frame was
  written in the last ~2 s), unmatched-tick counter.
- **Global panel:** total tokens subscribed, frames/sec, `MARKET_DATA` disk usage,
  today's file list with sizes, EOD-compression status.
- **Download history:** cumulative sessions/files/bytes and per-trading-date raw versus
  verified archive sizes, index sets, stock files, and current-session state. It polls
  `/api/capture/history` while the service runs.
- **Session/log stream:** connection events, reconnects, errors (observed in the browser on
  the `capture-status` and `session` topics).

## Components to reuse

| Component | Reuse | Change |
|---|---|---|
| `OptionChainTable.tsx` | ✅ | Show OI, Chg OI, Vol, Bid, Ask, LTP, Chg; Greeks/IV computed on read (optional columns) |
| `lib/wsTopicConnection.ts` | ✅ | As-is (topic WS with reconnect) |
| Historical / execution / strategy / backtest / risk components | ❌ | Not ported |

## Option-chain columns

CALLS and PUTS show **OI, Chg OI, Volume, Bid, Ask, LTP, Chg**, IV and the Greeks. Greeks/IV
are **not in the feed**; the backend computes them for display from raw + the day's
risk-free rate ([[bin-format]]). ATM / spot-ATM row highlighting stays.

## Data flow

- The option-chain page consumes the tagged WS envelope `{ type, payload }` from
  `/ws/market-data` ([[websocket-protocol]]).
- `OptionGrid` = full keyframe, sent every second.
- Capture Monitor consumes `/ws/capture-status`.

## What we delete

Strategy building, live/backtest execution, positions, P&L, risk management, RBI-rate,
and settings that only served those flows.

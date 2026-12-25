---
title: Code-Map
area: map
type: code-map
status: living
tags: [area/map, type/code-map]
up: "[[Home]]"
related: ["[[Build-Status]]", "[[build-guide]]", "[[Architecture-MOC]]"]
---

# 🧩 Code Map — docs ↔ source

Maps each specification note to the module(s) that implement it and the tests that
cover it. Paths are relative to the repo root. See [[Build-Status]] for phase status.

> [!info] Shape
> `backend/` — Python 3.11+ (3.13 in the image) / FastAPI service (over 100 modules).
> `frontend/` — Next.js 16 + React 19 + Tailwind v4.
> `backend/tests/` — about 100 pytest modules, **about 1,500 tests**.

## Backend — package map

```
backend/app/
├── main.py                 FastAPI app: routers, /monitor, /ws/*, starts the daily automation
├── server.py               md-serve launcher (port from .env)
├── config.py               pydantic-settings (env), derived MARKET_DATA paths
├── session.py              transitional combined token cache + daily risk-free-rate state
├── session_service.py      session facade: token fetch + validation, AUTH_BLOCKED, legacy direct login
├── logging_config.py       central logging
├── bin_codec/              ← [[bin-structure-spec]] (the foundation)
│   ├── layout.py           primitives, enum tags, dtypes, column order, frame models
│   ├── writer.py           framed, header-once index/stock/index-F&O writers
│   ├── reader.py           scan → ts index, nearest-ts, ranges, mmap/.zst, truncation-safe
│   ├── scan.py             fast frame/timestamp scan, header axis + schema version
│   ├── quarantine.py       mislabelled v1 index frames, read as missing
│   └── compress.py         whole-file zstd L17, verified raw removal
├── kite/                   ← Kite integration
│   ├── auth.py             auth header plus legacy request-token exchange helper
│   ├── login.py login_flow.py   legacy direct login/TOTP/request-token exchange and md-login
│   ├── external_token.py   Kite token from the broker login service (via token_service/)
│   ├── external_rate.py    daily risk-free rate from Calspread, env fallback
│   ├── errors.py           recognises a rejected token
│   ├── instruments.py      instrument dump fetch/parse + daily archive
│   ├── ticks.py            full-tick field extraction (paise, OHLC, depth)
│   ├── ticker.py           KiteTicker → asyncio.Queue bridge
│   └── quotes.py           one-shot LTP quote (seeds ATM at bootstrap)
├── chain/                  ← [[option-chain-selection]]
│   ├── config.py           per-index config (step, tokens), VIX token
│   ├── filter.py           get_spot_atm, ATM ± 50 window, nearest-strike
│   ├── assembler.py        strike vector + token→role map
│   └── table.py            live L1 IndexTable (apply/snapshot)
├── stocks/                 ← [[stocks-capture]]
│   ├── board.py            CalSpread F&O board discovery + token routing
│   ├── depth.py            one stock's L5 depth for the API
│   └── matrix.py           live L5 StockMatrix (apply/snapshot)
├── index_fno/              ← [[live-data-pipeline]]
│   └── board.py matrix.py  index futures + spot, all indices in one file (L5)
├── bus/                    optional tick output to `market_data_bus/`, off by default
│   └── normalize.py protocol.py publisher.py session.py
├── capture/                ← [[live-data-pipeline]]
│   ├── engine.py           1 Hz snapshot engine, routing, async run loop
│   ├── writer_thread.py    thread-per-file writer (+ heartbeat)
│   ├── reconnect.py        FreshnessMonitor (drives recovery), StallDetector, ReconnectPolicy
│   ├── feed_health.py      transport / artifact / content → one classification
│   ├── subscription.py     token count against the broker's limits
│   ├── snapshot.py         the immutable 1 Hz hand-off
│   ├── maintenance.py      release drain lease
│   ├── monitor.py          CaptureMonitor telemetry (per-underlying + global)
│   ├── broadcaster.py      reconstructs Greeks → pushes MarketHeader/OptionGrid/StockBoard
│   ├── bootstrap.py        wire instruments→chains+board→engine/monitor/broadcaster→ticker
│   └── run.py              md-capture CLI (resume→bootstrap→run→EOD)
├── ws/                     ← [[websocket-protocol]]
│   ├── protocol.py         tagged-envelope builders
│   └── routes.py           ConnectionManager + /ws/{topic}
├── api/
│   ├── auth.py             /api/auth/status · /login · /login-url
│   ├── capture.py          CaptureController + status/history/maintenance APIs
│   └── calendar.py candles.py health.py stats.py status.py   /api/calendar · /api/candles · /health · /api/stats · /api/status
├── ops/                    ← [[operations-runbook]]
│   ├── automation.py       the day: token → start capture → stop → EOD
│   ├── calendar.py         IST trading date + session phase
│   ├── market_overrides.py the operator's holidays and special sessions
│   ├── sessions.py         derivatives/cash sessions: when a frame is owed
│   ├── eod.py              stop→verify→compress sweep, stale-raw prune
│   ├── completeness.py reconcile_session.py   the archive against the schedule
│   ├── incidents.py incident_timeline.py session_outcome.py session_report.py   each day's losses and causes
│   ├── stats_store.py      persisted statistics JSON
│   └── retention.py        storage/history reports + .zst integrity check
├── candles_dhan/           ← [[dhan-candles-plan]] (its own container; imports only token_service)
│   └── nightly/            each night's files beside FYERS', compared until the handover
├── token_service/          ← [[broker-session-authentication]] (one token API client for both brokers)
├── historical/             ← [[historical-data]] (a library; nothing runs it)
│   ├── intervals.py windows.py request.py limiter.py client.py assembly.py jobs.py
└── reconstruct/            ← [[reconstruction]]
    ├── bs.py               Black-Scholes price/Greeks/IV (algo_engine parity)
    ├── greeks.py           per-frame IV+Greeks from stored raw + risk-free rate
    ├── metrics.py          ATM / max-pain / PCR
    └── spreads.py          CalSpread live/daily spread + summary
```

## Frontend — map

```
frontend/
├── app/{layout,page}.tsx           shell + landing
├── app/monitor/page.tsx            Capture Monitor        ← capture-status, session
├── app/option-chain/page.tsx       chain + Greeks table   ← market-data
├── app/stocks/page.tsx             F&O board + spreads    ← stocks
├── app/calendar/page.tsx           holidays + special sessions   ← /api/calendar
├── app/candles/page.tsx            the nightly Dhan candle job   ← /api/candles
├── app/login/page.tsx              downloader init/status view   ← /api/auth
├── components/                     NavBar, SessionBadge, ConnectionDot, OptionChainTable, StockDepthPanel,
│                                   monitor/, calendar/, operator-events/, ui/
├── hooks/                          polling, useMonitorTelemetry, useSessionPages
└── lib/                            wsTopicConnection, wsTypes, useTopic, api, config, numberFormat
```

## Spec → code → tests

| Spec note | Module(s) | Tests |
|-----------|-----------|-------|
| [[bin-structure-spec]] | `bin_codec/*` | `test_layout`, `test_writer`, `test_roundtrip`, `test_compress` |
| [[reconstruction]] | `reconstruct/*` | `test_reconstruct_bs`, `test_reconstruct_metrics` |
| [[option-chain-selection]] | `chain/*` | `test_chain`, `test_table_matrix` |
| [[stocks-capture]] | `stocks/*` | `test_board`, `test_table_matrix` |
| [[live-data-pipeline]] | `kite/{ticks,ticker}`, `capture/*`, `chain/table` | `test_ticks`, `test_ticker`, `test_capture`, `test_monitor` |
| [[websocket-protocol]] | `ws/*`, `capture/broadcaster`, `frontend/lib/ws*` | `test_ws_protocol`, `test_ws_routes`, `test_broadcaster` |
| [[dhan-candles-plan]] | `candles_dhan/*`, `token_service/*` | `test_dhan_*`, `test_token_service` |
| [[historical-data]] | `historical/*` | `test_historical_core`, `test_historical_assembly`, `test_historical_jobs` |
| [[operations-runbook]] | `ops/*`, `main.py`, `capture/{bootstrap,run}`, `api/capture` | `test_calendar`, `test_daily_automation`, `test_sessions`, `test_eod`, `test_bootstrap`, `test_capture_run`, `test_capture_api` |
| [[config-and-env]] / [[session-state]] | `config.py`, `kite/{external_token,external_rate,login,quotes}`, `session*`, `api/auth` | `test_config`, `test_external_token`, `test_external_rate`, `test_login`, `test_auth_api`, `test_quotes` |
| [[data-retention]] / [[failure-modes]] | `ops/retention`, `bin_codec/{reader,compress}` | `test_retention`, `test_roundtrip` |

---
title: Build-Status
area: map
type: dashboard
status: living
tags: [area/map, type/dashboard, area/build]
up: "[[Home]]"
related: ["[[build-guide]]", "[[Code-Map]]", "[[progress-log]]"]
---

# 📊 Build Status

> [!success] Overall — capture, dashboard and releases built (0.3.2)
> Phases 0–7 are implemented and tested and the Next.js frontend is built. The Kite token comes
> from the broker login service; same-token handling and `AUTH_BLOCKED` are built. Legacy direct
> login remains for recovery, with password login off by default.
> **Backend: about 1,500 tests, ruff clean.** **Frontend: `next build` + `eslint` clean.**
> The tests need no Kite credentials: live paths (WS/REST) are covered by mocks/fixtures + a
> synthetic tick stream.

## Phases

| Phase | Scope | Status | Key modules |
|------:|-------|:------:|-------------|
| 0 | Scaffold (FastAPI, config, `/health`) | ✅ | `main.py`, `config.py` |
| 1 | **BIN codec** (foundation) | ✅ | `bin_codec/*` |
| 2 | Kite integration + discovery | ✅ | `kite/{auth,instruments}`, `chain/*`, `stocks/board` |
| 3 | Live capture (1 Hz) | ✅ | `kite/{ticks,ticker}`, `chain/table`, `stocks/matrix`, `capture/*` |
| 4 | Capture Monitor + WS | ✅ | `ws/*`, `capture/{monitor,broadcaster}`, `frontend/` |
| 5 | EOD compression + rollover + session | ✅ | `ops/{automation,calendar,sessions,eod}`, `session_service` |
| 6 | Historical downloader (library, not wired) | ✅ | `historical/*` |
| 7 | Reconstruction + hardening | ✅ | `reconstruct/*`, `ops/retention`, `logging_config` |

## Follow-on work (post-plan)

| Item | Status | Notes |
|------|:------:|-------|
| algo_engine cross-verification | ✅ | parity confirmed; 3 BS gaps fixed → [[change-log]] |
| Next.js frontend (`/monitor`, `/option-chain`, `/stocks`, `/candles`, `/calendar`, `/login`) | ✅ | ported from `algo_engine/frontend_stack` |
| WS broadcaster (Greeks-enriched) | ✅ | `capture/broadcaster.py` |
| Legacy direct login (env creds + terminal TOTP) | ⚠️ | `kite/login.py` (`md-login`); for recovery, password login by the server off by default |
| Kite token from the broker login service, startup resume, `AUTH_BLOCKED`, status UI | ✅ | `token_service/`, `kite/external_token.py`, `session_service.py` |
| Live capture bootstrap (`md-capture` + `/api/capture`) | ✅ | validated session→instruments→chains+board→ticker→1 Hz engine, broadcasting |
| Live end-to-end against real Kite creds | ✅ | checked against the 2026-08-07 session → [[live-data-pipeline]] |
| Docker-compose (backend + frontend) | ✅ | `compose.yaml`, `release_manager/stacks/data_downloader/` |
| Nightly 1-minute candles from Dhan | ✅ | runs since 25 December 2026; writes day files once `DHAN_CANDLES_FROM` is set → [[dhan-candles-plan]] |

## Definition-of-Done gates (met)

- [x] `.bin` round-trips losslessly and re-indexes after zstd → `test_roundtrip`, `test_compress`
- [x] Byte-level header check → `test_writer`
- [x] Live L1/L5 apply → snapshot → file grows → replay → `test_capture`
- [x] Greeks match reference within tolerance; IV round-trips → `test_reconstruct_bs`
- [x] Historical job resumes without duplicate rows → `test_historical_jobs`
- [x] Legacy login flow (mocked) + `/api/auth` → `test_login`, `test_auth_api`; token from the
  login service → `test_external_token`, `test_session_refresh`, `test_recovery_and_auth_alarms`
  ([[broker-session-authentication]])

_Run:_ `cd backend && pytest` · `cd frontend && npm run build && npm run lint`

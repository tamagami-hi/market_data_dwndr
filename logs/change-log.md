---
title: Change Log
area: logs
type: log
status: living
tags: [area/logs, log/change, status/living]
up: "[[Logs-MOC]]"
related: ["[[decisions-and-open-questions]]", "[[progress-log]]"]
---

# Change Log

Design decisions and notable changes. Newest first.

---

## 2026-12-25 — Nightly 1-minute candles from Dhan
- A job of its own, `app/candles_dhan/`, carries StrategySpace's candle files on when
  FYERS' plan ends (about 2 January 2027). It writes the same files, byte for byte, with
  names built by rule from Dhan's list ([[dhan-candles-plan]]).
- It runs in its own container (`candles`, switched on by `COMPOSE_PROFILES=candles`) with
  the candle folder's owner as its user. Without the switch the resolved compose file is
  the same as before.
- The request to the token API moved to `app/token_service/`, shared by Kite and Dhan. The
  Kite path's behaviour and tests are unchanged.
- The backend ignores the `DHAN_` values on purpose: a wrong one must not stop capture.
- No request leaves in the market's hours of a trading day: the check sits in the client
  itself. The status counts each week: due, held, missing and why.
- What was tested, and what only real answers can show:
  [[dhan-candles-tests-2026-12-25]].

## 2026-12-25 — The operator's new hours, the token on the page, a nightly comparison
- On a trading day the candle job asks from the token at 08:31:37 until 09:00 and from 16:00
  until 06:00 the next morning. On a holiday or a weekend it may use the entire day. Before,
  it stopped at 08:55 and went through the whole night.
- The night leaves 4,300 requests for the minutes between the token and nine.
- The dashboard's pages "Downloader" and "Dhan Candles" say when the Dhan token came, how long
  it holds, when the next is due, and the day's hours. The token itself never leaves the job.
- Until `DHAN_CANDLES_FROM` each night's files are also made in a side folder and compared with
  FYERS' files of the day; a short report a night says how far the prices are apart and what
  is in the way of the handover ([[dhan-candles-plan]], section 6).
- After v0.6.0: how far the evening is, on "Dhan Candles" and "Downloader", is counted from the
  job's store at the start of each run and no longer from the process alone, so a restart does
  not send it back to zero.
- The candle job no longer holds a whole step's candles in memory. On 25 December the kernel ended
  it twice at its 1.5 GB limit, while it asked 90 days of every share (1.3 MB each); Docker
  started it again and nothing was lost. With 1,000 such shares it now takes 94 MB, not 1,353.
- After the comparison's rehearsal on 23 and 24 December: a volume more than 2% apart stands in
  the way of the handover too, highs and lows are judged by how far apart they are, and a last
  price is no longer held against Dhan where Dhan counted the later trades. Chains that one
  side cannot have are named once and are no fault.
- After v0.6.1: "Downloader" and "Dhan Candles" say for three days when the candle job restarted
  by itself, and what it was doing. Before, only the server's journal knew. A stop that was asked
  for, by a deploy or by the server going down in order, leaves a mark and is not told.

## 2026-12-25 — The operator sets the candle job's requests a day
- "Downloader" has a form for it, with the operator key like every change: 60,000 to 120,000 a
  day. It starts at 100,000, Dhan's own number, in place of 80,000 fixed in the code. The job
  looks at it at every request; one that waits for midnight goes on within 15 seconds.
- Over 100,000 one request goes first. If Dhan does not answer it, nothing more is asked that
  day ([[dhan-candles-plan]], section 2).
- On a day without a market the job rests from 07:30 until the token at 08:31:37, while the
  operator logs in. Before, it ran through and would have fetched a token at about 07:58. The
  hours of a trading day stay.

## 2026-12-25 — After the candle job's trial
- The trial passed and the job was switched on ([[dhan-candles-trial-2026-12-25]]).
- The job follows the holidays and special sessions entered on the dashboard. The backend
  leaves a copy of them in `MARKET_DATA/_calendar`, which the job's container has to read only.
- It asks 2.5 requests a second, not 2.7: Dhan refused it after about 9,340 within an hour.
  The refusals of one hour slow it once, no longer each time.
- Every evening it asks each live future for the days that are in no file yet. From
  `DHAN_CANDLES_FROM` on it adds them to FYERS' files, whose header then says `fyers+dhan`.
- The dashboard has a page "Dhan Candles": what the job downloads now, how far the evening
  and the week are, and what needs a look.
- Its test of whose candles a live future holds no longer takes a thin contract for a copy.
- Four unused items were removed ([[cleanup-candidates-2026-12-25]]).

## 2026-12-25 — Documents checked against the code
- Every document outside the dated records was read against the code and corrected. Who holds
  the Kite token is now told the same everywhere (the broker login service, decision 16);
  sizes, times, routes, pages and folders are today's.
- Old designs and records got one status line each. No file was removed.

## 2026-07-21 — Unattended token recovery and boot lifecycle completed
- Kite REST/WebSocket authentication failures now stop and flush capture, invalidate
  only the exact rejected daily session, and return automation to the existing secure
  broker polling path; replacement tokens resume capture without a backend restart.
- Added validated `MARKET_HOLIDAYS` configuration to every runtime trading calendar.
- Added a Docker Compose systemd unit ordered after Tailscale, Docker, networking, and
  required storage mounts; it starts existing release images after preflight checks.

## 2026-07-21 — Operator-auth layer removed
- Removed the separate operator token, unlock endpoint, HttpOnly browser session,
  HTTP middleware, WebSocket cookie gate, and frontend unlock screen for the private
  home-VPS deployment.
- `FRONTEND_URL` remains the CORS/WebSocket Origin allow-list; host-level loopback or
  Tailscale access is the deployment boundary. Kite login, shared-token polling,
  scheduling, capture, and release-maintenance authentication are unchanged.
- Removed browser Start/Stop capture endpoints and controls; the market-hours scheduler
  exclusively owns normal capture lifecycle. Replaced Start login with automatic broker
  fetch/validation progress, and added per-session live/archive download history.

## 2026-07-21 — Phases 2–7 implemented (full backend build)
- Built the entire capture pipeline on `ai-dev/made` per the locked specs, batch-by-batch
  with tests + ruff after each: Kite auth/instruments/discovery, chain filter/assembler,
  stock board, KiteTicker→asyncio bridge, L1/L5 tables + matrix, 1 Hz capture engine +
  writer threads + reconnect/stall policy, WS tagged-envelope protocol/routes + Capture
  Monitor, trading calendar/scheduler + EOD sweep + session resume, historical downloader
  (intervals/windows/limiter/client/assembly/jobs), and reconstruction (BS Greeks/IV,
  chain metrics, CalSpread spreads).
- No schema/format decisions changed — specs implemented as-is. Non-schema choices:
  price sentinels 0 for empty depth; VIX token fans out to all index tables; `/monitor`
  shipped as a standalone dependency-free dashboard (algo_engine Next.js components are
  not in this repo, so the reused option-chain/stocks pages are deferred).

## 2026-07-21 — Build started: Phase 0 scaffold + Phase 1 BIN codec landed
- Implemented the `backend/` FastAPI scaffold and the full integer-native BIN codec
  (`app/bin_codec/{layout,writer,reader,compress}.py`) exactly per
  [[bin-structure-spec]]. No format/schema decisions changed — the spec was
  implemented as-is (schema_version = 1).
- Implementation choices (non-schema): little-endian NumPy dtypes so `tobytes()` is the
  wire layout; raw `.bin` read via `mmap`, `.zst` via whole-stream decompress; reader
  returns raw integers (paise→rupees kept as an explicit separate step so round-trips
  stay bit-exact); verified raw removal after compression.
- Marked Phase 0 (minus deferred frontend) and Phase 1 batches done in [[build-guide]].

## 2026-07-21 — Branch setup: main (baseline/default) + ai-dev/made (working)
- Created `main` as the stable/default baseline and `ai-dev/made` as the active
  development branch. Phase work lands on `ai-dev/made` and PRs into `main`.
- Documented the git/PR workflow in a hand-over note (removed on 25 December 2026).

## 2026-07-21 — Gap docs + build guide added; vault completed
- Added [[build-guide]] (phase/batch checklist with DoD gates), the `60-operations`
  domain ([[operations-runbook]], [[config-and-env]], [[session-state]],
  [[failure-modes]], [[data-retention]]), [[testing-strategy]], and [[reconstruction]].
- New MOCs [[Operations-MOC]] + [[Quality-MOC]]; Home/Overview/Data-Storage/Tags updated.
- Knowledge base is now complete; ready to branch + push.

## 2026-07-21 — Knowledge base reorganized into an Obsidian vault
- Moved 17 flat docs into domain folders under `docs/`; added YAML frontmatter,
  wikilinks, and tags. Created `logs/` and `repo-map/` (MOCs). See [[Home]].

## 2026-07-21 — Depth levels locked: indices L1, stocks L5
- Rationale + sources in [[depth-level-research]]. Affects [[bin-structure-spec]],
  [[stocks-capture]].

## 2026-07-21 — Numeric types → integer-native (lossless)
- Prices as `i64` paise, quantities/OI `u64`, orders `u32`; risk-free rate the only `f64`.
- Replaces the earlier `f64` plan. See [[lossless-and-precision]], [[bin-structure-spec]].

## 2026-07-21 — Greeks/IV not stored; risk-free rate stored in header
- Greeks reconstructed on read (Black-Scholes + stored risk-free rate). Risk-free rate entered
  manually at login. Means files are **not** the byte-identical `algo_engine` structs.
  See [[bin-format]].

## 2026-07-21 — Format engine: struct + NumPy + zstandard
- Dropped msgpack/bincode-lib/Parquet ideas. Historical uses the same `.bin` format.
  See [[tech-stack-and-efficiency]].

## 2026-07-21 — Scope, cadence, universe
- 1 Hz capture; indices NIFTY/BANKNIFTY/FINNIFTY/SENSEX (no MIDCPNIFTY/BANKEX); full
  F&O stock board; KiteTicker; `.env` api key+secret + daily login. See
  [[decisions-and-open-questions]].


## 2026-07-21 — Cross-verified against algo_engine Rust source
- Cloned `tamagami-hi/algo_engine` and diffed the Python ports against the Rust
  reference (`oc_maker/table/{filter,assembler}.rs`, `bs_models.rs`, `utils.rs`,
  `metrics/calculations.rs`, `historical/orchestrator/bin_export.rs`,
  `stream/ingestion.rs`).
- **Confirmed parity:** ATM window + nearest-strike-on-tie, per-1% Greek normalization
  (vega/100, rho/100) + per-day theta (/365), max-pain/PCR aggregation, reconnect policy
  (5s→300s, 20 attempts, exponential), and header-once + per-date sequence in bin export.
- **Fixed 3 parity gaps** in `reconstruct/`: time-to-expiry now uses **365.25** days/yr
  (was 365) with a `1e-5` maturity floor; the IV intrinsic-value guard now uses
  algo_engine's combined tolerance `max(intrinsic·0.5%, ₹0.50)`; added a **VIX-derived
  fallback IV** when the solve fails within tolerance.
- **Intentional (kept) divergences:** `.bin` stores raw only — no IV/Greeks/change_in_oi
  columns (algo_engine persists derived Greeks); custom struct packing instead of bincode;
  per-index ATM step (50/100) instead of a hardcoded 50. All match the market_data_dwndr
  locked specs.


## 2026-07-21 — Automated Kite login (env-seeded creds + terminal TOTP)
- Added a headless Kite login (`app/kite/login.py`, `md-login` entrypoint) that
  automates algo_engine's OAuth flow: `/api/login` → `/api/twofa` (TOTP) →
  `/connect/login` redirect → `request_token` → `/session/token` exchange, persisting
  today's `access_token` + risk-free rate to session state.
- Credentials are **seeded from the environment** (`KITE_USER_ID`, `KITE_PASSWORD`,
  optional `KITE_TOTP_SECRET`, `RISK_FREE_RATE`) rather than a database (algo_engine
  keeps them encrypted in Postgres). The **TOTP is taken from the terminal** when no
  secret is configured; otherwise it is generated via `pyotp`.
- Outbound Kite calls go through one client that can bind a **static source IP**
  (`KITE_STATIC_IP`) or use a proxy (`KITE_HTTP_PROXY`) to meet Kite's static-IP
  whitelist requirement (Apr 2026).
- Only `backend/.env.example` is maintained in-repo (real `.env` provided at deploy).

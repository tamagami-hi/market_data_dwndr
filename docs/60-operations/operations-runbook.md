---
title: Operations Runbook
area: operations
type: spec
status: locked
tags: [area/operations, type/spec, status/locked]
up: "[[Operations-MOC]]"
related: ["[[config-and-env]]", "[[session-state]]", "[[failure-modes]]", "[[live-data-pipeline]]", "[[build-guide]]"]
---

# Operations Runbook

The daily lifecycle of the capture service.

> **Implementation status:** This note describes the current service. The distributed target
> is in [[broker-session-authentication]]; see also [[Build-Status]].

## Time & timezone

- The exchange operates in **IST (Asia/Kolkata)**.
- Timestamps are **stored as Unix epoch milliseconds (UTC)** in every frame; the UI
  converts to IST for display. File dates (`<YYYY-MM-DD>.bin`) use the **IST trading
  date**.

## Market calendar & hours

- **Configured downloader window:** 09:10–15:40 IST, as the `.env` templates set it
  (`CAPTURE_START_TIME`/`CAPTURE_END_TIME`). Capture stops and writers flush at the 15:40
  boundary; compression follows at 15:42 (`EOD_TAIL_SECONDS`).
- **Session authority:** the broker login service owns Kite login and the active access token.
  Do not infer token rotation from the clock or trading-date rollover.
- **Holidays:** trading holidays vary; keep `MARKET_HOLIDAYS` current, or enter them on the
  dashboard's `/calendar` page, which also takes special sessions. On holidays the service
  idles (no files created). The candle job follows the same page.
- The scheduler captures only during its configured window; it rolls files and
  compresses at/after close.

## Token synchronization

1. Until 08:30 the backend remains idle and does not call the token API.
2. From 08:30 until 09:00 it polls the broker login service's token API at
   the env-seeded interval, and again from 09:10 if it still has no token. This retrieves the
   existing token; it does not log in or create a new one. A returned token is validated with
   Kite before persistence.
3. At 09:10 capture starts automatically once today's token and risk-free rate are
   available. The risk-free rate is fetched daily from the calspread broker (env
   `RISK_FREE_RATE` is the fallback).
4. If the service has no token yet, `/api/auth/status` reports `NO_SESSION`. An
   administrator must log the account in from the broker login dashboard.
5. For a late market-day start, the backend validates the newest saved token first. If
   Kite rejects it, the backend asks the token API; a token from there that Kite rejects too
   means `AUTH_BLOCKED` until an administrator logs the account in again.

## During the session

- Watch the **Capture Monitor** ([[frontend]]): per-underlying WS health, frames
  written, file sizes, 1 Hz heartbeat, disk usage.
- Recovery is automatic: the ticker reconnects, after 10 s without fresh data the socket is
  replaced, and after 60 s the process restarts ([[live-data-pipeline]]).
- Feed reconnects reuse the same API key/access-token pair. Only a process restart over a dead
  feed first asks whether there is a different token.
- API ingestion and BIN persistence are the protected hot path. Frontend WS updates
  are best-effort and may be delayed or coalesced for slow clients; they never apply
  backpressure to market-data fetching or disk writes.

## End of day (from 15:40 IST)

1. Capture engine stops subscribing; writers flush and close today's files.
2. **EOD compression sweep** (from 15:42): each `<date>.bin` under `MARKET_DATA_PATH` is written to
   the same relative path plus `.zst` under `ARCHIVE_DATA_PATH` (zstd L17). The raw is
   removed only after destination-side verification ([[bin-format]]).
3. Instrument-master archive for the day is retained under `_instruments/`.
4. Session state for the day is finalized.

## Restart mid-day

- On restart, the service loads session state ([[session-state]]): reuses the day's
  `access_token` + risk-free rate and **appends** to today's already-open files (header is
  written only when a file is empty). No re-prompt, no duplicate headers.

## Authentication blocked

Use this procedure only for an explicit Kite authentication rejection, not for a stale or
disconnected feed:

1. Confirm `/health` or `/api/auth/status` reports `AUTH_BLOCKED`.
2. Do not loop-restart the backend or request a “refresh”; the broker login service will return
   the same token.
3. Have an administrator log the account in again from the broker login dashboard.
4. Inside the polling and capture windows the backend picks up the changed token by itself,
   validates it, and starts capture. At another hour of a trading day, use the token fetch on
   the `/calendar` page.
5. Confirm market-data timestamps advance. Never paste or log the access token.

See [[config-and-env]].

## Shutdown

- Graceful stop flushes and closes all writers before exit. It does not compress; the
  scheduler does that after the close.

## Related failure handling

See [[failure-modes]] for disk-full, explicit Kite authentication rejection, stall/reconnect, and
truncated-file recovery.

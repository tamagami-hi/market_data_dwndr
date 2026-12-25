---
title: Config & .env Reference
area: operations
type: spec
status: locked
tags: [area/operations, type/spec, status/locked]
up: "[[Operations-MOC]]"
related: ["[[operations-runbook]]", "[[session-state]]", "[[implementation-plan]]", "[[storage-layout]]"]
---

# Config & `.env` Reference

Configuration is via **pydantic-settings** reading a `.env` file (typed, validated).

> **Implementation status:** The variable table describes the current code.
> `KITE_EXPECTED_USER_ID` and credential revisions are target design and are not implemented
> yet. `AUTH_BLOCKED` is: `/health` and `/api/auth/status` report it.

## `.env` variables

| Var | Required | Example | Purpose |
|---|---|---|---|
| `KITE_API_KEY` | ✅ | `abcd1234` | Kite Connect app key |
| `KITE_EXPECTED_USER_ID` | target | `AB1234` | Non-secret account binding used by `md-control` to reject a token for the wrong broker account |
| `KITE_API_SECRET` | ✅ | `wxyz5678` | Kite Connect app secret. The backend does not start without it, though only the manual login uses it |
| `MARKET_DATA_PATH` | ✅ | `/data/MARKET_DATA` | Output root ([[storage-layout]]) |
| `ARCHIVE_DATA_PATH` | ✅ | `/data/z_market_data` | Separate root for verified `.bin.zst` archives |
| `KITE_USER_ID` | with `KITE_TOKEN_BROKER_URL` | `AB1234` | The Zerodha account whose token is asked for, and which Kite must confirm |
| `KITE_PASSWORD` | – | `••••` | Used by the manual login only |
| `KITE_PASSWORD_LOGIN_ENABLED` | – | `false` | Lets the login API send the stored password to Zerodha when the token API has no token. Off by default |
| `KITE_TOKEN_BROKER_URL` | – | `https://<subdomain>.beonedge.in/api/v1/token` | The broker login service's token API, which hands out the Kite token it logged in for `KITE_USER_ID`; set with the three below |
| `KITE_TOKEN_BROKER_CF_CLIENT_ID` | with the URL | `••••.access` | Cloudflare Access service token Client ID the token API's Access policy allows |
| `KITE_TOKEN_BROKER_CF_CLIENT_SECRET` | with the URL | `••••` | That service token's Client Secret |
| `KITE_TOKEN_BROKER_TOTP_SEED` | with the URL | `••••` | The account's token API seed (base32), shown once by the broker login dashboard; each request sends its current code. Not the Zerodha login seed |
| `DHAN_CLIENT_ID` | – | `1100000001` | The Dhan account the nightly candle job uses. Set with the three below, or none of them; the same `KITE_TOKEN_BROKER_URL` hands out its token |
| `DHAN_TOKEN_BROKER_TOTP_SEED` | with the client ID | `••••` | That account's token API seed (base32), shown once by the broker login dashboard. Not Dhan's login seed |
| `DHAN_TOKEN_BROKER_CF_CLIENT_ID` | with the client ID | `••••.access` | Cloudflare Access service token Client ID for this account's requests |
| `DHAN_TOKEN_BROKER_CF_CLIENT_SECRET` | with the client ID | `••••` | That service token's Client Secret |
| `DHAN_CANDLES_FROM` | – | `2027-01-02` | The first day the candle job writes files for: the day after FYERS' last. Empty: it asks and keeps the answers, and writes no file. From that day on it also adds to FYERS' files the days of live futures that they lack |
| `DHAN_CANDLES_PATH` | – | `/srv/data/DATA_DOWNLOADER/OHLC` | The candle folder StrategySpace reads (the default). For a run outside the container; on the VPS the compose file sets it |
| `MARKET_SPECIAL_SESSIONS` | – | `2027-01-31` | Weekends or holidays on which the exchange trades all the same, comma-separated. Read by the candle job alone: it then keeps a trading day's pauses on that day (nothing from 09:00 to 16:00, nothing from 06:00 to the token at 08:31:37). Those entered on the dashboard reach the job by themselves; this is for a day the dashboard no longer takes, one that has passed |
| `DHAN_PROGRESS_FILE` | – | `/progress/progress.json` | Where the candle job leaves what it is doing, for the dashboard's page. The compose file sets it; it does not belong in `.env` |
| `MARKET_CALENDAR_FILE` | – | `/calendar/market_calendar.json` | The backend's copy of the dashboard's holidays and special sessions, for the candle job to read. The compose file sets it; it does not belong in `.env` |
| `COMPOSE_PROFILES` | – | `candles` | On the VPS only: starts the candle job's container with the stack. Compose reads it, no program does |
| `KITE_TOKEN_BROKER_PASSCODE` | with `KITE_RATE_BROKER_URL` | `••••` | `x-token-passcode` for the Calspread risk-free-rate endpoint; it is not a Kite credential |
| `RELEASE_MAINTENANCE_TOKEN` | release | `••••` | At least 32 characters; authenticates the capture drain API, the manual login routes and changes to the calendar |
| `RELEASE_MAINTENANCE_TTL_SECONDS` | – | `900` | Persistent drain lease lifetime (30–900 seconds) |
| `RISK_FREE_RATE` | – | `0.0691` | Fallback risk-free rate (decimal) used only when `KITE_RATE_BROKER_URL` is unavailable |
| `INDICES` | – | `NIFTY,BANKNIFTY,FINNIFTY,MIDCPNIFTY,SENSEX,BANKEX` | Index universe (default: these six) |
| `MARKET_HOLIDAYS` | – | `2026-08-15,2026-10-02` | Comma-separated exchange closure dates (`YYYY-MM-DD`); no broker polling, capture, or EOD on these dates |
| `STOCK_UNIVERSE` | – | `all` | `all` or a comma allow-list |
| `CAPTURE_HZ` | – | `1` | Frames per second in the expected-frames figure. Capture itself always runs at 1 Hz |
| `ZSTD_LEVEL` | – | `17` | EOD compression level |
| `AUTH_POLL_START` / `AUTH_POLL_END` | – | `08:30` / `09:00` | Trading-day window (IST) in which the token is first asked for |
| `AUTH_POLL_INTERVAL_SECONDS` | – | `60` | Delay between two attempts to fetch the token |
| `MARKET_OPEN` / `MARKET_CLOSE` | – | `09:15` / `15:40` | Broad market window (IST): shown in the UI, read by the deploy's capture guard, and the capture window when the next two are unset |
| `CAPTURE_START_TIME` / `CAPTURE_END_TIME` | – | `09:10` / `15:40` | When the capture process runs (IST; the end is exclusive) |
| `EOD_TAIL_SECONDS` | – | `120` | Wait between the end of capture and compression |
| `TIMEZONE` | – | `Asia/Kolkata` | Exchange timezone |
| `LOG_LEVEL` | – | `INFO` | Logging verbosity |
| `HTTP_HOST` | – | `127.0.0.1` | Loopback bind; use TLS + API authentication before exposing remotely |
| `HTTP_PORT` | ✅ | `9000` | Example seed for the backend HTTP/WS port — **no default**, env-only |
| `FRONTEND_URL` | ✅ | `http://localhost:<frontend-port>` | Frontend origin(s) for CORS and WebSocket Origin checks (comma-separate for many) |

The other values (statistics folder, recovery, market sessions, broker limits, index futures,
the market data bus) are in `backend/.env.example` with their defaults. Three are in no
template: `EQUITY_CASH_PREOPEN_START` / `EQUITY_CASH_PREOPEN_END` (`09:00` / `09:15`) and
`EXPECTED_FRAMES_PER_SESSION`, which overrides the expected-frames figure.

> **Ports are env-only.** `HTTP_PORT` has no code default; start the backend with
> `md-serve` (reads `HTTP_PORT`/`HTTP_HOST`). `FRONTEND_URL` sets the CORS allow-list and
> carries the frontend port, so no port is hardcoded anywhere. On the frontend side,
> `NEXT_PUBLIC_BACKEND_URL` is the single source for both HTTP and WebSocket URLs: empty for a
> same-origin build, as releases are by default, or `http(s)://<host>:<HTTP_PORT>`.

> The `access_token` is **not** in `.env`. The broker login service is the sole Kite
> login/session authority, and this downloader only retrieves, validates and caches its
> existing token. Retrieval does not imply rotation; only a new login in the broker login
> dashboard changes the token.

> The `DHAN_` values belong to the nightly candle job ([[dhan-candles-plan]]). The
> backend does not read them, so a wrong one cannot stop live capture: the job checks them
> itself, holds the token in memory only, and never sends a refused code again within a
> quarter of an hour (five wrong codes lock the source, which Kite's token uses too).

## Private VPS access

There is no separate browser operator-authentication layer. HTTP APIs are reachable to
clients that can reach the backend, and WebSocket handshakes enforce the browser origin
allow-list from `FRONTEND_URL`. CORS and Origin checks are not user authentication, so
bind the backend and frontend only to loopback, Tailscale, or another trusted private
network. The release-maintenance API, the manual login routes and changes to the calendar
need the `X-Release-Maintenance-Token` credential.

## Daily token synchronization

On trading days the backend does not contact the broker login service before 08:30. From
08:30 (inclusive) until 09:00 (exclusive), and again inside the capture window, it asks the
token API every `AUTH_POLL_INTERVAL_SECONDS` until it has a token, validates that token
directly with Kite, and persists it. Capture starts at `CAPTURE_START_TIME` only when the
token and the risk-free rate are present. Without a token, an administrator logs the account
in from the broker login dashboard.

This polling retrieves an already-established session. Repeated calls normally return the same
token, including across backend restarts. A feed stall does not start it; just before the
process restarts itself over a dead feed, it asks once whether there is a different token. If
Kite explicitly rejects the token, the state is `AUTH_BLOCKED` and an administrator must log
the account in again; retrieving the unchanged token cannot recover capture.

On configured market holidays and weekends, the backend does not poll the broker,
start capture, or run EOD work, unless a special session is entered on the dashboard's
`/calendar` page. Keep `MARKET_HOLIDAYS` synchronized with the official
exchange calendar before each calendar year; the same page takes further holidays.

If the backend starts late on a market day, it first validates the most recent persisted access
token. A working cache remains usable when the broker login service is temporarily unavailable.
If Kite rejects the cached token, the backend asks the token API; capture starts when a token
is available and validates.

The risk-free rate is fetched once per trading day from `KITE_RATE_BROKER_URL` (it
returns a percent, which the backend converts to a decimal, reusing the
`x-token-passcode`). `RISK_FREE_RATE` is used only as a fallback when that broker is
unavailable.

## Release-maintenance lease

Before replacing the backend container, the release manager acquires
`POST /api/capture/maintenance` with `X-Release-Maintenance-Token`. The backend first
atomically persists a bounded lease under `_state/release-maintenance.json`, then stops
capture and waits for its writer task to flush before returning the opaque `lease_id`.
While the lease is valid, manual and scheduled capture starts are rejected. After the
deployment, the manager releases it with
`DELETE /api/capture/maintenance/<lease_id>`. A lease survives container restart but
expires automatically, so an interrupted deployment cannot block capture indefinitely.

Generate the shared secret with `openssl rand -hex 32`. Keep it in ignored environment
files and pass it to the request without placing its value in logs or process arguments.

## Manual login

The repository still contains `md-login`, Kite password/TOTP handling, and
`request_token` → `access_token` exchange code, behind the operator token on the HTTP side.
It conflicts with the target trust boundary and must not be copied into new services. The
normal recovery is a login in the broker login dashboard, after which this downloader
retrieves and validates the resulting token.

Market-data Kite calls use `KITE_API_KEY + access_token`. This project only downloads
market data (quotes, instruments, WebSocket ticker), so it does **not** require a
static egress IP — Kite's static-IP whitelist (Apr 2026) applies only to order-placement
endpoints, which live in the separate `algo_engine` service.

See [[broker-session-authentication]] for the target state-machine and secret
distribution design.

## `.gitignore` (must-haves)

```
.env
.env.local
.venv/
__pycache__/
node_modules/
MARKET_DATA/         # captured data — never committed
*.bin
*.bin.zst
```

## Settings object (backend)

`app/config.py` exposes a typed `Settings` (pydantic-settings) with the fields above,
plus derived live paths (`indices_dir`, `stocks_dir`, `indices_his_dir`,
`stocks_his_dir`, `instruments_dir`, `state_dir`) rooted at `MARKET_DATA_PATH`.
`ARCHIVE_DATA_PATH` is the separate destination for the same relative market-data
layout after verified zstd compression. Never log secrets.

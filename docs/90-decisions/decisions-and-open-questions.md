---
title: Decisions & Open Questions
area: decisions
type: decision
status: locked
tags: [area/decisions, type/decision, status/locked]
up: "[[Decisions-MOC]]"
related: ["[[overview-and-scope]]", "[[bin-structure-spec]]", "[[implementation-plan]]", "[[depth-level-research]]"]
---

# Decisions & Open Questions

## Resolved decisions

| # | Topic | Decision |
|---|---|---|
| 1 | Storage approach | `algo_engine`-style framing (`[u32 LE len][payload]`, header-once, frame-by-frame, whole-file zstd L17) with **our own schema** — not byte-identical to algo_engine. ([[bin-format]], [[bin-structure-spec]]) |
| 2 | Numeric types | **Integer-native / lossless:** prices `i64` paise, quantities/OI/volume `u64`, order counts `u32`, timestamps `u64`. `risk_free_rate` is the only `f64`. ([[lossless-and-precision]]) |
| 3 | Risk-free rate | **Stored in every file header.** The risk-free rate is fetched daily from the calspread broker (env `RISK_FREE_RATE` is the fallback). Enables Greek reconstruction. ([[bin-format]]) |
| 4 | Greeks / IV | **Not stored at all** — reconstructed on read via Black-Scholes + header risk-free rate. ([[bin-format]]) |
| 5 | Raw only | Store raw API fields; drop all computable (`change`, `change_in_oi`, IV, Greeks, spreads, summary stats). No raw loss. ([[lossless-and-precision]]) |
| 6 | Depth — indices | **L1** (top of book) for the option chain. ([[depth-level-research]]) |
| 7 | Depth — stocks | **L5** (top-5 order book each side) for spot + each future. ([[depth-level-research]], [[stocks-capture]]) |
| 8 | Cadence | **1 Hz** — one snapshot/second, last-value-wins. ([[live-capture-performance]]) |
| 9 | Index universe | **NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, SENSEX, BANKEX** — all six. MIDCPNIFTY and BANKEX were originally excluded; **revised 2026-08-07** when the index-F&O domain was added. ([[option-chain-selection]]) |
| 10 | Stock universe | **Full F&O stock board** (CalSpread discovery). ([[stocks-capture]]) |
| 11 | Storage layout | `INDICES/<INDEX>/<date>.bin`, `STOCKS/<date>.bin` (all stocks, matrix), `INDICES_FnO/<date>.bin` (index futures); historical under `INDICES_HIS/` & `STOCKS_HIS/`, which nothing writes yet. ([[storage-layout]]) |
| 12 | Historical | Same BIN format as live, for the Kite historical library, which nothing calls yet. The 1-minute candles have StrategySpace's own format (21). ([[historical-data]]) |
| 13 | VIX | Kept (raw). |
| 14 | Compression | zstd level 17 at end of day. ([[bin-format]]) |
| 15 | WebSocket lib | **KiteTicker** (decodes 5-level depth + reconnect), bridged into an asyncio queue. ([[tech-stack-and-efficiency]]) |
| 16 | Auth | **The broker login service is the sole Kite login/session authority** (until October 2026 it was Calspread, which still supplies the risk-free rate). The downloader retrieves and validates the service's existing token, then reuses it across process and feed restarts. Retrieval does not rotate it; only a new login in the broker login dashboard can expose a different token. Explicit Kite rejection enters `AUTH_BLOCKED` until a different token validates. The target downloader holds no Kite API secret, password, TOTP, or request-token exchange path; today's still has them, for a manual login. ([[broker-session-authentication]], [[config-and-env]]) |
| 17 | BIN tooling | Python `struct` + NumPy custom codec + `zstandard` (no bincode lib, no msgpack, no Parquet). ([[tech-stack-and-efficiency]]) |
| 18 | Frontend | Reused option-chain UI + a new **Capture Monitor** dashboard, with stocks and calendar pages; no historical page. ([[frontend]]) |
| 19 | Knowledge base | `docs/` (domain folders) + `logs/` + `repo-map/` (Obsidian vault). |
| 20 | Build order | Live downloader first (BIN codec → discovery → live capture → monitor), then historical. ([[implementation-plan]]) |
| 21 | 1-minute candles | **From Dhan, by a job of its own, once FYERS ends (about 2 January 2027).** It writes the day files StrategySpace already reads, names built by rule, and keeps no raw answers: an answer goes once its candles are read back from a file. Own container, user, memory limit and mount, so that no fault in it reaches live capture. ([[dhan-candles-plan]]) |
| 22 | Token API client | One client for both brokers (`app/token_service/`). The backend does not read the `DHAN_` values, so a wrong one cannot stop capture. ([[broker-session-authentication]]) |

## Still open (minor, non-blocking)

### A. Non-Greek header analytics
Whether to show cheap aggregations (PCR-OI, max-pain, live spread) in the UI header.
These are display-only (never persisted). Recommendation: include a minimal set.

### B. Capture Monitor metric set
Resolved: the fields of the `CaptureStatus` message ([[websocket-protocol]]) are those in
`frontend/lib/wsTypes.ts`.

### C. Exchange timestamp (optional fidelity)
Whether to also store Kite's `exchange_timestamp` per snapshot ([[lossless-and-precision]]).
Recommendation: include it (cheap, useful for exact market timing).

Nothing here blocks the build.

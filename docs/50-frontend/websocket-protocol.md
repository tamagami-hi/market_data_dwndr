---
title: WebSocket Protocol
area: frontend
type: spec
status: locked
tags: [area/frontend, type/spec, status/locked]
up: "[[Frontend-MOC]]"
related: ["[[frontend]]", "[[live-data-pipeline]]", "[[historical-data]]"]
---

# WebSocket Protocol (Backend → Frontend)

The frontend expects a tagged-JSON envelope, identical in shape to `algo_engine`:

```json
{ "type": "OptionGrid", "payload": { ... } }
```
Keeping this contract means the reused `wsTopicConnection.ts` works with minimal edits.
The payload types are in `frontend/lib/wsTypes.ts`.

## Topics (`/ws/{topic}`)

| Topic | Purpose | Keep? |
|---|---|---|
| `market-data` | Live option-chain frames | ✅ |
| `stocks` | Live stock board and index-futures board frames (spot + futures) | ✅ (new) |
| `capture-status` | Data-saving telemetry for the Capture Monitor | ✅ (new) |
| `session` | `connected` on joining, then a heartbeat | ✅ (trimmed) |
| `historical-jobs` | Historical download progress | accepted; nothing sends on it yet |
| `backtest` / `execution` | replay / execution | ❌ (out of scope) |

Access: WebSocket handshakes validate the browser `Origin` against `FRONTEND_URL`.
There is no separate operator cookie or query-string token; deploy the services only on
the trusted private VPS network.

## Message types

| `type` | Payload summary |
|---|---|
| `MarketHeader` | Status-bar scalars: underlying, expiry, spot, atm, vix, risk_free_rate, timestamp, sequence |
| `OptionGrid` | Full keyframe, every second: `strikes[]` + per-side `GridBlock` + market_atm, max_pain, spot_atm, spot, vix |
| `OptionGridDelta` | Sparse patch: `changed_indices[]` + per-field arrays. The frontend applies one, but the backend sends none |
| `StockBoard` | Full stock matrix, one array per field: spot + up to 3 futures, each with its 11 scalars and 5 depth levels; live and daily spread computed on read |
| `IndexFnoBoard` | The same shape for the indices and their futures, on the `stocks` topic |
| `CaptureStatus` | Per-underlying: connected, last_tick_ms, frames_written, file_bytes, heartbeat_ok, unmatched, …; global: tokens, fps, disk_bytes, feed health and loss counters |
| `CompressionProgress` | End-of-day compression, on the `capture-status` topic |
| `Heartbeat` | `{ ts }` liveness |
| `SessionStatus` | Phase string + connection diagnostics |
| `Log` | Log line string; the backend sends none |
| `HistoricalJobUpdate` | Historical job progress state (no job runs yet) |

## `GridBlock` (downloader)

```ts
interface GridBlock {
  oi: number[];
  change_in_oi: number[];  // since the previous broadcast
  volume: number[];
  bid: number[];           // rupees (paise/100 on the wire→UI)
  ask: number[];
  ltp: number[];
  // NOT in the feed: the backend computes these for display (raw + risk-free rate).
  iv: number[];            // percent
  delta: number[];
  gamma: number[];
  theta: number[];
  vega: number[];
  rho: number[];
  change: number[];
}
```

## On-demand stock depth

`StockBoard` carries all five levels, so expanding a stock row asks for nothing.
`GET /api/capture/stocks/{symbol}/depth` remains for `curl`. The response contains `spot_depth` and a
`depth` array for each available futures leg. Each array has exactly five levels ordered
best-first. Prices are display-ready rupees; quantities and order counts remain integers.

```ts
interface DepthLevel {
  level: number;       // 1 through 5
  bid_price: number;
  bid_qty: number;
  bid_orders: number;
  ask_price: number;
  ask_qty: number;
  ask_orders: number;
}
```

## Keyframe / delta rules

- Full `OptionGrid` keyframe every second; the backend sends no deltas.
- Clients that miss a frame recover at the next one (no resync handshake).

> Note: broadcast values are for **display**; they are independent of the on-disk
> integer-native format ([[bin-structure-spec]]). The backend converts paise→rupees and
> computes Greeks for display only.

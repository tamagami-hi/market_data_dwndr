# TickVault

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](backend/pyproject.toml) [![TypeScript 5](https://img.shields.io/badge/TypeScript-5-3178C6?style=flat-square&logo=typescript&logoColor=white)](frontend/package.json) [![Shell](https://img.shields.io/badge/Shell-41633D?style=flat-square&logo=gnubash&logoColor=white)](release_manager/)

[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)](backend/app/main.py) [![NumPy](https://img.shields.io/badge/NumPy-013243?style=flat-square&logo=numpy&logoColor=white)](backend/app/bin_codec/layout.py) [![Next.js 16](https://img.shields.io/badge/Next.js-16-171717?style=flat-square&logo=nextdotjs&logoColor=white)](frontend/README.md) [![React 19](https://img.shields.io/badge/React-19-087EA4?style=flat-square&logo=react&logoColor=white)](frontend/package.json) [![Tailwind CSS 4](https://img.shields.io/badge/Tailwind_CSS-4-0F7490?style=flat-square&logo=tailwindcss&logoColor=white)](frontend/package.json) [![Docker Compose](https://img.shields.io/badge/Docker_Compose-2496ED?style=flat-square&logo=docker&logoColor=white)](compose.yaml)

TickVault records one-second snapshots of Indian options and futures markets for historical replay. It consumes Zerodha Kite WebSocket updates, writes the latest market state to a custom binary format and verifies each daily Zstandard archive against the original bytes.

**The strike list travels with every one-second index frame**, so a replay knows which contract each price belongs to even after the strike window moves. [See why that matters](#why-the-strike-list-travels-with-each-snapshot).

Each evening a job of its own adds [one-minute candles of the whole market](#one-minute-candles-of-the-whole-market) from Dhan's data API: indices, NSE stocks, and the futures and options of NSE, BSE and MCX.

[Run the codec tests](#try-the-codec-offline) · [Read the binary specification](docs/20-data-and-storage/bin-structure-spec.md) · [Set up the backend](backend/README.md)

## Technology stack

| Component | Built with | Responsibility |
| --- | --- | --- |
| [Capture engine](backend/app/capture/) | Python, Kite Connect, WebSockets | Route incoming ticks, track feed freshness and take one snapshot per second |
| [Binary codec](backend/app/bin_codec/) | NumPy, Zstandard | Encode integer columns, index frames by timestamp and verify compressed files |
| [Dashboard service](backend/app/ws/) | FastAPI, WebSockets | Send option chains, stock data and capture health to the browser |
| [Dashboard](frontend/app/) | TypeScript, Next.js, React, Tailwind CSS | Inspect the live market and spot gaps in capture |
| [Market data bus](market_data_bus/) | Python, ZeroMQ | Distribute updates to independent consumers without blocking capture |
| [Candle job](backend/app/candles_dhan/) | Python, SQLite, Dhan data API | Ask for the whole market's one-minute candles each evening and write them as day files for backtests, in a container of its own |
| [Deployment](compose.yaml) | Docker Compose, shell scripts | Package and run the services |

## Why the strike list travels with each snapshot

An option chain moves as the underlying price changes. If a recorder saves the strike list only at market open, a replay can attach a perfectly preserved price to the wrong contract later in the day.

Consider a simplified three-strike window that shifts by one strike. The middle column still occupies the same position in memory, but it now describes a different option.

| Snapshot | Strike window | Strike at the middle position |
| --- | --- | --- |
| 09:15:00 | 24,950 · 25,000 · 25,050 | 25,000 |
| 09:15:01 | 25,000 · 25,050 · 25,100 | 25,050 |

TickVault's [version 2 index format](backend/app/bin_codec/layout.py) writes the strike list between the call and put columns **in every frame**. That costs a few more bytes per snapshot and lets a reader interpret the frame without reconstructing earlier changes to the window.

Index snapshots carry top-of-book quotes for up to 101 strikes. Stock derivatives use a separate layout with five levels of market depth.

## From WebSocket to archive

```mermaid
flowchart TD
    A[Kite WebSocket updates] --> B[Latest values by instrument]
    A -.->|Optional| Z[ZeroMQ market data bus]
    B -->|Once per second| C[Immutable snapshot]
    C -->|Fresh data| D[Writer queue per file]
    C --> E[Live dashboard]
    D --> F[Append-only BIN file]
    F -->|End of day| G[Temporary Zstandard archive]
    G --> H{Decompressed bytes match?}
    H -->|Yes| I[Publish archive atomically]
    H -->|No| J[Keep raw file for retry]
```

### Capture and timing

The [engine](backend/app/capture/engine.py) routes each tick to the tables that use its instrument token. Every second it copies the latest values into a [snapshot](backend/app/capture/snapshot.py). A dedicated [writer thread](backend/app/capture/writer_thread.py) drains each file's queue, keeping disk writes off the capture loop.

If a quote changes three times between snapshots, only the last observed value survives. A snapshot can also repeat an earlier quote. The archive supports second-by-second replay, but it cannot reconstruct the sequence of ticks within a second.

### What happens when the feed stops?

A healthy file size can hide an outage. If the WebSocket freezes and the recorder keeps writing the last known prices, the archive appears complete. A replay would interpret the outage as a quiet market.

With stale-write suppression enabled, the engine skips writes once the feed is classified as stale. The missing interval remains visible in the timestamps. A single unchanged instrument does not establish that the entire feed has stopped.

| Failure | Behaviour | Evidence |
| --- | --- | --- |
| Feed goes silent | Suppress stale frames and count missed seconds | [Outage tests with a simulated feed](backend/tests/test_stale_write_suppression_e2e.py) |
| Connection stalls | Monitor freshness, replace the socket, then restart the process | [Stall recovery tests](backend/tests/test_recovery_and_auth_alarms.py) |
| Capture restarts during a session | Recount frames from the existing file and resume appending | [Scanner](backend/app/bin_codec/scan.py) · [Header tests](backend/tests/test_writer.py) |
| Live subscriber falls behind | Drop and count messages when the outbound queue fills | [Non-blocking publisher](backend/app/bus/publisher.py) |
| Compression or verification fails | Retain the raw file for another attempt | [Recovery tests](backend/tests/test_compress.py) |

The optional [ZeroMQ bus](market_data_bus/) favours timely delivery over guaranteed delivery. Its publisher uses a bounded queue and non-blocking sends. A slow subscriber can miss updates without holding up the archive writer.

### Binary storage

A file starts with a header frame followed by data frames. Each frame has a four-byte little-endian payload length. Fixed-width columns preserve the feed's integer values without converting prices through floating point. The [structural scanner](backend/app/bin_codec/scan.py) can count frames after a restart without decoding every column.

### End-of-day compression

The [compressor](backend/app/bin_codec/compress.py) streams the daily file through Zstandard, then compares the decompressed output with the raw file byte for byte. It publishes the verified archive before any requested removal of the source. A failed verification leaves the raw file available for retry.

## One-minute candles of the whole market

The live recorder keeps every second, but only of the strikes near the money, the index futures and the F&O stocks. The [candle job](backend/app/candles_dhan/) keeps the rest of the market by the minute. After the close it asks [Dhan's data API](https://docs.dhanhq.co/api/v2/historical-data/) for the day's open, high, low, close, volume and open interest of each instrument, one request at a time. On 25 December 2026 Dhan's public list held 157,760 of them.

**Dhan serves a contract only while it lives.** A candle that is not fetched before the expiry is gone, so the job [asks first for what would be lost first](backend/app/candles_dhan/order.py):

| Order | What is asked | When |
| ---: | --- | --- |
| 1 | 166 indices, India VIX, NIFTY and SENSEX first | Every trading evening |
| 2 | Everything that expires today | The same evening, before anything else can wait |
| 3 | The nearest expiry of every NSE underlying and of BSE's indices, every strike | Every trading evening |
| 4 | Futures of NSE and BSE, then NSE's cash stocks | Every trading evening |
| 5 | Every other expiry of NIFTY and SENSEX | Every trading evening |
| 6 | MCX: what expires today, futures and the nearest options | After 23:56, when MCX has closed |
| 7 | All other expiries | About once a week, and each evening in a contract's last seven days |

Currency and NSE's commodity options are not asked for. An index the [name table](backend/app/candles_dhan/data/indices.csv) lacks is named in the report and never guessed.

**It stays out of the recorder's way.** On a trading day no request leaves between 09:00 and 16:00, and the rule sits at the request itself, so a retry or a run started by hand meets the same closed door. The job has its own container with one core at the lowest priority and 1.5 GB of memory, and it cannot reach the live data or the broker's session.

**It keeps to Dhan's limits:** 2.5 requests a second and a number a day that the operator sets on the dashboard, 100,000 at first. When Dhan refuses for pace the job slows down, and an hour without a refusal brings the full pace back.

### What it writes

One Zstandard file per day, in the [layout StrategySpace reads](docs/40-historical/dhan-candles-plan.md#3-the-files):

| Folder | One file holds |
| --- | --- |
| `INDEX` | One index |
| `CHAIN` | The nearest expiry of one underlying, up to 50 traded strikes on each side of the money, with its spot and India VIX |
| `EXPIRY` | One later expiry of NIFTY or SENSEX |
| `FUTURES` | The futures of one underlying |
| `EQUITY` | Every NSE stock |
| `FNO` | Every strike, expiry and future of one underlying, on NSE, BSE and MCX |

These files are the only copy, so the job is careful with them:

- **Whole or not at all.** Every file but `FNO` waits until each of its contracts has answered. One that fails on three evenings no longer holds the file up; the report names it instead. `FNO` grows as more is answered, and a merge never drops a minute it already holds.
- **Read back before anything is removed.** An answer from Dhan is deleted only when [each of its candles has been found in a file](backend/app/candles_dhan/filing.py).
- **One source a day.** A file another source wrote is never replaced. The one thing added to it is a future it lacks, and its header then names both sources.
- **Unknown stays unknown.** Dhan gives no implied volatility or Greeks here, so those fields are marked as missing. A price that is not a whole number of paise is left out and counted, never rounded.

The job writes day files only from the date set in `DHAN_CANDLES_FROM`; until then it collects answers and keeps them. Its page on the dashboard shows the evening step by step, how complete the week is, and what was lost or failed. The [plan](docs/40-historical/dhan-candles-plan.md) explains each choice, and the [tests](backend/tests/test_dhan_order.py) run against a made-up market without an account.

## Live dashboard

The dashboard and archive serve different purposes. The archive preserves the feed’s integer values. The [broadcaster](backend/app/capture/broadcaster.py) converts paise to rupees and reconstructs implied volatility and Greeks for display.

| Page | What to look for |
| --- | --- |
| [Capture monitor](frontend/app/monitor/page.tsx) | Feed health, heartbeat, frame counts and file growth |
| [Option chain](frontend/app/option-chain/page.tsx) | Calls and puts around the at-the-money strike, implied volatility and Greeks |
| [Stocks](frontend/app/stocks/page.tsx) | Spot prices, futures and calendar spreads |
| [Dhan Candles](frontend/app/candles/page.tsx) | What the nightly candle download is doing, how far it is, and what is missing |
| [Downloader](frontend/app/login/page.tsx) | Token automation, readiness to capture, and the candle job's requests a day |
| [Calendar](frontend/app/calendar/page.tsx) | Market holidays and special trading sessions |

One important distinction when reading the chain is the baseline for open interest. The broadcaster calculates the change since the **previous broadcast**. A comparison with the previous trading day requires a different baseline.

## Reading a session

The [reader](backend/app/bin_codec/reader.py) scans the frames once to build a timestamp index. It can then locate the nearest snapshot by binary search or retrieve a range of frames.

| File | How the reader opens it | Trade-off |
| --- | --- | --- |
| `.bin` | Memory-maps the raw file | Convenient for repeated random reads, with a larger file on disk |
| `.bin.zst` | Decompresses the full stream before indexing | Smaller archives, with an upfront decompression and memory cost |

[StrategySpace](https://github.com/tamagami-hi/strategy_xspace) uses these snapshots and the one-minute candles for historical simulation. TickVault handles market data capture and storage. It does not place orders.

## Try the codec offline

The tests generate synthetic index and stock snapshots in temporary files. No broker account, market data subscription or running service is required.

From the repository root, use Python 3.11 or newer and [uv](https://docs.astral.sh/uv/). The initial dependency installation may require internet access.

```sh
cd backend
uv sync --locked --extra dev
uv run --no-sync python -m pytest -q \
  tests/test_roundtrip.py tests/test_compress.py tests/test_writer.py \
  tests/test_writer_health.py tests/test_stale_write_suppression_e2e.py
```

- [Binary round trips](backend/tests/test_roundtrip.py) check that decoded integer arrays match the generated inputs.
- [Compression and recovery](backend/tests/test_compress.py) check byte equality, timestamp indexing, interrupted compression, retry behaviour and replacement of corrupt archives.
- [Writer health](backend/tests/test_writer_health.py) exercises persistence failures and queue draining.
- [Stale-feed simulation](backend/tests/test_stale_write_suppression_e2e.py) runs the capture loop with a fake feed and real writer threads, then reads the files back to check where the gaps occurred.

## Running the services

For live capture, start with the [backend setup guide](backend/README.md). The [format specification](docs/20-data-and-storage/bin-structure-spec.md) describes the byte layout for anyone implementing a reader in another language.

For the dashboard, follow the [frontend setup guide](frontend/README.md) to configure the backend URLs. Start the development server from the repository root with Node.js and npm installed:

```sh
cd frontend
npm ci
npm run dev
```

Live data requires an authorised Kite session and the relevant market data access. Keep local credentials out of version control. For frontend checks, run `npm run typecheck` and `npm test` from `frontend/`.

## License

The [backend package](backend/pyproject.toml) is marked proprietary.

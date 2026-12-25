---
title: Cleanup Candidates, 25 December 2026
area: quality
type: report
status: living
tags: [area/quality, type/report, status/living]
up: "[[Quality-MOC]]"
related: ["[[decisions-and-open-questions]]", "[[change-log]]"]
---

# What could be removed

**Removed so far:** the four items under "Safe to remove", on the operator's word of 25 December 2026. Everything else stays, by the same word. "Unused" means: no import, call, route, script or document reaches it, by a search of the whole repository on 25 December 2026. A name reached only by a dynamic lookup could be missed.

**Not on the list, because it stays:** the Kite historical library (`backend/app/historical/`), the branches `claude/market-data-plans` and `ai-dev/made` on GitHub, `market_data_bus/` (optional, off by default), and the public readers the README describes.

## Safe to remove (removed on 25 December 2026)

| What | Why it is dead | Risk |
| --- | --- | --- |
| `backend/app/security/` | one empty module, imported nowhere; left from the operator login removed in July | none |
| `set_token_provider` and `_apply_new_token` in `kite/ticker.py`; `minutes_before` in `ops/market_overrides.py` | called by nothing, not even a test | none |
| `docs/60-operations/release-bundles.md` | describes the signed bundles of July; `release_manager/README.md` replaced it; no document links to it | none |
| `logs/next-session-handoff.md` | a hand-over of July 2026 | four documents link to it and need the link taken out |

## Used by tests only

Removing one means removing its tests too. None costs anything while it stays.

| What | It was for | Worth knowing |
| --- | --- | --- |
| `verify_integrity`, `scan_storage` in `ops/retention.py` | checking the archive | **could be worth connecting instead:** nothing checks the archive today |
| `run_interactive_login` in `kite/login.py` | the first `md-login` | |
| `ReconnectPolicy` in `capture/reconnect.py` | increasing delays between reconnects | the feed's recovery does without it |
| `load_reconciliation_history`, `load_session_history`, `is_eod_completed` in `ops/stats_store.py` | history | |
| `spread_summary`, `compress_directory`, `filter_by_type`, `get_or_login` | helpers | |
| `option_grid_delta` in `ws/protocol.py` and the frontend's delta branch | sending only what changed | the full grid is sent every second; both sides go together |
| Frontend: `Skeleton.tsx`, `getStockDepth`, `lossTone`, `historicalJobsConnection` | earlier pages | |
| `layout-audit/shot.mjs` | layout screenshots of July | `frontend/e2e/visual.e2e.mjs` does this now |

## Wrong words in the code

Left alone because the task was documents only; each is one line.

| Where | It says | True today |
| --- | --- | --- |
| `frontend/lib/automationStatus.ts` | "checking calspread.online" | the broker login service |
| `frontend/lib/downloader/initialization.ts` | "Configure KITE_TOKEN_BROKER_URL and its passcode" | a seed and a Cloudflare service token |
| `ops/eod.py`, `ws/protocol.py`, `capture/reconnect.py` (docstrings) | old behaviour | see [[live-data-pipeline]] and [[websocket-protocol]] |
| `release_manager/stacks/data_downloader/paths.json` | the deploy guard's fallback hours are 09:00 to 15:30 | 09:10 to 15:40; it matters only if the server's `.env` sets no `MARKET_CLOSE` |

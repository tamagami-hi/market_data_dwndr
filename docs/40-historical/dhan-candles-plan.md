# Dhan candles on strategy space's setup: a plan

**Status: proposed 2026-12-21 by the cloud agent, for the local agents to review. Plan only: no code, no decision record and no question row yet.** It replaces the Kite (Zerodha) candle plan, withdrawn the same day when the operator chose Dhan ("instead of switching back and forth in to different brokers, I would like to use Dhan"). The same file sits in both repositories: strategy space (`docs/market_data/next/dhan-candles-plan.md`) and market_data_dwndr (`docs/40-historical/dhan-candles-plan.md`).

## The answer

A nightly job in **market_data_dwndr** downloads each trading day's 1-minute candles from Dhan's data APIs after the close and writes them as the same day files the FYERS backfill wrote under `/srv/data/DATA_DOWNLOADER/OHLC`, with FYERS-style names, so strategy space reads them unchanged. Until it is built, FYERS carries on nightly from 3 Dec 2026 (§6) and hands over at its last day. The Dhan job covers all F&O, today's expiring options first, runs from about 16:00 to a hard stop before the next session, and stays as its own module with its own Dhan token, apart from live trading. Dhan's expired-options endpoint also gives about 5 years of past weekly options, which the plan maps onto the FYERS chain files (§4), with one caveat: its strikes are relative to ATM, so far strikes are missing.

## Decided by the operator (2026-12-21)

- **Dhan, not Kite,** for the nightly candle downloads.
- **The job lives in market_data_dwndr,** "the actual place where market data downloading is going to happen". Strategy space only reads the files.
- **FYERS-style names** in every file header: the downloader maps Dhan's instruments to FYERS symbols before writing, so strategy space needs no change.
- **All F&O, expiring options first,** using the window after the close ("after 4 p.m. ... until the next session starts ... 16 hours is enough for the entire stock list").
- **Until market_data_dwndr's job is built, FYERS carries on** from 3 Dec 2026, nightly, and the Dhan job takes over from FYERS' last day.
- **Nothing existing is removed.** The Kite code in market_data_dwndr stays until the operator's local agent has reviewed it.

## 1. What Dhan offers (official docs, read 2026-12-21)

| Item | What Dhan says | Source |
|---|---|---|
| Intraday candles | `POST https://api.dhan.co/v2/charts/intraday`: `securityId`, `exchangeSegment` (`NSE_EQ`, `NSE_FNO`, `BSE_EQ`, `BSE_FNO`, `MCX_COMM`, `IDX_I`), `instrument`, `interval` (1, 5, 15, 25, 60), `oi`, `fromDate`, `toDate` | DhanHQ v2 docs |
| Per request | "only 90 days of data can be polled at once" | DhanHQ v2 docs |
| How far back | Last 5 years, for equities and **active** derivative contracts | DhanHQ v2 docs; Dhan announcement |
| Response | Arrays of `open`, `high`, `low`, `close`, `volume`, `open_interest`, `timestamp` (epoch seconds) | DhanHQ v2 docs |
| Expired options | `POST https://api.dhan.co/v2/charts/rollingoption`: `exchangeSegment` (`NSE_FNO`, `BSE_FNO`), `interval`, `securityId` (the underlying), `instrument` (`OPTIDX`, `OPTSTK`), `expiryFlag` (`WEEK`, `MONTH`), `expiryCode` (1 near, 2 next, 3 far), `strike` (`ATM`, `ATM+n`, `ATM-n`), `drvOptionType` (`CALL`, `PUT`), `requiredData` (`open`, `high`, `low`, `close`, `iv`, `volume`, `strike`, `oi`, `spot`), `fromDate`, `toDate` | DhanHQ v2 docs |
| Expired options range | Up to ATM±10 for index options near expiry, ATM±3 for all other contracts; "up to one day of data in a single API call"; about 5 years back | DhanHQ v2 docs (a third-party SDK says 31 days a call: to test) |
| Moneyness, not fixed strikes | "the strike automatically changes based on the selected moneyness and the prevailing underlying price"; it does not give one fixed strike all session | Dhan support |
| Rate limits | Data APIs 5 a second; historical data 100,000 a day; no per-minute or per-hour cap | DhanHQ v2 docs; Dhan announcement |
| Tokens | Access token valid 24 hours; up to 5 active tokens per account at once | Dhan support |
| Cost | Data API ₹499 + GST a month | Dhan support |

**Not checked:** whether the rate limits are per account (shared with live trading) or per token; whether `/charts/intraday` still serves a contract on the evening of its expiry day; whether candle timestamps are each candle's start; the unit of `iv`.

## 2. The file contract it writes (unchanged)

The FYERS backfill's contract, as `docs/market_data/next/candles-plan.md` §3 (in the strategy_xspace repository) states it:

```
/srv/data/DATA_DOWNLOADER/OHLC/1MIN/
  INDEX/<EXCH>/<NAME>/<YYYY>/<YYYY-MM-DD>.bin.zst     spot, one instrument; India VIX is INDEX/NSE/INDIAVIX
  CHAIN/<EXCH>/<NAME>/<YYYY>/<YYYY-MM-DD>.bin.zst     nearest-expiry chain: candle-chain v1 (BAR-6, BAR-7)
  FUTURES/<EXCH>/<NAME>/<YYYY>/<YYYY-MM-DD>.bin.zst   that day's futures: candles v2, segment FUTURES
  EQUITY/<EXCH>/<YYYY>/<YYYY-MM-DD>.bin.zst           every stock's cash candles: candles v2
candles.changed.json                                  rewritten after a run, so strategy space's market_scan runs
```

- zstd level 17 with the checksum, `[u32 length][payload]` records, a header then one frame a minute, written as `.partial` then renamed.
- Prices `i64` paise, volume and OI `u64`, a flag bit per value; an unknown value is flag-off, never a fake 0 (rule 5). A minute with no candle is a gap, never filled.
- `source` = `dhan` in every header.
- **Never replace a FYERS day.** The FYERS backfill runs to 2 Dec 2026 (run date 3 Dec). Dhan writes only days with no file yet, so sources never mix inside a day.
- The downloader's own records stay under their own names (`_raw/dhan/`, `_state/dhan/`), so `tools/fyers status` and its resumes never read them.
- Rule 4 needs a line in strategy space: today only `tools/fyers` writes under the OHLC root. A decision record naming market_data_dwndr's Dhan job as the second writer keeps it true.

## 3. The nightly job

**Where:** market_data_dwndr, as its own package (for example `backend/app/candles_dhan/`) that only downloads and writes files. It imports nothing from the live capture, the Kite login or any trading code, and it reuses only generic pieces (the `.partial`-then-rename write, a token-bucket limiter, resumable checkpoints).

**Token:** its own Dhan access token, one of the account's 5, kept in its own file outside git and never logged. Live trading's token is never read. The token lasts 24 hours, so the operator makes it once a day (the login stays the operator's; no password, PIN or TOTP passes through the tool).

**Window and order, each trading day:**
1. **About 16:00 IST: today's expiring contracts first**, while they may still be served by contract: each index's and stock's options expiring today, by `securityId` through `/charts/intraday`, 1-minute, `oi=true`. If Dhan has stopped serving them, they come from `rollingoption` (§4) for the same day.
2. **Today's spots and India VIX** (`IDX_I`), so each chain's spot and VIX candles are ready.
3. **The nearest-expiry chains of every F&O underlying**, ATM ±50 listed strikes, ATM from the day's first spot candle, by contract through `/charts/intraday` (fixed strikes, as the FYERS chains hold).
4. **Futures** of every F&O underlying.
5. **Every stock's cash candles** (`NSE_EQ`, and `BSE_EQ` if wanted).
6. **Backfill while time is left:** only days before the FYERS handover day that no file covers, oldest first, with past weekly options from `rollingoption`.

**Hard stop at 08:45 IST,** well before the 09:00 pre-open, whatever is left; it resumes the next evening from its checkpoints.

**Spot files come first, for every day (added after engine 1.5.0, 2026-12-21).** Since 1.5.0 (SPEC-43) a candle run reads the `1MIN/INDEX` spot file of every session before its first day to build daily bars, and a missing spot file leaves every later day's daily bars unknown in those runs (named in their `warm_up_short` event). A spot file is one request a day per index, so the night should never end with a session's spot missing: fetch today's spots and India VIX before anything else that can be cut by the hard stop, and in the backfill fetch every missing day's spot files before that day's chains.

**Rate budget:** at most 4 requests a second and 80,000 a day, under Dhan's 5 and 100,000, so live trading keeps headroom if the limits are per account. If Dhan answers rate-limited, it pauses and slows down; two such pauses in a night stop the run for that night.

**Size of a night (estimate):** about 2,000 equities, about 200 futures, up to about 202 option contracts per index chain and fewer per stock chain: roughly 25,000 to 40,000 requests, about 2 to 3 hours at 4 a second. The backfill uses the rest of the window.

## 4. Mapping Dhan's expired options onto the FYERS chain files

FYERS kept each expired option as its own contract (fixed strike, all day). Dhan's `rollingoption` gives, for one underlying, expiry, side and **offset from ATM** (ATM, ATM+1, ATM-1, …), one day of minute candles, and in each minute the `strike` that offset pointed at then, with `open`, `high`, `low`, `close`, `volume`, `oi`, `iv` and `spot`. The chain file needs the opposite view: one fixed strike axis for the day, each strike's own candles.

**Turning offsets into strikes:**
1. For a day, ask every offset in range for both sides: ATM±10 for index options near expiry (21 offsets × 2 sides = 42 requests a day for one expiry), ATM±3 for stock options (14 requests).
2. Each answer row is (minute, offset, actual strike, candle). Regroup by the **actual strike**: each strike gets the minutes in which some offset pointed at it.
3. **The strike axis** is every strike seen that day, ascending (about 21 to 30 for an index, well under the file's 101).
4. **Each strike's candle in a minute** is the row that named it. A minute in which the strike was outside the ATM window has no candle: its flags stay 0 (unknown), never filled from a neighbour (rule 5). So far strikes have candles only while the market was near them.
5. If two offsets name the same strike in one minute (an ATM switch inside the minute), keep neither, log it, and leave the candle unknown, unless a check on real answers shows they are the same contract's candle.

**The header (candle-chain v1, BAR-6):**
- `trading_date`: the day. `exchange`: `NSE` or `BSE` from `exchangeSegment`.
- `underlying`: the FYERS root (`NIFTY`, `SENSEX`, `BANKNIFTY`, `M&M`), mapped from Dhan's underlying `securityId`.
- `expiry_date`: the actual date, worked out from `expiryFlag` and `expiryCode` with the exchange's expiry calendar (code 1 `WEEK` on a day is the nearest weekly expiry on or after it; stocks use `MONTH`). It must equal the "nearest expiry on or after the day" the FYERS chains use.
- `source`: `dhan`. `spot_symbol` and `vix_symbol` in FYERS spelling (`NSE:NIFTY50-INDEX`, `BSE:SENSEX-INDEX`, `NSE:INDIAVIX-INDEX`; a stock's `NSE:<tradingsymbol>-EQ`).
- `atm_strike_paise`: the ATM offset's strike in the day's first minute.

**The frames:**
- One frame per minute in which the spot, VIX or any strike has a candle, stamped at the candle's start in epoch ms (Dhan's epoch seconds × 1,000, after checking that Dhan stamps the start).
- **Spot and VIX** from their own `/charts/intraday` `IDX_I` candles (full OHLC). Dhan's `spot` field in `rollingoption` is one value a minute, so it is used only as a cross-check.
- **Calls and puts:** flags, open, high, low, close, volume, OI and IV per strike; delta, gamma, theta and vega flag-off, since Dhan gives none here. IV only after its unit is checked against FYERS' percent.
- No option symbols are needed: the chain file names a leg by its strike, side and the header's expiry, and strategy space builds the keys from those (SID-8).

**What this loses against FYERS:** strikes beyond ATM±10 (index) or ±3 (stocks), and minutes when a strike sat outside that window. A backtest that holds a far strike sees it as unknown, not as zero.

**Live contracts (the nightly path) need no regrouping:** today's contracts come by `securityId`, one fixed strike each, so the chain is built exactly as FYERS' was.

## 5. FYERS-style names (the mapping table)

The downloader keeps one table from Dhan's instrument master to FYERS symbols, and refuses to write an instrument it cannot map (logged, left out, never guessed):
- **Indices:** `NIFTY` → `NSE:NIFTY50-INDEX`, `SENSEX` → `BSE:SENSEX-INDEX`, `INDIA VIX` → `NSE:INDIAVIX-INDEX`, and the rest from FYERS' master as `tools/fyers` kept it.
- **Stocks:** `RELIANCE` → `NSE:RELIANCE-EQ`.
- **Futures:** FYERS' future symbol (ending `FUT`), built from the root, expiry and exchange, checked against FYERS' kept masters.
- **Folder names:** the FYERS master name made safe (`M&M` → `M_M`), so one underlying has one folder whichever source wrote the day.

## 6. Until the Dhan job is built: FYERS carries on (interim)

**The operator, 2026-12-21:** 1-minute OHLC is downloaded up to 2 Dec 2026. Until market_data_dwndr is built for OHLC backfills, a FYERS job should fill 3 Dec 2026 to today and keep running each night; once the Dhan job is ready it carries on from the last FYERS day. Plan only: whether to build it is the operator's call.

**What exists:** `tools/fyers` is a one-time backfill. It pins a run date in `_state/run.json` and walks every series back from the day before it. `download --stage N` fetches, `frames --from --to [--stage] [--step]` writes the day files for a date range, `status` reports, and `login.sh` gets the day's token (valid to 06:30).

**What a nightly FYERS job needs:**
1. **A forward walk.** Today a restart reuses a series' coverage record only when its first window ends at the same run-date boundary; a new run date walks each series again and rereads its kept answers (hours on `beonedge`). A nightly mode would ask each series only for the days after its last covered candle up to yesterday (or today after the close), and append to its coverage record. This is the main code change.
2. **Each night's scope, in order:** contracts that expired today on the expired endpoint (fixed strikes, every listed strike, with IV and Greeks), then the nearest-expiry chains' live contracts (`history-oi`), the spots and India VIX, the futures, and every stock's cash candles. Same stages, same `_raw`, `_coverage` and `_state`. Since engine 1.5.0 a candle run's daily bars read every earlier session's spot file, so a night cut short must not leave a session without its spot; if the stages are reordered, spots go first (§3).
3. **Then `frames --from <day> --to <day>`** for stages 1 to 4 at `1MIN`, which writes the same `INDEX`, `CHAIN`, `FUTURES` and `EQUITY` day files and rewrites `candles.changed.json`, so strategy space's `market_scan` picks them up. No new format.
4. **Scheduling on `beonedge`:** the operator logs in each evening after the close with `login.sh` (the login is never automated), then a timer or cron entry starts `download` and `frames`; the token lasts to 06:30, so the run must finish overnight.
5. **The backfill first:** one run for 3 Dec 2026 to today (about 13 trading days) with the same forward walk.
6. **FYERS Prime has to stay active.** On Standard, expired F&O intraday is 10 requests a day, which can't cover even one index's expiry. Prime is 10 a second, 500 a minute, 500,000 a day.

**What it gives that Dhan doesn't:** every listed strike of an expired option, fixed all day, with Greeks. **Its gaps:** FYERS' master lists only today's instruments (survivorship), and a night missed for any reason is caught up next night from the expired endpoint, which FYERS keeps.

**The handover:**
- The FYERS job writes up to a last day D, recorded in its `_state` (for example `_state/last_day.json`) and in the handover line of the decision record.
- The Dhan job starts at D+1 and never writes a day that already has a file (§2), so the two never overlap or overwrite.
- Every header's `source` (`fyers` or `dhan`) says which wrote the day.
- Once the Dhan job has run cleanly for a few nights, the FYERS nightly job and the Prime subscription can stop.

## 7. What happens to the Kite code in market_data_dwndr

Nothing for now. The live Kite capture is untouched. The unused Kite historical library (`backend/app/historical/`) stays until the operator's local agent has reviewed it; then it can be kept for its generic parts (window chunking, limiter, resumable jobs) or removed. The Dhan job doesn't depend on that choice.

## Open questions for the operator

1. Should the job also write `1DAY` files from Dhan's daily candles, or only `1MIN` (strategy space builds coarser bars from 1MIN anyway)?
2. Are Dhan's rate limits per account, shared with live trading? (To ask Dhan's API support or test; it sets how hard the night can run.)
3. Should BSE cash stocks be in the EQUITY files too, or NSE only, as FYERS' stage 3 did?

## Sources

- DhanHQ v2 docs (intraday, rolling option, rate limits): https://docs.dhanhq.co/docs-export.md
- Dhan rate limits: https://dhan.co/support/platforms/dhanhq-api/what-are-the-api-rate-limits-for-dhan/
- Dhan, more data and higher limits: https://madefortrade.in/t/enhanced-dhanhq-data-apis-with-more-data-and-higher-rate-limits/50328
- Dhan, timeframes: https://dhan.co/support/platforms/dhanhq-api/what-timeframe-data-is-available-through-dhan-s-historical-data-apis/
- Dhan, rolling option data: https://dhan.co/support/platforms/dhanhq-api/can-i-fetch-ohlc-data-for-a-fixed-option-strike-throughout-the-entire-trading-session-using-the-rolling-option-data-api/
- Dhan, token validity: https://dhan.co/support/platforms/dhanhq-api/what-is-the-maximum-validity-of-an-api-access-token-in-dhan-apis/
- Dhan, tokens per account: https://dhan.co/support/platforms/dhanhq-api/how-many-access-tokens-can-i-generate-for-my-dhan-account/
- Dhan, plans: https://dhan.co/support/platforms/dhanhq-api/what-are-the-available-api-subscription-plans-and-how-can-i-subscribe-to-them/
- Strategy space: `docs/market_data/next/candles-plan.md`, `docs/market_data/reference/fyers-historical-data.md`, `tools/fyers/`

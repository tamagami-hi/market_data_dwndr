---
title: Dhan Candle Job
area: historical
type: plan
status: living
tags: [area/historical, type/plan, status/living, dhan, candles, strategyspace]
up: "[[Historical-MOC]]"
related: ["[[historical-data]]", "[[storage-layout]]", "[[config-and-env]]", "[[broker-session-authentication]]", "[[decisions-and-open-questions]]"]
---

# Nightly 1-minute candles from Dhan

**Status: built on the track `track/dhan-candles`, 2026-12-25; not merged, released or run with the real account.** It replaces the version on `claude/market-data-plans` and governs over the copy in StrategySpace (`docs/market_data/next/dhan-candles-plan.md`), which says so itself. Every figure below was checked on 2026-12-25 against Dhan's public list, FYERS' lists of 24 December and 823 day files copied from `beonedge`.

## In short

- StrategySpace backtests on 1-minute day files under `/srv/data/DATA_DOWNLOADER/OHLC`. `tools/fyers` writes them until FYERS' paid plan ends, about 2 January 2027.
- From then a job in this repository carries on: each evening it asks Dhan for the day's candles and writes **the same files**. StrategySpace's engine does not change.
- Dhan serves a contract only while it lives. So **what expires today is asked first**, and everything else is asked before it expires.
- **The files are the only copy.** Dhan's raw answers are working data for the night: they go once every candle in them has been read back from a file.
- It runs as its own container with its own user, a memory limit and one folder. Live capture does not know it exists.

## 1. How the data is saved

**Decided: the files that exist, names built by rule, one spelling table for the indices, and no raw answers.** The three ways were weighed:

| Way | What it costs | Verdict |
| --- | --- | --- |
| A Dhan-shaped layout, by Dhan's id | an id means something only with its exchange, its segment and that day's list (227,487 rows, 210,156 ids), so StrategySpace needs the list, a second reader and a change in six places of a frozen engine, and again for the next broker | no |
| A map table for every instrument | about 170,000 rows to keep right every day, when Dhan's own columns already spell each contract | no |
| **Names by rule, today's files** | 166 index names in a table | **yes** |

The reasoning was tested, not assumed:

- **The rules give FYERS' own names.** Built from underlying, expiry, strike and side, all 117,559 option symbols and all 895 future symbols in FYERS' lists come out letter for letter, on NSE, BSE and MCX. So do the headers of 226 futures files and 224 stock and index chains.
- **The names agree.** All 224 NSE underlyings with F&O, all 17 on BSE and all 3,275 NSE cash symbols FYERS downloads are in Dhan's list under the same name.
- **One trap found.** Dhan types a stock as `Other` for some days after a corporate action (BOSCHLTD on 25 December). Read by type alone, it would lose its cash candles and its chain; its ISIN and series still say what it is.
- **The bytes agree.** This repository's zstd library (1.5.7, level 17, checksum on) compresses all 823 sample files to exactly the bytes on the server. The wide files (`FNO`) and MCX's are at level 9, as StrategySpace's `fno` command writes them; its files of an invented market and ours are the same bytes.
- **An index needs a table** because its FYERS symbol follows no rule (`NIFTY` is `NSE:NIFTY50-INDEX`, `BANKNIFTY` is `NSE:NIFTYBANK-INDEX`). The table names 166 indices (`app/candles_dhan/data/indices.csv`). An index that is not in it is not asked for: it is named in the report, never guessed. There are 25 today, none with F&O.

### Rules by name

| What | Rule | Example |
| --- | --- | --- |
| Folder | every character outside `A-Za-z0-9._-` becomes `_` | `M&M` → `M_M` |
| Cash | `<EXCH>:<UNDERLYING_SYMBOL>-<SERIES>` | `NSE:RELIANCE-EQ` |
| Future | `<EXCH>:<NAME><YY><MON>FUT` | `NSE:NIFTY26DECFUT` |
| Option, last expiry of its month | `<EXCH>:<NAME><YY><MON><STRIKE><CE/PE>` | `NSE:NIFTY26DEC25400CE` |
| Option, any other expiry | `<EXCH>:<NAME><YY><M><DD><STRIKE><CE/PE>`, month as `1`-`9`, `O`, `N`, `D` | `BSE:SENSEX26D2482800CE` |

### What an unknown value looks like

A value Dhan did not give has its flag off and is written as 0, as in every file today. Three traps:

- **Open interest of a stock or an index.** Dhan answers `[0, 0, 0]` for it (its own documentation shows this). It is unknown there, so its flag stays off.
- **IV and the Greeks.** The nightly endpoint gives none: all five flags are off. A run that decides on its own delta needs none.
- **A price that is not a whole number of paise, or a stamp off the minute,** is left out and counted. It is never rounded.

### No raw answers (the operator, 2026-12-25)

"instead of saving raws we can do is write bins directly with the frame (chains) already in place, and no raw responses" (SRC-28). So the files are the only copy, and these rules follow:

- **Every contract asked is in a file.** `FNO` holds every strike, every expiry and every future of an underlying, so nothing depends on a chain's 101 strikes.
- **The answers wait in `_state/dhan/work/` until they are filed.** An answer is removed only when each of its candles has been read back from its file and is equal. That check runs at the end of every run.
- **A file gains later contracts only by a merge that loses nothing.** A minute already in the file stays; a later answer may correct its values, never take it away.
- **What could not be read or was odd is not removed.** Its answer stays and the report says so. If Dhan changed its format on an expiry evening, the raw text would be the only copy there is.
- **Nor is what has no place to go:** candles for which FYERS' file, or a damaged one, sits under the name, and days before `DHAN_CANDLES_FROM` for which FYERS has written no file of that underlying yet.
- **Nor is a future that FYERS' files leave out,** until it has been added to them (section 6, "The days a live future lacks"). Dhan's candles of those days may be the only ones there are.
- **An option or stock that FYERS' file of an earlier day does not hold** gets no file from this job, since a day of FYERS is never written again. All of them are named, with their days, in `_state/dhan/not-in-fyers-files.json`.
- **After a fortnight** such answers are moved to `_state/dhan/aside/` and told in the report. Nothing in there is ever removed by the job.

The trial keeps every answer, until the comparison with FYERS is settled. Until `DHAN_CANDLES_FROM` is set (§6) no file is written, so nothing is removed either.

Two things stay in `_state/dhan/` for good, both small: Dhan's public list of each day (4 MB), which is the only record of what an id meant, and `store.sqlite`, which says how far each contract is held. If the second is lost, everything is asked once more and merged.

## 2. What is asked, and when

**The operator's times** (2026-12-25, SRC-28 in StrategySpace, and the same afternoon in this repository's session, DEC-11):

| On a trading day | What the job does |
| --- | --- |
| 08:31:37 | fetches the token |
| until 09:00 | downloads, about 28 minutes |
| 09:00 to 16:00 | nothing. The live capture is running |
| from 16:00 | downloads, until all is done, at the latest until 06:00 the next morning |
| 06:00 to 08:31:37 | nothing, until the new token is there |

- **On a day without a market,** a holiday or a weekend, the live capture is not running and the job may use the entire day but for one rest, from 07:30 until the token at 08:31:37. The operator logs in between 07:45 and 08:15 every day, with a quarter of an hour more for a login that needs a second look, and the old token ends just before eight (DEC-13, which answers Q-6).
- **Does a trading week fit into the hours?** Yes (calculated on 25 December 2026 with the job's own plan, Dhan's list of 24 December and 100,000 requests a day): what a day file waits for is asked by about 21:30, on the evening of BSE's monthly expiry by 23:03, and MCX by 00:23. The day's number of requests is the limit and not the hours, so a night that ends at 07:30 in place of 06:00 would change nothing.
- If the service has no token yet, the job asks again when the service said to, in the market's hours too: a token is not a download.
- What the week left undone is finished on **Saturday and Sunday**.

**The closed hours are enforced at the request itself.** The client and the fetch of Dhan's list pass one door, which is shut in every pause. A retry, a resume, a trial or a dry run started by hand meets the same door. For nine o'clock it shuts a minute early, since a request can take 45 seconds and none is to be on its way then.

- **Holidays and special sessions** come from the dashboard's calendar page and from `MARKET_HOLIDAYS` and `MARKET_SPECIAL_SESSIONS` in the `.env`, both together. A special session (a Budget Sunday) counts as a trading day in every way, and as in the live capture it opens a holiday too. A holiday that is missing costs only time: the job keeps quiet all day.
- **What is entered while the job runs counts from the next request.** One case waits: a holiday entered after nine of that same day, for then the job sleeps until 16:00.
- **A special session's own hours are quiet too.** If one ends after 15:30, the job stays away until half an hour after its close, and only then is that day over.
- **How it reaches the job:** the backend leaves a copy of its calendar in `MARKET_DATA/_calendar/`, a folder with nothing else in it, at each start and each save. The job's container has that folder to read only. It cannot be given the original: that file is closed to other users, lies beside the broker's session, and is replaced at each save, so a mounted file would stay the old one. Without the copy, or with a damaged one, both the job and the live capture go on; `status` says what has come from the dashboard. A change made to the file by hand reaches the job only with the next save or start, so use the dashboard.
- **MCX** trades on some of NSE's holidays, often in the evening alone. The job takes every weekday for a day of MCX; one without candles gives no file.

**Pace: 2.5 requests a second, and as many a day as the operator sets** on the dashboard's page "Downloader": from 60,000 to 120,000, at first 100,000 (80,000 until 25 December 2026). Dhan allows 5 and 100,000, and names no limit for a minute or an hour. The limits are per user, all data endpoints together (Dhan's staff), so **a trading engine on the same account shares them**. There is one for the hour all the same: a user measured refusals above about 10,000 in April 2026, and on 25 December 2026 Dhan refused this job after about 9,340 within its first hour, at 2.7 a second. 2.5 a second is 9,000. The day's 100,000 take 11.1 hours. When the daily count starts again is not documented; the job counts by the calendar day in India.

**One request asks for one instrument.** A list or a pair of ids is refused with DH-905 (tried on 25 December 2026); the 1,000 instruments of Dhan's documentation are for live quotes. Dhan's chief executive declined both a bulk call and looser limits in January 2026: https://madefortrade.in/t/rate-limit-on-historical-data-api-too-conservative/58892.

**Over Dhan's 100,000,** if the operator allows more, exactly one request is sent first (the operator's rule, 25 December 2026). If Dhan answers it, "no data" included, the job carries on. If anything else comes, or nothing, no more is asked that day, also not after a restart. It is written into `_state/dhan/over-100000.json` before it is sent, and what came of it stands on the page "Dhan Candles" under "Notes".

**Before a night starts** the job asks Dhan's profile call whether the data plan is active. "Deactive" stops it with those words. Any answer it does not understand is noted and stops nothing: a lost expiry costs more than an hour of refusals.

**What a day needs** (Dhan's list of 25 December: 157,760 instruments, of which 134,259 options and 1,326 futures of NSE and BSE, 18,723 contracts of MCX, 3,286 cash stocks and 166 indices):

| Order | What | Requests |
| --- | --- | --- |
| 1 | Index spots, India VIX first | 191 |
| 2 | Everything that expires today: indices, stocks, then BSE's stocks | 0 to 35,000 |
| 3 | The nearest expiry of every NSE underlying and of BSE's indices, every strike | up to 36,400 |
| 4 | Futures of NSE and BSE | 1,300 |
| 5 | NSE cash stocks | 3,284 |
| 6 | Every other expiry of NIFTY and SENSEX | 6,000 |
| – | The days live futures still lack (section 6) | about 1,500, at most 4,500 |
| 7 | MCX, after 23:56: what expires today, futures, nearest options | 3,700 |
| 8 | All other expiries, the longest unasked first | about 106,000 a week |

By the job's own dry run on that list, everything a day file waits for is asked by about 21:15. Row 8 fills the time around MCX, and the weekend.

- **The day's share is kept for its evening.** Before 16:00 of a trading day row 8 stops at 20,000 requests: a monthly expiry needs about 55,000 that same evening. Of these the night leaves 4,300 for the 28 minutes after the token, so that these are never empty while something is left to ask.
- **A long night plans afresh at 23:56,** so that MCX's expiring contracts come before the rest of row 8.

- **One request covers 90 days,** so a contract in row 8 is asked about once a week. It is asked each evening once it expires within seven days.
- **Why every strike of the nearest expiry,** when a chain file holds 50 each side: the file's strikes are the 50 *that have traded*, so the window depends on answers not yet held. Asking the expiry whole also means nothing is left to chance on its last day.
- **It resumes from the last kept candle.** The day of that candle is asked again, at no extra request. If Dhan's answer for that day has changed since (a late candle), the day's files are written again.
- **A missed night** costs only what expired that day. A later night asks for it once more, in case Dhan still serves it.
- **MCX trades to 23:30, or 23:55 in winter,** so its day is asked after 23:56. What expires on MCX that day is asked in the evening as well, in case Dhan drops it at midnight.
- **Not asked:** currency, NSE's commodity options, and the exchange's test symbols (`011NSETEST`).

### The week

**A week is complete when it has been counted, not when a run ended without a fault.** For each instrument that was listed in the week, the job compares the last day it was due with the last day it is held. The report of every run and the `status` command show the result, `status` for the week before as well:

| Word in the report | Meaning |
| --- | --- |
| not asked yet | the rest of the week's work. From Monday to Thursday this is normal: row 8 is asked once a week |
| did not answer | refused or failed; asked again in every run |
| expired, asked for once more | its last day is not held; tried on three evenings |
| expired and gone | Dhan no longer serves it. The week is then "finished, but not whole", never "complete" |
| held only near the money | its last day had to come through `rollingoption` |
| files that wait for an answer | day files not written yet |

It also says how many of the contracts that expire within a week are not held to the last session. **That number should be 0 each evening:** then a missed night costs one day of a contract and not its whole life.

**The weekend** asks from Friday 16:00 to Monday 06:00, but for the rest from 07:30 until the token on Saturday and Sunday, up to 80,000 requests on each of the two days (100,000 since 25 December 2026). That is 160,000, so even a week in which nothing was asked fits, by a little. When Dhan refuses for pace, the job goes on at two thirds of the pace, once for the refusals of one hour: a full hour stays full for some minutes and refuses each try. An hour without a refusal brings the full pace back. Without such an hour, refusals in two different hours slow it twice, to 1.11 a second: that is 96,000 in a whole day.

**What a weekend cannot repair:** a contract that expired in the week. Dhan serves it no longer, and `rollingoption` gives only the strikes near the money, of NSE's and BSE's options alone. NIFTY's weekly expiry is a Tuesday and SENSEX's a Thursday. That is why what expires today comes first each evening, and what expires within a week comes first in row 8.

**A silence on the last day is not believed at once.** A future that traded lately and has no candle on its last day, or any contract that is refused on it, is named in the report and asked for again on the next evenings, three in all. After that the report lists it under LOST.

**If Dhan no longer serves an expiry on its last evening** (not known yet): the first six strikes around the money are asked. If none of them has a candle that day although they traded in the days before, the rest of that expiry is not wasted on. The same holds if Dhan drops the expiry while it is being asked. Its options are then asked through `rollingoption`, which holds ATM±10 for an index and ATM±3 for a stock, and put back on their own strikes. A strike outside that window is unknown for that day. Dhan may prepare this data later, so it is tried for a week. A future has no such second way.

**When Dhan refuses:**

| Answer | What the job does |
| --- | --- |
| Too many requests (DH-904, 429) | waits a minute and asks more slowly: 1.67 a second after the first. After an hour without a refusal it asks 2.5 a second again. From the fifth refusal of a day the limit is taken for a real one: it waits for the next full hour and stays slower until midnight |
| Code 805, a warning that the account may be blocked | nothing more is sent for an hour, then at a quarter of the pace. A second warning the same day ends the day. Kept on the disk (`_state/dhan/block-warning.json`), so a restart does not forget it |
| Token refused | fetches a token once more; the same token refused twice stops the session |
| Data plan not active (profile, DH-902, 806) | stops, says so, and looks again an hour later |
| No such data | an answer like any other, but for a contract's last day (above) |
| Data in a form the job does not know | kept word for word and counted as a failure |
| Server error or timeout | three more tries, then again at the end of the session |
| NIFTY has no candle for a trading day | asks again every ten minutes. After an hour it asks for everything, and once more the next evening |

## 3. The files

Under `1MIN/`, one file a day, each `.bin.zst`:

| Folder | Holds | Written when |
| --- | --- | --- |
| `INDEX/<EXCH>/<NAME>/<YYYY>/` | one index | the index is held |
| `CHAIN/<EXCH>/<NAME>/<YYYY>/` | the nearest expiry, up to 50 traded strikes each side of the day's ATM, the spot, India VIX | every strike of that expiry is held |
| `FUTURES/<EXCH>/<NAME>/<YYYY>/` | that day's futures of one underlying | every one is held |
| `EQUITY/NSE/<YYYY>/` | every NSE stock | every one is held |
| `EXPIRY/<EXCH>/<NAME>/<YYYY>/<DAY>/<EXPIRY>` | NIFTY's and SENSEX's later expiries | every strike of it is held |
| `FNO/<EXCH>/<NAME>/<YYYY>/` | every strike, expiry and future of one underlying (SRC-27), on NSE, BSE and MCX | at once, and merged into as more is answered |

- **The first five are written only when they are whole.** A day still waiting for an answer has no such file, and the report names it. A contract that failed on three sessions no longer holds a file up; the report names it for as long as the file lacks it, and the file is written again if it answers after all.
- **MCX** (from the first night, PRJ-28) has `FNO/MCX/<NAME>` and `FUTURES/MCX/<NAME>`, the layout StrategySpace settled in E32. Its day is the calendar day.
- `candles.changed.json` is rewritten after a run that wrote a file StrategySpace scans. As with `tools/fyers`, `EXPIRY` and `FNO` alone do not touch it.
- **BSE's stock options** are in `FNO` and have no `CHAIN` file, as today.
- **Dhan's IV and Greeks are not taken** (SRC-28): StrategySpace works them out itself.

### Where, checked on the server (25 December)

`/srv/data/DATA_DOWNLOADER/` holds `ARCHIVE` (this repository's per-second recordings, `10001:10001`) and `OHLC` (the candles, `1000:1000`). Of these the job mounts `OHLC` alone. Every file there is `1000:1000` with mode 664 and every folder 775, and the job writes them so.

| The job writes | An existing file of the same kind |
| --- | --- |
| `1MIN/INDEX/NSE/NIFTY/2027/2027-01-04.bin.zst` | `1MIN/INDEX/NSE/NIFTY/2026/2026-12-24.bin.zst` |
| `1MIN/CHAIN/NSE/M_M/2027/2027-01-04.bin.zst` | `1MIN/CHAIN/NSE/M_M/2026/2026-12-23.bin.zst` |
| `1MIN/FUTURES/BSE/SENSEX/2027/2027-01-04.bin.zst` | `1MIN/FUTURES/BSE/SENSEX/2026/2026-12-24.bin.zst` |
| `1MIN/EQUITY/NSE/2027/2027-01-04.bin.zst` | `1MIN/EQUITY/NSE/2026/2026-12-24.bin.zst` |
| `1MIN/EXPIRY/NSE/NIFTY/2027/2027-01-04/2027-01-12.bin.zst` | `1MIN/EXPIRY/NSE/NIFTY/2026/2026-12-24/2027-01-05.bin.zst` |
| `1MIN/FNO/NSE/NIFTY/2027/2027-01-04.bin.zst` | `1MIN/FNO/NSE/NIFTY/2026/2026-12-02.bin.zst` |
| `1MIN/FNO/MCX/CRUDEOIL/2027/2027-01-04.bin.zst` | none yet; StrategySpace's `fno` command writes the same path |
| `1MIN/FUTURES/MCX/CRUDEOIL/2027/2027-01-04.bin.zst` | none yet, the same |
| `candles.changed.json` | the same file, rewritten |
| `_state/dhan/` (its lists, its index, a night's answers) | beside `_state/checkpoints.jsonl` and the rest of FYERS' |
| `_trial/dhan/` (a trial's own tree) | new |

`tools/fyers` opens what it needs in `_state` by name and never lists it, and it knows no `_trial`. So it reads nothing of the job's, and the job reads nothing of `_raw`, `_coverage` or FYERS' `_state`.

### For the README on the server

The README there was written on 11 December for FYERS alone. These lines are for whoever edits it when the job is switched on; this repository changes nothing on the server.

> **In "Who writes each part", in place of the row "future daily files":**
>
> | `1MIN/**/*.bin.zst` of the days from `DHAN_CANDLES_FROM` on | the Dhan candle job: the container `market-data-dwndr-candles` of market_data_dwndr, each evening after 16:00 and at the weekend | uid 1000 |
> | `_state/dhan/`, `_trial/dhan/` | the same job; its trial | uid 1000 |
>
> **In "Where to look":**
>
> | MCX: every strike, expiry and future of a commodity | `1MIN/FNO/MCX/<NAME>/`, its futures alone in `1MIN/FUTURES/MCX/<NAME>/` | `1MIN/FNO/MCX/CRUDEOIL/2027/2027-01-04.bin.zst` |
>
> **A section "Files from Dhan":**
>
> - The header's `source` says who wrote a file: `fyers` or `dhan`. A day of an underlying has one source. The Dhan job never replaces a file of FYERS.
> - Dhan's files hold no IV and no Greeks: those flags are off.
> - `FNO` files of recent days still grow, because a contract that no other file waits for is asked about once a week. A new version replaces the old one only after it was read back and found to hold everything the old one held.
> - There is no `_raw` for Dhan. The `.bin.zst` files are the only copy.
> - `_state/dhan/lists/` holds Dhan's public instrument list of each day, `store.sqlite` how far each contract is held, `work/` the answers of a night until they are filed, `aside/` answers that are in no file after a fortnight, `not-in-fyers-files.json` what Dhan has and FYERS' files of earlier days lack. Do not edit or remove any of it.
> - `_trial/dhan/` is a trial's own tree with its raw answers. It can be removed once the comparison with FYERS is settled and the operator says so.
>
> **In "Rules for this folder", in place of "Only `tools/fyers` writes here":**
>
> - Only `tools/fyers` and the Dhan candle job write here.
> - From `DHAN_CANDLES_FROM` on, do not run `tools.fyers frames` or `fno` for those days: they replace the files of their range.

**What ends with FYERS, because Dhan does not list it:** the spot of `NIFTYFPI`, and so its chain (its futures go on), and about 15 minor NSE indices and one of BSE's.

## 4. Who writes

**A service of its own, `candles`, in the same compose file: the backend's image, another command.** It is switched on by a compose profile, so until the operator turns it on nothing at all changes.

| Question | Answer | Why |
| --- | --- | --- |
| User | `1000:1000` | the OHLC folder's owner; the backend stays 10001 and never mounts it |
| Memory | 1.5 GB, no swap beyond it | past it the system ends this container and nothing else |
| Processor | one core, lowest share | end-of-day compression of the live capture comes first |
| Mounts | the OHLC folder; to read only, the folder with the calendar's copy; and the folder in which it says what it is doing | it cannot reach the live data, the broker's session or the archive |
| Secrets | the token URL and the four `DHAN_` values, by name | it is not handed the backend's `.env` |
| Ports | none; a network of its own | the deploy's health gate looks at the backend and frontend alone, and the job cannot reach the backend's API |
| Progress | a small file every five seconds in `MARKET_DATA/_candles`, read by the backend for `GET /api/candles` and the dashboard's page "Dhan Candles" | the live capture's container gets no new mount, and nothing is decided from that file |
| Restarts | at its start the job reads its own last status: if that does not say "stopped" and no mark `asked-to-stop` lies beside it, the restart is told on both pages for three days | a job ended for its memory can say nothing itself. A crash before Python has loaded the job is not seen this way; the page then says "stopped" or "no sign of life" |
| Start | with `compose up`, after the backend is healthy | the backend has made the calendar's folder by then; made by Docker it would be root's, and the backend could not write into it |
| Disk | it stops below 20 GB free | the disk is the archive's too |

Two choices keep a mistake in it away from live capture:

- **The backend does not read the `DHAN_` values.** Its settings refuse to start on a bad value, so a typing error in a Dhan seed would stop live capture. The job checks them itself.
- **A mount cannot fail.** A mount that fails, fails the whole `compose up`, and with it a deploy of the live stack. So the candle folder is written in the compose file and not taken from `.env`, and Docker may create either folder; the job itself refuses a folder that does not hold the candles.

With today's `.env` the resolved compose file is the same as before, line for line. With the job switched on, the backend's part is still the same, so switching it on does not restart the backend.

A second compose project was the alternative. It would be freer still, but it needs its own upload, image retention and rollback in the release tool, and the health gate already ignores this service.

## 5. The token

`POST` to the same `KITE_TOKEN_BROKER_URL`, with a fresh code each time. The Kite client's request, limits and errors move to `app/token_service/`, and both brokers use them; the Kite path behaves as before, and its tests are unchanged.

| Value | What it is |
| --- | --- |
| `DHAN_CLIENT_ID` | the Dhan account's client id |
| `DHAN_TOKEN_BROKER_TOTP_SEED` | the account's token API seed (not Dhan's login seed) |
| `DHAN_TOKEN_BROKER_CF_CLIENT_ID` | the Cloudflare service token's id |
| `DHAN_TOKEN_BROKER_CF_CLIENT_SECRET` | and its secret |

- All four or none. With none, the job waits and does nothing.
- "No token yet" is no refusal: the job waits as long as the service says, whoever needs the token meanwhile, and asks again.
- Only an answer whose `broker` is `dhan` and whose `client_id` is ours is accepted.
- The token lives in memory only. It is fetched again when it runs out, when Dhan refuses it, or after a restart.
- **A refused code is never tried again in the same quarter of an hour,** across restarts too. Five wrong codes in ten minutes lock the source, and the Kite token is fetched from the same source.

## 6. The handover from FYERS

1. **The job starts asking and keeping answers as soon as it is switched on.** That harms nothing, and from that night no expiring contract is lost.
2. **A trial** writes to a folder of its own (`_trial/dhan`) and reaches two sessions back, to days FYERS has written. `compare` sets the two against each other, candle by candle. On a holiday or a weekend it can run at any hour.
3. **The operator sets `DHAN_CANDLES_FROM`** to the day after FYERS' last day. Until then the job writes no day file. This matters: `tools/fyers` replaces files, so a Dhan file on a day FYERS has yet to write would be lost, and a day must have one source.
4. From that day on it writes what is missing. **A day that has a file is never replaced:** the file is put in place by a call that fails if the name exists. Only a file whose own header says `dhan` may be written again.
5. **After the handover, `tools.fyers frames` and `fno` must not be run for days from that date on.** They replace the day files of their range, and `frames` removes futures files it did not write itself.

### Whose candles a live future holds

FYERS keeps a live future's history by its place in the row, not by contract (found by StrategySpace on 25 December). `NIFTY26DECFUT`, the nearest future in December, holds November's candles from 28 October to 23 November and October's before that. FYERS' `FNO` files leave those days out; its `FUTURES` files hold the wrong ones.

**The trial tests whether Dhan does the same.** It compares Dhan's December, January and February futures on days before 24 November with the contracts that have expired since, minute by minute, by trades and prices, allowing for a split. It ends with one of these:

| It says | What follows |
| --- | --- |
| "its own candles, which FYERS cannot" | Dhan fills what FYERS lacks: see "The days a live future lacks" |
| "BY PLACE IN THE ROW" or "BEFORE A CONTRACT WAS LISTED" | **`DHAN_CANDLES_FROM` stays empty.** After each expiry the job would take another contract's candles for the day before; it has to leave them out first |
| "tells nothing yet" | too few minutes, or no expired contract in FYERS' files; the command `futures` can be run again later |

- **What the trial said** (25 December 2026, with the rule corrected that day): its own candles, on NIFTY, BANKNIFTY, M&M, SENSEX, CRUDEOIL and GOLD ([[dhan-candles-trial-2026-12-25]], section 4).
- **The rule was measured, not guessed.** On 8,017 days that FYERS' older files had copied, 51 to 100% of the minutes are the same; on 8,491 days of two different contracts, 0 to 22%. The limit is half. A minute counts only if both contracts traded in it. TECHM's December future holds October's candles with the split of 30 November worked in, and is recognised as well.
- **First a proof that the comparison works:** on days after the last expiry both must have the same contract's candles. The trial says on how many of those days they agree. An underlying with fewer than nine in ten is named as not told, and does not speak for the others.
- **Only the nearest month proves it.** January's place in November was December's, which still lives, so no file can show that copy.
- **MCX** can be compared once `fno --exchange MCX` has written its futures.

### The days a live future lacks

The operator, 25 December 2026: "there is no need to worry. Just make it as a feature that for upcoming futures there will be a retry every day so that the prices can be fetched and saved in the archives." (SRC-32 in StrategySpace; it answers Q-4.)

**Asked every evening, from now on.** Once what the day files wait for is in, the job looks at every live future of NSE, BSE and MCX, and asks for each market day since its listing for which Dhan has given no candle and no file has one.

- **January 2027's futures** came whole with the first evening: one question reaches back 88 days, and they were listed on 28 October (BSE 30 October).
- **MCX lists some futures a year ahead.** Those are asked further back, 88 days at a time, until a window is empty. That is done once.
- **An answer that brings no new day is not kept.** A question that fails holds nothing up; the next evening asks again.
- **`_state/dhan/futures-not-in-files.json`** names what is missing: days not given yet, futures without any candle, days not added yet and days refused for good, each with the reason, and what a contract still lacked when it expired.

**Added to the files only from `DHAN_CANDLES_FROM` on,** at most 20 minutes an evening, NSE and BSE first. Until then FYERS' writers still make these files anew and would drop what was added; the answers wait in `_state/dhan/work/`, however long it takes. Only a day refused for what its candles are goes the way of other leftovers after a fortnight.

- **Only a contract the file does not hold.** What is in a file, FYERS' or ours, is never touched. The old columns are copied as they are, IV and the Greeks among them; before the file is replaced, every value of the old one is looked up in the new one.
- **Only a day whose candles are its own.** Each day is compared with every other future of that day by the trial's rule. Refused and named are: a copy, a day that is not clearly other (over 20% of its minutes the same), a day that ends at the same price with the same volume and open interest, and one from before the listing. With fewer than ten common minutes it is refused only if the match and the turnover are both the same.
- **A day for which FYERS has no file of that underlying** gets one with Dhan's futures alone, but only a week after the day and only if FYERS wrote the day for others. Made earlier it could stand in the way of FYERS' own.
- **How a file of both is marked:** its header's `source` says `fyers+dhan` in place of `fyers`. StrategySpace 1.9.0 reads that field as free text and checks nothing about it, but refuses a header with anything added to it, so there is no room for more. A file that is Dhan's alone says `dhan`.
- **Which days are Dhan's** is in `_state/dhan/futures-from-dhan.json`: each contract's symbol with its days. It is written before the files.
- **Tried on real files** on 25 December: the trial's nine names, copies of FYERS' files, see [[dhan-candles-tests-2026-12-25]], section 9.

**Checked against FYERS' own prices** (StrategySpace's session, 25 December). FYERS holds January's prices of these days under February's name, so they could be compared with the trial's answers, 09:15 to 15:29, on 18 or 19 days each:

| January 2027 | All four prices equal | Close equal | Worst close |
| --- | --- | --- | --- |
| NIFTY | 83.9% of the minutes | 97.5% | 0.28% apart at most, over all five |
| BANKNIFTY | 92.0% | 98.8% | |
| RELIANCE | 88.5% | 98.6% | |
| M&M | 98.0% | 99.7% | |
| SENSEX | 98.8% | 99.9% | |

By that session's report the day's high, low and last price are equal on every day, and the volume too. So RELIANCE's candles are its own as well: what the trial's rule could not tell there is only in which minute a trade is counted.

**The operator's word on it:** "Yes, use Dhan" (25 December 2026, DEC-10), after seeing these numbers. With that the job asks while the contract lives; an earlier thought, to fetch a future only after its expiry, is closed (Q-5), since Dhan serves active contracts alone.

**One more proof is due before 4 January:** December's futures expire on Tuesday 29 December. FYERS gives them whole after that, and the job keeps Dhan's answers for as long as `DHAN_CANDLES_FROM` is empty. Compare the two before that date is set: afterwards the job removes each answer whose day is in the files.

**The dates.** The first expiry FYERS can no longer give is NIFTY's on **Tuesday 5 January**, so the job has to be on by Monday the 4th. The aim is earlier: the trial between 25 and 27 December, while the market is closed, and the job from Monday the 28th, so that the monthly expiries of the 29th (NSE) and the 31st (BSE) are held from both sides and can be compared.

### The nightly comparison with FYERS

Asked for by the operator on 25 December, so that the days from Monday 28 December to Friday 1 January, which both sources have, say whether the change-over is safe. FYERS stays the only writer of the day files in that time.

**Each night the job's own writers make that day's files in a folder of their own,** `_trial/dhan-nightly/1MIN/`, from the answers it keeps anyway: the same seven kinds of files as from the handover on. Dhan is asked nothing for it. So it is a rehearsal of the writing as well as a comparison.

| Look | When | What FYERS has by then |
| --- | --- | --- |
| 1 | 22:00 that evening | indices, cash, some stocks |
| 2 | 01:00 | most stock options. MCX's day is over at Dhan |
| 3 | 07:00, in the pause before the token | the whole day on an ordinary night |
| 4 | 20:30 | what expired that day comes with FYERS' next round |
| 5 | 07:00 on the second morning, only if something was not finished | the rest |

- **What is not finished is named and left out,** on either side. A group of FYERS counts as finished when its chain, its futures' file and its wide file are there and the wide one lacks nothing the others have; for MCX, when its options are in it. A contract Dhan was not asked for yet is no difference either.
- **For each group** (NIFTY, SENSEX, India VIX, the other indices, commodities, F&O stocks, cash): the share of closes and of all four prices that are the same; the typical and the worst gap of the close in rupees and in per cent, with contract and minute; the day's high, low and last price; volume and open interest; what one side alone has, minutes without a trade apart.
- **Contracts are compared over the whole day, to 15:44,** for both sources give them. Prices of shares and indices are compared to 15:29; what FYERS has from 15:30 to 15:39 is counted apart, with how far it moves the day's last price.
- **An expiry evening gets its own answer:** how many contracts expired, how many of them Dhan answered to their last day, and which not. That is known the same night, although FYERS brings what expired only with its next round.
- **"In the way of 4 January"** gathers all days: contracts or minutes Dhan lacks, closes, highs, lows or last prices far apart, a volume that is another one, a share, an index or a future that is off all day, files not written, torn or not alike, the expiry evenings, and the two points that are the operator's to decide.
- **"Far apart"** means more than 0.25% and 10 paise for prices and futures, more than 5% and one rupee for options. More than one close in a hundred, or one high, low or last price of the day in a hundred, stands in the way; so does a contract with 30 minutes of trade that Dhan has nothing of, more than one minute with a trade in a thousand that is missing, and a volume more than 2% apart. A last price that is far apart because Dhan's last minute holds more trades is counted in the report and stands in nobody's way: it is the later one. These limits (`nightly/against.py`, `nightly/standing.py`) are the builder's proposal, not a decision; each line says the number itself.
- **What is told and is no fault:** the chain of `NIFTYFPI`, whose spot Dhan does not list, and the chain of an underlying nothing of which traded (`SENSEX50`), which Dhan's side has and FYERS' does not.
- **The rehearsal on 23 and 24 December** (made on the 25th) gave these limits their last form. Of the closes 0.02% or fewer were far apart, among cash stocks 0.13%. In commodities Dhan counts 3 to 4% more volume than FYERS, and which of the two is right is open: FYERS keeps no daily candles of commodities to ask.
- **It runs beside the job in a process of its own,** which gives way for the processor and is the first to go when memory runs short. It opens the job's store in SQLite's read-only mode and takes no lock of it. A look that fails is tried three times and then left to the next; one that hangs is ended after an hour, or when the market's hours begin.
- **Kept:** `_trial/dhan-nightly/reports/<day>.md`, the report; `days/<day>.json`, its numbers; `1MIN/`, about 40 MB a day. The command `nightly --show` prints the last report, `nightly --day <day>` makes a look by hand.
- **It ends by itself:** no day from `DHAN_CANDLES_FROM` on is compared. **Set that date only after the last look,** on Sunday 3 January after 07:00: from the first run with it on, the job removes answers whose days are in FYERS' files, and a look that comes later would find them missing.
- **What it cannot say:** expiries that no day file waits for are asked once a week, so on most evenings they are "not asked of Dhan yet" and not compared.

## 7. Tasks, in build order

| # | Task | Done when |
| --- | --- | --- |
| 1 | This plan | checked against the facts above |
| 2 | The shared token client and Dhan's own, the env examples and docs | the Kite tests pass unchanged |
| 3 | Dhan's list and the names | the real list gives every name in the sample |
| 4 | The writers | fixtures made by `tools/fyers` come out byte for byte |
| 5 | Dhan's client and the store of answers | a torn write is repaired; every refusal has its test |
| 6 | The order of a night, and the dry run | the real list, no token |
| 7 | The day files from the store, the handover, the changed mark | FYERS' tree and ours are the same tree |
| 8 | The fallback through `rollingoption` | strikes come back on their own axis |
| 9 | `FNO` with its merge, MCX, and the answers removed once filed | a real day at full size; nothing goes unread |
| 10 | The trial and the comparison | a shifted minute, a split and a wrong index are named |
| 11 | The service, its compose entry, its docs | the compose file validates with today's `.env` |
| 12 | The closed hours at the request, the token's retry, the profile check, code 805, the week's count | each breaks a test when it is taken out |
| 13 | Throwaway containers on the laptop and the server | the report in `docs/70-quality` |

## 8. Known only from real answers

The trial settles these; each has a check that names it. It ran on 25 December and passed: [[dhan-candles-trial-2026-12-25]], with what is still open.

| Question | If the answer is no |
| --- | --- |
| Is a contract still served on its last evening? | the fallback above, for options |
| Is a stamp the candle's start? | the job sees NIFTY open at 09:16, writes no day file and says so |
| Are prices whole paise? | the candles are counted and left out, and their answers are not removed |
| Does Dhan adjust for splits (TECHM 30 November, BOSCHLTD 23 December)? | `compare` shows the ratio of the two sources |
| Does a live future hold its own candles before the last expiry? | **Answered on 25 December: yes** (section 6) |
| Does Dhan give a minute without a trade? | FYERS does, with a volume of 0; `compare` counts the minutes on one side only |

## 9. Not in this version

- **`1DAY` year files.** `tools.fyers days` can build them from these minutes. It is StrategySpace's command, and someone has to run it after the handover.
- **Past options** through `rollingoption`: FYERS holds that history.
- **Removing the old Kite historical library** (`app/historical/`): it stays.

## Sources

- Dhan's documentation, exported 2026-11-25: https://docs.dhanhq.co/docs-export.md
- Dhan's list: https://images.dhan.co/api-data/api-scrip-master-detailed.csv
- Limits: the export above, "Rate Limits"; per user: https://madefortrade.in/t/getting-429-toomanyrequests-error-from-dataapi/31968; refusals above 10,000 an hour: https://madefortrade.in/t/dh-904-error-on-historical-data-throttling-query/63756
- The profile call and its fields: https://dhanhq.co/docs/v2/authentication/ ("User Profile")
- The file contract: StrategySpace `docs/market_data/next/candles-plan.md` §3 and `tools/fyers/`
- The operator's decisions: SRC-25 to SRC-28 in StrategySpace's `docs/records/decisions.json`

## Measured (25 December, on the laptop, one core)

- **A real day at full size.** Every candle of 23 December from the server's files, told as Dhan's answers with Dhan's real list: 624 of 625 day files byte for byte FYERS' own. The one is BOSCHLTD, whose strikes from before its split are no longer in the list of the 25th. The 16 files Dhan has no source for are those named in §3.
- **A whole invented night,** with Dhan's real list of 157,000 instruments: 97,764 requests between 16:00 and 02:03, everything a day file waits for by 21:00, MCX from 23:56, a stop at the evening's share. The job's own work took 5 to 9 minutes and at most 510 MB.
- **The same night in its container,** with its limits, on the laptop and on `beonedge`: 74,587 requests of a shortened list, none between 09:00 and 16:00, at most 490 MB, the working area empty in the morning. The full report is [[dhan-candles-tests-2026-12-25]].
- **Merging** later contracts into one whole day of `FNO` files took 36 seconds of one core at level 17. Level 9, which they are written at now, is 18 to 20 times as fast on real files of NIFTY and SENSEX.
- **The first evening's clean-up,** when every contract brings weeks of days, grew with the square of the contracts and would have taken hours. Each file is now opened once: 120 stocks and 120 options over 20 days take 4 seconds in place of 22, and twice as many take 7.
- **Three reviews** (lost data, isolation and secrets, correctness) found 29 points, and a second look at the fixes 8 more. All are fixed; those that could have lost data each have a test (`test_dhan_losses.py`).

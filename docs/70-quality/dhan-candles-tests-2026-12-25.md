---
title: Dhan Candle Job Tests, 25 December 2026
area: quality
type: report
status: record
tags: [area/quality, type/report, status/record, dhan, candles]
up: "[[Quality-MOC]]"
related: ["[[dhan-candles-plan]]", "[[testing-strategy]]", "[[change-log]]"]
---

# The Dhan candle job, tested on 25 December 2026

**Result: ready for its trial, not for use yet.** Everything that can be shown without a Dhan account is shown. No request went to Dhan's data API or to the token service; what only real answers can settle is listed at the end.

- **Built:** branch `track/dhan-candles`, commit `c881496`. Nothing was merged, pushed, released or deployed.
- **Where:** the laptop, and `beonedge` in throwaway containers.

## 1. Test suites

Run from the worktree, in parts side by side.

| What | Command | Result |
| --- | --- | --- |
| Backend, Dhan's tests | `python -m pytest -q tests/test_dhan_*.py` | 526 passed |
| Backend, all others | `python -m pytest -q` on the rest | 988 passed |
| Lint | `ruff check .` | clean |
| Release pipeline | `bash release_manager/tests/release_test.sh` | 91 passed |
| Frontend | `npm run typecheck`, `npm run lint`, `npm test` | clean, clean, 237 passed |

**Do the tests bite?** For the rules added last (closed hours, token, warning 805, the week), the guarding line was taken out in a copy of the code, one at a time, 22 times. Each time at least one test failed.

**Three reviews by another agent.** The first found eight points in the closed hours and the week's count, four of them serious. All are fixed, each with a test. The second look found nothing that blocks and four small points; two are fixed. The other two are rare and stay:

- A contract whose expiry the exchange moved while the job was off for days may be named as lost when it is not.
- A contract that Dhan drops early, and whose id it gives to a new one soon after, would not be named.

The third read the changes of section 4 and found nothing that blocks and four points, all fixed.

## 2. The container, as compose starts it

The same image, user, limits and read-only root as the compose entry, with OHLC mounted read-only.

| Check | Laptop | Server |
| --- | --- | --- |
| Runs as `1000:1000`, 1.5 GB, one core, 128 processes, no capability, no port | yes | yes |
| Without the four values it says so and waits; at rest | yes, 38 MB | yes, 40 MB |
| Stops at once when told to | yes | yes |
| `status` before the first run | yes | yes |
| `plan` on the real OHLC folder, with Dhan's public list from its own address | 12 s, the same table | 20 s, table below |
| Without a network, with a wrong folder, with a seed that is no seed: says why, ends | yes | yes |

The dry run on the server for Monday 28 December:

| Order | Requests | Begins | Ends |
| --- | --- | --- | --- |
| Index spots | 166 | 16:00 | 16:01 |
| Expiring on MCX that day, so far | 1,054 | 16:01 | 16:07 |
| Expired on 24 December, once more | 396 | 16:07 | 16:09 |
| Nearest expiries | 36,358 | 16:09 | 19:54 |
| Futures | 1,326 | 19:54 | 20:02 |
| Cash stocks | 3,286 | 20:02 | 20:22 |
| Later expiries of NIFTY and SENSEX | 6,406 | 20:22 | 21:02 |
| All others, around MCX | 45,095 | 21:02 | 08:55 |
| MCX | 3,673 | 23:56 | 00:18 |

## 3. A whole night

**How.** The job's own `serve` command, on a clock that jumps, against a stand-in for Dhan in a second container. The stand-in tells FYERS' candles of 23 December 2026 (21,780 instruments, 5.46 million candles) in Dhan's form, with Dhan's real instrument list. Of the contracts no day file waits for, one in twenty was kept, to save time. The two containers had a network of their own. The server ran commit `cf4534b`, the laptop `9f76965`, two small fixes earlier.

**What that night did not have:** MCX candles (its 3,673 contracts were asked and told as empty) and an expiry, since nothing expired on 23 December. Both are covered by the test suite on an invented market, not by a real day.

| | Laptop | Server |
| --- | --- | --- |
| Requests, in the evening and after midnight | 74,587 | 74,587 |
| Asked from, to | 16:00 to 23:17, MCX 23:56 to 00:18 | 16:00 to 23:17, MCX 23:56 to 00:18 |
| Requests between 09:00 and 16:00 | 0 | 0 |
| Most memory, of 1,536 MB | 444 MB | 470 MB |
| The job's own work | 6 minutes | 8 minutes |
| Token fetched | 16:00 at the first need, 08:31:37 | the same |
| Answers still in the working area in the morning | none | none |
| FYERS' files of the day before | untouched | untouched |
| Files 664, folders 775, all `1000:1000` | yes, but for the three of the job's own index (644) | the same |

**The files against FYERS' own.** Each was written again with FYERS' name in its header and compared byte for byte.

| Folder | Equal | Not equal, and why |
| --- | --- | --- |
| `INDEX` | 166 | 15: Dhan lists no such index (`NIFTYFPI`, `BHARATBOND` and others named in the plan) |
| `CHAIN` | 225 | 1 differs: BOSCHLTD, whose strikes from before its split are no longer in the list of the 25th. 1 not written: `NIFTYFPI`, which has no spot |
| `FUTURES` | 226 | none |
| `EQUITY` | 1 | none |
| `EXPIRY` | 19 | none |

## 4. Speed of the wide files

Merging later contracts into one whole day's `FNO` files (227 names, 12 MB) took 36 seconds of one core at zstd level 17, nearly all of it compression. Since commit `6d0475c` these files are at level 9, as StrategySpace's own command writes them: NIFTY's of 2 December (1,416 instruments) takes 0.26 seconds in place of 4.56 and is 5% larger. A contract no other file waits for is asked about once a week, so a night merges into at most the days since: well under a minute.

### Against StrategySpace's finished writer

After the nights above, StrategySpace's `fno` command was finished (`4e98ea0b`). It now makes the fixtures of the wide files itself, MCX's among them, from an invented market.

- **The job's files equal the command's byte for byte:** all 12 of NSE and BSE and all 12 of MCX (`FNO/MCX` and `FUTURES/MCX`). Before the change to level 9 their content was already the same; only the compression differed.
- **Found on the way, and fixed:** Dhan's candles of a live future on days that FYERS' file leaves out were dropped, because a file of the underlying was there. They are now kept and named.
- **Found on the way, and fixed:** on the first evening after `DHAN_CANDLES_FROM` is set, the check before answers are removed would have taken hours. The night above had only one earlier day and did not show it.
- **The check on a future's candles** was tried on 302 real files of FYERS, where the answer is known: all 189 days of the five December futures were recognised as another contract's.

**The night was repeated on the laptop after these changes** (commit `c881496`), this time with four earlier real days beside the one it writes, as on a real first evening: 26.9 million candles, 17 to 23 December, with FYERS' wide files of the earlier days in place.

- The same 637 files equal FYERS' byte for byte, the same requests, none between 09:00 and 16:00.
- The working area was empty afterwards, and filing and clean-up took about a minute.
- All of FYERS' files of the day before were untouched, its 228 wide files among them.
- The container's memory peaked at 843 MB of 1,536, its file cache included.

## 5. Live capture

The containers `market-data-dwndr-backend` and `-frontend` were not touched: same start time (18 December), no restart, before and after. The compose file was resolved with the values of the old template, before and after the change: without the switch it is the same line for line; with it, the parts of the backend and the frontend are the same and `candles` is new.

## 6. Not proven, and what settles it

| Open | Settled by |
| --- | --- |
| Does the token service answer for the Dhan account? | the first start with the four values |
| Is a contract still served on the evening it expires? | the first expiry evening: the job says "Not served on its last evening" if not |
| Does a stamp name the candle's start, are prices whole paise, are splits worked in, is a minute without a trade given? | the trial's comparison with FYERS |
| Does a live future hold its own candles before the last expiry, or another contract's, as with FYERS? | the trial's last lines |
| Does 2.7 requests a second hold? | the first long night; the job slows down by itself. **Answered on 25 December: no,** see [[dhan-candles-trial-2026-12-25]], section 6 |
| When does Dhan's daily count start again? | the same |
| Dhan's profile answer in reality | the first run; an answer it does not understand is noted and stops nothing |

## 7. Made for these tests, and removed

- **On the server:** the containers `dhan-check-wait`, `-status`, `-plan`, `-wrong`, `-seed`, `-dhan`, `-job` and `-verify`, the network `dhan-check-net`, the images `dhan-check:9f76965` and `dhan-check:cf4534b`, and the folder `/srv/dev_stack/DHAN_CHECK`. No volume was made. Nothing was written under `/srv/data`.
- **On the laptop:** the same containers and network, the images `dhan-check:e4f144e`, `:wip`, `:9f76965`, `:cf4534b`, `:5fc6590` and `:c881496`, the copies of five days of candle files and of 302 futures files, and the night's output. Docker's build cache was left, since it cannot be told apart from other projects'.
- **Kept:** the scripts and logs of these tests, in `.temp/dhan-candles/evidence` of the worktree, which git ignores.

## 8. The morning, in order

1. **Look:** this report and the plan's first page. On tally's board, confirm the six decisions and answer the four questions (the fourth after the trial).
2. **Land:** on the operator's word, the track goes to `main` through tally, and tally's waiting records are committed. A release needs a clean `main`.
3. **Push, release, deploy:** `./release_manager/status.sh --do release minor`, then `--do export`, then `--do deploy`. Not between 09:10 and 15:40 on a trading day. Nothing of live capture changes.
4. **The server's `.env`:** the four `DHAN_` values. `MARKET_HOLIDAYS` has to hold the exchange's holidays, 25 December among them. `COMPOSE_PROFILES` and `DHAN_CANDLES_FROM` stay empty for now.
5. **The trial,** about half an hour: the command is in `APP_GUIDE.md`, "The candle job". On a holiday or a weekend at any hour, otherwise after 16:00. It prints the comparison with FYERS and, in its last lines, whose candles a live future holds; read both together.
6. **Switch on:** `COMPOSE_PROFILES=candles`, then the start command from the same page. In time for Monday 28 December, 16:00, so that the monthly expiries of the 29th and 31st are held from both brokers. At the latest by 4 January.
7. **The next morning:** the `status` command.
8. **After FYERS' last day,** and only if the trial did not say "BY PLACE IN THE ROW" or "BEFORE A CONTRACT WAS LISTED": `DHAN_CANDLES_FROM` is the day after it; start the job again. The README on the server gets the lines from the plan, section 3.

## 9. The futures' missing days, on real files (25 December, afternoon)

The version after v0.4.1 adds the days that live futures lack to FYERS' files. It was tried with the trial's answers (nine names, 44 futures) on copies of FYERS' real `FUTURES` and `FNO` files from 1 October to 24 December, in throwaway containers on the server that could only read the real folder.

| What | Result |
| --- | --- |
| Files that gained a future | 712, all now marked `fyers+dhan` |
| Of these, files that lost or changed a value | 0, every column looked up, IV and the Greeks too |
| Size | 1% more |
| January 2027 on NSE (NIFTY, BANKNIFTY, RELIANCE, M&M, BOSCHLTD) | all 19 days from 28 October to 23 November |
| January 2027, TECHM | 18 of them: Dhan has no candle for 28 October. The nightly question asks for it |
| January 2027, SENSEX | 18 days from 2 to 26 November; Dhan has none for 30 October |
| Days that looked like another contract's | none |
| Not added | 24 December, where FYERS had not written the stocks' and MCX's files yet |
| Time | 0.1 to 0.4 seconds a file on one core. All underlyings and MCX: some evenings of 20 minutes |

- **The first try showed a mistake.** For 24 December it made new files for four stocks that FYERS had simply not written yet; FYERS' own file could not have replaced them later. A file is now made only a week after its day.
- **Joined equals written whole:** two futures taken out of an invented `FNO` file and added again give the same bytes.
- **Not proven:** StrategySpace's own reader was read, not run, on a `fyers+dhan` file. It takes the source as any text (`crates/ssp-core/src/candles/header.rs`), and all else in the file is as FYERS writes it.

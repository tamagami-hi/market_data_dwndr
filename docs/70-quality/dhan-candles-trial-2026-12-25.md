---
title: Dhan Candle Trial, 25 December 2026
area: quality
type: report
status: record
tags: [area/quality, type/report, status/record, dhan, candles]
up: "[[Quality-MOC]]"
related: ["[[dhan-candles-plan]]", "[[dhan-candles-tests-2026-12-25]]", "[[change-log]]"]
---

# The Dhan candle job's trial, 25 December 2026

**Result: passed, and the job was switched on at 12:26.** It keeps Dhan's answers and writes no day file, because `DHAN_CANDLES_FROM` is empty. Four things have to be settled before that date is set; they are at the end.

- **What ran:** v0.4.1 on `beonedge`, 11:50 to 12:19, a small night: every index, and the nearest expiries and futures of nine names (NIFTY, SENSEX, BANKNIFTY, RELIANCE, M&M, TECHM, BOSCHLTD, CRUDEOIL, GOLD).
- **Compared:** 22, 23 and 24 December against FYERS' files, minute by minute and contract by contract.

## 1. The three checks

| Check | Result |
| --- | --- |
| The account is accepted, no warning of a block | Yes. A token came at once, and 3,942 requests in 29 minutes brought no refusal and no warning |
| Prices and times match FYERS, and what differs has a cause that can be shown | Yes, section 2 |
| No answer lost or unreadable | Yes: 3,942 asked, 3,942 kept, none odd, none lost |

## 2. Prices, minute by minute

`CHAIN` files are left out here, since they hold the same contracts as `FNO`. So are BOSCHLTD's contracts on the 22nd: that is its split of the 23rd, which FYERS has worked in and Dhan has not (a factor of 20).

| | Minutes | All four prices equal | Only the open differs in kind | A trade at a minute's edge | A brief price one side missed |
| --- | ---: | ---: | ---: | ---: | ---: |
| Options, NSE | 821,892 | 77.8% | 9.8% | 9.9% | 2.50% |
| Options, BSE | 178,831 | 89.6% | 9.3% | 0.9% | 0.15% |
| Options, MCX | 254,853 | 89.2% | 9.6% | 1.2% | 0.10% |
| Futures, NSE | 15,148 | 70.9% | 15.9% | 11.1% | 2.15% |
| Futures, BSE | 3,448 | 96.9% | 3.0% | 0.0% | 0.00% |
| Futures, MCX | 11,851 | 91.4% | 7.6% | 1.0% | 0.03% |
| Four stocks | 4,500 | 35.5% | 15.1% | 41.2% | 8.13% |
| Indices, NSE | 129,375 | 76.1% | 20.4% | 3.4% | 0.03% |
| Indices, BSE | 57,375 | 60.6% | 34.6% | 4.2% | 0.67% |

- **The open.** Dhan often starts a candle at the close of the minute before; FYERS starts it at the first trade. On the 23rd, of the contracts' opens that differ, Dhan's is its own last close in 95% (BSE) and 97% (MCX) of the cases; on NSE in 42%, where most of the rest are trades at the edge. For BSE's indices it is the other way round. The carried open can also widen the candle's high or low.
- **The edge.** The range of one side lies within the other's range of that minute and its two neighbours. The day's volumes agree: on NSE's contracts within 0.03% on the 23rd and 24th.
- **A brief price.** In 84% of these minutes on NSE's options Dhan's range lies inside FYERS', and in 90% the two volumes are within 5%. Half of them are 25 paise or less. Over the day, 99% of the contracts have the same high and the same low on both sides. That one source missed a short spike is the reading that fits; there was no third source to prove it.
- **Stamps** agree: both name a candle by its start. No price level is off.

**Chains.** The trial took a later expiry for NIFTY on the 22nd and SENSEX on all three days, because Dhan's list of the 25th no longer has what expired. The job itself writes no chain for a day before its first list. The other chains have FYERS' expiry; BOSCHLTD's lacks the strikes from before the split.

## 3. Volume and open interest

- **MCX volume:** Dhan has 3 to 5% more. In about 900 minutes of the 23rd FYERS' own candle moves while its volume is 0, which cannot be; Dhan has 40 such minutes.
- **Volume of an index** is another figure on each side, and FYERS has none for BSE's.
- **Open interest** is equal in 96 to 99% of the minutes on NSE. On BSE and MCX it is equal in 48 to 76%: the two take over new figures at different moments. Whose is nearer to the exchange's is not known.

## 4. Before `DHAN_CANDLES_FROM` is set

1. **15:30 to 15:39.** FYERS has these ten minutes, the closing auction, for the F&O stocks and eight indices; Dhan's answers end at 15:29. For the four stocks they held 5 to 7% of the day's volume. From the handover on, a chain has no spot in those minutes and a day built from minutes closes at 15:29.
2. **The open** of a candle means something else from the handover on. StrategySpace has to know it wherever it uses a one-minute open.
3. **"BY PLACE IN THE ROW".** The trial's last lines say it, for one day of one contract: GOLD of February 2027 on Sunday 8 November holds December's candles. 484 other contract-days show no such copy, and 46 are unclear. **Settled the same day: a false alarm.** That Sunday was the hour of Diwali trading. The February contract had single lots in 18 of the hour's 62 minutes, and the rule also counted as equal the minutes in which only the other contract traded a little. A minute now counts only if both traded. Checked on 8,017 days that FYERS' older files had copied (all still found, 51 to 100% of the minutes equal) and on 8,491 days of two different contracts (0 to 22%).

   On the trial's answers the corrected rule finds **no copy: 531 contract-days hold the contract's own candles and none is unclear** (111 have too few minutes). It says "Dhan gives each contract its own candles", seen on NIFTY, BANKNIFTY, M&M, SENSEX, CRUDEOIL and GOLD. It says nothing for RELIANCE, TECHM and BOSCHLTD: there both sides have the same day's volume, last price and open interest, but put too many trades a minute apart.
4. **The first expiry evening** has not happened yet: whether Dhan still serves a contract on the evening it expires shows on Tuesday 29 December.

## 5. Seen on FYERS' side

`CHAIN/BSE/SENSEX/2026/2026-12-24` holds no option candle, and `FNO/BSE/SENSEX` of that day has none of the contracts that expired on it. The file was written that evening at 20:44. Dhan no longer lists them. FYERS can serve expired contracts for as long as its plan runs, until about 1 January 2027.

## 6. The first long run: the pace was too high

The job began at 12:26:17 at 2.7 requests a second. At 13:24:04, after about 9,340 requests, Dhan answered "too many requests", again a minute later and a minute after that; then it accepted again. So Dhan has a limit for an hour, near that number. The trial was too short to meet it.

**Each of the three refusals slowed the job by a third,** which left 0.8 a second for the rest of the day. On an ordinary evening that would have cost only time. On a monthly expiry it would have lost contracts. A simulated evening of seven hours against that limit:

| | Requests answered | Refusals |
| --- | --- | --- |
| v0.4.1 | 26,590 | 3 |
| corrected: 2.5 a second, and one slowdown for the refusals of one hour | 63,001 | 0 |
| corrected, with 2,000 an hour taken by another program | 43,242 | 5 |

A monthly expiry needs about 55,000 that evening. The next one is Tuesday 29 December, so the corrected version has to run before 16:00 on that day. **With another program on the same Dhan account it does not fit** (the last row): what expires is asked first, about 35,000 requests, and the rest would wait for the next days.

The job's dry run of that evening, with Dhan's list of 25 December and nothing held yet: what expires is asked from 16:01 to 19:56, all that a day file waits for by 21:22, MCX from 23:56.

The scripts and logs are in `.temp/dhan-candles/evidence` of the worktree, which git ignores.

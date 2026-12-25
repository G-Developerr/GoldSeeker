# Signal rule study (December 2026)

Why the app's rule changed in 0.9.0, and how much to trust it.

## Method

The candidates, the periods and the decision rule were written down before any result was seen.

- Signals: the app's own technical engine, replayed day by day on Binance daily candles (no look-ahead).
- Universe: 45 coins, including some that collapsed. LUNA is cut at 2022-05-13 and FTT at 2022-11-15.
- Costs per side: fee 0.09 % (Revolut X taker) + slippage 0.10 %.
- Portfolio: one equal slot per listed coin, in cash when there is no position. Returns in USDT.
- **Development** 2018-06-01 to 2023-12-31. **Holdout** 2024-01-01 to 2026-12-20.
- Winner on development: best return / maximum drawdown, with at least 200 trades, a positive average
  trade in at least half of the years, and better than the live rule in both halves.
- Adopted only if it also beat the live rule on the holdout, on both return and drawdown.

All rules enter on WAIT FOR CONFIRMATION with score >= 65 and start with the invalidation level as stop.

| Development 2018-2023 | Return | Max drawdown | Ratio | Trades | Profit factor |
|---|---|---|---|---|---|
| Old rule (target, 30 days) | +116.0 % | 26.4 % | 4.39 | 2457 | 1.58 |
| R1: enter only with BTC above its EMA200 | +130.8 % | 25.6 % | 5.11 | 2328 | 1.65 |
| R2: R1, and exit when BTC closes below | +134.1 % | 25.1 % | 5.34 | 2342 | 1.66 |
| RS: enter only coins stronger than BTC (90 days) | +41.4 % | 19.0 % | 2.18 | 932 | 1.45 |
| TR: no target, 3 x ATR trailing stop, 120 days | +233.4 % | 28.9 % | 8.07 | 1083 | 2.20 |
| R1 + RS | +50.7 % | 18.3 % | 2.78 | 808 | 1.58 |
| R1 + TR | +244.7 % | 28.7 % | 8.52 | 1022 | 2.32 |
| **R2 + TR (adopted)** | **+252.9 %** | 28.3 % | **8.95** | 1037 | 2.35 |
| R2 + RS + TR | +63.7 % | 22.4 % | 2.84 | 515 | 1.75 |
| BTC buy and hold | +464.9 % | 76.6 % | | | |
| Equal-weight buy and hold | +271.7 % | 84.3 % | | | |

| Holdout 2024-2026 | Return | Max drawdown | Trades | Average trade | Win rate | Profit factor |
|---|---|---|---|---|---|---|
| Old rule | -32.0 % | 39.5 % | 1718 | -0.57 % | 54 % | 0.85 |
| **R2 + TR** | **-0.8 %** | 33.1 % | 826 | +0.72 % | 29 % | 1.12 |
| BTC buy and hold | +9.8 % | 65.4 % | | | | |
| Equal-weight buy and hold | -61.1 % | 82.4 % | | | | |

## What this does and does not show

- The new rule lost much less than the old one, and made no money in 2024-2026. The average trade was
  +3.0 % in 2024, -2.6 % in 2025 and -1.0 % in 2026.
- It returned less than holding BTC in both periods, with a much smaller drawdown.
- About 3 trades in 10 win. A few large winners pay for many small losses.
- The improvement is likely, not proven. In the holdout 32 of 41 coins did better, by 16.6 points on
  average, but a bootstrap over coins gives a 95 % range of -13 to +39 points, which includes zero.
  Coins also move together, so the real uncertainty is larger.
- The gain comes mostly from the trailing stop. The BTC filter alone added little.
- The holdout was not perfectly untouched: the old rule's 2025-2026 result on six coins had been
  seen before, during the backtesting work of 0.7.0.
- Only the technical part is tested. News, fundamentals, spreads and the 4h trend have no reliable
  free history. The coin list is still mostly made of survivors.

## Checks after the decision

These ran after the rule was fixed and changed nothing. Settings that look better on the holdout were
**not** adopted: choosing them there would make the holdout worthless.

| Variant of the new rule | 2018-2023 | 2024-2026 |
|---|---|---|
| Trail 2 / 2.5 / 3 / 3.5 / 4 / 5 ATR | +150 / +194 / +253 / +263 / +265 / +347 % | -20.5 / -3.4 / -0.8 / +7.2 / +11.5 / +12.2 % |
| Max hold 60 / 90 / 120 / 180 days | +252 / +253 / +253 / +253 % | -0.8 % for all |
| Score >= 65 / 70 / 75 / 80 | +253 / +173 / +124 / +69 % | -0.8 / +10.9 / +18.2 / +22.4 % |
| Same exits, entry on any status | +704 % (drawdown 57 %) | -67.7 % (drawdown 78 %) |

The rule in `backend/app/services/rule.py` was compared with the study's own simulator: 1860 trades,
3 differences, all in positions still open on the last day of the data, which the two close differently.

Any later change needs a new pre-registered plan and data after 2026-12-20.

The slow trend (0.29.0, below) runs next to this rule with virtual money only. It does not change it.

## Taker flow and trade size (0.22.0)

Question: does an unusual week of buyers (or sellers) in a hurry, or of bigger trades, say anything about the next one?

* Data: Binance daily USDT candles of 40 coins with at least five years of history, with the taker-buy volume and the
  number of trades. Readings from April 2019 to November 2026; only 10 coins had enough history at the start. Coins that disappeared are missing, so absolute returns are flattering;
  the comparison is with the average coin of the same week.
* Reading, once a week: the taker-buy share and the average trade of the last 7 days, as a percentile of the same coin's
  previous half year. "Unusual" is the lowest or highest tenth. 13,529 readings.
* Result: return of the next 7 days minus the average coin, averaged per week. t compares the weeks with zero.

| Reading | 2019–2023 | 2024–2026 |
|---|---|---|
| Unusually many buyers in a hurry | +0.63% (t 1.4) | −0.27% (t −0.8) |
| Unusually many sellers in a hurry | −0.52% (t −1.0) | −0.53% (t −1.7) |
| Unusually big trades | +1.00% (t 1.3) | +0.28% (t 0.4) |

Nothing reaches the usual limit of 2 in either period, and the 30-day results are no better. Five combinations (with each
other or with the direction of the price) were also tried; one passed the limit in the second period only (sellers together with big trades, −2.9%), with
67 readings and the opposite sign in the first. With that many tries one such result is expected by chance. So the
numbers are shown as a picture of the market and enter no score, signal or limit.

## Target or stop first (0.26.0)

Question: of the signals this app would have given, how often was the target reached before the stop? The answer is
shown next to a coin as a description of the past. It enters no score, signal, size or limit, and nothing was chosen
from it. The plan (cases, groups, costs, the 100-case minimum) was written on 2026-12-23, before any result.

* Data: the 45 coins of the rule's study, daily USDT candles from Binance, up to 2026-12-20. Several of them later collapsed.
* A case: status "wait for confirmation" with a technical score of at least 65, bought at the next open, with
  stop < entry < target. Stop = the app's invalidation level, target = its nearest resistance. At most one case per coin in 7
  days, followed for 30 days. If both levels were touched on the same day the order is unknown, so it is not counted as a target.
* Costs: 0.19 % per side. The 95 % range draws whole calendar months again, because coins move together.
* Shown: 2024 onwards, and only with at least 100 cases in 12 months. Otherwise the app says how few they were.

| Bitcoin | Reward / risk | 2018–2023: cases, target first | 2024–2026: cases, target first | Average after costs, 2024–2026 |
|---|---|---|---|---|
| above EMA200 | below 1 | 1090, 77.5 % | 717, 72.5 % (65.6–78.9) | −0.76 % (−1.8 to +0.3) |
| above EMA200 | 1 to 1.5 | 120, 50.0 % | 93, 29.0 % (too few) | −3.86 % |
| above EMA200 | 1.5 or more | 96, 44.8 % | 108, 25.0 % (7.4–43.3) | −1.90 % (−6.9 to +3.2) |
| below EMA200 | below 1 | 73, 74.0 % | 58 (too few) | |
| below EMA200 | 1 to 1.5 | 11 | 10 (too few) | |
| below EMA200 | 1.5 or more | 4 | 14 (too few) | |

How to read it: a high share does not mean a profit. When the target is nearer than the stop it is hit often, and the average
after costs is still about zero or below. No group shown has an average that is clearly above zero.

Two things to know. The plan had separate groups for 1.5–3 and for 3 or more; each had fewer than 100 cases, so they were
joined **after** seeing that, at the validator's own minimum of 1.5. And the study has daily candles only: the app's live score
also looks at the 4-hour trend, so a live score can be up to 5 points higher than the one used here.

Repeat it with `python tools/evidence_study.py FOLDER` from `backend/`.

## Slow trend (0.29.0)

Question: does a much slower rule lose less than ours without earning less? Idea: Donchian channels of nine lengths,
held as an ensemble and made smaller when the market is wild (after Zarattini and others, "Catching Crypto Trends"; the paper
itself could not be opened, so the exact rules here are ours). Four variants and the way to choose between them were written down
before any result (the plan's sha256 starts with `90207a43`).

* Rule (`backend/app/services/slow_trend.py`): for 5, 10, 20, 30, 60, 90, 150, 250 and 360 days, "in" when the close is the
  highest of the period, "out" when it falls under a line at the middle of the channel that only moves up. Size = share of the nine that are in ×
  25 % ÷ the coin's own yearly volatility over 90 days, never above 100 %. Next day's open, 0.19 % per side, no
  trade for a change under a fifth of the target.
* Data: Binance daily USDT candles, in dollars. Return / maximum drawdown.

| | June 2018–2023 | 2024 to 2026-12-20 |
|---|---|---|
| Bitcoin only | +154.6 / 19.8 % | +20.4 / 16.6 % |
| **Half Bitcoin, half Ethereum (chosen)** | **+141.8 / 15.1 %** | **+16.8 / 15.4 %** |
| Twenty biggest coins | +50.3 / 13.6 % | +16.0 / 9.7 % |
| Same size rule, always in | +202.0 / 41.6 % | +6.6 / 46.6 % |
| The app's rule | +252.9 / 28.3 % | −0.8 / 33.1 % |
| Bitcoin bought and held | +464.9 / 76.6 % | +9.8 / 65.4 % |

How to read it: it holds only 14–18 % of the money on average, so it loses little because it risks little. In the first
period it earned less than our rule. Bitcoin and Ethereum are known survivors, and 2024–2026 had already been seen while other
rules were studied, so it is not a clean test. That is why nothing changes hands: both rules run on paper from 2026-12-21
(`services/race.py`), the first day no study had seen, and nobody is called ahead before 90 days.

The comparison in the app counts in euro and uses the 38 study coins that still trade. That matters: over 2024–2026 the same
arithmetic gives our rule +10.4 % instead of −0.8 %, mainly because collapsed coins are missing, and the slow trend +22.8 % instead of +16.8 %, because the
dollar rose while it was invested. From 2026-12-21 on, a coin that stops trading is named on the page.

## Without Bitcoin's door (0.38.0)

Question from the owner: does waiting for Bitcoin above its EMA200 keep us out of coins worth entering? The plan was written before
the result (sha256 starts with `7762a18c`): the live rule with `btc_regime` off, for entries and exits, nothing else changed; reported
next to the live rule whatever comes out; the live rule does not change.

The list of the seven collapsed coins is not written down in full above, so this check used LUNA, FTT, EOS, MATIC, FTM, WAVES and MKR next to
the 38 that still trade. The live rule was measured again on the same coins: compare the two rows, not these numbers with the tables above.
Return / maximum drawdown, trades and average trade, in USDT, 0.19 % per side.

| | June 2018–2023 | 2024 to 2026-12-20 (43 coins) |
|---|---|---|
| The app's rule | +304.6 / 27.8 %, 1000, +7.90 % | −2.9 / 30.5 %, 828, +0.86 % |
| Without Bitcoin's door | +236.9 / 36.7 %, 1041, +7.45 % | −1.6 / 30.9 %, 842, +0.94 % |
| Its trades entered while Bitcoin was below | 78, +0.56 %, 31 % won | 57, +4.12 %, 35 % won |

How to read it: in the first period the door gave more return and a smaller fall. In the second the two are the same within noise. 57 trades are too few,
and that period had been seen before. So it neither shows that the door is needed nor that it hides profits, and nothing changes. From
2026-12-21 the rule without the door runs on paper as the third line of `services/race.py`, and nobody is called ahead before 90 days.

## Big moves and levels (0.29.0)

The bars of the hourly check (`services/pulse.py`) were set by how many messages they give, not by profit. Over nine
months of 2026, hourly prices of 12 coins, a move of 1.5 usual days in an hour (at least 4 %) or 2.5 in a day (at least 8 %) happens
2 to 5 times a month per coin (3.5 on average); half a usual day beyond a level, 2 to 6 times. No claim is made about what follows.

## Fed days (0.32.0)

Question: does Bitcoin move more after a decision of the Fed, and which way? Hourly BTCUSDT candles of Binance, the 32 scheduled decisions from
February 2023 to December 2026, from 14:00 in New York, against 176 other Wednesdays at the same hour. Range = highest over lowest.

| After | Median range, Fed | Median range, other Wednesdays | Fed days wider than the usual one | Up |
|---|---|---|---|---|
| 4 hours | 3.01 % | 1.29 % | 31 of 32 | 16 of 32 |
| 24 hours | 4.90 % | 3.52 % | 22 of 32 | |

It shows how much the price moves, not where it goes. So the app warns before a purchase in the 24 hours before a decision
and changes nothing in the rule, the score or the amounts. The same was not measured for US inflation, the ECB or the options, and
the app says so. Dates (`services/events.py`) were read on 2026-12-24 through search results of the official pages, which this
environment cannot open directly: federalreserve.gov, bls.gov, ecb.europa.eu, support.deribit.com. They can change.

## Waiting a day, and buying in instalments (0.33.0)

The plan was written before the numbers (sha256 starts `cc131629`). Neither result touches the rule, the score or the amounts.

**A. Does waiting help after a coin has run up?** Daily candles in dollars of 40 coins (two of them collapsed), 2018-06-01 to 2026-12-20. Event: up at least
15 % in a day or 30 % in a week, with no other in the 7 days before. 1,119 events.

| After | Cheaper | Median | Mean | Other days: cheaper, median, mean |
|---|---|---|---|---|
| 1 day | 58.1 % (54 to 63 %) | -1.30 % | -0.20 % | 49.6 %, 0.00 %, +0.11 % |
| 3 days | 53.8 % | -1.05 % | +0.48 % | |
| 30 days | 51.3 % | -1.21 % | +15.52 % | 55.0 %, -2.72 %, +4.56 % |

The range is a bootstrap by week (95 %). 2018 to 2023: 57.8 %; 2024 to 2026: 59.0 %. The best missed day was +85 %. So one day of waiting is offered as a
brake on haste, and the app says that it is not a way to a better price.

**B. Twelve monthly purchases or all at once?** Half Bitcoin, half Ethereum, 12 months, 0.19 % cost, 2,759 start days from 2018-06-01 to 2025-12-20.

| | Median | Worst | Ends with a loss | Median drawdown |
|---|---|---|---|---|
| All at once | +31.5 % | -76.5 % | 33 % | 55.2 % |
| 12 monthly | +22.4 % | -60.2 % | 30 % | 35.7 % |
| 52 weekly | +21.7 % | -59.7 % | 30 % | 34.0 % |

Instalments did better in 37 % of the starts, and in 81 % of those where buying at once lost. Four weekly parts instead of one purchase a month gave no
more coins (median -0.99 % Bitcoin, -0.59 % Ethereum). The start days overlap: independent samples are far fewer than 2,759.

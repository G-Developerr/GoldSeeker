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

# GoldSeeker rulebook (versioned)

These rules bind every module and every AI agent. Rules marked **[code]** are
enforced by code and covered by tests; an agent cannot override them.

## Rule #1 — No money is spent without the owner's explicit OK  **[code]**

* Default spend is €0. Only free data sources and a local AI model are used.
* Paid providers are locked. Unlocking needs an owner-approved monthly cap.
* The system may *ask* (spend request). No answer within 7 days = **no**.
* An approved cap is never exceeded. Real costs are always recorded.
* Applies equally to data, AI, infrastructure and — if ever added — trading.

## Capital protection  **[code]**

1. Never invest borrowed money, emergency savings or money for essentials.
2. Emergency reserve first: target = (essential expenses + debt payments) ×
   reserve months + extra liquidity. While incomplete, real-money crypto = €0
   and half of the surplus goes to the reserve.
3. Monthly crypto cap = surplus × profile % (very conservative 20 %,
   conservative 30 %, balanced 40 %), lowered by the owner's desired amount and
   by the maximum crypto exposure. Exposure counts the larger of the profile's figure and the
   recorded holdings.
4. Max monthly loss = surplus × profile % (2 / 3 / 5 %), or the owner's lower value.
5. Max risk per position: 1 / 1.5 / 2 % of crypto capital. Position size is
   derived from the stop distance **including fees** and what the same coin, already held,
   would lose at that stop. A coin that moves N times as sharply as Bitcoin (90 days) gets the smallest of the
   limits divided by N; an unknown one counts as twice as sharp. A calmer coin gets nothing extra.
6. Drawdown freeze: no new positions after an 8 / 10 / 15 % portfolio drop. The drop is measured per
   unit (like a fund's share price), so adding money never hides it. A missing price, or one older
   than 24 hours, makes it unknown, and unknown means no new position.
7. No signal, however "certain", raises any limit. Extra amounts can only come
   from the Opportunity Fund (unused monthly budget), with owner approval per use, at most one
   monthly cap per approval and three monthly caps in total (a running balance: money used does not
   come back except from later unused months). The fund never raises a risk limit.
8. The guard (`services/guard.py`) follows what was really bought with a stop that only moves up. It warns, it never
   sells. Three losing sales in a row: a pause of two days is proposed before the next purchase.
9. The pilot (`services/autopaper.py`) is off until the owner turns it on and uses virtual money only. No code path leads
   from it to a real order.

## Research integrity

* Never invent data, prices, wallets, trader performance or probabilities.
* Returning zero opportunities is a valid, often correct, result.
* Probabilities only from historical, out-of-sample evidence with a stated
  sample size and horizon; otherwise: *"Insufficient evidence to estimate a
  reliable probability."*
* Every important claim has a source (publisher, URL, published and retrieved
  time) and a label: VERIFIED, CORROBORATED, UNCONFIRMED, SPECULATIVE, OUTDATED.
  Copies of one announcement are not independent confirmation.
* Separate observations from interpretations. Show disagreements.
* A wallet transfer is not a purchase. Whales are not automatically smart money.
* Stale data is labelled stale; cached prices are never presented as live.
* Fees and slippage are included in every profit/loss figure; costs round up.
* Original recommendations are immutable; outcomes are appended, never edited.

## Base rates the agents must keep in mind

* Most altcoins underperform BTC over multi-year periods.
* High short-term momentum after a large pump often mean-reverts.
* Thin liquidity makes quoted prices unreliable for real orders.
* Small accounts are disproportionately hurt by fees; prefer fewer, better trades.

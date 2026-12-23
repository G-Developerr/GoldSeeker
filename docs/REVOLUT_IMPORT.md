# Revolut X import

`services/revolut_import.py`, `/api/portfolio/import/revolut-x`, card on the Portfolio page.

Revolut publishes no specification of the statement. The format was taken from public sample files
and open-source parsers, and **has not been tested against a real Greek export yet**.

Header: `Symbol,Type,Quantity,Price,Value,Fees,Date`. The file follows the language of the app, has no
row id and no time zone, and may start with the holder's name and address.

| Topic | Behaviour |
|---|---|
| Columns, types, months | English and Greek. Other languages: a message to export in English |
| Numbers | Decimal comma or point is taken from the number itself, else from the rest of the file; if neither proves it (`1,234`), the row is refused |
| Dates | Read as Europe/Athens. `03/04/2026` is refused unless the file shows the order |
| Buy, Sell | Imported when quantity, price or value, fee and date are all certain |
| Send, receive, staking, rewards, cash | Listed as skipped, never counted as buys |
| Not in euro | Refused, no exchange rate is guessed |
| Missing fee | Refused, never treated as 0 |
| Price | From the less rounded of price and value / quantity; refused if they disagree |
| Fee | Added to the cost of a buy, taken from a sell, as in manual entries |
| Duplicates | Same coin, side and quantity within a minute. Within 12 hours and 1 %: "maybe the same", not selected |
| Sell of coins the app does not know | Refused, the owner first records how they were acquired |

The preview saves nothing. To import, the browser sends the same file again with the chosen lines;
all of them go in, or none. File contents are never logged or stored, and the audit log records only
how many rows were added.

## Binance and Kraken files (0.27.0)

A buy paid with another coin (not with euro) is saved with `exchanged: true` when its sale goes in with it, so it does not count
as new money in the drawdown (0.30.0).

The same card reads them (`services/exchange_import.py`); the venue is recognised from the header. The layouts come from
public documentation and sample files and **have not been tested against the owner's own exports**.

| Topic | Behaviour |
|---|---|
| Binance | Spot trade history, both layouts (`Date(UTC),Pair,Side,Price,Executed,Amount,Fee` and `Market,Type,…`). Times are UTC |
| Kraken | "Trades" export. Times are UTC. The "Ledgers" file is refused with a message |
| Paid in euro | One movement, as in Revolut X |
| Paid with another coin (`SOLBTC`, `SOLUSDT`) | A sale of the one and a purchase of the other, both at that hour's price in euro from Binance's public candles. Without that price the row is refused |
| Paid in dollars or another currency | Refused, no exchange rate is guessed |
| Fee in a third coin (BNB) | Its value in euro is added to the cost, and the coin leaves the portfolio as a sale |
| Selection | The movements of one trade that can go in are chosen together. When the coin that was sold is not in the portfolio, only the purchase goes in, and it counts as new money |
| Monthly limit | A purchase paid with another coin is not new money, so it does not use up the month's cap |

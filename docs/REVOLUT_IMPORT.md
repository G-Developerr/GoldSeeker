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

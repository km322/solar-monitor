# Money estimates

The dashboard can show what your solar saves, in dollars. This works for PG&E electricity on NEM 2.0 with the E-TOU-C rate. With any other utility or plan, leave the settings below empty.

These are estimates from your own solar meters. PG&E's meter and bill decide what you pay. Taxes and some small fees are left out, except your city's Utility Users' Tax on the fixed charge and on what is due at the true-up.

## Turn it on

1. Download the PDF of your latest bill from pge.com, with all its pages.
2. On the dashboard's [Settings screen](settings.md#the-settings-screen), press **Fill in from a bill (PDF)** and choose the file.
3. Check the fields, then press **Save and restart**.

Nothing is saved before step 3. The screen says what it filled in and what it didn't find on the bill. Those fields stay as they were: a bill prints a city tax or a medical baseline only if you have one. A scan or a printout can't be read. Solar Monitor doesn't keep the bill.

You can also copy the values yourself, on that screen or in `.env`, as you have to in Docker. In `.env`, the line above each `BILLING_*` value says where the bill prints it. Write a value as the bill does: `01/2027`, `$1,234.50`, `ETOUC`, `NEM 2.0` or `PG&E`. For the rate schedule, write `ETOUC` also when your bill only says "Time-of-Use (Peak Pricing 4 - 9 p.m. Every Day)". The `BILLING_SEED_*` values are for the true-up balance and cover the months before Solar Monitor started. After a change in `.env`, [restart Solar Monitor](settings.md#use-a-changed-setting).

If a value can't be understood, `logs/solar.log` names it and the app leaves it out. With an unknown rate schedule, program or utility, the estimates stay off.

## The Money card on Home

- **Saved today:** what solar took off today's bill. Each hour's solar counts at that hour's price, minus a small state charge on power sent to the grid.
- **Cost today:** power bought from the grid, minus the credit for power sent out, plus the daily fixed charge.
- **Price now:** peak (4-9 PM) or off-peak, the price per kWh and when it changes.
- **True-up balance:** your credit or debt for the year so far, as if it were settled today, and the month it settles. Below it can be:
  - fees that credit can't pay, and when unused credit expires;
  - about what PG&E pays for extra power once those fees are taken out;
  - days since the last bill that are missing from the log.

Notes under the card say when prices may be out of date, when settings use defaults, when PG&E may not supply your power, or when a CARE, FERA or Medical Baseline discount is left out.

## The $ view in History

It shows each period's cost without solar, your cost, the total cost with the fixed charge, and what solar saved.

- The rows of a day or week add up to its total, give or take a few cents.
- PG&E works out its baseline adjustment per month, so it is only in the totals for whole months and in the true-up balance.
- Periods with a logger outage are marked as estimated. PG&E's own data can [fill them in](pge-check.md#fill-in-outages) later.

## New rates

PG&E's rates usually change every January 1. They are kept in `solar_monitor/tariffs/pge/`. To add new ones, follow section 7.3 of [pge-billing-spec.md](pge-billing-spec.md), which has all the billing rules and their sources.

# PG&E solar billing spec

This spec is research plus the original design. Where it differs from the code, the code wins: the app calculates only NEM 2.0 with E-TOU-C, not NBT and not a CCA's charges.

**Household assumptions**
- PG&E electric service.
- A SunPower PV system with no battery. (The household's own plan details live in its private `.env`, not here.)
- The logger records cumulative kWh every 5 minutes for solar, gross import, gross export and home consumption, with UTC timestamps.

**Conventions**
- **Confidence tags:**
  - `[H]`: primary tariff, decision or advice-letter text, confirmed by an independent check.
  - `[M]`: arithmetic derived from verified values, one illustrative PG&E sample, or a reliable secondary source.
  - `[L]`: forum posts, conflicting sources, or unconfirmed.
  - `[U]`: not found (a gap).
  - Anything `[L]` or `[U]` must be a config switch, not hard-coded.
- **Source keys** such as `NEM2`, `ETOUC` and `AL7846` map to URLs in Appendix A. Every claim cites at least one.
- **"Derived"** values are my own decimal arithmetic on verified tariff numbers. I rechecked them on 2026-11-27, and every published total equals the sum of its components to the fifth decimal. PG&E does not publish the derived numbers themselves.
- **Rates** are bundled and non-CARE unless stated. Unless marked otherwise, current values took effect 2026-03-01, were confirmed current on 2026-11-27, and are expected to be replaced on 2027-01-01.

---

## Key points for implementation

1. **Plan.** Treat the home as NEM2 on E-TOU-C until the bill says otherwise. The NEM2 window is [H | AL4999, NEM2]; the E-TOU-C default is [M | TOUFAQ].
2. **Core NEM2 identity (bundled).** Monthly pre-tax NEM charge = `sum_h N_h * r_h + nbc * sum_h max(0, -N_h) + baseline adjustment`, where `N_h` is clock-hour net import (import minus export). Put simply: hourly net imports cost the full TOU rate, and hourly net exports earn the TOU rate minus the NBC rate (0.01230 $/kWh since 2026-03-01). [M | NEM2 SC 2.b-2.c, E4792, AL5257, GUIDE]
3. **Monthly cash.** NEM charges build up all year. Each month the bill is only the Base Services Charge (0.79343 $/day for most customers) plus local tax, and solar credits cannot offset it. [H | GUIDE, SOLARPAGE, AL7846]
4. **True-up.** Amount due = MAX(YTD NEM charges, YTD NBCs). A transition rule applies to minimum delivery charges billed before 2026-03-01. Leftover credit is erased. Net-surplus kWh earn NSC (0.02804 $/kWh for December 2026 true-ups), bundled customers only. The formula is [M | AL7351, SAMPLE_TU]; the zeroing and NSC rules are [H | NEM2 SC 2.h, SC 5, NSC].
5. **Hourly savings** (derived, before monthly and annual corrections) = `solar_kWh * TOU total rate - nbc * hourly net export kWh`.
6. **Biggest open modeling question.** How does E-TOU-C's baseline credit (0.08140 $/kWh) behave in months with net export? The plausible rules differ by about $24 in a strong net-export month for territory X, Code B (294 kWh x 0.08140, derived). One summer bill settles it. [L | ETOUC, NEM2]
7. **Rates change on 2027-01-01.** Final values come in PG&E's late-December Annual Electric True-Up filing. The rate file must be updated then, and the app must warn after 2026-12-31 until it is. [H | AL8025, NBCBA]

---

## 1. Billing model summary

### 1.1 Which plan applies

| Question | Answer | Conf. / source |
|---|---|---|
| NEM2 window | NEM1 closed when PG&E hit its cap on 2016-12-15. NEM2 took effect 2016-12-16 and closed to applications submitted after 2023-04-14. | [H] AL4999, NEM2 Sheet 1 |
| NEM2 sub-schedule | A NEM2 solar system of 30 kW or less is on sub-schedule NEM2S. Confirm NEM2 (not NEM1) from the PTO date (Section 5, row 15). | [H] NEM2 Sheet 8 |
| PTO before 2016-12-16 | NEM1: no NBCs, and TOU is not required. Not modeled here. | [H] AL4999 |
| Legacy term | NEM2 lasts 20 years from the original PTO, ending with the Relevant Period that ends on or after the 20th anniversary. It stays with the system if the system stays at this address. | [H] NEM2 SC 8.a, 8.c |
| Bill identification | NEM bills say "Enrolled Programs: Net Energy Metering (NEM)" and "Summary of Your Year-to-Date (YTD) NEM Charges". That label does not separate NEM1 from NEM2, so use the PTO date. A bill of October 2026 says "Net Energy Metering (NEM2)". NBT bills say "Enrolled Programs: Solar Billing Plan" and "Rate Schedule: EELEC Electric Home", and show an "Energy Export Credit Bank". E-ELEC alone does not prove NBT. A suffix like "ETOUC/NEM2" is unverified. | [H] SAMPLE_M, SBPGUIDE, EELEC Sheet 1 |
| Rate schedule | NEM2 requires a TOU schedule. Candidates: E-TOU-C (PG&E moved most residential customers to it from Oct 2020 through 2022; NEM customers moved at their true-up), E-TOU-D, EV2-A (needs an EV, the battery pilot, or a primary heat pump), and E-ELEC (NEM/NEM2 customers need an eligible technology). E-6 closed 2016-05-31. Read the "Rate Schedule:" line on the bill. | [H] SOLARPAGE, TOUFAQ, EV2, EELEC, E6 |
| Battery | NEM paired storage (NEM2 SC 9) bills differently and is not modeled. Confirm there is no battery. | [H] NEM2 |

### 1.2 NEM2 in plain language

- **Netting.** Each billing month, PG&E nets the electricity you took from the grid against the electricity you sent to it, separately for each time-of-use period. On E-TOU-C, peak is 4-9 p.m. every day and everything else is off-peak.
- **Charges and credits.** If you used more than you sent in a period, you pay that period's price. If you sent more, you get a credit at the same price, minus about 1.2 cents per kWh of state-mandated "non-bypassable charges" that solar credits cannot cancel.
- **Settled once a year.** These charges and credits are tracked all year and settled once, at the annual true-up. Each month you pay only the Base Services Charge (about $24 for most homes) plus city taxes. Solar cannot reduce this charge.
- **At true-up:**
  - If the year's charges exceed your credits, you pay the difference.
  - You always pay at least the year's non-bypassable charges.
  - Leftover credit is erased.
  - If you sent more kWh than you used over the whole year, PG&E pays a small surplus rate (about 2.7-3.1 cents per kWh in 2026) for the extra kWh. This applies only if PG&E, not a CCA, supplies your generation.
- **Baseline credit.** On E-TOU-C, the first block of each month's usage (the "baseline" allowance) gets 8.14 cents per kWh off.
- **Climate Credit.** Every household gets the California Climate Credit. In 2026 it was $36.18 on the August bill and $36.18 on the September bill.
- **CCA customers.** If a Community Choice Aggregator (MCE, SVCE, Ava and so on) supplies your electricity, PG&E settles only the delivery part. The CCA settles generation under its own rules and calendar.

### 1.3 NEM2 precise rules

- **R1. Netting.** Within each monthly billing cycle, for each discrete TOU period:
  - Net consumption is billed at that period's otherwise-applicable-schedule (OAS) price.
  - Net generation is valued at the same price, except for the NBC calculation.
  - If net usage across all periods is exactly zero, Tier 1 rates apply. We ignore this case.
  - [H | NEM2 SC 2.b, AL 7076-E eff. 2023-11-22]
- **R2. Linearity.** Within a sub-period whose rates are constant, `sum_p net_p * rate_p = sum_h N_h * r_h`. So accruing per hour gives the same total as PG&E's monthly netting. The non-linear exceptions are the baseline cap, the annual floor and zeroing, and NSC. [M, derived from R1]
- **R3. NBC definition.**
  - NBCs are Public Purpose Programs (PPP), Nuclear Decommissioning, the Competition Transition Charge (CTC) and the Wildfire Fund Charge (WFC).
  - They are charged on kWh consumed "in each metered interval net of exports" and cannot be reduced by export credits.
  - PG&E's stated basis is "positive net hourly consumption".
  - [H | NEM2 SC 2.c (AL 7846-E, eff. 2026-03-01), E4792, AL5257]. No 2026 document re-confirms the hourly interval. [U]
- **R4. NBC bill mechanics.** The bill has two lines:
  - "NBC Net Usage Adjustment" = -(cycle net kWh) x NBC rate.
  - "State Mandated Non-Bypassable Charge" = sum of hourly net imports x NBC rate. PG&E says the adjustment is "to ensure that you don't pay for NBCs twice".
  - Net effect: hourly net exports are credited at the TOU total rate minus the NBC rate, and hourly net imports pay the full rate.
  - [M | GUIDE p.31, E4792. The sample is a CCA EV2A bill at pre-March-2026 rates (5.79 / 168 kWh = 0.03446). The formulas come from customer bills.]
- **R5. NBC rate.**
  - Non-CARE: 0.01230 $/kWh from 2026-03-01 (PPP 0.00614 + ND -0.00002 + CTC 0.00027 + WFC 0.00591). It is the same on E-TOU-C, E-TOU-D, EV2, E-ELEC and E-1.
  - Non-CARE, 2026-01-01 to 2026-02-28: 0.03445 (PPP was 0.02829).
  - Medical Baseline, non-CARE: 0.00639 (exempt from the WFC).
  - CARE: below 0.00639 (CARE is also exempt from the CARE-surcharge part of PPP). The exact value is not published.
  - [H components | ETOUC, AL7797] [M totals, derived] [U CARE | DCARE]
- **R6. Baseline credit (E-TOU-C only).**
  - Rate: 0.08140 $/kWh from 2026-03-01; 0.09566 from 2026-01-01 to 2026-02-28.
  - It applies to usage up to the allowance. Allowance = billing days x daily quantity, set by baseline territory, season and Code B (basic) or H (all-electric). Allowance and rates are prorated by days across a season change. Under NEM2 the credit applies to the cycle's net usage.
  - The tariff does not say what happens in a net-export cycle:
    - SC 2.a (net generation valued "at the rate for the kWh up to the baseline quantity") is written for tiered baseline schedules, while E-TOU-C falls under SC 2.b.
    - Forum bills show the credit reversing into a charge in net-export months.
  - Confidence: [H value | ETOUC SC 4, Sheet 2] [L net-export treatment | NEM2]
  - E-TOU-D, EV2-A and E-ELEC have no baseline credit. [H | ETOUD, EV2, EELEC]
- **R7. Settlement timing.**
  - NEM charges (energy, the two NBC lines, the baseline line, energy taxes) are calculated monthly and billed at true-up. The NEM summary resets to zero at true-up.
  - Conflict: PG&E's guide says there is no monthly reconciliation option (customers can prepay as an account credit), while NEM2 SC 2.f says small customers "may pay monthly or annually".
  - Default to annual and allow a per-household override.
  - [H | GUIDE, NEM2 SC 2.f]
- **R8. Base Services Charge (BSC), from 2026-03-01.**
  - Rates: Tier 1 (CARE) 0.19713 $/day, Tier 2 (FERA or deed-restricted housing) 0.39688, Tier 3 (everyone else) 0.79343. That is $6.00 / $12.08 / $24.15 per month at 30.4375 days.
  - It is billed monthly and cannot be offset by generation credits, either monthly or at true-up.
  - It replaced the Minimum Delivery Charge on E-TOU-C, E-TOU-D, EV2, E-ELEC and E-1.
  - City Utility Users' Tax and franchise surcharges are also billed on it.
  - [H | AL7846, ETOUC, SOLARPAGE, SAMPLE_M]
- **R9. Minimum Delivery Charge (MDC), before the BSC.**
  - E-TOU-C, E-TOU-D and EV2: 0.40317 $/meter/day from 2026-01-01 to 2026-02-28.
  - It was billed monthly and credited against the true-up amount.
  - Values before 2026 were not compiled. PG&E's sample bill prints 0.39167, which is illustrative and must not be used.
  - [H | WB_ETOUC_2026_01, AL7797] [U for 2025]
- **R10. True-up amount (Relevant Periods entirely on or after 2026-03-01).**
  - Formula: MAX(net electricity charges, NBCs), with the BSC paid separately each month.
  - The only source is AL 7351-E, which calls it "high level". The NEM2 tariff text (SC 2.d, 2.h) still describes the delivery minimum bill.
  - No post-March-2026 true-up statement confirming the arithmetic has been seen.
  - [M | AL7351]
- **R11. Transition (Relevant Periods that include service before 2026-03-01, i.e. true-ups through about February 2027).**
  - PG&E's sample transition true-up (dated 04/15/2026) shows:
    - Total NEM Charges Before Taxes: -$6.96
    - "Total Electric Minimum Delivery Charges up to March 1, 2026": $17.62
    - Total NEM Charges: $0.00
    - NSC: -$0.60 at 0.03094
  - This fits `MAX(NEM, NBC, MDC) - MDC_paid`.
  - AL 7351-E section 3.3.3 commits that NEM customers will not lose credits earned under the minimum-charge rules.
  - [M | SAMPLE_TU, AL7351]
- **R12. Relevant Period.**
  - It is 12 monthly billing cycles starting on the PTO approval date, repeating on each anniversary.
  - It ends early if service ends or the customer changes CCA or ESP.
  - The true-up month is printed on each bill: "Your NEM balance will be reconciled on your annual True-Up statement (mm/yyyy)".
  - [H | NEM2 SC 2.g, SAMPLE_M]
- **R13. End of the Relevant Period.**
  - Remaining credits are set to zero.
  - Net Surplus Electricity (kWh generated in excess of kWh consumed over the Relevant Period) is paid at the NSC rate for the true-up month.
  - NSC rate = the simple 12-month average of PG&E's DLAP price from 7 a.m. to 5 p.m., with a cutoff on the 20th of the month before the true-up month. It is recalculated monthly.
  - NSC is applied first to amounts owed to PG&E. Any remainder rolls forward, or the customer can request a check if it exceeds $1.
  - The Renewable Attribute Adder is paid only if the customer files Form 79-1155-02, so ignore it.
  - CCA and Direct Access customers get no NSC from PG&E.
  - [H | NEM2 SC 2.h, SC 5 (AL 7489-E, eff. 2025-01-22), NSC]
- **R14. Climate Credit.**
  - It is a dollar credit per household, not a NEM energy credit, and solar customers receive it.
  - 2026: $36.18 in the August bill cycle and $36.18 in the September cycle. D.26-04-036 moved it from April/October.
  - It appears to offset the cash amount due, carry forward, and not be zeroed at true-up. That is inferred from the CPUC FAQ (URL not captured); PG&E does not say so explicitly.
  - [H amount | CC_PR, ETOUC, CC_PAGE] [L treatment]
- **R15. Taxes.**
  - Energy Commission Tax (the CA Electrical Energy Surcharge, 0.00030 $/kWh since 2019-01-01) and city Utility Users' Tax appear inside monthly NEM charges.
  - The true-up statement shows "Total NEM Charges Before Taxes" and then "Taxes".
  - The exact basis and the handling of negative amounts are unverified.
  - [M | SAMPLE_TU, GUIDE, CDTFA]
- **R16. Mid-cycle changes.** PG&E splits a bill into sub-periods at season changes and rate-change dates and prices each separately (sample: 02/16-02/28/2026 and 03/01-03/15/2026). [H | ETOUC SC 4, SAMPLE_M]
- **R17. TOU clock.** The tariffs give wall-clock hours with no time-zone statement. Assume local prevailing time (PDT in summer). [L | ETOUC]

### 1.4 NBT (Solar Billing Plan) in plain language

This section applies only if the bill says "Solar Billing Plan". A NEM2 home stays off NBT unless one of the events in 1.6 happens.

- The home must be on E-ELEC.
- Every imported kWh is charged at the full price.
- Every exported kWh earns a separately published hourly export rate. In 2025-2026 application vintages this is often under 1 cent at spring midday and can exceed $1 on summer evenings.
- There is no netting.
- **Monthly payment.** You pay every month. Credits are dollars held in separate banks:
  - Generation credits only reduce generation charges.
  - Delivery credits only reduce delivery charges.
  - Neither covers NBCs or the Base Services Charge.
  - A small bonus credit (ACC Plus) can pay any charge.
- Credits roll over from year to year while the home stays on NBT.
- Annual surplus kWh are first charged back at an average export rate, then paid at NSC.

### 1.5 NBT precise rules

- **N1. Rate plan.**
  - Residential NBT customers must take E-ELEC (SmartRate is optional).
  - TOU periods every day, including weekends and holidays: peak 4-9 p.m.; part-peak 3-4 p.m. and 9 p.m.-12 a.m.; off-peak at all other hours.
  - Summer runs Jun 1-Sep 30 and winter Oct 1-May 31, prorated by days.
  - No baseline credit, no minimum charge, and an income-tiered BSC.
  - [H | NBT Sheets 1, 9 (AL 7975-E, eff. 2026-08-28), EELEC SC 1-2]
- **N2. No netting.**
  - The import and export channels "are not netted".
  - The residential billing interval is 1 hour; 15-minute data is available on request.
  - [H | NBT Sheet 7, SC 1.b; D2212056 s.8.4.8]
- **N3. Import charges.**
  - Gross hourly imports are billed at the E-ELEC total rate.
  - For credit offsets, the rate splits into:
    - "Energy Produced" = generation + bundled PCIA (footnote: "combined for presentation").
    - "Energy Delivered" = all other volumetric components except the four NBCs.
    - NBC = 0.01230.
  - This split reproduces all six E-ELEC totals exactly. The bucket for the tiny ECRA component (0.00002) is unverified.
  - [M | EELEC Sheet 3]
- **N4. Export credits.**
  - The hourly Export Compensation Rate comes from the Avoided Cost Calculator (ACC). It is a table of 576 values per year (12 months x 24 hours x weekday or weekend/holiday), split into generation and delivery components, each floored at $0.
  - Bundled customers get both components. CCA and DA customers get only delivery from PG&E.
  - CARE/FERA discounts do not apply to export rates.
  - [H | NBT Sheets 10-11 (AL 7155-E-A, eff. 2024-07-01), D2212056 OP 1(a)]
- **N5. Lock-in.**
  - A complete interconnection application from 2023-04-15 to 2027-12-31 gets a nine-year schedule from the ACC in force on January 1 of the application year. The nine years run from PTO.
  - After that, export values float with the latest ACC.
  - The customer can leave the lock-in early but cannot re-enter it.
  - The lock-in belongs to the customer who caused the system to be installed, not to the system.
  - [H | NBT Sheet 10, SC 7.c; D2212056 p.144]
  - Ambiguity: NEM2 footnote 7 and PG&E's web page tie the vintage to the PTO year, not the application year. [M | NEM2, SBPPAGE]
- **N6. ACC Plus (Energy Export Bonus Credit), per exported kWh, by application year:**
  - Standard residential: 2023 0.02200, 2024 0.01760, 2025 0.01320, 2026 0.00880, 2027 0.00440.
  - Low-income: 0.09000 / 0.07200 / 0.05400 / 0.03600 / 0.01800 for the same years.
  - It is fixed for 9 years from PTO, can offset any charge, never expires, and is paid out if service ends.
  - It does not apply to NEM/NEM2 customers moved to NBT at the end of their legacy period, or to Change of Party customers.
  - [H | NBT Sheets 11-12, 17, 19]
- **N7. Monthly payment and credit banks.**
  - Customers pay monthly.
  - Generation credits offset only volumetric generation charges, and delivery credits only volumetric delivery charges. Neither offsets NBCs, the BSC or other fixed charges.
  - Unused credits carry forward and can offset generation/delivery charges elsewhere in the Relevant Period, including charges already paid.
  - Credits left at true-up roll into the next Relevant Period (after any surplus debit) and are forfeited at the last NBT true-up.
  - Overpayment found at true-up is credited to future bills.
  - [H | NBT SC 2.d-2.e, Sheet 19]
- **N8. Annual surplus.**
  - If annual exports exceed imports in kWh, the surplus kWh are first debited from the Produced and Delivered banks at PG&E's 12-month average NBT export rate (the "True-Up Credit Adjustment"). That rate is not published. [U]
  - The same kWh are then credited at NSC.
  - ACC Plus is not debited.
  - [H rule | NBT SC 5.c-5.d, SBPGUIDE]
- **N9. Export data files.**
  - https://www.pge.com/eecvalues serves a ZIP of hourly CSV/XML files per vintage: NBT23 to NBT28, plus NBT00 (Floating).
  - Date and time columns are UTC. ValueName and DayStart are in Pacific prevailing time.
  - Holidays use observed dates (e.g. Friday 2026-07-03 is coded holiday). Take the day type from each CSV row.
  - The NBT27, NBT28 and Floating files posted 2026-11-09 look anomalous. Do not use them.
  - [H | EECZIP] [L for NBT27/28/00]
- **N10. Paired storage.** With a battery, export credits are capped at renewable exports ("NBT Integrity"). Not relevant to a solar-only home. [M | NBT SC 8]

### 1.6 Events that would move this NEM2 home to NBT

Any of the following would move the home to NBT:
1. Expanding the system after 2023-04-14 by more than the greater of 10% of nameplate or 1 kW (1 kW governs for systems under 10 kW) and choosing whole-system NBT. The alternative is to interconnect the addition separately as Rule 21 non-export, which keeps NEM2.
2. Adding storage with an SGIP reservation accepted on or after 2024-06-04, outside the equity, low-income resiliency and San Joaquin Valley budgets.
3. Switching voluntarily, which permanently forfeits NEM2.
4. Moving the system to a new location.

Adding storage by itself, or replacing failed SunPower microinverters like-for-like within the size limit, keeps NEM2. [H | NEM2 SC 8.a-c (AL 7489-E, eff. 2025-01-22), NBT SC 7]

---

## 2. Calculation algorithm

This section is the original proposal. Not built: the estimate and flag for a missing `ytd_nbc` (2.9; a missing seed value counts as 0), minimum delivery charges from logged days (2.5 and 2.9; only the seed's total counts), the projection to the true-up month (2.9), the Climate Credit and the monthly cash view (2.5), and taxes in the savings (2.7). The Utility Users' Tax is applied to the Base Services Charge and to the amount due at the true-up only.

### 2.0 Notation

| Symbol | Meaning |
|---|---|
| `h` | One local clock hour, keyed by its UTC start instant (so the repeated DST fall-back hour gives two distinct keys) |
| `S_h, I_h, E_h, L_h` | kWh in hour `h`: solar, gross import, gross export, home consumption |
| `N_h = I_h - E_h` | Hourly net import (negative means net export) |
| `NI_h = max(N_h, 0)`, `NE_h = max(-N_h, 0)` | Hourly net import and hourly net export |
| `r_h` | Total $/kWh of the OAS for the hour's epoch, season and TOU period |
| `g_h`, `p_b` | Generation component and bundled PCIA (-0.01011) for the hour |
| `nbc_h` | NBC $/kWh for the hour's epoch and customer class |
| `m` | Billing cycle. `k` is a sub-period inside `m` with constant (epoch, season). |
| `A_k` | Baseline allowance kWh for `k` = sum over days in `k` of daily quantity (territory, Code B/H, season of the day) |
| `c_k` | Baseline credit $/kWh for `k` (E-TOU-C; 0 on other schedules) |
| `bsc_d`, `mdc_d` | BSC and MDC $/day for day `d` |
| `uut` | City Utility Users' Tax as a fraction |
| `ecs` | 0.00030 $/kWh state surcharge |

### 2.1 Clean the 5-minute data

1. Compute per-interval deltas for each counter: `d = C(t_i) - C(t_{i-1})`. Each delta belongs to the interval `(t_{i-1}, t_i]`.
2. **Reset handling.** If `d < 0` and `C(t_i)` is small, the counter restarted: use `d = C(t_i)`. Otherwise drop the delta and flag it.
3. **Plausibility.** Drop and flag any delta above a configured limit (for example, main breaker kW x 5/60 h).
4. **Gaps.** Cumulative counters do not lose energy across a gap; they only lose timing. Spread the first delta after a gap evenly over the missing 5-minute slots and mark the affected hours `estimated`. If a gap crosses a TOU boundary (on E-TOU-C, 16:00 or 21:00 local), flag that day's TOU split as estimated.
5. **Timestamps.** Require NTP-synced samples on 5-minute marks (:00, :05, ...). Every TOU boundary falls on the hour, so then no interval straddles a boundary.
6. **Energy balance.** Compute `L_calc = S + I - E` (no battery). Use `L_calc` for the counterfactual so savings decomposes exactly (2.7). Log `L_meas - L_calc` as a data-quality metric.

### 2.2 Localize and aggregate to clock hours

1. Convert each interval start to America/Los_Angeles. Bucket by local clock hour, keyed by the UTC hour start. Pacific offsets are whole hours, so this is exact.
2. On the fall-back day there are two 1:00 a.m. buckets. On the spring-forward day there are 23 buckets.
3. Sum per hour: `S_h, I_h, E_h, L_h`. Compute `N_h, NI_h, NE_h`.
4. Why hourly: NBCs are assessed on positive net hourly consumption [H | AL5257]. AL 6884-E found residential NEM2 metered exports were 5.64% higher than exports after 60-minute netting (2022 data), so raw 5-minute gross values overstate the NBC basis [H | AL6884]. TOU energy charges do not depend on the netting interval (R2).

### 2.3 Classify each hour

1. **Service date** = the local date of the hour.
2. **Epoch** = the latest epoch in the rate file with `start <= service date` and `status = "verified"` (provisional epochs are never used). An epoch ends where the next one starts.
3. **Season** from the local month-day (Jun 1-Sep 30 summer, Oct 1-May 31 winter on all four schedules). [H | ETOUC SC 4, ETOUD SC 2, EV2 SC 2, EELEC SC 2]
4. **Day type**: `weekday` (Mon-Fri) or `weekend`; a holiday counts as `weekend`. Holidays matter only for E-TOU-D (8 holidays, "legally observed" dates; the weekend-shift rule is an assumption [L]) and for NBT export lookups, which take day type from the CSV.
5. **TOU period**: the first period whose `day_types` include the day type and whose hour ranges include the local hour start. Otherwise the schedule's default period.
6. **Rates**: look up `r_h`, `g_h`, `nbc_h` from (epoch, season, period). Choose `nbc_h` by income tier and Medical Baseline status (R5).

### 2.4 Billing cycles and the Relevant Period

- If meter-read dates are known (from the bill), a cycle is `[read_date_i, read_date_{i+1})`. Otherwise use calendar months in local time and flag the monthly figures as approximate.
- Within each cycle, split into sub-periods `k` at Jun 1, Oct 1 and every epoch start date. [H | R16]
- The current Relevant Period is the 12 cycles ending with the true-up month printed on the bill. [H | R12]
- Hours before the logger started are covered by the seed values from the latest bill (2.9).

### 2.5 (a) Bill with solar: NEM2, bundled

Per cycle `m`:

```
energy_m      = sum_{h in m} N_h * r_h                      # TOU netting at total rates
nbc_adj_m     = - sum_{h in m} N_h * nbc_h                  # bill line "NBC Net Usage Adjustment"
nbc_chg_m     =   sum_{h in m} NI_h * nbc_h                 # bill line "State Mandated Non-Bypassable Charge"
baseline_m    = sum_{k in m} -c_k * clamp(N_k, lo_k, A_k)   # E-TOU-C only; N_k = sum_{h in k} N_h
                #   lo_k = -A_k  (mode "clamp_symmetric", DEFAULT, unverified)
                #   lo_k = 0     (mode "floor_zero": no reversal in net-export cycles)
                #   lo_k = -inf  (mode "uncapped": reversal not limited to the allowance)
pretax_m      = energy_m + nbc_adj_m + nbc_chg_m + baseline_m
              = sum_h [ NI_h * r_h - NE_h * (r_h - nbc_h) ] + baseline_m      # identity
tax_m         = uut * pretax_m + ecs * sum_h NI_h           # basis unverified; see 2.12
```

Monthly cash (what is paid each month while the true-up is pending):

```
cash_m = sum_{d in m, d >= 2026-03-01} bsc_d * (1 + uut)
       + sum_{d in m, d <  2026-03-01} mdc_d * (1 + uut)   # transition only
       + cca_generation_due_m                                # 0 if bundled; see Section 4
       - climate_credit_applied_m                            # Aug/Sep 2026 cycles; unused balance carries forward
```

Annual bill with solar = `sum_m cash_m + trueup_due` (from 2.9) - NSC paid as a check (if any).

Notes:
- `bsc_d` uses the tier from the bill's per-day BSC rate. The city franchise surcharge on the BSC (seen as a separate line, e.g. "<City> Franchise Surcharge") was not researched; omit it unless the household supplies the bill line. [U]
- If the household is on monthly NEM payment (R7 override), add `pretax_m + tax_m` to `cash_m` and drop it from the true-up ledger.

### 2.6 (b) Bill without solar (counterfactual)

The counterfactual uses the same schedule, same epoch rates and same cycles, with `L_h` as if every kWh came from the grid. For a non-NEM customer, NBCs sit inside `r_h`, so there is no separate NBC term.

```
cf_energy_m = sum_{h in m} L_h * r_h - sum_{k in m} c_k * min(L_k, A_k)
cf_tax_m    = uut * cf_energy_m + ecs * sum_h L_h
cf_cash_m   = cf_energy_m + cf_tax_m
            + sum_{d in m, d >= 2026-03-01} bsc_d * (1 + uut)
            - climate_credit_m
```

Before 2026-03-01, a non-solar E-TOU-C bill had no fixed charge beyond the minimum bill, which any normal usage exceeds, so ignore it. [M, derived from R9]

Simplification: a home without solar might have chosen a different plan. State this in the tooltip (Section 6). [method: LOOKBACK s.4.2.5]

### 2.7 (c) Savings

Because `L_h - N_h = S_h` (no battery), the per-hour identity is:

```
sav_h = S_h * r_h - nbc_h * NE_h                       # derived; before baseline and annual effects
```

Monthly correction for the baseline credit (E-TOU-C):

```
dbase_m   = sum_{k in m} c_k * ( min(L_k, A_k) - clamp(N_k, lo_k, A_k) )
savings_m = sum_{h in m} sav_h - dbase_m + (cf_tax_m - tax_m)
```

Annual savings over the Relevant Period:

```
savings_year = sum_m savings_m - forfeited + nsc_amount        # forfeited and nsc_amount from 2.9 and 2.10
             = sum_m cf_cash_m - ( sum_m cash_m + trueup_due - nsc_paid_out )   # same thing, cash view
```

- The BSC and Climate Credit appear on both sides and cancel. [M | LOOKBACK]
- If the system is leased or under a PPA, net savings must subtract those payments, which are outside PG&E billing.
- **Display rule.** Every daily figure, including "Saved today" and the days in the Week view and in Month's weeks, uses `sum sav_h` for the day, so the views always add up. The baseline correction `dbase_m` appears only in month totals (computed with the month-to-date allowance) and in the true-up figures, which also add the projected forfeiture and NSC.

### 2.8 (d) Export credit value

```
grid_credit_h = NE_h * (r_h - nbc_h)    # value of hourly net exports as PG&E credits them (bundled)
self_use_h    = (S_h - NE_h) * r_h      # solar used at home, including 5-minute exports offset by imports in the same hour
check:          grid_credit_h + self_use_h = sav_h
```

- Current E-TOU-C hourly-net export values (derived): summer peak 0.51010, summer off-peak 0.38710, winter peak 0.38527, winter off-peak 0.35527 $/kWh. These are before any baseline effect.
- Export credit is worth this only up to the year's floor (2.9). Beyond the floor, credit is erased and surplus kWh earn only NSC (about 0.028 $/kWh).
- The dashboard must show "credit that may expire" once the projected position falls below the floor.

### 2.9 (e) Running NEM true-up balance (current Relevant Period)

Seed from the latest bill: `ytd_nem_before_taxes`, `ytd_mdc` ("Total Electric Minimum Delivery Charges"), `ytd_net_kwh` (sum of the monthly net kWh table), and optionally `ytd_nbc` (sum of the "State Mandated Non-Bypassable Charge" lines on each statement since the last true-up). If `ytd_nbc` is missing, estimate the pre-logger part as the logger's average daily NBC x the missing days and flag it.

```
YTD_NEM  = seed.ytd_nem_before_taxes + sum_{m after seed} pretax_m
YTD_NBC  = seed.ytd_nbc            + sum_{m after seed} nbc_chg_m
YTD_MDC  = seed.ytd_mdc            + sum of logger-covered pre-2026-03-01 days * mdc_d
YTD_kWh  = seed.ytd_net_kwh        + sum_{h after seed} N_h

floor        = max(YTD_NBC, YTD_MDC)
due_pretax   = max(YTD_NEM, floor) - YTD_MDC          # reduces to max(YTD_NEM, YTD_NBC) when YTD_MDC = 0
forfeited    = max(0, floor - YTD_NEM)                # credit erased at true-up if nothing changes
due_taxed    = due_pretax * (1 + uut) + ecs * (YTD hourly net imports)   # basis unverified
nsc_amount   = (bundled ? max(0, -YTD_kWh) * nsc_rate(true_up_month) : 0)
trueup_due   = max(0, due_taxed - nsc_amount)
nsc_paid_out = max(0, nsc_amount - due_taxed)        # rolls forward, or a check if > $1
```

- The "if true-up were today" figure is the result above.
- Projection to the true-up month: if the logger has the same calendar months from the previous year, extrapolate the remaining cycles from them. Otherwise show only the as-of-today figure.
- Cross-check the result against "YTD Estimated NEM Charges At True-Up" on the latest bill. [H for bill fields | SAMPLE_M] [M for the formula | AL7351, SAMPLE_TU]

### 2.10 (f) Net Surplus Compensation estimate

- Applies to bundled customers only.
- If `YTD_kWh` (net import over the Relevant Period) is negative at true-up, NSC = surplus kWh x the NSC rate for the true-up month.
- PG&E posts each month's rate shortly before it applies (the December 2026 rate, 0.02804, was in a table modified 2026-11-24). If the true-up month's rate is not yet posted, use the latest posted rate and label it "estimated".
- CCA customers: use the CCA's rules in Section 4.7.
- [H | NEM2 SC 5, NSC]

### 2.11 NBT variant (only if the bill says "Solar Billing Plan")

```
per hour h (gross values; no netting):
  produced_chg_h  = I_h * P_h              # E-ELEC "Energy Produced" (generation + bundled PCIA)
  delivered_chg_h = I_h * D_h              # E-ELEC "Energy Delivered"
  nbc_chg_h       = I_h * nbc_h
  gen_cr_h        = E_h * eg(vintage, local month, local hour, csv day type)   # 0 from PG&E for CCA customers
  del_cr_h        = E_h * ed(vintage, local month, local hour, csv day type)
  bonus_cr_h      = E_h * acc_plus(vintage)
per cycle m:
  apply gen bank (prior + this cycle's gen_cr) to produced charges, up to the charge
  apply delivery bank to delivered charges, up to the charge
  apply bonus bank to anything remaining, including NBC, BSC and taxes
  amount_due_m = remaining charges + taxes; carry unused banks forward
at true-up:
  unused banks may offset generation/delivery charges paid earlier in the Relevant Period (credited to future bills)
  if sum E > sum I: debit (sum E - sum I) * avg_export_rate (GAP: unpublished) from banks, then credit NSC
  remaining gen/delivery banks roll into the next Relevant Period
savings_h = (S_h - E_h) * r_h + E_h * (eg + ed + acc_plus)   # derived; counterfactual on E-ELEC
```

[H rules | NBT SC 2, SC 5] [M split | EELEC] [U surplus debit rate]

### 2.12 Acceptable simplifications and expected error

| Simplification | Acceptable? | Expected error (basis) |
|---|---|---|
| Calendar months instead of meter-read cycles | Yes, until read dates are known | Annual energy charges unaffected (R2 linearity). Monthly figures will not match bill lines. The baseline clamp per cycle shifts slightly. |
| Hourly NBC netting | Yes | PG&E's own stated basis [H AL5257]. If PG&E actually nets at 15 minutes, the difference is kWh shifted x 0.01230, a few dollars per year at most. |
| Pricing hours by timestamp instead of PG&E's day proration at season and rate changes | Yes | Limited to the boundary cycles. |
| Ignore Tier 1 rule for exactly-zero net months | Yes | Only when a cycle nets to exactly 0 kWh. |
| Ignore Renewable Attribute Adder | Yes | Requires a WREGIS filing. |
| Flat UUT % on signed monthly amounts; ECS on hourly net imports | Yes, flagged | ECS is 0.0003 $/kWh, cents per month. UUT error is at most UUT% x the disputed amount. |
| Counterfactual on the same schedule | Yes, disclose | Not quantifiable. A non-solar home might choose another plan. |
| Baseline net-export mode `clamp_symmetric` | Only as a flagged default | The modes differ by `c x A` per strong net-export cycle: about $24 for territory X Code B in a 30-day summer cycle (9.8 x 30 x 0.08140 = $23.93, derived). Uncapped can differ more. Calibrate with a summer bill. |
| Logger CTs vs PG&E revenue meter | No; calibrate | Unknown until compared with the bill's Imports/Exports. |
| No CARE volumetric discount | No, if CARE | Estimates too high by the discount (percentage unverified: 35% vs about 42% effective in different sources). Show a warning. |
| Seeding pre-logger history from the bill | Yes | Without a seed, hide the true-up projection. |
| CCA PCIA/FFS treatment (Section 4) | Flagged | About +/-0.037 $/kWh x annual net kWh for 2014-2020 vintages [L PELEGRI]. |

With good inputs and calibration, the remaining material error sources are the baseline mode, meter mismatch and (for CCA homes) PCIA treatment. I cannot honestly give a single overall percentage before calibration.

### 2.13 Calibration against real bills

1. Compare logger gross import and export totals per cycle with the bill's Service Information "Imports" and "Exports". Compare `sum N_h` with "Net Usage". [H fields | SAMPLE_M]
2. Compare per-TOU net kWh with the "Summary of Your Year-to-Date (YTD) NEM Charges" table.
3. Compare `nbc_chg_m` and `nbc_adj_m` with the two NBC bill lines.
4. In a net-export cycle, compare `baseline_m` with the "Baseline Credit" line (the app always uses `clamp_symmetric`; there is no setting).
5. Compare the true-up arithmetic with the last true-up statement.
6. Optional: compare hour by hour with a Green Button CSV (expect hourly data with separate import and export columns; verify the format on the real file). [M | GB]

---

## 3. Tariff data model (TOML)

This section is the original research proposal, kept for its rate values and sources. It was not implemented as written: the shipped files are `solar_monitor/tariffs/pge/common.toml`, `nem2.toml` and `e-tou-c.toml`, with the simpler flat schema described in 7.3. There is one invariant test (the NSC months have no hole), no `revision` field, and values are parsed as floats.

### 3.1 Conventions

- One file per schedule, plus shared files. Each file is append-only: never edit a past epoch, only add new ones. Keep the files in git.
- **Epochs** are sorted by `start` (a local service date, inclusive). An epoch ends where the next one begins, so there are no gaps. The last epoch is open-ended and carries `review_by` and `expected_change`.
- **`status`**:
  - `verified`: tariff text, independently confirmed.
  - `derived`: arithmetic on verified values.
  - `assumption`: modeling choice not stated in the tariff.
  - `unverified`: secondary source or forum.
  - `provisional`: filed but not final. The engine ignores it unless a flag is set.
  - Items not found are listed in a `gaps` array. The engine must check `gaps` and degrade gracefully.
- **Money**: $/kWh or $/day, five decimals as published. Parse floats as decimals (e.g. Python `tomllib.load(f, parse_float=decimal.Decimal)`).
- **Sources**: every block has `src` keys resolved in the file's `[sources]` table.
- **TOU hours**: `[start, end)` local clock hours.
- **Invariant tests** (run in CI):
  - `total == generation + distribution + sum(shared components) + bundled_pcia (+ cia_over_baseline on E-TOU-C)` to the fifth decimal.
  - TOU periods cover 24 hours for every day type.
  - Season ranges cover all 365/366 days.
  - The NSC list has no missing months.
  - Holiday rules produce 8 dates per year.

### 3.2 File layout

```
rates/pge/common.toml             NBC, Climate Credit, state surcharge, holidays
rates/pge/programs/NEM2.toml      NEM2 rules + NSC table
rates/pge/programs/NBT.toml       NBT rules, ACC Plus, export-CSV reference
rates/pge/schedules/E-TOU-C.toml  (filled below)
rates/pge/schedules/E-TOU-D.toml
rates/pge/schedules/EV2-A.toml
rates/pge/schedules/E-ELEC.toml
rates/pge/cca_crs.toml            vintaged PCIA and Franchise Fee Surcharge (paid to PG&E by CCA customers)
rates/cca/<cca>.toml              CCA generation rates and NEM rules (mostly gaps today)
household.toml                    per-home inputs from the bill
```

### 3.3 `common.toml`

```toml
schema_version = 1
utility = "PGE"
revision = 1
retrieved = 2026-11-27
review_by = 2026-12-31          # Annual Electric True-Up expected effective 2027-01-01
expected_change = 2027-01-01

[sources]
ETOUC = "https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-TOU-C.pdf"
ETOUD = "https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-TOU-D.pdf"
EELEC = "https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-ELEC.pdf"
NEM2 = "https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_NEM2.pdf"
DCARE = "https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_D-CARE.pdf"
AL7797 = "https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_7797-E.pdf"
AL7846 = "https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_7846-E.pdf"
WB_ETOUC_2026_01 = "http://web.archive.org/web/20260112042858/https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-TOU-C.pdf"
GUIDE = "https://www.pge.com/content/dam/pge/docs/account/billing-and-assistance/nem_brochure.pdf"
CC_PR = "https://investor.pgecorp.com/news-events/press-releases/press-release-details/2026/California-Climate-Credit-Brings-Summer-Bill-Relief-to-PGE-Customers/default.aspx"
CC_PAGE = "https://www.pge.com/en/account/billing-and-assistance/understand-your-bill/california-climate-credit.html"
CDTFA = "https://cdtfa.ca.gov/taxes-and-fees/special-taxes-and-fees-tax-rates/"

# NEM2 non-bypassable charges, $/kWh on hourly net imports.
# Same values on E-TOU-C, E-TOU-D, EV2, E-ELEC, E-1 (checked 2026-11-27).
[[nbc]]
start = 2026-01-01
ppp = 0.02829
nuclear_decommissioning = -0.00002
ctc = 0.00027
wildfire_fund = 0.00591
total_non_care = 0.03445
status = "derived"   # PPP verified (AL 7797-E); ND/CTC/WFC assumed unchanged; matches GUIDE sample 5.79/168 kWh
gaps = ["total_care", "total_medical_baseline_non_care"]
src = ["AL7797", "WB_ETOUC_2026_01", "GUIDE"]

[[nbc]]
start = 2026-03-01
ppp = 0.00614
nuclear_decommissioning = -0.00002
ctc = 0.00027
wildfire_fund = 0.00591                    # not charged on CARE or Medical Baseline sales
total_non_care = 0.01230
total_medical_baseline_non_care = 0.00639  # derived: total minus WFC
status = "verified"                        # components verified; totals derived
gaps = ["total_care"]                      # below 0.00639 (D-CARE exemptions); not published
src = ["ETOUC", "EELEC", "NEM2", "AL7846", "DCARE"]

[[climate_credit]]
bill_cycle = "2026-08"
amount = 36.18
status = "verified"
src = ["CC_PR", "ETOUC", "CC_PAGE"]

[[climate_credit]]
bill_cycle = "2026-09"
amount = 36.18
status = "verified"
src = ["CC_PR", "ETOUC", "CC_PAGE"]
# 2027 electric credit: 42.11 in the August and September bill cycles (see Section 3.10).

[[state_surcharge]]
name = "CA Electrical Energy Surcharge (bill line: Energy Commission Tax)"
start = 2019-01-01
rate_per_kwh = 0.00030
basis = "hourly_net_imports"   # assumption: PG&E's basis on NEM statements not confirmed
status = "verified"            # rate only
src = ["CDTFA"]

[holidays]
# Used only by E-TOU-D. NBT export lookups use the day type in PG&E's CSV rows.
status = "assumption"          # tariff: "dates on which the holidays are legally observed"; weekend rule not stated
observed_shift = "sat_to_fri_sun_to_mon"
rules = [
  { name = "New Year's Day", month = 1, day = 1 },
  { name = "Presidents' Day", month = 2, weekday = "MON", nth = 3 },
  { name = "Memorial Day", month = 5, weekday = "MON", nth = -1 },
  { name = "Independence Day", month = 7, day = 4 },
  { name = "Labor Day", month = 9, weekday = "MON", nth = 1 },
  { name = "Veterans Day", month = 11, day = 11 },
  { name = "Thanksgiving Day", month = 11, weekday = "THU", nth = 4 },
  { name = "Christmas Day", month = 12, day = 25 },
]
src = ["ETOUD"]
```

### 3.4 `programs/NEM2.toml`

```toml
schema_version = 1
revision = 1
retrieved = 2026-11-27
review_by = 2026-12-26          # next NSC month (2027-01) normally posted late December

[sources]
NEM2 = "https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_NEM2.pdf"
AL4999 = "https://www.pge.com/assets/rates/tariffs/assets/pdf/adviceletter/ELEC_4999-E.pdf"
AL5257 = "https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_5257-E.pdf"
AL7351 = "https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_7351-E.pdf"
E4792 = "https://docs.cpuc.ca.gov/PublishedDocs/Published/G000/M163/K978/163978119.PDF"
SAMPLE_TU = "https://www.pge.com/assets/pge/docs/account/billing-and-assistance/nem-2-bundled-true-up-base-services-charge.pdf"
NSC = "https://www.pge.com/assets/pge/docs/clean-energy/solar/AB920-RateTable.pdf"

[program]
id = "NEM2"
pto_from = 2016-12-16
applications_closed_after = 2023-04-14
legacy_years_from_pto = 20
requires_tou = true
monthly_netting = "per_tou_period"        # SC 2.b
export_value = "oas_total_rate"           # SC 2.b
nbc_basis = "interval_net_import"         # SC 2.c, Res. E-4792
nbc_interval_minutes = 60                 # AL 5257-E "positive net hourly consumption"
settlement = "annual"                     # SC 2.f also allows monthly; household may override
annual_rule = "max_net_charges_nbc"       # AL 7351-E only; tariff text not updated (medium)
leftover_credit = "zeroed"                # SC 2.h
nsc_eligibility = "bundled_only"          # SC 5.a
src = ["NEM2", "AL4999", "AL5257", "AL7351", "E4792"]

[program.mdc_transition]
applies_to_service_before = 2026-03-01
mode = "floor_and_credit"                 # due = max(NEM, NBC, MDC) - MDC_paid
status = "unverified"                     # one illustrative PG&E sample true-up dated 04/15/2026
src = ["SAMPLE_TU", "AL7351"]

[nsc_table]
unit = "USD per kWh of net annual surplus; energy portion only (no Renewable Attribute Adder)"
status = "verified"
source_last_modified = 2026-11-24
src = ["NSC"]
rates = [
  { true_up_month = "2025-11", rate = 0.03094 },
  { true_up_month = "2025-12", rate = 0.03145 },
  { true_up_month = "2026-01", rate = 0.03116 },
  { true_up_month = "2026-02", rate = 0.03025 },
  { true_up_month = "2026-03", rate = 0.02962 },
  { true_up_month = "2026-04", rate = 0.02860 },
  { true_up_month = "2026-05", rate = 0.02897 },
  { true_up_month = "2026-06", rate = 0.02862 },
  { true_up_month = "2026-07", rate = 0.03089, note = "identical to 2025-07 as printed; possible PG&E table error" },
  { true_up_month = "2026-08", rate = 0.02684 },
  { true_up_month = "2026-09", rate = 0.02751 },
  { true_up_month = "2026-10", rate = 0.02740 },
  { true_up_month = "2026-11", rate = 0.02781 },
  { true_up_month = "2026-12", rate = 0.02804 },
]
```

### 3.5 `schedules/E-TOU-C.toml`: the most likely configuration (bundled, NEM2)

```toml
schema_version = 1
revision = 1
retrieved = 2026-11-27
review_by = 2026-12-31
expected_change = 2027-01-01     # final values due in PG&E's late-December AET advice letter

[sources]
ETOUC = "https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-TOU-C.pdf"
WB_ETOUC_2026_01 = "http://web.archive.org/web/20260112042858/https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-TOU-C.pdf"
AL7797 = "https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_7797-E.pdf"
AL7846 = "https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_7846-E.pdf"
BASELINE = "https://www.pge.com/en/account/rate-plans/how-rates-work/baseline-allowance.html"
CALADV = "https://www.publicadvocates.cpuc.ca.gov/-/media/cal-advocates-website/files/press-room/reports-and-analyses/261112-public-advocates-office-q3-2026-electric-rates-report.pdf"

[schedule]
id = "E-TOU-C"
bill_codes = ["ETOUC", "E-TOU-C"]   # match leniently; exact print on NEM statements unverified
tou_clock = "America/Los_Angeles"   # local prevailing time
tou_clock_status = "assumption"
has_baseline_credit = true

[baseline_quantities]
effective = 2022-06-01              # unchanged in the 2026-03-01 sheet
status = "verified"
unit = "kWh per day"
columns = ["summer_B", "winter_B", "summer_H", "winter_H"]   # B basic, H all-electric (primary electric heat)
P = [13.5, 11.0, 15.2, 26.0]
Q = [9.8, 11.0, 8.5, 26.0]
R = [17.7, 10.4, 19.9, 26.7]
S = [15.0, 10.2, 17.8, 23.7]
T = [6.5, 7.5, 7.1, 12.9]
V = [7.1, 8.1, 10.4, 19.1]
W = [19.2, 9.8, 22.4, 19.0]
X = [9.8, 9.7, 8.5, 14.6]
Y = [10.5, 11.1, 12.0, 24.0]
Z = [5.9, 7.8, 6.7, 15.7]
gaps = ["medical_baseline_additional_quantity"]
src = ["ETOUC", "BASELINE"]

# ---------------- Epoch: 2026-01-01 (superseded 2026-03-01) ----------------
[[epochs]]
id = "2026-01-01"
start = 2026-01-01
status = "verified"
authority = "AL 7797-E"
tou_status = "assumption"           # periods not re-read from the Jan 2026 sheet; assumed same as 2026-03-01
gaps = ["distribution", "components.bundled_pcia"]
src = ["AL7797", "WB_ETOUC_2026_01"]

  [[epochs.seasons]]
  name = "summer"
  from = "06-01"
  to = "09-30"

  [[epochs.seasons]]
  name = "winter"
  from = "10-01"
  to = "05-31"

  [[epochs.tou_periods]]
  name = "peak"
  day_types = ["all"]
  hours = [[16, 21]]

  [[epochs.tou_periods]]
  name = "off_peak"
  default = true

  [epochs.rates.summer.peak]
  total = 0.58943
  generation = 0.20782              # generation unchanged 2026-01-01 to 2026-03-01 (verifier)

  [epochs.rates.summer.off_peak]
  total = 0.46643
  generation = 0.10482

  [epochs.rates.winter.peak]
  total = 0.46460
  generation = 0.13710

  [epochs.rates.winter.off_peak]
  total = 0.43460
  generation = 0.11042

  [epochs.fixed]
  minimum_delivery_per_day = 0.40317   # billed monthly to NEM customers; credited at true-up (R9, R11)

  [epochs.baseline]
  credit = 0.09566
  nem2_net_export_mode = "clamp_symmetric"   # unverified; "floor_zero" | "uncapped"

# ---------------- Epoch: 2026-03-01 (current as of 2026-11-27) ----------------
[[epochs]]
id = "2026-03-01"
start = 2026-03-01
status = "verified"
authority = "AL 7846-E components eff. 2026-03-01; Sheet 2 reissued AL 7921-E eff. 2026-06-01 with unchanged values"
src = ["ETOUC", "AL7846", "CALADV"]

  [[epochs.seasons]]
  name = "summer"
  from = "06-01"
  to = "09-30"

  [[epochs.seasons]]
  name = "winter"
  from = "10-01"
  to = "05-31"

  [[epochs.tou_periods]]
  name = "peak"
  day_types = ["all"]                # weekdays, weekends and holidays alike
  hours = [[16, 21]]

  [[epochs.tou_periods]]
  name = "off_peak"
  default = true

  [epochs.rates.summer.peak]
  total = 0.52240
  generation = 0.20782
  distribution = 0.20388

  [epochs.rates.summer.off_peak]
  total = 0.39940
  generation = 0.10482
  distribution = 0.18388

  [epochs.rates.winter.peak]
  total = 0.39757
  generation = 0.13710
  distribution = 0.14977

  [epochs.rates.winter.off_peak]
  total = 0.36757
  generation = 0.11042
  distribution = 0.14645

  [epochs.components]                # $/kWh, identical in every period (Sheet 3)
  bundled_pcia = -0.01011            # combined with generation on bundled bills
  transmission = 0.04638
  transmission_rate_adjustments = 0.00453
  reliability_services = 0.00013
  public_purpose_programs = 0.00614
  nuclear_decommissioning = -0.00002
  competition_transition = 0.00027
  energy_cost_recovery = 0.00002
  wildfire_fund = 0.00591
  new_system_generation = 0.00000
  wildfire_hardening = 0.00391       # NOT a NEM2 NBC; netted like other components
  recovery_bond_charge = 0.00857
  recovery_bond_credit = -0.00857
  cia_baseline = -0.02786
  cia_over_baseline = 0.05354        # embedded in totals; credit 0.08140 = 0.05354 - (-0.02786)

  [epochs.fixed]
  base_services_per_day = { tier1_care = 0.19713, tier2_fera = 0.39688, tier3 = 0.79343 }
  minimum_delivery_per_day = 0.0     # eliminated on this schedule 2026-03-01

  [epochs.baseline]
  credit = 0.08140
  nem2_net_export_mode = "clamp_symmetric"   # unverified (L); calibrate with a net-export bill

  [epochs.derived]                   # informational; engine recomputes
  export_value_non_care = { summer_peak = 0.51010, summer_off_peak = 0.38710, winter_peak = 0.38527, winter_off_peak = 0.36527 }
  cca_delivery_only = { summer_peak = 0.32469, summer_off_peak = 0.30469, winter_peak = 0.27058, winter_off_peak = 0.26726 }
```

> **Correction to the block above:** `winter_off_peak` in `export_value_non_care` must be **0.35527** (0.36757 - 0.01230). Use 0.35527.

Invariant check (passes for all four cells): `total = generation + distribution + 0.06727 (12 shared components) - 0.01011 + 0.05354`.

### 3.6 Other schedules with verified 2026-03-01 numbers

Each file has the same structure as E-TOU-C. Only the epoch bodies are shown. NBC, Climate Credit and holidays come from `common.toml`. The BSC is identical on all three: `{ tier1_care = 0.19713, tier2_fera = 0.39688, tier3 = 0.79343 }`, and none has an MDC since 2026-03-01. [H | ETOUD, EV2, EELEC, AL7846]

**`schedules/E-TOU-D.toml`** (no baseline credit; `bill_codes = ["ETOUD"]`)

```toml
[[epochs]]
id = "2026-03-01"
start = 2026-03-01
status = "verified"
src = ["ETOUD", "AL7846"]

  [[epochs.tou_periods]]
  name = "peak"
  day_types = ["weekday"]            # Mon-Fri; the 8 holidays in common.toml count as off-peak
  hours = [[17, 20]]

  [[epochs.tou_periods]]
  name = "off_peak"
  default = true

  [epochs.rates.summer.peak]
  total = 0.47708
  generation = 0.20626
  distribution = 0.21366

  [epochs.rates.summer.off_peak]
  total = 0.34212
  generation = 0.10130
  distribution = 0.18366

  [epochs.rates.winter.peak]
  total = 0.38747
  generation = 0.16539
  distribution = 0.16492

  [epochs.rates.winter.off_peak]
  total = 0.34886
  generation = 0.13031
  distribution = 0.16139
```

**`schedules/EV2-A.toml`** (`bill_codes = ["EV2A"]`; needs an EV, the battery pilot or a primary heat pump; 800%-of-baseline annual usage cap)

```toml
[[epochs]]
id = "2026-03-01"
start = 2026-03-01
status = "verified"
src = ["EV2", "AL7846"]

  [[epochs.tou_periods]]
  name = "peak"
  day_types = ["all"]
  hours = [[16, 21]]

  [[epochs.tou_periods]]
  name = "part_peak"
  day_types = ["all"]
  hours = [[15, 16], [21, 24]]

  [[epochs.tou_periods]]
  name = "off_peak"                  # 00:00-15:00
  default = true

  [epochs.rates.summer.peak]
  total = 0.53809
  generation = 0.18830
  distribution = 0.29263

  [epochs.rates.summer.part_peak]
  total = 0.42760
  generation = 0.14359
  distribution = 0.22685

  [epochs.rates.summer.off_peak]
  total = 0.22558
  generation = 0.10245
  distribution = 0.06597

  [epochs.rates.winter.peak]
  total = 0.41099
  generation = 0.13143
  distribution = 0.22240

  [epochs.rates.winter.part_peak]
  total = 0.39428
  generation = 0.11894
  distribution = 0.21818

  [epochs.rates.winter.off_peak]
  total = 0.22558
  generation = 0.09546
  distribution = 0.07296
```

**`schedules/E-ELEC.toml`** (`bill_codes = ["EELEC"]`; NEM2 customers need an EV, a battery or a primary heat pump; required for NBT)

```toml
[[epochs]]
id = "2026-03-01"
start = 2026-03-01
status = "verified"
authority = "Components AL 7846-E eff. 2026-03-01; Sheet 2 eff. 2026-06-01; Sheet 1 text AL 7975-E eff. 2026-08-28"
src = ["EELEC", "AL7846"]

  [[epochs.tou_periods]]
  name = "peak"
  day_types = ["all"]
  hours = [[16, 21]]

  [[epochs.tou_periods]]
  name = "part_peak"
  day_types = ["all"]
  hours = [[15, 16], [21, 24]]

  [[epochs.tou_periods]]
  name = "off_peak"
  default = true

  [epochs.rates.summer.peak]
  total = 0.55214
  generation = 0.26299
  distribution = 0.23199

  [epochs.rates.summer.part_peak]
  total = 0.39026
  generation = 0.16388
  distribution = 0.16922

  [epochs.rates.summer.off_peak]
  total = 0.33358
  generation = 0.11878
  distribution = 0.15764

  [epochs.rates.winter.peak]
  total = 0.32063
  generation = 0.10086
  distribution = 0.16261

  [epochs.rates.winter.part_peak]
  total = 0.29854
  generation = 0.08089
  distribution = 0.16049

  [epochs.rates.winter.off_peak]
  total = 0.28468
  generation = 0.06754
  distribution = 0.15998

  [epochs.nbt_split]                 # derived; used only under NBT (produced + delivered + 0.01230 = total)
  status = "derived"
  summer = { peak = [0.25288, 0.28696], part_peak = [0.15377, 0.22419], off_peak = [0.10867, 0.21261] }
  winter = { peak = [0.09075, 0.21758], part_peak = [0.07078, 0.21546], off_peak = [0.05743, 0.21495] }
  # each pair is [energy_produced, energy_delivered]
```

**Historical totals verified for 2026-01-01 to 2026-02-28** (only needed if logger data or a back-fill covers those dates):

| Schedule | Summer peak / (part) / off | Winter peak / (part) / off | Fixed charge | Source |
|---|---|---|---|---|
| E-TOU-D | 0.53623 / 0.40127 | 0.44662 / 0.40801 | MDC 0.40317 $/day | [H] WB_ETOUD_2026_02, AL7797 |
| EV2-A | 0.59724 / 0.48675 / 0.28474 | 0.47013 / 0.45343 / 0.28474 | MDC 0.40317 $/day | [H] WB_EV2_2026_02, AL7797 |
| E-ELEC | 0.57908 / 0.41720 / 0.36052 | 0.34756 / 0.32547 / 0.31161 | flat BSC 0.49281 $/day | [H] WB_EELEC_2026_01 |

Rates before 2026-01-01 (for example Sep-Dec 2025) were not extracted. [U]

### 3.7 `cca_crs.toml`: PG&E charges paid by CCA customers

```toml
schema_version = 1
retrieved = 2026-11-27
review_by = 2026-12-31
expected_change = 2027-01-01      # ERRA 2027; proposed decision issued 2026-11-16, not final

[sources]
ETOUC = "https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-TOU-C.pdf"
CCACRS = "https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_CCA-CRS.pdf"
EFFS = "https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-FFS.pdf"
SCP_PCIA = "https://sonomacleanpower.org/uploads/documents/PCIA-FF-to-PDF-for-Web-Effective-1.1.2026.pdf"

[vintage_rule]
# Vintage follows when the CCA committed to serve the customer: Jan-Jun gives the prior year, Jul-Dec the current year.
# The bill prints the customer's vintage below "Total PG&E Electric Delivery Charges"; prefer the bill.
src = ["CCACRS"]

[[pcia]]
start = 2026-03-01                 # same values for 2009-2025 since 2026-01-01; 2026 vintage new on 2026-03-01
status = "verified"
unit = "USD per kWh, residential"
src = ["ETOUC", "CCACRS"]

  [pcia.vintage]
  2009 = 0.02973
  2010 = 0.03366
  2011 = 0.03492
  2012 = 0.03676
  2013 = 0.03708
  2014 = 0.03686
  2015 = 0.03680
  2016 = 0.03687
  2017 = 0.03661
  2018 = 0.03679
  2019 = 0.03725
  2020 = 0.03632
  2021 = 0.05264
  2022 = 0.05272
  2023 = 0.05380
  2024 = 0.05066
  2025 = -0.01011
  2026 = -0.01011

[[ffs]]
start = 2026-01-01
status = "verified"
unit = "USD per kWh, residential"
src = ["EFFS", "SCP_PCIA"]

  [ffs.vintage]
  pre_2009 = 0.00086
  2009 = 0.00064
  2010 = 0.00061
  2011 = 0.00060
  2012 = 0.00059
  2013 = 0.00059
  2014 = 0.00059
  2015 = 0.00059
  2016 = 0.00059
  2017 = 0.00059
  2018 = 0.00059
  2019 = 0.00059
  2020 = 0.00059
  2021 = 0.00048
  2022 = 0.00048
  2023 = 0.00047
  2024 = 0.00049
  2025 = 0.00093
  2026 = 0.00093

[nem_treatment]
pcia_ffs_basis = "monthly_net_kwh_in_pg_e_nem_charges"   # unverified (L); conflicting reports; see Section 4
```

### 3.8 `programs/NBT.toml` (reference; not shipped)

```toml
schema_version = 1
retrieved = 2026-11-27

[sources]
NBT = "https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_NBT.pdf"
EECZIP = "https://www.pge.com/assets/pge/docs/vanities/PGE-Solar-Billing-Plan-Export-Rates.zip"
EECPDF = "https://www.pge.com/assets/pge/docs/vanities/PGE-EEC-Price-Sheets.zip"

[program]
id = "NBT"
customer_name = "Solar Billing Plan"
required_oas = "E-ELEC"
netting = "none"
billing_interval_minutes = 60
settlement = "monthly_with_annual_true_up"
credit_banks = ["energy_produced", "energy_delivered", "bonus"]
credits_offset_nbc_or_fixed = false        # except bonus (ACC Plus)
leftover_credit = "roll_forward"           # forfeited at last NBT true-up
nsc_eligibility = "bundled_only"
lock_in_years_from_pto = 9
lock_in_basis = "application_year"         # tariff; PTO year per NEM2 fn 7 and PG&E web page (ambiguous)
src = ["NBT"]

[acc_plus]                                 # USD per kWh exported, fixed 9 years from PTO
status = "verified"                        # NBT Sheet 11, AL 7155-E, eff. 2024-07-01
residential = { 2023 = 0.02200, 2024 = 0.01760, 2025 = 0.01320, 2026 = 0.00880, 2027 = 0.00440 }
residential_low_income = { 2023 = 0.09000, 2024 = 0.07200, 2025 = 0.05400, 2026 = 0.03600, 2027 = 0.01800 }
src = ["NBT"]

[export_rates]
zip_source = "EECZIP"                      # https://www.pge.com/eecvalues redirects here
zip_last_modified = 2026-11-09
csv_columns = ["RIN", "RateName", "DateStart", "TimeStart", "DateEnd", "TimeEnd", "DayStart", "DayEnd", "ValueName", "Value", "Unit", "RateType", "Sector"]
rin_generation_marker = "USCA-XXPG"
rin_delivery_marker = "USCA-PGXX"
time_columns = "UTC"                       # ValueName and DayStart/DayEnd are Pacific prevailing time
day_type_from = "csv_row"                  # 1=Mon..7=Sun, 8=holiday; observed dates already applied
usable_vintages = ["NBT23", "NBT24", "NBT25", "NBT26"]
suspect_vintages = ["NBT27", "NBT28", "NBT00"]   # anomalous; do not use until checked against EECPDF price sheets
human_check_source = "EECPDF"
src = ["EECZIP", "EECPDF"]

[surplus]
gaps = ["true_up_credit_adjustment_rate"]  # PG&E 12-month average NBT export rate; not published
```

### 3.9 `household.toml` (filled from the bill; see Section 5)

The app keeps these values private as `BILLING_*` entries in `.env` (see `.env.example`) instead of a tracked TOML file. The block below is the original research proposal with placeholder defaults.

```toml
schema_version = 1

[account]
program = "NEM2"                  # NEM2 | NBT   (from "Enrolled Programs")
schedule = "E-TOU-C"              # from "Rate Schedule:"
true_up_month = ""                # "YYYY-MM" from page 1; REQUIRED for the true-up view
billing_read_dates = []           # optional meter-read dates; empty means calendar months
nem_payment = "annual"            # "monthly" only if the bill shows NEM charges billed monthly
income_tier = 3                   # 1 CARE, 2 FERA/deed-restricted, 3 other (read the BSC $/day on the bill)
medical_baseline = false
baseline_territory = "X"          # Service Information box (E-TOU-C only)
heat_source = "B"                 # B basic, H all-electric
battery = false
pto_date = ""                     # optional, "YYYY-MM-DD"
cca = "none"                      # none | MCE | SVCE | AVA | SJCE | CPSF | SCP | 3CE | WESTLIGHT | VCE | PIONEER_PLACER | PIONEER_ELDORADO | RCEA | KCCP
cca_product = ""
pcia_vintage = 0                  # CCA only
defaults_used = ["baseline_territory", "heat_source"]   # drives the "using defaults" badge

[local_taxes]
utility_users_tax_pct = 0.0       # e.g. 5.0 if the bill shows "<City> Utility Users' Tax (5.000%)"
franchise_surcharge_note = ""     # copy the bill line; basis not researched

# [seed]                          # from the latest NEM statement; uncomment when available
# statement_date = YYYY-MM-DD
# period_end = YYYY-MM-DD
# ytd_nem_before_taxes = 0.00     # "YTD NEM Charges Before Taxes"
# ytd_mdc = 0.00                  # "Total Electric Minimum Delivery Charges"
# ytd_estimated_at_true_up = 0.00 # "YTD Estimated NEM Charges At True-Up" (cross-check only)
# ytd_net_kwh = 0.0               # sum of the monthly net kWh table
# ytd_nbc = 0.00                  # optional: sum of "State Mandated Non-Bypassable Charge" lines this Relevant Period
# cca_nem_credit_balance = 0.00   # CCA only

[ownership]
lease_or_ppa_monthly = 0.0        # subtract from savings if non-zero
```

### 3.10 2027 values

The final Annual Electric True-Up, AL 8056-E (submitted 2026-12-30, effective 2027-01-01), replaced the preliminary AL 8025-E (filed 2026-11-16). Its E-TOU-C, NBC and Climate Credit values were read on 2027-01-01 in the E-TOU-C tariff (Sheets 2 and 3) and in the advice letter, and are in the rate files as verified. [H | ETOUC, AL8056] The rows without a final value were not checked against AL 8056-E and stay provisional, not for billing. [L | AL8025, ERRA27]

AL 8056-E says that its transmission balancing account (TACBAA) rates were reduced by mistake and that a supplemental advice letter will follow, so the E-TOU-C totals may be corrected without a date known today. [H | AL8056]

| Item | Final from 2027-01-01 | Proposed in AL 8025-E | Until 2026-12-31 |
|---|---|---|---|
| E-TOU-C totals (S pk / S off / W pk / W off) | 0.51970 / 0.39670 / 0.39487 / 0.36487 | 0.52814 / 0.40514 / 0.40331 / 0.37331 | 0.52240 / 0.39940 / 0.39757 / 0.36757 |
| E-TOU-C baseline credit | 0.08086 | 0.08255 | 0.08140 |
| E-TOU-D totals | not checked | 0.48443 / 0.34947 / 0.39483 / 0.35622 | 0.47708 / 0.34212 / 0.38747 / 0.34886 |
| EV2-A totals (S pk/pp/op; W pk/pp/op) | not checked | 0.53715 / 0.42666 / 0.22465; 0.41005 / 0.39334 / 0.22465 | see 3.6 |
| E-ELEC totals | not checked | 0.55284 / 0.39096 / 0.33428; 0.32133 / 0.29924 / 0.28538 | see 3.6 |
| NBC | 0.01823 (PPP 0.01307 + ND 0.00001 + CTC -0.00030 + WFC 0.00545); Medical Baseline 0.01278 (without WFC) | 0.01842 (PPP 0.01322 + ND 0.00001 + CTC -0.00026 + WFC 0.00545) | 0.01230 |
| BSC per day | unchanged (0.79343 / 0.39688 / 0.19713) | unchanged | same |
| Climate Credit per payment | 42.11, August and September bill cycles | 42.11 (timing not final) | 36.18 |
| Bundled PCIA (2027 vintage) | not checked | +0.01015 (ERRA PD, not final) | -0.01011 |
| Residential PCIA, selected vintages | not checked | 2016 0.03362; 2017 0.03385; 2018 0.03891; 2020 0.04029; 2021 0.04264; 2025 +0.04614 | see 3.7 |
| NSC, true-up month 2027-01 | 0.02840 (table modified 2026-12-28) | | 0.02804 (2026-12) |

Context: the CPUC approved $456M of interim 2027 GRC revenue on 2026-11-19. This is confirmed by news reports; I did not find the decision number. PG&E's own estimate for non-CARE residential is +1.2% (+$2.53/month at 500 kWh). CBS reported 2.2% and NBC Bay Area about 3%. [M | NBCBA, CBS, AL8025]

### 3.11 Data gaps in the rate files

- **E-TOU-C:** bundled PCIA and distribution for 2026-01-01 to 2026-02-28.
- **All schedules:** rates before 2026-01-01; MDC before 2026.
- **CARE:** NBC total and volumetric discount (D-CARE/E-CARE); FERA discount.
- **Medical Baseline:** extra baseline quantity.
- **2027 values:** final rates of the schedules other than E-TOU-C, final 2027 PCIA/FFS.
- **CCA:** TOU generation rates for every CCA (Section 4).
- **NBT:** the surplus debit rate.

---

## 4. CCA handling

### 4.1 Detecting a CCA customer

Being inside a CCA's area does not prove CCA service, because customers can opt out. A CCA customer's bill shows:
- On page 1: "<CCA name> Electric Generation Charges".
- On the PG&E page: a "Generation Credit" line (PG&E prices the bundled bill and then removes PG&E generation), plus "Power Charge Indifference Adjustment" and "Franchise Fee Surcharge" lines.
- A "Details of <CCA name> Electric Generation Charges" page with the CCA's per-period rates and NEM balance.

[H | CCALIST, CCACRS] [M | RCEA_GUIDE, GUIDE p.31]

PG&E lists 12 CCAs: Ava, 3CE, CleanPowerSF, King City Community Power, MCE, Pioneer (two areas with different PCIA vintages), RCEA, San Jose Clean Energy, SVCE, Sonoma Clean Power, Valley Clean Energy, and WestLight Energy. WestLight is the former Peninsula Clean Energy, renamed 2026-07-01, with the new name on bills from 2026-07-17; treat the two names as aliases. [H | CCALIST, WL_PR]

### 4.2 Two separate ledgers

- PG&E bills and trues up only its own charges. The CCA bills generation under its own NEM tariff.
- "Separate true-ups will be calculated" for each.
- CCA generation credits never reduce PG&E charges, including NBCs.
- PG&E pays no NSC to CCA customers and zeroes leftover delivery credits.
- The PG&E Relevant Period ends early when the customer changes CCA, so the PG&E true-up month must be read from the bill.

[H | NEM2 SC 2.a, 2.g, 2.h, 5.a]

### 4.3 PG&E-side changes to the Section 2 formulas

```
r_pge_h   = r_h - g_h - p_b                  # delivery-only (derived); E-TOU-C now: 0.32469 / 0.30469 / 0.27058 / 0.26726
pcia_ffs  = pcia[vintage] + ffs[vintage]     # e.g. 2016 vintage: 0.03687 + 0.00059 = 0.03746
pretax_pge_m = sum_h N_h * r_pge_h
             + nbc terms as in 2.5            # NBC components are part of delivery
             + baseline_m                     # CIA is a delivery component, so the credit stays on the PG&E side
             + pcia_ffs * sum_{h in m} N_h    # basis unverified (L): see 4.9
true-up (PG&E): due = max(YTD_pge, YTD_NBC [, YTD_MDC]) - YTD_MDC ; leftover zeroed ; no NSC
```

Delivery-only values for the other schedules (derived, 2026-03-01):
- E-TOU-D: 0.28093 / 0.25093 / 0.23219 / 0.22866
- EV2-A: 0.35990 / 0.29412 / 0.13324; 0.28967 / 0.28545 / 0.14023
- E-ELEC: 0.29926 / 0.23649 / 0.22491; 0.22988 / 0.22776 / 0.22725

[M | ETOUD, EV2, EELEC]

CCA customers pay every unbundled component except generation and the bundled PCIA, plus the vintaged PCIA and E-FFS. [H | ETOUC SC 8, CCACRS]

### 4.4 CCA-side ledger

```
cca_net_m = sum_{h in m} N_h * cca_gen_rate(schedule, season, period)
          + premium terms (per CCA, e.g. +0.01 $/kWh on net generation)
settlement: most CCAs settle monthly on the PG&E bill (charges billed when net charges exceed the bank; credits roll within the CCA year)
year end: CCA-specific month; surplus paid per CCA formula (table 4.7)
```

Cash consequence: in winter months, a CCA NEM customer's amount due can include CCA generation charges on top of the BSC. [H | AVA_NEM, SJCE, MCE_TARIFF]

### 4.5 Counterfactual for a CCA customer

```
cf_energy_m = sum_h L_h * (r_pge_h + pcia_ffs + cca_gen_rate_h) - sum_k c_k * min(L_k, A_k)
```

### 4.6 Data required for a CCA home

| Item | Where | Status |
|---|---|---|
| CCA name and product (e.g. ECOplus vs ECO100, Light vs Deep Green) | Page 1 and the CCA details page | From bill |
| CCA TOU generation rates for the household's schedule | CCA details page on the bill, or the CCA's rate sheet | [U] not compiled for any CCA |
| PCIA vintage (or PCIA $/kWh) and FFS | Printed below "Total PG&E Electric Delivery Charges"; PCIA line | From bill [H AVA_BILL] |
| CCA NEM rules: settlement, year-end month, surplus formula, premium, caps | Table 4.7 | Partly verified |
| CCA NEM credit balance (seed) | CCA details page ("Your <CCA> NEM Credit Balance") | From bill [M RCEA_GUIDE] |

### 4.7 CCA NEM (generation-side) rules as researched

| CCA | Monthly treatment | Year-end month | Surplus payment | Caps / thresholds | Conf. / source |
|---|---|---|---|---|---|
| MCE | Monthly TOU credits at MCE rates; Deep Green +0.01 $/kWh (web page only) | After the March-April cycle | NSC + 0.02 $/kWh (tariff: 2 cents above MCE's 12-month solar-hours wholesale average) | $5,000 cap; checks over $200 | [H] MCE_TARIFF, MCE_NEM |
| SVCE | Credits at SVCE generation rates; GreenPrime +0.0074 | April | 1x PG&E April-March NSC average since the Mar-Apr 2025 cycle (2x before); 2.5x for CARE/FERA | $5,000 cap | [H] SVCE_TARIFF, SVCE_NEM |
| Ava | Monthly by default (annual if chosen by Feb 28/29) | April | PG&E NSC. The CARE/FERA retail-rate exception covers only systems interconnected after the customer joined Ava. | Checks over $100 | [H] AVA_NEM |
| San Jose Clean Energy | Monthly only since 2024-04-01; TotalGreen +0.01 | April | 0.03575 $/kWh as an on-bill credit (as of 2026-04-01). Stated basis ("March NSC + 25%") is inconsistent: 0.03575 = 1.25 x the April 2026 NSC. | | [H] SJCE |
| CleanPowerSF | Monthly retail credits, zeroed at true-up | April | 0.0893 $/kWh, labeled "FY 24-25" (may be stale). A Solar Billing Plan-style replacement was proposed 2026-06-22; adoption unconfirmed. | | [M] CPSF; [L] CPSF_RFB |
| Sonoma Clean Power | "NEM" tariff replaced NetGreen 2.0 on 2026-01-01 | Spring | 0.03079 $/kWh in 2026 (= PG&E's 2025 calendar-year NSC average; no penny adder) | $5,000 cap | [H] SCP_NSC, SCP_NEM |
| 3CE | | December | 0.023 $/kWh in the PG&E area (eff. 2025-12-01; recalculated each December, likely superseded about 2026-12-01) | | [M] 3CE |
| WestLight (ex-PCE) | Net generators credited at OAS + 0.01 $/kWh | After April | Accrued dollar balance paid by check if over $500 | $10,000 cap | [H] WL_NEM |
| Valley Clean Energy | Retail + 0.01 $/kWh | February (monthly billing) or the PG&E date (annual billing) | NSC + 0.01 as a bill credit | | [M] VCE |
| Pioneer | | March/April | NSC + 0.005 | $50 threshold | [L] PIONEER |
| RCEA | +0.01 $/kWh premium on net generation per TOU period | Balance fixed at the April cycle, paid in May | Balances over $100 | $5,000 cap | [M] RCEA_TARIFF, RCEA_GUIDE |
| King City | not researched | | | | [U] |

**MCE specifics:**
- From 2026-04-01, MCE Light Green E-TOU-C generation rates equal PG&E's E-TOU-C generation components (0.20782 / 0.10482 / 0.13710 / 0.11042).
- An "MCE Cost Relief Credit" of up to 0.03725 $/kWh applies to usage from 2026-11-01 through 2027-03-31. It replaced the earlier 0.0062 credit, which would have ended 2026-12-31.
- How the per-kWh credit treats NEM net exports is unverified.
- [M | MCE_CUT, MCE_CREDIT]

**Context only, not for calculation:** PG&E's joint rate comparisons put CCA default products on E-TOU-C between -1.5% (VCE) and +17.2% (MCE, before its April cut) versus PG&E, and +13.2% for Pioneer's El Dorado/Grass Valley/Nevada City area. The comparisons are dated Jan-Sep 2026 and use different usage profiles, so they are not comparable across CCAs. [M | RCC_*]

### 4.8 2027 changes that matter for CCA homes

The PCIA will likely change on 2027-01-01. The ERRA proposed decision (2026-11-16, not final) would:
- Lower 2014-2017 vintages to about 0.0335-0.0339.
- Raise 2018-2020 vintages to 0.0385-0.0403.
- Flip the 2025 vintage from -0.01011 to +0.04614.
- Move the bundled PCIA from -0.01011 to +0.01015.

Tag every PCIA value with its effective date. [L | ERRA27]

### 4.9 Open CCA issues

- **PCIA/FFS under NEM is unresolved.** It is unclear whether they apply to monthly net kWh, become credits in net-export months, and are billed monthly or accrued into PG&E's YTD NEM charges and true-up. One 2024 bill analysis says net consumption with no PCIA at true-up; a forum post says the true-up takes the greater of the NEM balance or NBC+PCIA. A real CCA NEM bill and true-up statement are needed. [L | PELEGRI]
- **Medical Baseline.** CCA customers on Medical Baseline have PCIA exemption or phase-in rules that depend on when the CCA began residential service. CARE and Medical Baseline customers are exempt from the WFC. [M | CCACRS]

---

## 5. Questions for the homeowner

**Ask for these documents first.** Together they answer nearly everything below.
1. The latest PG&E statement PDF, all pages (pge.com account, Billing / bill history, download the statement).
2. The last annual True-Up statement. This calibrates the true-up, NBC floor and taxes.
3. One statement covering June-September. This settles the baseline credit question.
4. Optional: a Green Button CSV for the last 12-13 months (sign in, Usage and rates, View Usage Details, Green Button "Download my data"). This checks the logger hour by hour. [M | GB]

| # | Field | Where to find it | Why it matters | Default if unknown |
|---|---|---|---|---|
| 1 | Enrolled Programs | Page 1 "Your Enrolled Programs"; "Enrolled Programs:" on details pages | NEM vs Solar Billing Plan; also shows CARE, FERA, Medical Baseline | NEM2, no discounts |
| 2 | Rate Schedule | "Rate Schedule: <code> <name>" at the top of the details pages, upper left of Electric Delivery Charges (e.g. "EV2A Home Charging"). A bill of October 2026 has only the name: "Time-of-Use (Peak Pricing 4 - 9 p.m. Every Day)" is E-TOU-C | Picks the rate file and TOU periods | E-TOU-C (warn) |
| 3 | True-up month | Page 1: "Your NEM balance will be reconciled on your annual True-Up statement (mm/yyyy)" | Defines the Relevant Period and NSC month | None. Show daily savings only; hide the true-up card. |
| 4 | Baseline Territory and Heat Source | "Service Information" box on the electric details page (PG&E says page 3; on NEM statements it may be later). Do not confuse it with "Serial", which is the meter-read cycle. | Sets the E-TOU-C baseline allowance | Territory X, Code B (warn) |
| 5 | CCA name and product | Page 1 "<CCA> Electric Generation Charges"; "Generation Credit" line | Splits the model into two ledgers (Section 4) | Bundled PG&E (warn, because CCAs are common in NorCal) |
| 6 | PCIA vintage / PCIA $/kWh | Below "Total PG&E Electric Delivery Charges"; PCIA line | Adds about 0.037-0.054 $/kWh on the PG&E side | The CCA's original vintage from PG&E's comparison |
| 7 | Base Services Charge per-day rate | "Base Services Charge NN days @ $0.xxxxx" | Gives the income tier | Tier 3, 0.79343 $/day |
| 8 | City taxes | Lines like "<City> Utility Users' Tax (5.000%)" and "<City> Franchise Surcharge" | Monthly cash and tax on NEM charges | 0% |
| 9 | YTD NEM seed | Page 1 "Your Net Energy Metering (NEM) Account Summary": YTD NEM Charges Before Taxes, YTD State Mandated Non-Bypassable Charges, Total Electric Minimum Delivery Charges, YTD Estimated NEM Charges At True-Up; plus the "Summary of Your Year-to-Date (YTD) NEM Charges" monthly kWh table | Covers the year before the logger started | Start from zero at logger start; label the true-up "partial" |
| 10 | Billing period dates | Statement period dates on page 1 | Matches PG&E's monthly cycles | Calendar months |
| 11 | Imports / Exports / Net Usage | Service Information box | Calibrates the logger against PG&E's meter | Skip calibration (warn) |
| 12 | CCA NEM balance | "Details of <CCA> Electric Generation Charges" | Seeds the CCA ledger | 0 |
| 13 | Battery added? System expanded by more than the greater of 10% or 1 kW? SGIP storage? Switched plans? | Ask verbally | Any of these could change NEM2 billing or eligibility | No |
| 14 | Owned outright, or lease/PPA payments? | Ask verbally | Net savings should subtract payments | Owned, no payments |
| 15 | PTO date | Interconnection approval letter or installer documents | Confirms NEM2 (not NEM1) and the legacy end date | Infer from true-up month |

Sources for the field locations: [H | SAMPLE_M, SBPGUIDE, BASELINE] [M | RCEA_GUIDE, AVA_BILL]

---

## 6. Dashboard wording

This section is the original research proposal. The dashboard's actual labels and tooltips live in `solar_monitor/static/js/`, and not every label below is used.

Avoid jargon in primary labels: never "NEM", "NBC", "PCIA", "true-up" without explanation. Put technical terms in a "details" view. Show daily figures to the cent and monthly or annual figures to the dollar, prefixed with "about" or "est.".

| Concept | Label | Tooltip (plain language) |
|---|---|---|
| `sum sav_h` today | **Saved today** | "What solar took off your electricity cost today, compared with the same PG&E plan and no solar." |
| `self_use_h` | **Solar used at home** | "Solar power your home used directly, valued at PG&E's price for that hour." |
| `grid_credit_h` | **Solar credit** | "Extra solar sent to PG&E. It becomes a credit toward this year's electricity, not cash." |
| `NI_h * r_h` | **Bought from PG&E** | "Electricity you took from the grid when solar wasn't enough." |
| `YTD_NEM` | **Solar year so far** | "+$X credit" or "$X used beyond solar". "PG&E adds up your charges and solar credits all year and settles once in <Month YYYY>." |
| `trueup_due` | **Estimated year-end bill (<Month YYYY>)** | State A: "About $X due." State B: "Nothing due beyond the minimum of about $Y. About $Z of credit would expire." |
| `forfeited` | **Credit that may expire** | "PG&E erases leftover solar credit at year end. Extra solar beyond this point earns only a small surplus payment." |
| `cash_m` | **Estimated monthly PG&E bill** | "Mostly the fixed Base Services Charge (about $24) plus city tax. Solar credits can't reduce this part." |
| `cf_cash_m` | **Without solar, this month would cost about** | "Same PG&E plan, same usage, no solar." |
| `nsc_amount` | **Surplus payment (est.)** | "If you send PG&E more electricity than you use over the whole year, PG&E pays about 3 cents per kWh for the extra." |
| Climate credit | **California Climate Credit** | "A state credit every household gets. In 2026 it was $36.18 on the August bill and $36.18 on the September bill." |
| Footer | **Rates as of March 1, 2026** | Links to the stale-rates banner when applicable. |

**Required disclaimers** (short versions on the main screen, full text in "About these numbers"):
1. "These are estimates from our own meter, not your PG&E bill. PG&E's meter and rules decide what you pay."
2. "Based on PG&E rates in effect since March 1, 2026. Rates change, usually every January."
3. "Solar credits settle once a year in <Month>. Leftover credit then expires; only a small surplus payment is made for extra electricity."
4. "The Base Services Charge (about $24 a month) is billed every month and can't be covered by solar credits."
5. "Savings compare your bills with the same PG&E plan and no solar. Lease or loan payments are not included." (Drop the second sentence if lease payments are configured.)
6. If CCA: "Your electricity supply comes from <CCA>. It settles solar credits on its own schedule (<month>), which we estimate separately."
7. If data gaps: "Some readings are missing for <dates>; totals for those days are estimated."
8. If E-TOU-C and the baseline mode is not yet calibrated: "Summer estimates may be off by up to about $24 a month until we compare them with a summer PG&E bill." (Use the household's own computed allowance x credit, not a fixed $24.)
9. If defaults are in use: "Some settings use defaults (<list>). Check your PG&E bill to improve accuracy."

---

## 7. Maintenance

### 7.1 How often each input changes

| Input | Typical cadence | Recent evidence | Source |
|---|---|---|---|
| PG&E energy rates, NBC, baseline credit | Main change on Jan 1 (Annual Electric True-Up). Preliminary filing in mid-November, final Tier 1 filing in late December. Mid-year changes also happen. | 2026: Jan 1 (AL 7797-E), Mar 1 (AL 7846-E, BSC start), Jun 1 reissue (AL 7921-E, Climate Credit timing). Preliminary 2027 AET filed 2026-11-16. | [H] AL7797, AL7846, AL8025, ADVISORIES |
| BSC | With rate changes | Unchanged in the 2027 proposal | [L] AL8025 |
| NSC | Monthly | December 2026 rate in a table modified 2026-11-24 | [H] NSC |
| Climate Credit | Yearly | 2026 Aug/Sep; 2027 not final (42.11 proposed) | [H] CC_PAGE; [L] AL8025 |
| PCIA / FFS | Jan 1 (ERRA) | 2027 proposed decision 2026-11-16 | [L] ERRA27 |
| Baseline quantities | Rare | Last changed 2022-06-01 | [H] BASELINE |
| CCA generation rates and NEM rules | Each CCA's own schedule, often several times a year | MCE: 2026-04-01 cut, 2026-11-01 credit; 3CE NSC each December; SCP replaced its NEM tariff 2026-01-01 | [H] MCE_CUT, MCE_CREDIT, 3CE, SCP_NSC |
| NBT export CSVs | New vintages and files posted irregularly | ZIP last modified 2026-11-09 | [H] EECZIP |

### 7.2 Where to check

- **Tariff PDFs.** https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_<name>.pdf for E-TOU-C, E-TOU-D, EV2 (Sch), E-ELEC, NEM2, NBT, CCA-CRS, E-FFS and D-CARE. Last-Modified headers on 2027-01-01: E-TOU-C 2026-12-31; NEM2 2026-08-29. On 2026-11-27: E-TOU-D and EV2 2026-06-02; E-ELEC 2026-08-29.
- **Rate advisories:** https://www.pge.com/en/account/rate-plans/rate-advisories.html
- **Advice letters:** https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_<number>-E.pdf. The final 2027 AET is AL 8056-E; watch for its supplement, which will correct the TACBAA rates.
- **NSC table:** https://www.pge.com/assets/pge/docs/clean-energy/solar/AB920-RateTable.pdf
- **Climate Credit:** https://www.pge.com/en/account/billing-and-assistance/understand-your-bill/california-climate-credit.html
- **Independent "unchanged" check:** the Cal Advocates quarterly rates report (CALADV).
- **CCA:** PG&E's CCA list and joint rate comparisons (CCALIST, RCC_*), plus each CCA's NEM page (Appendix A).
- **OpenEI URDB:** has current PG&E entries (start 2026-03-27, region X E-TOU-C matched the tariff) but almost no CCA coverage, and needs an API key. Use it only as a cross-check. [M | OPENEI]

### 7.3 Update procedure

The rate files are `solar_monitor/tariffs/pge/common.toml`, `nem2.toml` and `e-tou-c.toml`. Do not edit old entries; add new ones.

1. In `e-tou-c.toml`, add an `[[epochs]]` block after the last one with the same keys: `start`, `status`, `authority`, `src`, `rates = { summer_peak = ..., summer_off_peak = ..., winter_peak = ..., winter_off_peak = ... }` (total $/kWh), `baseline_credit`, `minimum_delivery_per_day` and `base_services_per_day = { tier1 = ..., tier2 = ..., tier3 = ... }`. Add any new source to `[sources]`. Only epochs with `status = "verified"` are used, so filed but not final numbers can be stored as `"provisional"` and switched to `"verified"` when the final advice letter or tariff sheet shows the same numbers.
2. In `common.toml`, add an `[[nbc]]` block with `start`, `total_non_care`, `total_medical_baseline`, `status` and `src`. `[[nbc]]` blocks with `status = "provisional"` are ignored; switch them to `"verified"` once final. Add a `[[climate_credit]]` entry once the year's credit is set.
3. In `nem2.toml`, append each newly posted month to the `[nsc]` `rates` list and move `review_by` to the next posting.
4. In `common.toml` and `e-tou-c.toml`, update `retrieved`, `review_by` (the next expected change, or 6 months out if none is announced) and `expected_change`.
5. Run the unit tests: `python3 -W error::ResourceWarning -m unittest discover -s tests -t .`.

### 7.4 How the app warns when rates are stale

This table is the original proposal. Only W1 is implemented: once today is past the earlier `review_by` of `common.toml` and the schedule file, the dashboard says the rate table may be out of date.

| Rule | Trigger | Behavior |
|---|---|---|
| W1 | `today > review_by` for any active file | Yellow banner: "Our rate table may be out of date (last checked <retrieved>)." Keep computing with the last verified epoch. |
| W2 | Hours with service date on or after `expected_change` and no verified epoch starting on or after that date | Mark those values "using old rates" in tooltips and totals. For the current files this starts 2027-01-01. |
| W3 | The NSC table has no entry for the household's true-up month by the 1st of that month | Show NSC as "estimated with <latest month> rate". |
| W4 | No Climate Credit entry for the current year by August 1 | Info notice; exclude it from the estimate. |
| W5 | A CCA file's `review_by` has passed, or its rates are older than 180 days | Banner on CCA-dependent figures. |
| W6 | Some settings are not given | "Using defaults: ..." badge linking to Section 5's list. |
| W7 | An hour falls before the earliest epoch | No dollar value; "No rates for this period." |
| W8 | Optional: a user-run checker reports a changed Last-Modified header on a tariff PDF, the NSC table or the EEC ZIP | "PG&E published an update; review needed." |

---

## 8. Unknowns and risks

This table is the original research. The settings it names (`nem2_net_export_mode`, `nem_payment`, `observed_shift`) were never built: the app always uses `clamp_symmetric`, annual NEM payment, and only E-TOU-C.

| # | Unknown or risk | Impact | Mitigation | Conf. / source |
|---|---|---|---|---|
| 1 | Plan identity: NEM1 vs NEM2 vs NBT, actual schedule, CCA | Wrong model entirely | Bill fields 1-5 | [H] Section 1.1 |
| 2 | E-TOU-C baseline credit in net-export cycles (reversal, cap) | About $24 per strong export cycle (territory X, Code B); more if uncapped | Summer bill; config `nem2_net_export_mode` | [L] ETOUC, NEM2 |
| 3 | True-up formula after the BSC exists only in AL 7351-E; MDC transition from one sample | Wrong true-up estimate for true-ups through about Feb 2027 | Last true-up statement; the next real one | [M] AL7351, SAMPLE_TU |
| 4 | TOU periods assumed on local prevailing time | If wrong, summer peak hours shift by one hour | Compare Green Button hourly data with the bill's TOU kWh | [L] ETOUC |
| 5 | Logger CTs vs PG&E revenue meter | Proportional error in all figures | Calibrate against bill Imports/Exports | [U] |
| 6 | NBC interval (hourly assumed; 2026 not re-confirmed) | Pennies to a few dollars per year | None needed | [H] AL5257; [U] for 2026 |
| 7 | CARE NBC and CARE/FERA volumetric discounts not researched | Large overestimate if the home is enrolled | Ask; add D-CARE/E-FERA if needed | [U] DCARE |
| 8 | CCA PCIA/FFS treatment under NEM; CCA TOU generation rates not compiled; CCA rules change often | About +/-0.037 $/kWh x net kWh; CCA ledger incomplete | Real CCA bill; per-CCA dated config | [L] PELEGRI |
| 9 | 2027 rates, NBC, PCIA and Climate Credit not final | All January 2027 figures provisional | W1/W2 warnings; update in late December | [L] AL8025, ERRA27 |
| 10 | Rates before 2026-01-01 and MDC history not compiled | Back-filled savings for years before 2026 impossible today | Archived tariffs if a back-fill is wanted | [U] |
| 11 | PG&E sample-bill numbers are illustrative (e.g. BSC 0.79350 vs tariff 0.79343; EV2A sample peak 0.44746 vs tariff 0.41099) | Wrong rates if copied | Never take rates from sample bills | [H] SAMPLE_M |
| 12 | Climate Credit applied against the true-up (inferred) | Small timing differences in cash shown | Treat as a cash-side credit; verify on an Aug/Sep bill | [L] CC_PAGE |
| 13 | Tax basis (UUT on signed NEM amounts, ECS basis, franchise surcharge) | A few percent of amounts due, at most | Calibrate with the true-up statement | [M] SAMPLE_TU, CDTFA |
| 14 | NEM2 SC 2.f monthly-payment option vs PG&E guide | Cash timing | Detect on bill; `nem_payment` override | [H] NEM2, GUIDE |
| 15 | Losing NEM2 (SGIP battery, expansion over about 1 kW, voluntary switch) | Model switches to NBT, which values exports much lower at midday | Ask before any battery or expansion project | [H] NEM2 SC 8 |
| 16 | E-TOU-D weekend-holiday shift rule | Only if on E-TOU-D; a few hours per year | Config `observed_shift` | [L] ETOUD |
| 17 | July 2026 NSC equals July 2025 (possible PG&E typo) | Only for a July true-up | Use as printed; note it | [M] NSC |
| 18 | NBT-only: surplus debit rate unpublished; vintage basis ambiguous; 2027/2028/Floating export files anomalous | Only if the bill says Solar Billing Plan | Read the bonus rate off the bill; avoid suspect files | [U]/[L] NBT, EECZIP |
| 19 | Bill label formats (e.g. "ETOUC/NEM2", "E-TOU CL" for CARE) unverified | Parsing errors | Lenient matching; manual confirmation step | [L] SAMPLE_M |
| 20 | Lease or PPA payments not in PG&E data | Overstated net savings | Ask (Section 5, row 14) | [M] LOOKBACK |

---

## Appendix A: Sources

| Key | URL |
|---|---|
| NEM2 | https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_NEM2.pdf |
| ETOUC | https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-TOU-C.pdf |
| ETOUD | https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-TOU-D.pdf |
| EV2 | https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_EV2%20(Sch).pdf |
| EELEC | https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-ELEC.pdf |
| E1 | https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-1.pdf |
| E6 | https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-6.pdf |
| NBT | https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_NBT.pdf |
| DCARE | https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_D-CARE.pdf |
| CCACRS | https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_CCA-CRS.pdf |
| EFFS | https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-FFS.pdf |
| AL4999 | https://www.pge.com/assets/rates/tariffs/assets/pdf/adviceletter/ELEC_4999-E.pdf |
| AL5257 | https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_5257-E.pdf |
| AL6884 | https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_6884-E.pdf |
| AL7351 | https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_7351-E.pdf |
| AL7797 | https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_7797-E.pdf |
| AL7846 | https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_7846-E.pdf |
| AL8025 | https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_8025-E.pdf |
| AL8056 | https://www.pge.com/tariffs/assets/pdf/adviceletter/ELEC_8056-E.pdf |
| E4792 | https://docs.cpuc.ca.gov/PublishedDocs/Published/G000/M163/K978/163978119.PDF |
| D2212056 | https://docs.cpuc.ca.gov/PublishedDocs/Published/G000/M500/K043/500043682.PDF |
| ERRA27 | https://docs.cpuc.ca.gov/PublishedDocs/SupDoc/A2605007/9872/623865860.pdf |
| NSC | https://www.pge.com/assets/pge/docs/clean-energy/solar/AB920-RateTable.pdf |
| GUIDE | https://www.pge.com/content/dam/pge/docs/account/billing-and-assistance/nem_brochure.pdf |
| SAMPLE_M | https://www.pge.com/assets/pge/docs/account/billing-and-assistance/nem-monthly-transition-bill-base-services-charge.pdf |
| SAMPLE_TU | https://www.pge.com/assets/pge/docs/account/billing-and-assistance/nem-2-bundled-true-up-base-services-charge.pdf |
| SOLARPAGE | https://www.pge.com/en/account/billing-and-assistance/understand-your-bill/solar-bill.html |
| BASELINE | https://www.pge.com/en/account/rate-plans/how-rates-work/baseline-allowance.html |
| ADVISORIES | https://www.pge.com/en/account/rate-plans/rate-advisories.html |
| TOUFAQ | https://www.pge.com/assets/pge/docs/account/billing-and-assistance/TOU-Transition-FAQs.pdf |
| CC_PR | https://investor.pgecorp.com/news-events/press-releases/press-release-details/2026/California-Climate-Credit-Brings-Summer-Bill-Relief-to-PGE-Customers/default.aspx |
| CC_PAGE | https://www.pge.com/en/account/billing-and-assistance/understand-your-bill/california-climate-credit.html |
| CALADV | https://www.publicadvocates.cpuc.ca.gov/-/media/cal-advocates-website/files/press-room/reports-and-analyses/261112-public-advocates-office-q3-2026-electric-rates-report.pdf |
| CBS | https://www.cbsnews.com/sacramento/news/pge-electricity-rates-to-rise-january-2027/ |
| NBCBA | https://www.nbcbayarea.com/news/local/cpuc-approves-pg-rate-hike-2027/4179166/ |
| LOOKBACK | https://www.cpuc.ca.gov/-/media/cpuc-website/divisions/energy-division/documents/net-energy-metering-nem/nemrevisit/nem-2_lookback_study.pdf |
| CDTFA | https://cdtfa.ca.gov/taxes-and-fees/special-taxes-and-fees-tax-rates/ |
| SBPGUIDE | https://www.pge.com/assets/pge/localized/en/docs/clean-energy/solar/pge-solar-billing-plan-guide.pdf |
| SBPPAGE | https://www.pge.com/en/clean-energy/solar/getting-started-with-solar/solar-billing-plan.html |
| EECZIP | https://www.pge.com/assets/pge/docs/vanities/PGE-Solar-Billing-Plan-Export-Rates.zip |
| EECPDF | https://www.pge.com/assets/pge/docs/vanities/PGE-EEC-Price-Sheets.zip |
| WB_ETOUC_2026_01 | http://web.archive.org/web/20260112042858/https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-TOU-C.pdf |
| WB_ETOUD_2026_02 | http://web.archive.org/web/20260221024017/https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-TOU-D.pdf |
| WB_EV2_2026_02 | http://web.archive.org/web/20260208111319/https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_EV2%20(Sch).pdf |
| WB_EELEC_2026_01 | http://web.archive.org/web/20260129004118/https://www.pge.com/tariffs/assets/pdf/tariffbook/ELEC_SCHEDS_E-ELEC.pdf |
| GB | https://www.pge.com/en/save-energy-and-money/energy-usage-and-tips/understand-my-usage.html |
| SMD | https://www.pge.com/en/save-energy-and-money/energy-saving-programs/smartmeter/third-party-companies.html |
| OPENEI | https://openei.org/services/doc/rest/util_rates/?version=8 |
| CCALIST | https://www.pge.com/en/account/alternate-energy-providers/community-choice-aggregation.html |
| RCC_* | https://www.pge.com/assets/pge/docs/account/alternate-energy-providers/ + west-light-energy-rcc.pdf, mce-rcc.pdf, svce-rcc.pdf, ava-rcc.pdf, sjce-rcc.pdf, cpsf-rcc.pdf, scp-rcc.pdf, 3ce-rcc.pdf, vce-rcc.pdf, pio-rcc-placer.pdf, pio-rcc-eldorado-grassvalley-nevada.pdf, rcea-rcc.pdf, kccp-rcc.pdf |
| WL_PR | https://www.westlightenergy.org/news-releases/peninsula-clean-energy-rebrands-as-westlight-energy-name-change-will-appear-on-utility-bills-starting-july-17/ |
| WL_NEM | https://www.westlightenergy.org/residential/rates-billing/solar-rates/net-energy-metering/ |
| MCE_NEM | https://mcecleanenergy.org/net-energy-metering/ |
| MCE_TARIFF | https://mcecleanenergy.org/wp-content/uploads/2023/02/MCE_Net_Energy_Metering_Tariff_06182024.pdf |
| MCE_CUT | https://mcecleanenergy.org/mce-board-approves-14-percent-generation-rate-reduction-and-bill-relief-beginning-april-1/ |
| MCE_CREDIT | https://mcecleanenergy.org/lower-electricity-bills-this-winter-mce-expands-rate-credit/ |
| MCE_SBP | https://mcecleanenergy.org/wp-content/uploads/2024/12/MCE-Solar-Billing-Plan-Tariff_120424.pdf |
| SVCE_TARIFF | https://www.svcleanenergy.org/wp-content/uploads/2025-0212-01f-Attach-2-ELECTRIC-SCHEDULE-NEM-SVCE-2025_Final-with-letterhead.pdf |
| SVCE_NEM | https://www.svcleanenergy.org/net-energy-metering/ |
| AVA_NEM | https://avaenergy.org/your-energy-options/plans-and-rates/rates/net-energy-metering/ |
| AVA_BILL | https://avaenergy.org/your-energy-options/understanding-your-pge-bill/ |
| SJCE | https://sanjosecleanenergy.org/solar-billing-nem/ |
| CPSF | https://cleanpowersf.org/net-energy-metering |
| CPSF_RFB | https://www.sfpuc.gov/sites/default/files/agendas-minutes-rate-fairness-board/Item-5a_6.22.26.pdf |
| SCP_NSC | https://sonomacleanpower.org/uploads/documents/SCP_Running_Net_Energy_Metering_NSC.pdf |
| SCP_NEM | https://sonomacleanpower.org/nem |
| SCP_PCIA | https://sonomacleanpower.org/uploads/documents/PCIA-FF-to-PDF-for-Web-Effective-1.1.2026.pdf |
| 3CE | https://3cenergy.org/billing/nem/ |
| VCE | https://valleycleanenergy.org/rates-billing/vce-solar/ |
| PIONEER | http://pioneercommunityenergy.ca.gov/customers/solar-nem/ |
| RCEA_GUIDE | https://redwoodenergy.org/wp-content/uploads/sites/850/2025/10/Understanding-Your-PGE-Bill-Net-Energy-Metering-V1.0-251001.pdf |
| RCEA_TARIFF | https://redwoodenergy.org/wp-content/uploads/sites/850/2024/12/NEM-Electric-Schedule.pdf |
| PELEGRI | https://pelegri.substack.com/p/my-electric-bill-solar-and-nem-2 |
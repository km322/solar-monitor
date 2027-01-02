"""PG&E NEM 2.0 money estimates, checked against hand calculations from docs/pge-billing-spec.md."""

import re
import shutil
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from solar_monitor import billing
from solar_monitor.energy import add_months, make_buckets, midnight
from tests.helpers import LA, LEDGER_DAY, DatabaseTestCase, local_ts, write_meter_days

WINTER_OFF_PEAK, WINTER_PEAK = 0.36757, 0.39757
NBC = 0.01230
BASELINE_CREDIT = 0.08140
SURCHARGE = 0.00030
LEDGER_SAVED = 12.0 * WINTER_OFF_PEAK - NBC * 10.0
LEDGER_NET_COST = 2.0 * WINTER_PEAK - 10.0 * (WINTER_OFF_PEAK - NBC)
LEDGER_BASELINE = BASELINE_CREDIT * -7.5


def hour_at(day, hour, imported=0.0, exported=0.0):
    return billing.Hour(
        local_ts(day.year, day.month, day.day, hour),
        rate=0.4,
        nbc=NBC,
        solar=exported,
        imported=imported,
        exported=exported,
        estimated=False,
    )


class HourMathTests(unittest.TestCase):
    def test_savings_credit_and_cost_for_a_net_export_hour(self):
        hour = billing.Hour(0, rate=0.4, nbc=0.0123, solar=2.0, imported=0.5, exported=1.5, estimated=False)
        self.assertAlmostEqual(hour.savings, 2.0 * 0.4 - 0.0123 * 1.0)
        self.assertAlmostEqual(hour.solar_credit, 1.0 * (0.4 - 0.0123))
        self.assertAlmostEqual(hour.bought, 0.0)
        self.assertAlmostEqual(hour.net_cost, -(0.4 - 0.0123))
        self.assertAlmostEqual(hour.home, 1.0)
        self.assertAlmostEqual(hour.without_solar, 1.0 * 0.4)
        self.assertAlmostEqual(hour.savings, hour.without_solar - hour.net_cost)

    def test_net_import_hour_pays_full_rate(self):
        hour = billing.Hour(
            0, rate=0.5224, nbc=0.0123, solar=0.5, imported=2.0, exported=0.0, estimated=False
        )
        self.assertAlmostEqual(hour.bought, 2.0 * 0.5224)
        self.assertAlmostEqual(hour.net_cost, 2.0 * 0.5224)
        self.assertAlmostEqual(hour.savings, 0.5 * 0.5224)

    def test_baseline_credit_does_not_change_an_hours_money(self):
        hour = hour_at(LEDGER_DAY, 12, exported=3.0)
        before = (hour.savings, hour.net_cost, hour.without_solar)
        hour.baseline = -0.5
        self.assertEqual((hour.savings, hour.net_cost, hour.without_solar), before)


class TariffTests(unittest.TestCase):
    def setUp(self):
        self.tariff = billing.Tariff(billing.Household(baseline_territory="T", heat_source="B"))

    def rate(self, *args):
        return self.tariff.rate(datetime(*args, tzinfo=LA))

    def test_e_tou_c_periods_seasons_and_epochs(self):
        self.assertEqual(self.rate(2026, 7, 15, 17), 0.52240)
        self.assertEqual(self.rate(2026, 7, 15, 15), 0.39940)
        self.assertEqual(self.rate(2026, 7, 18, 20), 0.52240)
        self.assertEqual(self.rate(2026, 7, 15, 21), 0.39940)
        self.assertEqual(self.rate(2026, 11, 27, 18), 0.39757)
        self.assertEqual(self.rate(2026, 11, 27, 9), 0.36757)
        self.assertEqual(self.rate(2026, 2, 10, 18), 0.46460)
        self.assertEqual(self.rate(2027, 7, 15, 17), 0.51970)
        self.assertEqual(self.rate(2027, 7, 15, 15), 0.39670)
        self.assertEqual(self.rate(2027, 1, 1, 18), 0.39487)
        self.assertEqual(self.rate(2027, 1, 1, 9), 0.36487)
        self.assertIsNone(self.rate(2025, 12, 31, 12))

    def test_summer_runs_from_june_1_to_september_30(self):
        self.assertEqual(self.tariff.season(date(2026, 5, 31)), "winter")
        self.assertEqual(self.tariff.season(date(2026, 6, 1)), "summer")
        self.assertEqual(self.tariff.season(date(2026, 9, 30)), "summer")
        self.assertEqual(self.tariff.season(date(2026, 10, 1)), "winter")

    def test_nbc_epochs(self):
        self.assertEqual(self.tariff.nbc(date(2026, 2, 1)), 0.03445)
        self.assertEqual(self.tariff.nbc(date(2026, 3, 1)), 0.01230)
        self.assertEqual(self.tariff.nbc(date(2026, 12, 31)), 0.01230)
        self.assertEqual(self.tariff.nbc(date(2027, 1, 1)), 0.01823)

    def test_medical_baseline_nbc_leaves_out_the_wildfire_fund_charge(self):
        tariff = billing.Tariff(billing.Household(medical_baseline=True))
        self.assertEqual(tariff.nbc(date(2026, 11, 10)), 0.00639)
        self.assertEqual(tariff.nbc(date(2027, 1, 1)), 0.01278)

    def test_provisional_nbc_entries_are_ignored(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "pge"
        shutil.copytree(billing.TARIFF_DIR / "pge", folder)
        with (folder / "common.toml").open("a") as handle:
            handle.write(
                "\n[[nbc]]\nstart = 2099-01-01\ntotal_non_care = 9.0\n"
                'total_medical_baseline = 9.0\nstatus = "provisional"\n'
            )
        tariff = billing.Tariff(billing.Household(), directory=Path(tmp.name))
        self.assertEqual(tariff.nbc(date(2099, 1, 15)), self.tariff.nbc(date(2099, 1, 15)))

    def test_baseline_allowance(self):
        self.assertEqual(self.tariff.baseline_daily_kwh(date(2026, 7, 1)), 6.5)
        self.assertEqual(self.tariff.baseline_daily_kwh(date(2026, 11, 1)), 7.5)

    def test_all_electric_baseline_allowance(self):
        tariff = billing.Tariff(billing.Household(baseline_territory="T", heat_source="H"))
        self.assertEqual(tariff.baseline_daily_kwh(date(2026, 7, 1)), 7.1)
        self.assertEqual(tariff.baseline_daily_kwh(date(2026, 11, 1)), 12.9)

    def test_review_date_is_the_earlier_of_the_common_and_schedule_files(self):
        for earlier, later in (("common", "e-tou-c"), ("e-tou-c", "common")):
            with self.subTest(earlier=earlier), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp) / "pge"
                shutil.copytree(billing.TARIFF_DIR / "pge", folder)
                for name, day in ((earlier, "2030-01-01"), (later, "2031-01-01")):
                    path = folder / f"{name}.toml"
                    path.write_text(re.sub(r"(?m)^review_by = .*$", f"review_by = {day}", path.read_text()))
                tariff = billing.Tariff(billing.Household(), directory=Path(tmp))
                self.assertEqual(tariff.review_by, date(2030, 1, 1))

    def test_rates_as_of_is_the_start_of_the_prices_in_effect(self):
        self.assertEqual(self.tariff.rates_as_of(date(2026, 12, 31)), date(2026, 3, 1))
        self.assertEqual(self.tariff.rates_as_of(date(2027, 1, 1)), date(2027, 1, 1))
        self.assertEqual(self.tariff.rates_as_of(date(2025, 12, 31)), date(2026, 1, 1))

    def test_nsc_rate_lookup(self):
        self.assertEqual(self.tariff.nsc_rate("2026-12"), 0.02804)
        latest = self.tariff.program["nsc"]["rates"][-1]
        year, month = (int(part) for part in latest["true_up_month"].split("-"))
        unposted = add_months(date(year, month, 1), 1).strftime("%Y-%m")
        self.assertEqual(self.tariff.nsc_rate(unposted), latest["rate"])

    def test_the_nsc_months_have_no_hole_so_the_last_is_the_latest(self):
        months = [entry["true_up_month"] for entry in self.tariff.program["nsc"]["rates"]]
        first = date.fromisoformat(f"{months[0]}-01")
        self.assertEqual(months, [f"{add_months(first, i):%Y-%m}" for i in range(len(months))])

    def test_price_now(self):
        def at(hour):
            return billing.price_now(self.tariff, LA, local_ts(2026, 11, 27, hour, 30))

        self.assertEqual(at(15)["period"], "off_peak")
        self.assertEqual(at(15)["until"], local_ts(2026, 11, 27, 16))
        self.assertEqual(at(17)["period"], "peak")
        self.assertEqual(at(17)["until"], local_ts(2026, 11, 27, 21))
        self.assertEqual(at(21)["until"], local_ts(2026, 11, 28, 16))
        self.assertEqual(at(22)["until"], local_ts(2026, 11, 28, 16))

    def test_the_price_holds_until_4_pm_across_the_clock_change(self):
        for now in (local_ts(2026, 10, 31, 22), local_ts(2026, 11, 1, 0, 30) + 2 * 3600):
            price = billing.price_now(self.tariff, LA, now)
            self.assertEqual((price["period"], price["until"]), ("off_peak", local_ts(2026, 11, 1, 16)))

    def test_periods_today_follow_the_peak_hours(self):
        self.assertEqual(
            billing.periods_today(self.tariff),
            [
                {"start": "00:00", "end": "16:00", "period": "off_peak", "label": "Off-peak"},
                {"start": "16:00", "end": "21:00", "period": "peak", "label": "Peak"},
                {"start": "21:00", "end": "24:00", "period": "off_peak", "label": "Off-peak"},
            ],
        )


class HouseholdConfigTests(unittest.TestCase):
    def test_unmodelled_discounts_and_suppliers_are_warned_about(self):
        for config in ({"income_tier": 1}, {"medical_baseline": True}, {"provider": "MCE"}):
            with self.subTest(config=config), self.assertLogs("solar_monitor.billing", "WARNING"):
                household = billing.Household.from_config(
                    {**config, "baseline_territory": "T", "heat_source": "B"}
                )
                self.assertEqual(len(household.caveats), 1)
        self.assertEqual(billing.Household(baseline_territory="T", heat_source="B").caveats, [])
        self.assertIn("baseline territory", billing.Household(heat_source="B").caveats[0])


class BaselineTests(unittest.TestCase):
    """Statement-style figures (made up, not from any real bill) worked through by hand."""

    def setUp(self):
        self.tariff = billing.Tariff(billing.Household(baseline_territory="T", heat_source="B"))

    def test_baseline_credit_follows_the_bill_rule_in_both_directions(self):
        """September: 3 summer days x 6.5 = 19.5 kWh allowance, net -11 kWh: a $0.90 charge.

        October: 24 winter days x 7.5 = 180 kWh allowance, net +3 kWh: a $0.24 credit.
        """
        september = [
            hour_at(date(2026, 9, 28), 12, exported=15.0),
            hour_at(date(2026, 9, 29), 18, imported=4.0),
            hour_at(date(2026, 9, 30), 18),
        ]
        october = [hour_at(date(2026, 10, day), 18, imported=0.125) for day in range(1, 25)]
        billing.apply_baseline(self.tariff, LA, september + october)
        self.assertAlmostEqual(sum(h.baseline for h in september), -0.08140 * 11.0)
        self.assertAlmostEqual(sum(h.baseline for h in september), -0.90, places=2)
        self.assertAlmostEqual(sum(h.baseline for h in october), 0.08140 * 3.0)
        self.assertAlmostEqual(sum(h.baseline for h in october), 0.24, places=2)

    def test_net_usage_above_the_allowance_earns_credit_only_up_to_it(self):
        hours = [hour_at(LEDGER_DAY, 18, imported=10.0)]
        billing.apply_baseline(self.tariff, LA, hours)
        self.assertAlmostEqual(hours[0].baseline, 0.08140 * 7.5)

    def test_net_export_beyond_the_allowance_is_charged_only_up_to_it(self):
        hours = [hour_at(LEDGER_DAY, 12, exported=10.0)]
        billing.apply_baseline(self.tariff, LA, hours)
        self.assertAlmostEqual(hours[0].baseline, -0.08140 * 7.5)


class LedgerTests(DatabaseTestCase):
    """One day (Nov 10, 2026, winter): 10 kWh exported (of 12 made) at noon, 2 kWh imported at 6 PM.

    The day nets -8 kWh against a one-day winter allowance of 7.5 kWh (territory T, code B), so
    ``LEDGER_BASELINE`` is the baseline credit on -7.5 kWh: a charge.
    """

    DAY = LEDGER_DAY

    def setUp(self):
        super().setUp()
        write_meter_days(self.conn)
        self.household = billing.Household(true_up_month="2027-01", baseline_territory="T", heat_source="B")
        self.end_of_day = midnight(self.DAY, LA) + 86400 - 60

    def nsc_rate(self, month):
        return billing.Tariff(self.household).nsc_rate(month)

    def seed(self, **values):
        self.household.seed = {
            "period_end": date(2026, 11, 9),
            "ytd_nem_before_taxes": -150.0,
            "ytd_nbc": 40.0,
            "ytd_net_kwh": -800.0,
            **values,
        }

    def test_hourly_energy_from_meter_counters(self):
        tariff = billing.Tariff(self.household)
        hours = {
            datetime.fromtimestamp(h.start, LA).hour: h
            for h in billing.hours(self.conn, tariff, LA, self.DAY, self.DAY)
        }
        self.assertAlmostEqual(hours[12].exported, 10.0, places=6)
        self.assertAlmostEqual(hours[12].solar, 12.0, places=6)
        self.assertAlmostEqual(hours[18].imported, 2.0, places=6)

    def test_saved_today_values_each_hours_solar_at_its_price(self):
        money = billing.money(self.conn, self.household, LA, self.end_of_day)
        self.assertAlmostEqual(money["saved_today"], 4.29)
        self.assertAlmostEqual(money["saved_today"], round(LEDGER_SAVED, 2))
        self.assertAlmostEqual(money["bought_today"], round(2.0 * WINTER_PEAK, 2))
        self.assertAlmostEqual(money["earned_today"], round(10.0 * (WINTER_OFF_PEAK - NBC), 2))
        self.assertAlmostEqual(money["net_cost_today"], round(LEDGER_NET_COST, 2))
        self.assertLessEqual(money["earned_today"], money["saved_today"])

    def test_today_without_readings_is_unknown_not_zero(self):
        later = midnight(self.DAY + timedelta(days=2), LA) + 11 * 3600
        money = billing.money(self.conn, self.household, LA, later)
        for key in ("saved_today", "earned_today", "bought_today", "net_cost_today"):
            self.assertIsNone(money[key], key)
        self.assertAlmostEqual(money["fixed_today"], 0.79)
        self.assertEqual(money["price_now"]["period"], "off_peak")

    def test_fixed_daily_charge_is_the_base_services_charge(self):
        money = billing.money(self.conn, self.household, LA, self.end_of_day)
        self.assertAlmostEqual(money["fixed_today"], 0.79)
        self.household.utility_users_tax_pct = 10.0
        self.assertAlmostEqual(
            billing.money(self.conn, self.household, LA, self.end_of_day)["fixed_today"], 0.87
        )
        self.household.income_tier = 1
        tariff = billing.Tariff(self.household)
        self.assertAlmostEqual(tariff.fixed_per_day(self.DAY), 0.19713 * 1.1)
        self.assertEqual(tariff.fixed_per_day(date(2026, 2, 1)), 0.0)

    def test_no_true_up_without_a_seed_from_the_bill(self):
        self.assertIsNone(billing.money(self.conn, self.household, LA, self.end_of_day)["true_up"])

    def test_true_up_if_settled_today(self):
        self.seed()
        result = billing.money(self.conn, self.household, LA, self.end_of_day)["true_up"]
        ytd_nem = -150.0 + LEDGER_NET_COST - LEDGER_BASELINE
        ytd_nbc = 40.0 + 2.0 * NBC
        due = ytd_nbc + SURCHARGE * 2.0
        surplus = 808.0 * self.nsc_rate("2027-01")
        self.assertAlmostEqual(result["balance"], round(ytd_nem, 2))
        self.assertAlmostEqual(result["balance"], -152.15)
        self.assertAlmostEqual(result["credit_may_expire"], round(ytd_nbc - ytd_nem, 2))
        self.assertAlmostEqual(result["estimated_due"], round(due - surplus, 2))
        self.assertEqual(result["nsc_paid_out"], 0.0)
        self.assertEqual(result["month"], "January 2027")
        self.assertFalse(result["partial"])
        self.assertEqual(result["logger_from"], midnight(self.DAY, LA))
        self.assertEqual(result["since"], midnight(self.DAY, LA))

    def test_true_up_due_adds_city_tax_and_the_state_surcharge(self):
        self.seed()
        self.household.utility_users_tax_pct = 10.0
        result = billing.money(self.conn, self.household, LA, self.end_of_day)["true_up"]
        due = (40.0 + 2.0 * NBC) * 1.1 + SURCHARGE * 2.0
        self.assertAlmostEqual(result["estimated_due"], round(due - 808.0 * self.nsc_rate("2027-01"), 2))

    def test_only_the_surplus_left_after_the_fees_is_paid_out(self):
        self.seed(ytd_nbc=5.0)
        result = billing.money(self.conn, self.household, LA, self.end_of_day)["true_up"]
        due = 5.0 + 2.0 * NBC + SURCHARGE * 2.0
        surplus = 808.0 * self.nsc_rate("2027-01")
        self.assertAlmostEqual(result["nsc_paid_out"], round(surplus - due, 2))
        self.assertEqual(result["estimated_due"], 0.0)

    def test_the_surplus_is_paid_to_bundled_customers_only(self):
        self.seed()
        self.household.provider = "mce"
        result = billing.money(self.conn, self.household, LA, self.end_of_day)["true_up"]
        self.assertAlmostEqual(result["estimated_due"], round(40.0 + 2.0 * NBC + SURCHARGE * 2.0, 2))

    def test_a_true_up_month_of_another_year_is_the_next_one(self):
        self.seed()
        expected = billing.money(self.conn, self.household, LA, self.end_of_day)["true_up"]
        for month in ("2020-01", "2028-01"):
            self.household.true_up_month = month
            result = billing.money(self.conn, self.household, LA, self.end_of_day)["true_up"]
            self.assertEqual(result, expected, month)

    def test_a_seed_from_the_previous_solar_year_is_ignored_after_the_true_up(self):
        self.seed(period_end=date(2026, 10, 20), ytd_mdc=10.0)
        self.household.true_up_month = "2026-10"
        result = billing.money(self.conn, self.household, LA, self.end_of_day)["true_up"]
        self.assertEqual(result["month"], "October 2027")
        self.assertAlmostEqual(result["balance"], round(LEDGER_NET_COST - LEDGER_BASELINE, 2))
        self.assertAlmostEqual(result["balance"], -2.15)
        paid_out = 8.0 * self.nsc_rate("2027-10") - 2.0 * NBC - SURCHARGE * 2.0
        self.assertAlmostEqual(result["nsc_paid_out"], round(paid_out, 2))
        self.assertEqual(result["estimated_due"], 0.0)
        self.assertTrue(result["partial"])
        self.assertEqual(result["logger_from"], midnight(date(2026, 11, 1), LA))
        self.assertEqual(result["since"], midnight(self.DAY, LA))

    def test_a_minimum_delivery_total_typed_as_the_credit_the_bill_prints_counts_the_same(self):
        self.seed(ytd_mdc=11.29)
        expected = billing.money(self.conn, self.household, LA, self.end_of_day)["true_up"]
        self.seed(ytd_mdc=-11.29)
        result = billing.money(self.conn, self.household, LA, self.end_of_day)["true_up"]
        self.assertEqual(result, expected)

    def test_the_note_names_the_start_of_the_prices_in_effect(self):
        note = billing.money(self.conn, self.household, LA, self.end_of_day)["note"]
        self.assertEqual(note, "Estimated with PG&E E-TOU-C (NEM 2.0) prices since March 1, 2026.")

    def test_bucket_money_totals_are_unknown_without_priced_hours(self):
        buckets = make_buckets("week", date(2026, 9, 15), LA)
        per_bucket, totals = billing.bucket_money(self.conn, self.household, LA, buckets)
        self.assertEqual(per_bucket, [None] * 7)
        self.assertEqual(totals, dict.fromkeys(billing.HISTORY_TOTAL_KEYS))
        per_bucket, totals = billing.bucket_money(
            self.conn, self.household, LA, make_buckets("day", self.DAY, LA)
        )
        self.assertEqual(list(totals), list(billing.HISTORY_TOTAL_KEYS))
        self.assertAlmostEqual(totals["fixed"], 0.79)
        self.assertGreater(per_bucket[12]["solar_credit"], 0)

    def test_no_money_without_a_grid_meter(self):
        self.conn.execute("DELETE FROM meter_readings WHERE role = 'consumption'")
        self.assertIsNone(billing.money(self.conn, self.household, LA, self.end_of_day))

    def test_stale_rates_are_shown_after_review_date(self):
        review_by = billing.Tariff(self.household).review_by
        on_time = billing.money(self.conn, self.household, LA, midnight(review_by, LA) + 12 * 3600)
        self.assertEqual(on_time["caveats"], [])
        later = billing.money(
            self.conn, self.household, LA, midnight(review_by + timedelta(days=1), LA) + 12 * 3600
        )
        self.assertEqual(len(later["caveats"]), 1)
        self.assertIn("out of date", later["caveats"][0])

    def test_household_caveats_reach_the_money_card(self):
        self.household.income_tier = 1
        money = billing.money(self.conn, self.household, LA, self.end_of_day)
        self.assertEqual(money["caveats"], self.household.caveats)


class ViewConsistencyTests(DatabaseTestCase):
    """Nov 10-12, 2026 with different exports each day, so a per-window baseline clamp would show."""

    DAYS = [(12.0, 10.0), (6.0, 3.0), (9.0, 7.0)]

    def setUp(self):
        super().setUp()
        write_meter_days(self.conn, LEDGER_DAY, self.DAYS)
        self.household = billing.Household(baseline_territory="T", heat_source="B")

    def money(self, range_kind, day=LEDGER_DAY):
        return billing.bucket_money(self.conn, self.household, LA, make_buckets(range_kind, day, LA))

    def test_day_buckets_add_up_to_the_week_total(self):
        week_buckets, week_totals = self.money("week")
        week_days = make_buckets("week", LEDGER_DAY, LA)
        day_totals = []
        for offset, (made, sent) in enumerate(self.DAYS):
            day = LEDGER_DAY + timedelta(days=offset)
            _, totals = self.money("day", day)
            day_totals.append(totals)
            saved = made * WINTER_OFF_PEAK - NBC * sent
            self.assertAlmostEqual(totals["savings"], round(saved, 2))
            in_week = week_buckets[next(i for i, b in enumerate(week_days) if b.start == midnight(day, LA))]
            for key in billing.BUCKET_DOLLAR_KEYS:
                self.assertEqual(in_week[key], totals[key], key)
        for key in billing.BUCKET_DOLLAR_KEYS:
            self.assertAlmostEqual(sum(t[key] for t in day_totals), week_totals[key], delta=0.015)

    def test_month_buckets_are_its_weeks_and_add_up_to_its_total(self):
        """Friday, Nov 6 to Monday, Nov 9."""
        self.conn.execute("DELETE FROM meter_readings")
        write_meter_days(self.conn, date(2026, 11, 6), [(12.0, 10.0), (6.0, 3.0), (9.0, 7.0), (3.0, 1.0)])
        month_buckets, month_totals = self.money("month")
        self.assertEqual(month_buckets[2:], [None] * 3)
        for bucket, day in zip(month_buckets, (date(2026, 11, 6), date(2026, 11, 9)), strict=False):
            _, week_totals = self.money("week", day)
            for key in billing.BUCKET_DOLLAR_KEYS:
                self.assertEqual(bucket[key], week_totals[key], key)
        for key in ("bought", "solar_credit", "net_cost"):
            self.assertAlmostEqual(sum(b[key] for b in month_buckets[:2]), month_totals[key], delta=0.015)

    def test_whole_month_saved_and_without_solar_include_the_baseline_correction(self):
        """Home use L = made - sent + 2 per day: 4 + 5 + 4 = 13 kWh, under the 22.5 kWh allowance.

        Net N = 6 - 20 = -14 kWh, so the actual credit is c * -14 (a charge).
        """
        _, month = self.money("month")
        _, year = self.money("year")
        without_solar = (2.0 + 3.0 + 2.0) * WINTER_OFF_PEAK + 6.0 * WINTER_PEAK - BASELINE_CREDIT * 13.0
        net_cost = 6.0 * WINTER_PEAK - 20.0 * (WINTER_OFF_PEAK - NBC)
        dbase = BASELINE_CREDIT * (13.0 - -14.0)
        saved = 27.0 * WINTER_OFF_PEAK - NBC * 20.0 - dbase
        self.assertAlmostEqual(month["without_solar"], round(without_solar, 2))
        self.assertAlmostEqual(month["without_solar"], 3.90)
        self.assertAlmostEqual(month["net_cost"], round(net_cost, 2))
        self.assertAlmostEqual(month["savings"], round(saved, 2))
        self.assertAlmostEqual(month["savings"], 7.48)
        self.assertAlmostEqual(
            month["savings"],
            month["without_solar"] - (month["net_cost"] - month["baseline_credit"]),
            delta=0.015,
        )
        self.assertEqual(year, month)
        _, week = self.money("week")
        self.assertAlmostEqual(week["savings"], round(27.0 * WINTER_OFF_PEAK - NBC * 20.0, 2))

    def test_baseline_credit_appears_only_in_whole_month_totals(self):
        """Nov: 3 days x 7.5 kWh allowance; net (2 - 10) + (2 - 3) + (2 - 7) = -14 kWh."""
        _, month = self.money("month")
        _, year = self.money("year")
        _, week = self.money("week")
        _, day = self.money("day")
        self.assertAlmostEqual(month["baseline_credit"], round(-0.08140 * 14.0, 2))
        self.assertEqual(year["baseline_credit"], month["baseline_credit"])
        self.assertIsNone(week["baseline_credit"])
        self.assertIsNone(day["baseline_credit"])
        self.assertAlmostEqual(
            month["total_cost"], round(month["net_cost"] - month["baseline_credit"] + month["fixed"], 2)
        )
        self.assertAlmostEqual(day["total_cost"], round(day["net_cost"] + day["fixed"], 2))


class OutageTests(DatabaseTestCase):
    def test_energy_from_an_outage_is_priced_at_the_hours_it_flowed(self):
        """Exporting 2.5 kWh/h on Jul 15, 2026 while the logger is away from 10:00 to 16:05."""
        day = date(2026, 7, 15)
        times = [local_ts(2026, 7, 15, 8) + step * 300 for step in range(25)]
        times += [local_ts(2026, 7, 15, 16, 5) + step * 300 for step in range(12)]
        start = times[0]
        for ts in times:
            exported = 2.5 * (ts - start) / 3600
            for sn, role, values in (
                ("Mp", "production", (None, None, 1000.0 + exported)),
                ("Mc", "consumption", (500.0, 300.0 + exported, None)),
            ):
                self.conn.execute(
                    "INSERT INTO meter_readings (sn, msmt, role, p_kw, pos_kwh, neg_kwh, net_kwh)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (sn, ts, role, 0.0, *values),
                )
        self.conn.commit()
        tariff = billing.Tariff(billing.Household())
        priced = billing.hours(self.conn, tariff, LA, day, day)
        hours = {datetime.fromtimestamp(h.start, LA).hour: h for h in priced}
        for hour in range(10, 16):
            self.assertAlmostEqual(hours[hour].exported, 2.5, places=6)
            self.assertTrue(hours[hour].estimated)
        self.assertAlmostEqual(hours[16].exported, 2.5, places=6)
        self.assertFalse(hours[9].estimated)
        per_bucket, _ = billing.bucket_money(self.conn, billing.Household(), LA, make_buckets("day", day, LA))
        flagged = [hour for hour, dollars in enumerate(per_bucket) if dollars and dollars["money_estimated"]]
        self.assertEqual(flagged, list(range(10, 17)))
        self.assertFalse(per_bucket[9]["money_estimated"])


class NegativeZeroTests(DatabaseTestCase):
    def test_an_amount_under_half_a_cent_is_never_a_negative_zero(self):
        """The page would print -0.0 as "-$0.00"."""
        write_meter_days(self.conn, LEDGER_DAY, [(0.005, 0.005)])
        self.conn.execute("DELETE FROM meter_readings WHERE msmt > ?", (local_ts(2026, 11, 10, 13),))
        household = billing.Household(
            true_up_month="2027-01", seed={"period_end": date(2026, 11, 9), "ytd_nem_before_taxes": 0.0}
        )
        for kind in ("day", "month"):
            buckets = make_buckets(kind, LEDGER_DAY, LA)
            per_bucket, totals = billing.bucket_money(self.conn, household, LA, buckets)
            for dollars in (totals, *filter(None, per_bucket)):
                self.assertNotIn("-0.0", [str(value) for value in dollars.values()], (kind, dollars))
        money = billing.money(self.conn, household, LA, local_ts(2026, 11, 10, 13))
        self.assertEqual((str(money["net_cost_today"]), str(money["true_up"]["balance"])), ("0.0", "0.0"))


class MoneyScaleTests(unittest.TestCase):
    def bucket(self, without_solar, net_cost):
        return {"without_solar": without_solar, "net_cost": net_cost}

    def test_axis_fits_the_periods_dollars_with_headroom(self):
        scale = billing.money_scale([self.bucket(4.0, -2.0), None, self.bucket(10.0, 3.0)])
        self.assertEqual(scale, {"max_usd": 11.0, "min_usd": -2.2})

    def test_no_credit_keeps_the_bottom_at_zero(self):
        self.assertEqual(billing.money_scale([self.bucket(5.0, 1.0)]), {"max_usd": 5.5, "min_usd": 0.0})

    def test_no_axis_without_dollars(self):
        self.assertIsNone(billing.money_scale([None, None]))
        self.assertIsNone(billing.money_scale([]))


class SeededStatementTests(DatabaseTestCase):
    def test_true_up_from_a_seeded_statement(self):
        ts = local_ts(2026, 10, 25, 12)
        self.conn.execute(
            "INSERT INTO meter_readings (sn, msmt, role, pos_kwh, neg_kwh)"
            " VALUES ('Mc', ?, 'consumption', 1, 1)",
            (ts,),
        )
        self.conn.commit()
        household = billing.Household(
            true_up_month="2026-10",
            baseline_territory="T",
            heat_source="B",
            seed={
                "period_end": date(2026, 10, 24),
                "ytd_nem_before_taxes": -300.00,
                "ytd_nbc": 40.00,
                "ytd_mdc": 10.00,
                "ytd_net_kwh": -1000.0,
            },
        )
        result = billing.money(self.conn, household, LA, ts)["true_up"]
        self.assertEqual(result["balance"], -300.00)
        self.assertEqual(result["credit_may_expire"], 40.00 + 300.00)
        self.assertEqual(result["estimated_due"], round(40.00 - 10.00 - 1000.0 * 0.02740, 2))


if __name__ == "__main__":
    unittest.main()

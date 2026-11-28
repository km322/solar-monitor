"""PG&E NEM 2.0 money estimates, checked against hand calculations from docs/pge-billing-spec.md."""

import unittest
from datetime import date, datetime, timedelta

from solar_monitor import billing
from solar_monitor.energy import add_months, make_buckets, midnight
from tests.helpers import LA, LEDGER_DAY, DatabaseTestCase, local_ts, write_ledger_day


class HourMathTests(unittest.TestCase):
    def test_savings_credit_and_charge_for_a_net_export_hour(self):
        hour = billing.Hour(
            0, "off_peak", rate=0.4, nbc=0.0123, solar=2.0, imported=0.5, exported=1.5, estimated=False
        )
        self.assertAlmostEqual(hour.savings, 2.0 * 0.4 - 0.0123 * 1.0)
        self.assertAlmostEqual(hour.solar_credit, 1.0 * (0.4 - 0.0123))
        self.assertAlmostEqual(hour.bought, 0.0)
        self.assertAlmostEqual(hour.nem_charge, -(0.4 - 0.0123))
        self.assertAlmostEqual(hour.home, 1.0)
        self.assertAlmostEqual(hour.without_solar, 1.0 * 0.4)
        self.assertAlmostEqual(hour.net_cost, hour.nem_charge)
        self.assertAlmostEqual(hour.savings, hour.without_solar - hour.net_cost)

    def test_net_import_hour_pays_full_rate(self):
        hour = billing.Hour(
            0, "peak", rate=0.5224, nbc=0.0123, solar=0.5, imported=2.0, exported=0.0, estimated=False
        )
        self.assertAlmostEqual(hour.bought, 2.0 * 0.5224)
        self.assertAlmostEqual(hour.nem_charge, 2.0 * 0.5224)
        self.assertAlmostEqual(hour.savings, 0.5 * 0.5224)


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
        self.assertIsNone(self.rate(2025, 12, 31, 12))

    def test_nbc_epochs(self):
        self.assertEqual(self.tariff.nbc(date(2026, 2, 1)), 0.03445)
        self.assertEqual(self.tariff.nbc(date(2026, 3, 1)), 0.01230)

    def test_baseline_allowance(self):
        self.assertEqual(self.tariff.baseline_daily_kwh(date(2026, 7, 1)), 6.5)
        self.assertEqual(self.tariff.baseline_daily_kwh(date(2026, 11, 1)), 7.5)

    def test_nsc_rate_lookup(self):
        self.assertEqual(self.tariff.nsc_rate("2026-12"), (0.02804, False))
        latest = self.tariff.program["nsc"]["rates"][-1]
        year, month = (int(part) for part in latest["true_up_month"].split("-"))
        unposted = add_months(date(year, month, 1), 1).strftime("%Y-%m")
        self.assertEqual(self.tariff.nsc_rate(unposted), (latest["rate"], True))

    def test_price_now(self):
        def at(hour):
            return billing.price_now(self.tariff, LA, local_ts(2026, 11, 27, hour, 30))

        self.assertEqual(at(15)["period"], "off_peak")
        self.assertEqual(at(15)["until"], local_ts(2026, 11, 27, 16))
        self.assertEqual(at(17)["period"], "peak")
        self.assertEqual(at(17)["until"], local_ts(2026, 11, 27, 21))
        self.assertEqual(at(22)["until"], local_ts(2026, 11, 28, 16))

    def test_periods_today_follow_the_peak_hours(self):
        self.assertEqual(
            billing.periods_today(self.tariff),
            [
                {"start": "00:00", "end": "16:00", "period": "off_peak", "label": "Off-peak"},
                {"start": "16:00", "end": "21:00", "period": "peak", "label": "Peak"},
                {"start": "21:00", "end": "24:00", "period": "off_peak", "label": "Off-peak"},
            ],
        )


class LedgerTests(DatabaseTestCase):
    """One day (Nov 10, 2026, winter): 10 kWh exported at noon, 2 kWh imported at 6 PM."""

    DAY = LEDGER_DAY

    def setUp(self):
        super().setUp()
        write_ledger_day(self.conn)
        self.household = billing.Household(true_up_month="2027-01", baseline_territory="T", heat_source="B")
        self.end_of_day = midnight(self.DAY, LA) + 86400 - 60

    def test_hourly_energy_from_meter_counters(self):
        tariff = billing.Tariff(self.household)
        hours = {
            datetime.fromtimestamp(h.start, LA).hour: h
            for h in billing.hours(self.conn, tariff, LA, self.DAY, self.DAY)
        }
        self.assertAlmostEqual(hours[12].exported, 10.0, places=6)
        self.assertAlmostEqual(hours[12].solar, 12.0, places=6)
        self.assertAlmostEqual(hours[18].imported, 2.0, places=6)
        self.assertEqual(hours[18].period, "peak")

    def test_saved_today(self):
        money = billing.money(self.conn, self.household, LA, self.end_of_day)
        credit, allowance = 0.08140, 7.5
        bought = 2.0 * 0.39757
        earned = 10.0 * (0.36757 - 0.01230)
        net_baseline = credit * max(-allowance, min(-8.0, allowance))
        net_cost = bought - earned - net_baseline
        home_baseline = credit * 4.0
        without_solar = 2.0 * 0.36757 + 2.0 * 0.39757 - home_baseline
        self.assertAlmostEqual(money["bought_today"], round(bought, 2))
        self.assertAlmostEqual(money["earned_today"], round(earned, 2))
        self.assertAlmostEqual(money["baseline_credit_today"], round(net_baseline, 2))
        self.assertAlmostEqual(money["net_cost_today"], round(net_cost, 2))
        self.assertAlmostEqual(money["without_solar_today"], round(without_solar, 2))
        self.assertAlmostEqual(money["saved_today"], without_solar - net_cost, delta=0.005)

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

    def test_money_scale_is_fixed_from_the_energy_scale(self):
        scale = billing.money_scale(self.household, 30.0, -10.0, self.DAY)
        self.assertEqual(scale, {"max_usd": round(30.0 * 0.52240, 2), "min_usd": round(-15.0 * 0.52240, 2)})
        big_export = billing.money_scale(self.household, 30.0, -25.0, self.DAY)
        self.assertEqual(big_export["min_usd"], round(-25.0 * 0.52240, 2))
        self.assertIsNone(billing.money_scale(self.household, None, None, self.DAY))

    def test_true_up_if_settled_today(self):
        result = billing.money(self.conn, self.household, LA, self.end_of_day)["true_up"]
        energy = 2.0 * 0.39757 - 10.0 * (0.36757 - 0.01230)
        baseline = -0.08140 * max(-7.5, min(-8.0, 7.5))
        ytd_nem = energy + baseline
        ytd_nbc = 2.0 * 0.01230
        self.assertAlmostEqual(result["balance"], round(ytd_nem, 2))
        self.assertAlmostEqual(result["credit_may_expire"], round(ytd_nbc - ytd_nem, 2))
        nsc_rate, nsc_estimated = billing.Tariff(self.household).nsc_rate("2027-01")
        self.assertAlmostEqual(result["surplus_payment"], round(8.0 * nsc_rate, 2))
        self.assertEqual(result["estimated_due"], 0.0)
        self.assertEqual(result["surplus_rate_estimated"], nsc_estimated)
        self.assertEqual(result["month"], "January 2027")
        self.assertTrue(result["partial"])

    def test_seed_from_the_bill_covers_earlier_months(self):
        self.household.seed = {
            "period_end": date(2026, 11, 9),
            "ytd_nem_before_taxes": -150.0,
            "ytd_nbc": 40.0,
        }
        result = billing.money(self.conn, self.household, LA, self.end_of_day)["true_up"]
        self.assertLess(result["balance"], -150.0)
        self.assertFalse(result["partial"])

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

    def test_stale_rates_are_flagged_after_review_date(self):
        review_by = billing.Tariff(self.household).review_by
        on_time = billing.money(self.conn, self.household, LA, midnight(review_by, LA) + 12 * 3600)
        self.assertFalse(on_time["rates_stale"])
        self.assertNotIn("out of date", on_time["note"])
        later = billing.money(
            self.conn, self.household, LA, midnight(review_by + timedelta(days=1), LA) + 12 * 3600
        )
        self.assertTrue(later["rates_stale"])
        self.assertIn("out of date", later["note"])


class BillFormulaTests(unittest.TestCase):
    """Statement-style figures (made up, not from any real bill) worked through by hand."""

    def test_baseline_credit_follows_the_bill_rule_in_both_directions(self):
        tariff = billing.Tariff(billing.Household(baseline_territory="T", heat_source="B"))
        september = 3 * tariff.baseline_daily_kwh(date(2026, 9, 28))
        self.assertAlmostEqual(september, 19.5)
        net_export = 4.0 - 15.0
        self.assertAlmostEqual(-0.08140 * max(-september, min(net_export, september)), 0.90, places=2)
        october = 24 * tariff.baseline_daily_kwh(date(2026, 10, 1))
        self.assertAlmostEqual(october, 180.0)
        self.assertAlmostEqual(-0.08140 * max(-october, min(3.0, october)), -0.24, places=2)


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
        self.assertEqual(result["due_before_surplus"], 40.00 - 10.00)
        self.assertEqual(result["credit_may_expire"], 40.00 + 300.00)
        self.assertEqual(result["surplus_payment"], round(1000.0 * 0.02740, 2))
        self.assertFalse(result["surplus_rate_estimated"])


if __name__ == "__main__":
    unittest.main()

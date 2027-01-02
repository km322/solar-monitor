"""Reading the plan details from a PG&E bill. The bills here are made up, with the labels of a real one."""

import tracemalloc
import unittest
from unittest import mock

from solar_monitor import config, pdf
from solar_monitor.bill import read_bill
from solar_monitor.config import BILLING_FIELDS, SEED_FIELDS, billing_from_env
from solar_monitor.pdf import page_texts
from tests.helpers import BILL_PAGES, make_pdf

FOUND = {
    "BILLING_UTILITY": "pge",
    "BILLING_SCHEDULE": "E-TOU-C",
    "BILLING_PROGRAM": "NEM2",
    "BILLING_PROVIDER": "PG&E",
    "BILLING_TRUE_UP_MONTH": "04/2027",
    "BILLING_BASELINE_TERRITORY": "T",
    "BILLING_HEAT_SOURCE": "H",
    "BILLING_INCOME_TIER": "3",
    "BILLING_SEED_PERIOD_END": "06/12/2026",
    "BILLING_SEED_YTD_NEM_BEFORE_TAXES": "-1234.50",
    "BILLING_SEED_YTD_NBC": "8.25",
    "BILLING_SEED_YTD_MDC": "3.75",
    "BILLING_SEED_YTD_NET_KWH": "-1500",
}


def read(*changes: tuple[str, str]) -> dict[str, str]:
    """What is read from the made-up bill after replacing each first text with the second one."""
    pages = BILL_PAGES
    for old, new in changes:
        if not any(old in page for page in pages):
            raise AssertionError(f"{old!r} is not on the bill")
        pages = [page.replace(old, new) for page in pages]
    return read_bill(make_pdf(*pages))


class BillTests(unittest.TestCase):
    def found(self, *changes: tuple[str, str]) -> dict[str, str]:
        """What ``changes`` make different from ``FOUND``, with None for a setting that is no longer found."""
        found = read(*changes)
        return {key: found.get(key) for key in FOUND | found if found.get(key) != FOUND.get(key)}

    def refusal(self, *changes: tuple[str, str]) -> str:
        with self.assertRaises(ValueError) as caught:
            read(*changes)
        return str(caught.exception)

    def test_a_bill_has_everything_but_the_discounts_and_taxes_it_does_not_print(self):
        self.assertEqual(read(), FOUND)
        absent = (BILLING_FIELDS.keys() | SEED_FIELDS.keys()) - FOUND.keys()
        self.assertEqual(absent, {"BILLING_MEDICAL_BASELINE", "BILLING_UTILITY_USERS_TAX_PCT"})
        plan = billing_from_env(FOUND)
        self.assertEqual(
            (plan["schedule"], plan["program"], plan["provider"]), ("e-tou-c", "nem2", "bundled")
        )
        self.assertEqual(plan["seed"]["ytd_nem_before_taxes"], -1234.5)

    def test_discounts_a_city_tax_and_a_community_power_provider(self):
        self.assertEqual(self.found(("$0.79343", "$0.19713")), {"BILLING_INCOME_TIER": "1"})
        self.assertEqual(self.found(("$0.79343", "$0.39688")), {"BILLING_INCOME_TIER": "2"})
        self.assertEqual(
            self.found(("Programs: Net", "Programs: Medical Baseline Net")),
            {"BILLING_MEDICAL_BASELINE": "true"},
        )
        self.assertEqual(
            self.found(("Serial H", "Utility Users' Tax (5.000%) 1.19")),
            {"BILLING_UTILITY_USERS_TAX_PCT": "5.000"},
        )
        self.assertEqual(
            self.found(
                (
                    "directly from PG&E",
                    "Details of Sunny Town Power Electric Generation Charges Rate Schedule: RES",
                )
            ),
            {"BILLING_PROVIDER": "Sunny Town Power"},
        )

    def test_what_the_bill_does_not_say_clearly_is_not_found(self):
        self.assertEqual(self.found(("$0.79343", "$0.11111")), {"BILLING_INCOME_TIER": None})
        self.assertEqual(self.found(("(NEM2)", "(NEM)")), {"BILLING_PROGRAM": None})
        self.assertEqual(
            self.found(("Serial H", "Baseline Territory X Heat Source B - Not Electric")),
            {"BILLING_BASELINE_TERRITORY": None, "BILLING_HEAT_SOURCE": None},
        )

    def test_the_year_to_date_numbers_come_together_or_not_at_all(self):
        self.assertEqual(self.found(("TOTAL 300", "SUM 300")), dict.fromkeys(SEED_FIELDS))

    def test_a_bill_without_minimum_charges_had_none_this_year(self):
        line = "Total Electric Minimum Delivery Charges -3.75"
        self.assertEqual(self.found((line, "")), {"BILLING_SEED_YTD_MDC": "0"})
        unclear = line.replace("Charges", "Charges up to March 1, 2026")
        self.assertEqual(self.found((line, unclear)), dict.fromkeys(SEED_FIELDS))

    def test_the_net_metering_can_come_after_other_programs(self):
        others = "California Alternate Rates for Energy (CARE) Discount . Medical Baseline Allowance . Net"
        for change in (("Programs: Net", f"Programs: {others}"), ("(NEM2)", "(NEM2) Medical Baseline")):
            with self.subTest(change[1]):
                self.assertEqual(self.found(change), {"BILLING_MEDICAL_BASELINE": "true"})

    def test_a_bill_that_the_estimates_do_not_work_with_is_refused(self):
        for change, reason in (
            (("Time-of-Use (Peak Pricing 4", "EV2A (4"), "the rate schedule EV2A,"),
            (("4 - 9 p.m. Every Day", "5 - 8 p.m. Weekdays"), "(Peak Pricing 5 - 8 p.m. Weekdays), which"),
            (("Net Energy Metering (NEM2)", "Solar Billing Plan"), "not for Net Energy Metering"),
            (("www.pge.com", "www.example.com"), "not a PG&E bill"),
        ):
            with self.subTest(reason):
                self.assertIn(reason, self.refusal(change))

    def test_a_label_printed_many_times_is_checked_once(self):
        with mock.patch.object(config, "_rate_files", wraps=config._rate_files) as rate_files:
            self.assertEqual(self.found(("Serial H", "Rate Schedule: X " * 1_000)), {})
        self.assertLess(rate_files.call_count, 10)

    def test_a_file_that_is_no_readable_pdf_is_refused(self):
        bill = make_pdf(*BILL_PAGES)
        for broken in (
            b"",
            b"GIF89a",
            bill[: len(bill) // 2],
            bill.replace(b"~>", b""),
            bill.replace(b"/ToUnicode 2", b"/ToUnicode 99"),
            make_pdf(""),
        ):
            with self.subTest(size=len(broken)), self.assertRaisesRegex(ValueError, "not a PG&E bill"):
                read_bill(broken)


class PdfTests(unittest.TestCase):
    def test_each_page_is_one_line_of_text(self):
        pages = ('One "line"\nand #2 (round) \\ <sharp> mirror?', "", "Two")
        self.assertEqual(
            page_texts(make_pdf(*pages)), ['One "line" and #2 (round) \\ <sharp> mirror?', "", "Two"]
        )

    def test_a_long_string_takes_little_memory(self):
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        self.assertEqual(pdf.DRAWING.findall(b"(" + b"a" * 1_000_000), [])
        self.assertLess(tracemalloc.get_traced_memory()[1], 5_000_000)

    def test_a_long_packed_stream_takes_little_memory(self):
        zeros = make_pdf("A").replace(b"stream\n", b"stream\n" + b"z" * 700_000)
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        with self.assertRaisesRegex(ValueError, "can't be read"):
            page_texts(zeros)
        self.assertLess(tracemalloc.get_traced_memory()[1], 20_000_000)

    def test_a_small_file_can_not_unpack_to_a_huge_one(self):
        small = make_pdf("A" * 10_000)
        self.assertLess(len(small), 2_000)
        with mock.patch.object(pdf, "MAX_WORK", 10_000), self.assertRaisesRegex(ValueError, "too large"):
            page_texts(small)

"""Energy-from-counters math: splitting, gaps, bad reads, resets, and local-time buckets."""

import unittest
from datetime import date, timedelta

from solar_monitor.energy import (
    Bucket,
    add_months,
    counter_deltas,
    distribute,
    end_of_day,
    local_date,
    make_buckets,
    midnight,
    shift_anchor,
    span_buckets,
    split_by_source,
)
from tests.helpers import LA, local_ts


def buckets(*bounds):
    return [Bucket(start, end, str(start)) for start, end in bounds]


class CounterDeltaTests(unittest.TestCase):
    def test_consecutive_differences(self):
        self.assertEqual(
            counter_deltas([(0, 10.0), (300, 10.5), (600, 11.5)], True), [(0, 300, 0.5), (300, 600, 1.0)]
        )

    def test_missing_values_are_skipped(self):
        self.assertEqual(counter_deltas([(0, 10.0), (300, None), (600, 11.0)], True), [(0, 600, 1.0)])

    def test_isolated_collapse_is_a_bad_read(self):
        samples = [(0, 5000.0), (300, 0.0), (600, 5000.2)]
        deltas = counter_deltas(samples, True)
        self.assertEqual(len(deltas), 1)
        self.assertAlmostEqual(deltas[0][2], 0.2)

    def test_lasting_drop_is_a_reset_with_no_energy_across_it(self):
        samples = [(0, 5000.0), (300, 0.1), (600, 0.3)]
        deltas = counter_deltas(samples, True)
        self.assertEqual([(d[0], d[1]) for d in deltas], [(300, 600)])
        self.assertAlmostEqual(deltas[0][2], 0.2)

    def test_tiny_decrease_is_jitter_counted_as_zero(self):
        self.assertEqual(counter_deltas([(0, 10.0), (300, 9.9999)], True), [(0, 300, 0.0)])

    def test_several_bad_reads_in_a_row_are_skipped(self):
        samples = [(0, 1000.0), (300, 1000.1), (600, 0.0), (900, 0.0), (1200, 1000.3), (1500, 1000.4)]
        total = sum(d[2] for d in counter_deltas(samples, True))
        self.assertAlmostEqual(total, 0.4, places=6)

    def test_bad_read_as_first_sample_is_skipped(self):
        samples = [(0, 0.0), (300, 1000.0), (600, 1000.2)]
        total = sum(d[2] for d in counter_deltas(samples, True))
        self.assertAlmostEqual(total, 0.2, places=6)

    def test_impossible_jump_is_discarded(self):
        samples = [(0, 100.0), (300, 600.0), (600, 600.1)]
        deltas = counter_deltas(samples, True, max_kw=100.0)
        self.assertEqual(len(deltas), 1)
        self.assertAlmostEqual(deltas[0][2], 0.1, places=6)

    def test_signed_counters_may_go_down(self):
        self.assertEqual(counter_deltas([(0, -100.0), (300, -101.5)], False), [(0, 300, -1.5)])


class SourceSplitTests(unittest.TestCase):
    def test_runs_break_where_the_source_changes(self):
        samples = [(0, 1.0, "livedata"), (300, 1.1, "livedata"), (600, 9.0, "meters"), (900, 1.3, "livedata")]
        self.assertEqual(split_by_source(samples), [[(0, 1.0), (300, 1.1)], [(600, 9.0)], [(900, 1.3)]])


class DistributeTests(unittest.TestCase):
    def test_interval_split_across_buckets_by_time(self):
        target = buckets((0, 3600), (3600, 7200))
        distribute([(3300, 3900, 1.0)], target, "e")
        self.assertAlmostEqual(target[0].values["e"], 0.5)
        self.assertAlmostEqual(target[1].values["e"], 0.5)
        self.assertFalse(any(b.estimated for b in target))

    def test_gap_energy_goes_to_bucket_where_data_resumes_and_is_estimated(self):
        target = buckets((0, 3600), (3600, 7200), (7200, 10800))
        distribute([(1000, 9000, 4.0)], target, "e")
        self.assertNotIn("e", target[0].values)
        self.assertNotIn("e", target[1].values)
        self.assertAlmostEqual(target[2].values["e"], 4.0)
        self.assertTrue(target[2].estimated)

    def test_gap_with_no_energy_is_not_flagged_estimated(self):
        target = buckets((0, 86400))
        distribute([(0, 40000, 0.0)], target, "e")
        self.assertFalse(target[0].estimated)
        self.assertTrue(target[0].has_data)

    def test_ten_minute_interval_is_split_not_a_gap(self):
        target = buckets((0, 3600), (3600, 7200))
        distribute([(3300, 3900, 2.0)], target, "e")
        self.assertAlmostEqual(target[0].values["e"], 1.0)
        self.assertFalse(any(b.estimated for b in target))

    def test_fifteen_minute_interval_is_a_gap(self):
        target = buckets((0, 3600), (3600, 7200))
        distribute([(3150, 4050, 2.0)], target, "e")
        self.assertNotIn("e", target[0].values)
        self.assertAlmostEqual(target[1].values["e"], 2.0)
        self.assertTrue(target[1].estimated)

    def test_total_energy_is_conserved(self):
        target = buckets(*[(h * 3600, (h + 1) * 3600) for h in range(24)])
        samples = [(t, t / 3600 * 0.7) for t in range(0, 86400 + 1, 300)]
        distribute(counter_deltas(samples, True), target, "e")
        self.assertAlmostEqual(sum(b.values.get("e", 0) for b in target), 24 * 0.7, places=6)


class BucketTests(unittest.TestCase):
    def test_normal_day_has_24_hours(self):
        self.assertEqual(len(make_buckets("day", date(2026, 6, 1), LA)), 24)

    def test_daylight_saving_days(self):
        self.assertEqual(len(make_buckets("day", date(2026, 3, 8), LA)), 23)
        self.assertEqual(len(make_buckets("day", date(2026, 11, 1), LA)), 25)

    def test_week_runs_sunday_to_saturday(self):
        week = make_buckets("week", date(2026, 11, 27), LA)
        self.assertEqual([b.label for b in week], ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"])

    def test_month_and_year(self):
        self.assertEqual(len(make_buckets("month", date(2026, 2, 14), LA)), 28)
        year = make_buckets("year", date(2026, 5, 1), LA)
        self.assertEqual([b.label for b in year][:3], ["Jan", "Feb", "Mar"])
        self.assertEqual(year[0].end, year[1].start)

    def test_lifetime_spans_first_year_to_anchor(self):
        self.assertEqual(
            [b.label for b in make_buckets("lifetime", date(2026, 1, 1), LA, 2024)], ["2024", "2025", "2026"]
        )

    def test_buckets_are_contiguous(self):
        for kind in ("day", "week", "month", "year"):
            parts = make_buckets(kind, date(2026, 11, 1), LA)
            for a, b in zip(parts, parts[1:], strict=False):
                self.assertEqual(a.end, b.start, kind)

    def test_shift_anchor(self):
        self.assertEqual(shift_anchor("month", date(2026, 1, 31), -1), date(2025, 12, 1))
        self.assertEqual(shift_anchor("month", date(2026, 12, 5), 1), date(2027, 1, 1))
        self.assertEqual(shift_anchor("week", date(2026, 11, 27), -1), date(2026, 11, 20))
        self.assertEqual(shift_anchor("year", date(2026, 7, 4), 1), date(2027, 1, 1))


class CalendarTests(unittest.TestCase):
    def test_midnight_and_end_of_day_follow_local_time(self):
        self.assertEqual(midnight(date(2026, 6, 10), LA), local_ts(2026, 6, 10))
        self.assertEqual(end_of_day(date(2026, 6, 10), LA) - midnight(date(2026, 6, 10), LA), 86400 - 1)
        self.assertEqual(end_of_day(date(2026, 3, 8), LA) - midnight(date(2026, 3, 8), LA), 23 * 3600 - 1)
        self.assertEqual(end_of_day(date(2026, 11, 1), LA) - midnight(date(2026, 11, 1), LA), 25 * 3600 - 1)

    def test_local_date(self):
        self.assertEqual(local_date(local_ts(2026, 11, 1, 23, 59), LA), date(2026, 11, 1))
        self.assertEqual(local_date(local_ts(2026, 11, 2), LA), date(2026, 11, 2))

    def test_add_months_lands_on_the_first(self):
        self.assertEqual(add_months(date(2026, 1, 31), 1), date(2026, 2, 1))
        self.assertEqual(add_months(date(2026, 12, 15), 1), date(2027, 1, 1))
        self.assertEqual(add_months(date(2027, 1, 1), -11), date(2026, 2, 1))
        self.assertEqual(add_months(date(2026, 5, 9), 0), date(2026, 5, 1))


class SpanBucketTests(unittest.TestCase):
    """``span_buckets`` must give exactly what calling ``make_buckets`` for each range in turn gives."""

    SPANS = (
        (date(2024, 2, 27), date(2024, 3, 12)),
        (date(2025, 10, 28), date(2025, 11, 4)),
        (date(2024, 12, 30), date(2026, 11, 20)),
        (date(2026, 11, 20), date(2026, 11, 20)),
    )

    def expected(self, range_kind, first, last):
        buckets = []
        if range_kind == "day":
            day = first
            while day <= last:
                buckets += make_buckets("day", day, LA)
                day += timedelta(days=1)
        elif range_kind == "month":
            month = first.replace(day=1)
            while month <= last:
                buckets += make_buckets("month", month, LA)
                month = shift_anchor("month", month, 1)
        elif range_kind == "year":
            for year in range(first.year, last.year + 1):
                buckets += make_buckets("year", date(year, 1, 1), LA)
        else:
            buckets = make_buckets("lifetime", last, LA, first.year)
        return buckets

    def test_matches_one_range_at_a_time_across_daylight_saving(self):
        for range_kind in ("day", "month", "year", "lifetime"):
            for first, last in self.SPANS:
                with self.subTest(range_kind=range_kind, first=first, last=last):
                    self.assertEqual(
                        span_buckets(range_kind, first, last, LA), self.expected(range_kind, first, last)
                    )

    def test_spans_are_contiguous_and_cover_the_days(self):
        first, last = date(2025, 10, 28), date(2026, 3, 10)
        for range_kind in ("day", "month", "year", "lifetime"):
            with self.subTest(range_kind=range_kind):
                parts = span_buckets(range_kind, first, last, LA)
                self.assertLessEqual(parts[0].start, midnight(first, LA))
                self.assertGreater(parts[-1].end, end_of_day(last, LA))
                for a, b in zip(parts, parts[1:], strict=False):
                    self.assertEqual(a.end, b.start)

    def test_day_span_has_every_hour_including_dst_changes(self):
        hours = span_buckets("day", date(2026, 3, 7), date(2026, 3, 9), LA)
        self.assertEqual(len(hours), 24 + 23 + 24)
        self.assertEqual(span_buckets("day", date(2026, 3, 9), date(2026, 3, 8), LA), [])

    def test_unknown_span(self):
        with self.assertRaises(ValueError):
            span_buckets("week", date(2026, 3, 7), date(2026, 3, 9), LA)


if __name__ == "__main__":
    unittest.main()

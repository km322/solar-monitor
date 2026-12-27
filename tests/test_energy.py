"""Energy-from-counters math: splitting, gaps, bad reads, resets, and local-time buckets."""

import itertools
import time
import unittest
from datetime import date, timedelta

from solar_monitor.energy import (
    RANGES,
    SITE_MAX_KW,
    Bucket,
    add_months,
    clean_samples,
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
            counter_deltas([(0, 10.0), (300, 10.5), (600, 11.5)], True, SITE_MAX_KW),
            [(0, 300, 0.5), (300, 600, 1.0)],
        )

    def test_missing_values_are_skipped(self):
        self.assertEqual(
            counter_deltas([(0, 10.0), (300, None), (600, 11.0)], True, SITE_MAX_KW), [(0, 600, 1.0)]
        )

    def test_two_samples_of_the_same_time_make_no_interval(self):
        self.assertEqual(
            counter_deltas([(0, 10.0), (0, 10.5), (300, 11.0)], True, SITE_MAX_KW), [(0, 300, 0.5)]
        )

    def test_isolated_collapse_is_a_bad_read(self):
        samples = [(0, 5000.0), (300, 0.0), (600, 5000.2)]
        deltas = counter_deltas(samples, True, SITE_MAX_KW)
        self.assertEqual(len(deltas), 1)
        self.assertAlmostEqual(deltas[0][2], 0.2)

    def test_lasting_drop_is_a_reset_with_no_energy_across_it(self):
        samples = [(0, 5000.0), (300, 0.1), (600, 0.3)]
        deltas = counter_deltas(samples, True, SITE_MAX_KW)
        self.assertEqual([(d[0], d[1]) for d in deltas], [(300, 600)])
        self.assertAlmostEqual(deltas[0][2], 0.2)

    def test_a_reset_counter_that_passes_its_old_value_keeps_its_energy(self):
        samples = [(0, 2.0)] + [(300 * i, 0.05 * i) for i in range(1, 60)]
        total = sum(d[2] for d in counter_deltas(samples, True, SITE_MAX_KW))
        self.assertAlmostEqual(total, 0.05 * 58, places=6)

    def test_tiny_decrease_is_jitter_counted_as_zero(self):
        self.assertEqual(counter_deltas([(0, 10.0), (300, 9.9999)], True, SITE_MAX_KW), [(0, 300, 0.0)])

    def test_several_bad_reads_in_a_row_are_skipped(self):
        samples = [(0, 1000.0), (300, 1000.1), (600, 0.0), (900, 0.0), (1200, 1000.3), (1500, 1000.4)]
        total = sum(d[2] for d in counter_deltas(samples, True, SITE_MAX_KW))
        self.assertAlmostEqual(total, 0.4, places=6)

    def test_bad_read_as_first_sample_is_skipped(self):
        samples = [(0, 0.0), (300, 1000.0), (600, 1000.2)]
        total = sum(d[2] for d in counter_deltas(samples, True, SITE_MAX_KW))
        self.assertAlmostEqual(total, 0.2, places=6)

    def test_the_limits_of_a_bad_read(self):
        """A bad read is under 10% of a value above 1 kWh, and what follows it at least 90% of that value."""
        for values, kept in (
            ([100, 9.9, 90], [100, 90]),
            ([100, 9.9, 89.9], [100, 9.9, 89.9]),
            ([100, 10, 100], [100, 10, 100]),
            ([100, 0, 5, 100], [100, 100]),
            ([100, 5, 10, 100], [100, 5, 10, 100]),
            ([1.1, 0, 1.1], [1.1, 1.1]),
            ([1, 0, 1], [1, 0, 1]),
            ([9.9, 100], [100]),
            ([10, 100], [10, 100]),
            ([0, 1.1], [1.1]),
            ([0, 1], [0, 1]),
            ([], []),
        ):
            self.assertEqual([v for _, v in clean_samples(list(enumerate(values)), True)], kept, values)

    def test_the_limit_of_a_believable_power(self):
        for energy, count in ((12.0, 1), (12.02, 0)):
            samples = [(3600, 50.0), (7200, 50.0 + energy)]
            self.assertEqual(len(counter_deltas(samples, True, max_kw=12.0)), count, energy)

    def test_impossible_jump_is_discarded(self):
        samples = [(0, 100.0), (300, 600.0), (600, 600.1)]
        deltas = counter_deltas(samples, True, max_kw=100.0)
        self.assertEqual(len(deltas), 1)
        self.assertAlmostEqual(deltas[0][2], 0.1, places=6)

    def test_signed_counters_may_go_down(self):
        self.assertEqual(counter_deltas([(0, -100.0), (300, -101.5)], False, SITE_MAX_KW), [(0, 300, -1.5)])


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

    def test_fifteen_minute_reboot_interval_is_split_not_a_gap(self):
        target = buckets((0, 3600), (3600, 7200))
        distribute([(3150, 4050, 2.0)], target, "e")
        self.assertAlmostEqual(target[0].values["e"], 1.0)
        self.assertAlmostEqual(target[1].values["e"], 1.0)
        self.assertFalse(any(b.estimated for b in target))

    def test_twenty_five_minute_interval_is_split_not_a_gap(self):
        target = buckets((0, 3600), (3600, 7200))
        distribute([(3000, 4500, 5.0)], target, "e")
        self.assertAlmostEqual(target[0].values["e"], 2.0)
        self.assertAlmostEqual(target[1].values["e"], 3.0)
        self.assertFalse(any(b.estimated for b in target))

    def test_thirty_minute_interval_is_a_gap(self):
        target = buckets((0, 3600), (3600, 7200))
        distribute([(2700, 4500, 2.0)], target, "e")
        self.assertNotIn("e", target[0].values)
        self.assertAlmostEqual(target[1].values["e"], 2.0)
        self.assertTrue(target[1].estimated)

    def test_spread_gaps_spreads_a_gap_over_every_hour_it_covers_as_estimated(self):
        target = buckets(*[(h * 3600, (h + 1) * 3600) for h in range(24)])
        distribute([(10 * 3600, 16 * 3600 + 300, 14.8)], target, "e", spread_gaps=True)
        per_second = 14.8 / (6 * 3600 + 300)
        for hour in range(10, 16):
            self.assertAlmostEqual(target[hour].values["e"], per_second * 3600)
            self.assertTrue(target[hour].estimated)
        self.assertAlmostEqual(target[16].values["e"], per_second * 300)
        self.assertTrue(target[16].estimated)
        self.assertFalse(any(b.estimated or b.has_data for b in target[:10] + target[17:]))
        self.assertAlmostEqual(sum(b.values.get("e", 0) for b in target), 14.8)

    def test_spread_gaps_leaves_normal_intervals_and_empty_gaps_unflagged(self):
        target = buckets((0, 3600), (3600, 7200))
        distribute([(3300, 3900, 1.0), (3900, 7200, 0.0)], target, "e", spread_gaps=True)
        self.assertAlmostEqual(target[0].values["e"], 0.5)
        self.assertAlmostEqual(target[1].values["e"], 0.5)
        self.assertTrue(target[1].has_data)
        self.assertFalse(any(b.estimated for b in target))

    def test_total_energy_is_conserved(self):
        target = buckets(*[(h * 3600, (h + 1) * 3600) for h in range(24)])
        samples = [(t, t / 3600 * 0.7) for t in range(0, 86400 + 1, 300)]
        distribute(counter_deltas(samples, True, SITE_MAX_KW), target, "e")
        self.assertAlmostEqual(sum(b.values.get("e", 0) for b in target), 24 * 0.7, places=6)

    def test_a_year_of_five_minute_deltas_over_hourly_buckets_is_fast_and_exact(self):
        first = date(2025, 1, 1)
        start = midnight(first, LA)
        hours = span_buckets("day", first, date(2028, 12, 31), LA)
        samples = [(start + i * 300, i * 0.05) for i in range(365 * 288 + 1)]
        deltas = counter_deltas(samples, True, SITE_MAX_KW)
        began = time.perf_counter()
        distribute(deltas, hours, "e")
        self.assertLess(time.perf_counter() - began, 2.0)
        self.assertAlmostEqual(sum(b.values.get("e", 0) for b in hours), 365 * 288 * 0.05, places=6)
        for hour in hours[: 365 * 24]:
            self.assertAlmostEqual(hour.values["e"], 0.6, places=6)
        self.assertFalse(any(b.has_data for b in hours[365 * 24 :]))
        self.assertFalse(any(b.estimated for b in hours))


class BucketTests(unittest.TestCase):
    def test_normal_day_has_24_hours(self):
        self.assertEqual(len(make_buckets("day", date(2026, 6, 1), LA)), 24)

    def test_daylight_saving_days(self):
        self.assertEqual(len(make_buckets("day", date(2026, 3, 8), LA)), 23)
        self.assertEqual(len(make_buckets("day", date(2026, 11, 1), LA)), 25)

    def test_week_runs_sunday_to_saturday(self):
        week = make_buckets("week", date(2026, 11, 27), LA)
        self.assertEqual([b.label for b in week], ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"])
        for day in (date(2026, 11, 22), date(2026, 11, 28)):
            self.assertEqual(make_buckets("week", day, LA), week, day)

    def test_month_has_its_weeks_from_sunday(self):
        for anchor, labels in (
            (date(2026, 12, 26), ["1-5", "6-12", "13-19", "20-26", "27-31"]),
            (date(2026, 8, 31), ["1", "2-8", "9-15", "16-22", "23-29", "30-31"]),
            (date(2026, 2, 14), ["1-7", "8-14", "15-21", "22-28"]),
            (date(2026, 5, 1), ["1-2", "3-9", "10-16", "17-23", "24-30", "31"]),
        ):
            with self.subTest(anchor=anchor):
                weeks = make_buckets("month", anchor, LA)
                self.assertEqual([b.label for b in weeks], labels)
                self.assertEqual(weeks[0].start, midnight(anchor.replace(day=1), LA))
                self.assertEqual(weeks[-1].end, midnight(add_months(anchor, 1), LA))

    def test_a_week_with_a_clock_change_has_an_hour_less_or_more(self):
        for anchor, hours in ((date(2026, 3, 9), 167), (date(2026, 11, 2), 169)):
            week = next(b for b in make_buckets("month", anchor, LA) if b.end > midnight(anchor, LA))
            self.assertEqual(week.end - week.start, hours * 3600)

    def test_year_has_its_months(self):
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
            for a, b in itertools.pairwise(parts):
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
        elif range_kind == "week":
            end = midnight(last, LA)
            day = first
            while not buckets or buckets[-1].end <= end:
                buckets += make_buckets("week", day, LA)
                day += timedelta(days=7)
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
        for range_kind in RANGES:
            for first, last in self.SPANS:
                with self.subTest(range_kind=range_kind, first=first, last=last):
                    self.assertEqual(
                        span_buckets(range_kind, first, last, LA), self.expected(range_kind, first, last)
                    )

    def test_spans_are_contiguous_and_cover_the_days(self):
        first, last = date(2025, 10, 28), date(2026, 3, 10)
        for range_kind in RANGES:
            with self.subTest(range_kind=range_kind):
                parts = span_buckets(range_kind, first, last, LA)
                self.assertLessEqual(parts[0].start, midnight(first, LA))
                self.assertGreater(parts[-1].end, end_of_day(last, LA))
                for a, b in itertools.pairwise(parts):
                    self.assertEqual(a.end, b.start)

    def test_day_span_has_every_hour_including_dst_changes(self):
        hours = span_buckets("day", date(2026, 3, 7), date(2026, 3, 9), LA)
        self.assertEqual(len(hours), 24 + 23 + 24)
        self.assertEqual(span_buckets("day", date(2026, 3, 9), date(2026, 3, 8), LA), [])

    def test_unknown_span(self):
        with self.assertRaises(ValueError):
            span_buckets("decade", date(2026, 3, 7), date(2026, 3, 9), LA)


if __name__ == "__main__":
    unittest.main()

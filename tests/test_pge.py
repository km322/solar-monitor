"""The check against PG&E: storage, the hour-by-hour comparison, the pulls and both PG&E clients.

Nothing here reaches the network: the real client runs against a stand-in for ``opower.Opower``.
"""

import asyncio
import contextlib
import dataclasses
import errno
import importlib.util
import json
import sqlite3
import ssl
import sys
import tempfile
import threading
import time
import traceback
import types
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from solar_monitor import api, billing, pge, pge_sync, store, vault
from solar_monitor.api import pge_view
from solar_monitor.dev import simulate
from solar_monitor.energy import midnight
from solar_monitor.pge import (
    DemoClient,
    LoginRejected,
    NeedsCode,
    OpowerClient,
    PgeUnavailable,
    UtilityHour,
    aggregate_reads,
)
from solar_monitor.pge_sync import Conflict, PgeSync
from tests.helpers import (
    LA,
    Clock,
    DatabaseTestCase,
    local_ts,
    needs_jsc,
    private_to_this_user,
    run_page_checks,
    write_meter_days,
)

HAS_OPOWER = importlib.util.find_spec("opower") is not None
DAY = date(2026, 11, 10)
NOW = local_ts(2026, 11, 20, 12)
NOW_DAY = date(2026, 11, 20)


def write_grid(conn, start: int, hours: list[tuple[float, float]], skip: range | None = None) -> None:
    """Consumption-meter counters every 5 minutes from ``start``; ``hours`` is ``(import, export)`` per hour.

    Readings at the times in ``skip`` are left out, like a logger outage.
    """
    imported, exported = 100.0, 50.0
    rows = [(start, imported, exported)]
    for index, (hour_in, hour_out) in enumerate(hours):
        for step in range(1, 13):
            imported += hour_in / 12
            exported += hour_out / 12
            rows.append((start + index * 3600 + step * 300, imported, exported))
    for ts, pos, neg in rows:
        if skip is not None and ts in skip:
            continue
        conn.execute(
            "INSERT INTO meter_readings (sn, msmt, role, p_kw, pos_kwh, neg_kwh, net_kwh)"
            " VALUES ('Mc', ?, 'consumption', 0.0, ?, ?, NULL)",
            (ts, pos, neg),
        )
    conn.commit()


def write_pge(conn, start: int, nets: list[float | None], cost: float | None = None) -> None:
    """PG&E hours from ``start``: one per net value (None leaves that hour out)."""
    hours = [
        UtilityHour(start + i * 3600, start + (i + 1) * 3600, net, cost=cost)
        for i, net in enumerate(nets)
        if net is not None
    ]
    store.upsert_utility_hours(conn, [dataclasses.asdict(hour) for hour in hours], fetched=NOW)


def idle_status() -> dict:
    return {"state": "idle"}


def caused_by(error: BaseException, cause: BaseException) -> BaseException:
    """``error`` as if raised with ``raise error from cause``."""
    error.__cause__ = cause
    return error


def unverified_certificate() -> ssl.SSLCertVerificationError:
    """The ``ssl`` module's error when Python has no certificate authorities to check a site against."""
    return ssl.SSLCertVerificationError(
        1,
        "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: "
        "unable to get local issuer certificate (_ssl.c:1032)",
    )


def certificate_error():
    """aiohttp's error for it, as on a python.org Python whose Install Certificates.command never ran.

    Its text is the one seen on a real Mac: "Cannot connect to host myaccount.pge.com:443 ssl:True
    [SSLCertVerificationError: (1, '[SSL: CERTIFICATE_VERIFY_FAILED] ...')]".
    """
    import aiohttp

    key = types.SimpleNamespace(host="myaccount.pge.com", port=443, is_ssl=True, ssl=True)
    reason = unverified_certificate()
    return caused_by(aiohttp.ClientConnectorCertificateError(key, reason), reason)


class StoreTests(DatabaseTestCase):
    def test_a_pulled_hour_replaces_the_stored_one(self):
        first = {"start": 3600, "end": 7200, "net_kwh": 1.0, "imported_kwh": 1.0, "exported_kwh": 0.0}
        first["cost"] = 0.4
        store.upsert_utility_hours(self.conn, [first], fetched=10)
        revised = {**first, "net_kwh": -2.0, "imported_kwh": None, "exported_kwh": None, "cost": None}
        other = {**first, "start": 7200, "end": 10800}
        store.upsert_utility_hours(self.conn, [revised, other], fetched=20)
        rows = [tuple(row) for row in self.conn.execute("SELECT * FROM utility_hours ORDER BY start")]
        self.assertEqual(
            rows, [(3600, 7200, -2.0, None, None, None, 20), (7200, 10800, 1.0, 1.0, 0.0, 0.4, 20)]
        )

    def test_a_pull_without_the_cost_or_the_split_keeps_the_stored_ones_while_the_net_holds(self):
        """opower leaves the cost out when PG&E's cost endpoint fails, and the split when another one does."""
        first = {"start": 3600, "end": 7200, "net_kwh": 1.5, "imported_kwh": 2.0, "exported_kwh": 0.5}
        store.upsert_utility_hours(self.conn, [{**first, "cost": 0.6}], fetched=10)
        store.upsert_utility_hours(self.conn, [{**first, "cost": None}], fetched=20)
        bare = {**first, "imported_kwh": None, "exported_kwh": None, "cost": 0.61}
        store.upsert_utility_hours(self.conn, [bare], fetched=30)
        row = tuple(self.conn.execute("SELECT * FROM utility_hours").fetchone())
        self.assertEqual(row, (3600, 7200, 1.5, 2.0, 0.5, 0.61, 30))
        store.upsert_utility_hours(self.conn, [{**bare, "net_kwh": 1.25, "cost": None}], fetched=40)
        row = tuple(self.conn.execute("SELECT * FROM utility_hours").fetchone())
        self.assertEqual(row, (3600, 7200, 1.25, None, None, None, 40), "a revised net drops the rest")


class PvsHoursTests(DatabaseTestCase):
    def test_hours_are_built_like_the_money_estimates(self):
        write_meter_days(self.conn)
        hours = pge_view.pvs_hours(self.conn, LA, DAY, DAY)
        priced = billing.hours(self.conn, billing.Tariff(billing.Household()), LA, DAY, DAY)
        self.assertEqual(sorted(hours), [hour.start for hour in priced])
        for hour in priced:
            ours = hours[hour.start]
            self.assertAlmostEqual(ours["imported"], hour.imported)
            self.assertAlmostEqual(ours["exported"], hour.exported)
            self.assertAlmostEqual(ours["net"], hour.net)
            self.assertEqual(ours["estimated"], hour.estimated)
        noon = midnight(DAY, LA) + 12 * 3600
        self.assertAlmostEqual(hours[noon]["net"], -10.0)

    def test_hours_without_readings_are_absent(self):
        self.assertEqual(pge_view.pvs_hours(self.conn, LA, DAY, DAY), {})


class ToleranceTests(unittest.TestCase):
    def test_half_a_kwh_or_ten_percent_of_the_larger_reading(self):
        self.assertEqual(pge_view.tolerance(0.2, 0.3), 0.5)
        self.assertEqual(pge_view.tolerance(-4.0, 4.9), 0.5)
        self.assertAlmostEqual(pge_view.tolerance(10.0, -12.0), 1.2)

    def test_kinds(self):
        self.assertEqual(pge_view.mismatch_kind(4.0, -3.0), "reversed")
        self.assertEqual(pge_view.mismatch_kind(-1.0, 1.0), "reversed")
        self.assertEqual(pge_view.mismatch_kind(4.0, -0.9), "pvs_low")
        self.assertEqual(pge_view.mismatch_kind(0.5, -3.0), "pvs_low")
        self.assertEqual(pge_view.mismatch_kind(1.0, 2.0), "pvs_high")
        self.assertEqual(pge_view.mismatch_kind(-2.0, -1.0), "pvs_high")


class ReportTests(DatabaseTestCase):
    def report(self, household=None, now=NOW):
        return pge_view.pge_report(self.conn, LA, now, idle_status(), household)

    def test_nothing_pulled_yet(self):
        report = self.report()
        self.assertEqual(
            report,
            {
                "status": {"state": "idle"},
                "has_grid_meter": False,
                "tolerance_kwh": 0.5,
                "tolerance_pct": 10,
                "summary": None,
                "days": [],
                "flagged": [],
                "flagged_total": 0,
                "older_since": None,
                "can_pull_all": True,
            },
        )

    def test_hours_within_the_tolerance_match_and_others_are_flagged(self):
        start = local_ts(2026, 11, 10, 8)
        hours = [(2.0, 0.0), (0.0, 0.0), (10.0, 0.0), (10.0, 0.0), (0.0, 3.0), (0.0, 0.5)]
        write_grid(self.conn, start, hours)
        write_pge(self.conn, start, [2.45, 0.45, 10.9, 8.8, 4.0, 4.0])
        report = self.report()
        summary = report["summary"]
        self.assertEqual((summary["hours"], summary["matched"], summary["flagged"]), (6, 3, 3))
        self.assertEqual((summary["first"], summary["last"]), (start, start + 5 * 3600))
        self.assertEqual((summary["no_pvs"], summary["estimated"]), (0, 0))
        self.assertAlmostEqual(summary["pge_net"], 30.6)
        self.assertAlmostEqual(summary["pvs_net"], 18.5)
        self.assertEqual(report["flagged_total"], 3)
        newest, reversed_hour, high = report["flagged"]
        newest_first = [start + 5 * 3600, start + 4 * 3600, start + 3 * 3600]
        self.assertEqual([hour["start"] for hour in report["flagged"]], newest_first)
        self.assertEqual(newest["kind"], "pvs_low")
        self.assertEqual(
            reversed_hour,
            {
                "start": start + 4 * 3600,
                "pge_net": 4.0,
                "pvs_net": -3.0,
                "diff": -7.0,
                "kind": "reversed",
            },
        )
        self.assertEqual((high["kind"], high["diff"]), ("pvs_high", 1.2))

    def test_hours_the_pvs_lacks_or_only_estimated_are_counted_not_flagged(self):
        start = local_ts(2026, 11, 10, 8)
        hours = [(1.0, 0.0)] * 6
        outage = range(start + 3600 + 1, start + 3 * 3600)
        write_grid(self.conn, start, hours, skip=outage)
        write_pge(self.conn, start - 2 * 3600, [9.0, 9.0, 1.0, 5.0, 5.0, 1.0, 1.0, 1.0, 9.0])
        summary = self.report()["summary"]
        self.assertEqual(summary["hours"], 9)
        self.assertEqual(summary["no_pvs"], 3, "two hours before the PVS's readings and one after them")
        self.assertEqual(summary["estimated"], 2, "the two hours of the outage")
        self.assertEqual((summary["matched"], summary["flagged"]), (4, 0))

    def test_an_hour_the_pvs_only_partly_measured_at_its_start_is_not_compared(self):
        start = local_ts(2026, 11, 10, 8)
        write_grid(self.conn, start + 1800, [(2.0, 0.0), (2.0, 0.0)])
        write_pge(self.conn, start, [4.0, 2.0])
        summary = self.report()["summary"]
        self.assertEqual((summary["no_pvs"], summary["flagged"]), (1, 0))

    def test_an_hour_the_pvs_stopped_measuring_in_is_not_compared(self):
        """The logger (or the meter's readings) stopped at 10:20 and has not come back."""
        start = local_ts(2026, 11, 10, 8)
        stopped = range(start + 2 * 3600 + 20 * 60 + 1, start + 3 * 3600 + 1)
        write_grid(self.conn, start, [(2.0, 0.0)] * 3, skip=stopped)
        write_pge(self.conn, start, [2.0] * 5)
        report = self.report()
        summary = report["summary"]
        self.assertEqual((summary["matched"], summary["flagged"], summary["no_pvs"]), (2, 0, 3))
        self.assertEqual(report["flagged"], [])

    def test_totals_cover_only_the_hours_compared(self):
        start = local_ts(2026, 11, 10, 8)
        outage = range(start + 3600 + 1, start + 3 * 3600)
        write_grid(self.conn, start, [(1.0, 0.0)] * 4, skip=outage)
        write_pge(self.conn, start, [1.0, 1.2, 1.3, 1.0], cost=0.25)
        write_pge(self.conn, local_ts(2026, 11, 11, 8), [2.0, 2.0], cost=0.5)
        report = self.report()
        summary = report["summary"]
        counts = tuple(summary[name] for name in ("hours", "matched", "estimated", "no_pvs"))
        self.assertEqual(counts, (6, 2, 2, 2))
        self.assertEqual((summary["pge_net"], summary["pvs_net"], summary["pge_cost"]), (2.0, 2.0, 0.5))
        newest, older = report["days"]
        self.assertEqual((newest["hours"], newest["matched"], newest["no_pvs"]), (2, 0, 2))
        totals = tuple(newest[name] for name in ("pge_net", "pvs_net", "diff", "pge_cost"))
        self.assertEqual(totals, (None, None, None, None), "not 0: nothing was compared that day")
        totals = tuple(older[name] for name in ("matched", "estimated", "pge_net", "diff"))
        self.assertEqual(totals, (2, 2, 2.0, 0.0), "the gap's hours are left out of the sums")

    def test_days_split_at_local_midnight_newest_first(self):
        start = local_ts(2026, 11, 10, 22)
        write_grid(self.conn, start, [(1.0, 0.0)] * 4)
        write_pge(self.conn, start, [1.0, 1.0, 1.0, 4.0], cost=0.5)
        days = self.report()["days"]
        self.assertEqual(
            days,
            [
                {
                    "date": "2026-11-11",
                    "hours": 2,
                    "matched": 1,
                    "flagged": 1,
                    "no_pvs": 0,
                    "estimated": 0,
                    "pge_net": 5.0,
                    "pvs_net": 2.0,
                    "diff": -3.0,
                    "pge_cost": 1.0,
                    "app_cost": None,
                },
                {
                    "date": "2026-11-10",
                    "hours": 2,
                    "matched": 2,
                    "flagged": 0,
                    "no_pvs": 0,
                    "estimated": 0,
                    "pge_net": 2.0,
                    "pvs_net": 2.0,
                    "diff": 0.0,
                    "pge_cost": 1.0,
                    "app_cost": None,
                },
            ],
        )

    def test_the_day_clocks_go_back_has_25_hours(self):
        start = local_ts(2026, 11, 1, 0)
        write_grid(self.conn, start, [(1.0, 0.0)] * 26)
        write_pge(self.conn, start, [1.0] * 26)
        days = self.report()["days"]
        self.assertEqual(
            [(day["date"], day["hours"]) for day in days], [("2026-11-02", 1), ("2026-11-01", 25)]
        )
        self.assertEqual(days[1]["flagged"], 0)

    def test_the_day_clocks_go_forward_has_23_hours(self):
        start = local_ts(2026, 3, 8, 0)
        write_grid(self.conn, start, [(1.0, 0.0)] * 23)
        write_pge(self.conn, start, [1.0] * 23)
        days = self.report(now=local_ts(2026, 3, 10, 12))["days"]
        self.assertEqual([(day["date"], day["hours"]) for day in days], [("2026-03-08", 23)])

    def test_a_cost_total_needs_every_hour_priced(self):
        start = local_ts(2026, 11, 10, 8)
        write_grid(self.conn, start, [(1.0, 0.0)] * 3)
        write_pge(self.conn, start, [1.0, 1.0], cost=0.4)
        write_pge(self.conn, start + 2 * 3600, [1.0])
        report = self.report()
        self.assertIsNone(report["summary"]["pge_cost"])
        self.assertIsNone(report["days"][0]["pge_cost"])
        write_pge(self.conn, start + 2 * 3600, [1.0], cost=0.45)
        self.assertEqual(self.report()["summary"]["pge_cost"], 1.25)

    def test_the_apps_own_estimate_is_shown_only_with_money_on(self):
        start = local_ts(2026, 11, 10, 8)
        write_grid(self.conn, start, [(2.0, 0.0), (0.0, 1.0)])
        write_pge(self.conn, start, [2.0, -1.0], cost=0.1)
        self.assertIsNone(self.report()["summary"]["app_cost"])
        household = billing.Household()
        tariff = billing.Tariff(household)
        priced = billing.hours(self.conn, tariff, LA, DAY, DAY)
        expected = round(sum(hour.net_cost for hour in priced if start <= hour.start < start + 7200), 2)
        report = self.report(household)
        self.assertEqual(report["summary"]["app_cost"], expected)
        self.assertEqual(report["days"][0]["app_cost"], expected)
        self.assertGreater(expected, 0)

    def test_a_cost_under_half_a_cent_is_never_a_negative_zero(self):
        start = local_ts(2026, 11, 10, 8)
        write_grid(self.conn, start, [(0.0, 0.005)])
        write_pge(self.conn, start, [-0.005], cost=-0.002)
        report = self.report(billing.Household())
        for group in (report["summary"], report["days"][0]):
            self.assertEqual((str(group["pge_cost"]), str(group["app_cost"])), ("0.0", "0.0"))

    def test_without_a_grid_meter_there_is_nothing_to_compare(self):
        start = local_ts(2026, 11, 10, 8)
        write_pge(self.conn, start, [1.0, 2.0], cost=0.3)
        report = self.report(billing.Household())
        self.assertFalse(report["has_grid_meter"])
        summary = report["summary"]
        self.assertEqual((summary["hours"], summary["no_pvs"], summary["flagged"]), (2, 2, 0))
        self.assertEqual((summary["pge_net"], summary["pvs_net"]), (None, None), "nothing was compared")
        self.assertIsNone(summary["pge_cost"])
        day = report["days"][0]
        self.assertEqual((day["pge_net"], day["pvs_net"], day["diff"]), (None, None, None))

    def test_only_the_last_60_days_are_compared(self):
        start = local_ts(2026, 9, 1, 8)
        write_pge(self.conn, start, [1.0])
        write_pge(self.conn, local_ts(2026, 11, 10, 8), [1.0])
        self.assertEqual(self.report()["summary"]["hours"], 1)

    def test_the_flagged_list_is_capped_but_the_total_is_not(self):
        start = local_ts(2026, 11, 10, 8)
        write_grid(self.conn, start, [(0.0, 0.0)] * 5)
        write_pge(self.conn, start, [3.0] * 5)
        with mock.patch.object(pge_view, "MAX_FLAGGED", 2):
            report = self.report()
        self.assertEqual(report["flagged_total"], 5)
        self.assertEqual([hour["start"] for hour in report["flagged"]], [start + 4 * 3600, start + 3 * 3600])

    def test_the_report_is_plain_json(self):
        start = local_ts(2026, 11, 10, 8)
        write_grid(self.conn, start, [(1.0, 0.0)])
        write_pge(self.conn, start, [3.0], cost=0.3)
        report = self.report(billing.Household())
        self.assertEqual(json.loads(json.dumps(report)), report)


class HomeCheckTests(DatabaseTestCase):
    """``pge_check``: the check's warnings for Home's warnings card (``/api/now``)."""

    WEEK = 7 * 86400

    def check(self, status=None, days=7):
        return pge_view.pge_check(self.conn, LA, NOW, status or idle_status(), days)

    def test_nothing_pulled_yet(self):
        status = dict.fromkeys(("last_attempt", "last_error", "needs_code", "auth_failed"))
        self.assertEqual(self.check(), {"days": 7, "flagged": 0, "status": status})

    def test_an_hour_eight_days_old_is_left_out(self):
        eight_days_ago, recent = local_ts(2026, 11, 12, 8), local_ts(2026, 11, 18, 8)
        write_grid(self.conn, eight_days_ago, [(0.0, 0.0)])
        write_grid(self.conn, recent, [(0.0, 0.0), (0.0, 0.0), (2.0, 0.0)])
        write_pge(self.conn, eight_days_ago, [3.0])
        write_pge(self.conn, recent, [3.0, 3.0, 2.0])
        check = self.check()
        self.assertEqual((check["days"], check["flagged"]), (7, 2))
        self.assertEqual(pge_view.pge_report(self.conn, LA, NOW, idle_status())["flagged_total"], 3)

    def test_the_days_end_now_and_start_that_many_days_before(self):
        start = NOW - self.WEEK - 2 * 3600
        write_grid(self.conn, start, [(0.0, 0.0)] * 4)
        write_pge(self.conn, start, [3.0] * 4)
        self.assertEqual(self.check()["flagged"], 2)
        self.assertEqual(self.check(days=1)["flagged"], 0)
        self.assertEqual(self.check(days=8)["flagged"], 4)

    def test_every_hour_is_sorted_as_the_report_sorts_it(self):
        start = local_ts(2026, 11, 17, 8)
        hours = [(2.0, 0.0), (0.0, 0.0), (10.0, 0.0), (10.0, 0.0), (0.0, 3.0), (0.0, 0.5)]
        hours += [(1.0, 0.0), (1.0, 0.0)]
        write_grid(self.conn, start, hours, skip=range(start + 6 * 3600 + 1, start + 8 * 3600))
        write_pge(self.conn, start - 3600, [9.0, 2.45, 0.45, 10.9, 8.8, 4.0, 4.0, 5.0, 5.0, 9.0])
        report = pge_view.pge_report(self.conn, LA, NOW, idle_status())
        summary = report["summary"]
        counts = tuple(summary[name] for name in ("matched", "flagged", "no_pvs", "estimated"))
        self.assertEqual(counts, (3, 3, 2, 2))
        with mock.patch.object(pge_view, "_app_costs") as costs:
            check = self.check()
        costs.assert_not_called()
        self.assertEqual(check["flagged"], 3)

    def test_bad_reads_across_the_start_of_the_days_are_sorted_as_the_report_sorts_them(self):
        """Counters that read 0 from just before the midnight Home's days start to past 3 AM.

        The 2 AM hour is EV charging. The PVS shares the run's energy out over its hours, so the
        report marks them ``estimated``; Home must not compare one as if the PVS read nothing.
        """
        day = local_ts(2026, 11, 13)
        now = day + 7 * 86400 + 1800
        imported = 1000.0
        for ts in range(day - 2 * 86400, day + 2 * 86400 + 1, 300):
            imported += (3.0 if day + 2 * 3600 <= ts < day + 3 * 3600 else 0.3) / 12
            bad = day - 1800 <= ts <= day + 3 * 3600 + 600
            self.conn.execute(
                "INSERT INTO meter_readings (sn, msmt, role, p_kw, pos_kwh, neg_kwh, net_kwh)"
                " VALUES ('Mc', ?, 'consumption', 0.0, ?, ?, NULL)",
                (ts, 0.0 if bad else imported, 0.0 if bad else 500.0),
            )
        write_pge(self.conn, day - 2 * 86400, [0.3] * 48 + [3.0 if hour == 2 else 0.3 for hour in range(24)])
        report = pge_view.pge_report(self.conn, LA, now, idle_status())
        self.assertEqual((report["days"][0]["date"], report["days"][0]["estimated"]), ("2026-11-13", 4))
        self.assertEqual(report["flagged_total"], 0)
        check = pge_view.pge_check(self.conn, LA, now, idle_status(), 7)
        self.assertEqual(check["flagged"], 0)

    def test_without_a_grid_meter_nothing_is_flagged(self):
        write_pge(self.conn, local_ts(2026, 11, 18, 8), [3.0, 4.0])
        self.assertEqual(self.check()["flagged"], 0)

    def test_nothing_for_home_while_the_check_cant_run(self):
        start = local_ts(2026, 11, 18, 8)
        write_grid(self.conn, start, [(0.0, 0.0)])
        write_pge(self.conn, start, [3.0])
        self.assertIsNone(self.check({"state": "idle", "problem": "Install opower, then restart."}))
        self.assertEqual(self.check({"state": "idle", "problem": None})["flagged"], 1)

    def test_only_the_status_home_warns_about(self):
        status = {
            "state": "choose",
            "options": [{"id": "Email", "label": "k***@example.com"}],
            "problem": None,
            "last_sync": NOW - 3600,
            "last_attempt": NOW - 60,
            "last_error": "PG&E is down.",
            "needs_code": False,
            "auth_failed": True,
        }
        check = self.check(status)
        self.assertEqual(
            check["status"],
            {
                "last_attempt": NOW - 60,
                "last_error": "PG&E is down.",
                "needs_code": False,
                "auth_failed": True,
            },
        )
        self.assertNotIn("1234567890", json.dumps(check))
        self.assertNotIn("example.com", json.dumps(check))


class OlderHistoryTests(DatabaseTestCase):
    """PG&E's hours from before the first reading: in History, but not in the check."""

    FIRST = local_ts(2026, 11, 10, 2) + 45 * 60

    def setUp(self):
        super().setUp()
        self.poll(self.FIRST, pv_kw=0, load_kw=1, pv_en=10.0, load_en=10.0, net_en=0.0)
        self.poll(self.FIRST + 3600, pv_kw=0, load_kw=1, pv_en=10.0, load_en=11.0, net_en=1.0)

    def history(self, range_kind, day):
        return api.history(self.conn, range_kind, day, LA, NOW_DAY)

    def test_history_goes_back_to_pg_es_first_hour(self):
        self.assertIsNone(self.history("day", DAY)["prev"])
        write_pge(self.conn, local_ts(2024, 3, 5), [1.0])
        self.assertEqual(self.history("day", DAY)["prev"], "2026-11-09")
        self.assertIsNone(self.history("day", date(2024, 3, 5))["prev"])
        self.assertEqual(
            [b["label"] for b in self.history("lifetime", DAY)["buckets"]], ["2024", "2025", "2026"]
        )

    def test_a_period_has_only_the_net_grid_energy(self):
        write_pge(self.conn, local_ts(2024, 5, 1), [1.5, None, -2.0])
        data = self.history("day", date(2024, 5, 1))
        self.assertEqual(data["older"]["net"][:4], [1.5, None, -2.0, None])
        self.assertEqual((data["older"]["total"], data["older"]["until"]), (-0.5, self.FIRST))
        self.assertEqual((data["older"]["max_kwh"], data["older"]["min_kwh"]), (1.5, -2.0))
        for name in ("production", "consumption", "net"):
            self.assertIsNone(data["totals"][name])
            self.assertEqual({b[name] for b in data["buckets"]}, {None})

    def test_older_weeks_and_days_each_have_their_own_scale(self):
        for day, net in ((1, 2.0), (3, 3.0), (5, -4.0)):
            write_pge(self.conn, local_ts(2024, 5, day, 8), [net])
        month = self.history("month", date(2024, 5, 1))["older"]
        self.assertEqual(month["net"], [5.0, -4.0, None, None, None])
        self.assertEqual((month["max_kwh"], month["min_kwh"]), (5.0, -4.0))
        week = self.history("week", date(2024, 5, 1))["older"]
        self.assertEqual((week["max_kwh"], week["min_kwh"]), (3.0, -4.0))

    def test_the_hour_of_the_first_reading_and_later_ones_are_left_out(self):
        write_pge(self.conn, local_ts(2026, 11, 9, 23), [1.0, 2.0, 4.0, 8.0, 16.0])
        older = self.history("day", DAY)["older"]
        self.assertEqual(older["net"][:5], [2.0, 4.0, None, None, None])

    def test_a_period_without_older_hours_is_unchanged(self):
        before = self.history("day", NOW_DAY)
        write_pge(self.conn, local_ts(2024, 5, 1), [1.5])
        self.assertEqual(self.history("day", NOW_DAY), before)
        self.assertNotIn("older", before)

    def test_hours_of_the_first_day_alone_change_nothing(self):
        write_pge(self.conn, local_ts(2026, 11, 10), [1.0, 1.0])
        data = self.history("day", DAY)
        self.assertNotIn("older", data)
        self.assertIsNone(data["prev"])

    def test_the_check_starts_on_the_day_of_the_first_grid_reading(self):
        write_grid(self.conn, local_ts(2026, 11, 10, 3), [(1.0, 0.0)])
        write_pge(self.conn, local_ts(2026, 11, 9, 23), [1.0, 1.0, 1.0, 1.0, 1.0])
        report = pge_view.pge_report(self.conn, LA, NOW, idle_status())
        self.assertEqual(report["summary"]["first"], local_ts(2026, 11, 10))
        self.assertEqual([day["date"] for day in report["days"]], ["2026-11-10"])
        self.assertEqual(report["older_since"], local_ts(2026, 11, 9, 23))


@needs_jsc
class PageWarningTests(unittest.TestCase):
    def test_home_rows_and_the_windows_warnings(self):
        run_page_checks(self, "pge_warnings.mjs")


@dataclasses.dataclass
class Read:
    """The parts of opower's ``CostRead`` that ``aggregate_reads`` uses."""

    start_time: datetime
    end_time: datetime
    consumption: float
    provided_cost: float | None = None
    imported: float | None = None
    exported: float | None = None


def quarter_hours(start: datetime, count: int, **values) -> list[Read]:
    return [
        Read(start + timedelta(minutes=15 * i), start + timedelta(minutes=15 * (i + 1)), **values)
        for i in range(count)
    ]


class AggregateReadsTests(unittest.TestCase):
    def test_quarter_hours_add_up_to_clock_hours(self):
        start = datetime(2026, 11, 10, 8, tzinfo=LA)
        reads = quarter_hours(start, 8, consumption=0.5, provided_cost=0.1, imported=0.75, exported=0.25)
        hours = aggregate_reads(reads)
        self.assertEqual(
            [hour.start for hour in hours], [local_ts(2026, 11, 10, 8), local_ts(2026, 11, 10, 9)]
        )
        self.assertEqual(hours[0].end - hours[0].start, 3600)
        self.assertAlmostEqual(hours[0].net_kwh, 2.0)
        self.assertAlmostEqual(hours[0].imported_kwh, 3.0)
        self.assertAlmostEqual(hours[0].exported_kwh, 1.0)
        self.assertAlmostEqual(hours[0].cost, 0.4)

    def test_an_unknown_part_makes_the_hours_value_unknown(self):
        start = datetime(2026, 11, 10, 8, tzinfo=LA)
        reads = quarter_hours(start, 4, consumption=0.5, provided_cost=0.1)
        reads[2].provided_cost = None
        (hour,) = aggregate_reads(reads)
        self.assertIsNone(hour.cost)
        self.assertIsNone(hour.imported_kwh)
        self.assertAlmostEqual(hour.net_kwh, 2.0)

    def test_an_hour_still_being_published_is_left_out(self):
        start = datetime(2026, 11, 10, 8, tzinfo=LA)
        hours = aggregate_reads(quarter_hours(start, 6, consumption=0.5))
        self.assertEqual([hour.start for hour in hours], [local_ts(2026, 11, 10, 8)])

    def test_hourly_reads_with_a_fixed_offset_or_a_named_zone(self):
        fixed = timezone(timedelta(hours=-8))
        reads = [
            Read(datetime(2026, 11, 10, 8, tzinfo=fixed), datetime(2026, 11, 10, 9, tzinfo=fixed), 1.5),
            Read(datetime(2026, 11, 10, 9, tzinfo=LA), datetime(2026, 11, 10, 10, tzinfo=LA), -0.5),
        ]
        hours = aggregate_reads(reads)
        expected = [(local_ts(2026, 11, 10, 8), 1.5), (local_ts(2026, 11, 10, 9), -0.5)]
        self.assertEqual([(h.start, h.net_kwh) for h in hours], expected)

    def test_both_1_am_hours_of_the_night_clocks_go_back_are_kept(self):
        first = datetime(2026, 11, 1, 1, tzinfo=timezone(timedelta(hours=-7)))
        second = datetime(2026, 11, 1, 1, tzinfo=timezone(timedelta(hours=-8)))
        reads = quarter_hours(first, 4, consumption=0.25) + quarter_hours(second, 4, consumption=0.5)
        hours = aggregate_reads(reads)
        self.assertEqual(len(hours), 2)
        self.assertEqual(hours[1].start - hours[0].start, 3600)
        self.assertEqual([hour.net_kwh for hour in hours], [1.0, 2.0])


class Script:
    """What a ``FakeClient`` does: the code PG&E sends, its options, errors and hours."""

    def __init__(self):
        self.options = {"Email": "k***@example.com", "Phone": "(***) ***-0123"}
        self.code = "123456"
        self.login_error = None
        self.step_error = None
        self.hours_error = None
        start = local_ts(2026, 11, 10, 8)
        self.hours = [UtilityHour(start, start + 3600, 1.5, 2.0, 0.5, 0.6)]
        self.gate: threading.Event | None = None
        self.calls: list[tuple] = []
        self.clients: list = []

    def client(self):
        return FakeClient(self)


class FakeClient:
    """A PG&E client following a ``Script``: saved login data ``{"token": ...}`` skips the code."""

    def __init__(self, script: Script):
        self.script = script
        self.closed = False
        script.clients.append(self)

    async def login(self, login_data):
        self.script.calls.append(("login", login_data))
        if self.script.gate is not None:
            await asyncio.to_thread(self.script.gate.wait, 10)
        if self.script.login_error:
            raise self.script.login_error
        if not (login_data or {}).get("token"):
            raise NeedsCode(dict(self.script.options))

    async def choose(self, option_id):
        self.script.calls.append(("choose", option_id))
        if self.script.step_error:
            raise self.script.step_error

    async def submit_code(self, code):
        self.script.calls.append(("code", code))
        if self.script.step_error:
            raise self.script.step_error
        if code != self.script.code:
            raise LoginRejected("Invalid MFA code")
        return {"token": "t1"}

    async def hours(self, start, end):
        self.script.calls.append(("hours", start, end))
        if self.script.hours_error:
            raise self.script.hours_error
        return list(self.script.hours)

    async def close(self):
        self.closed = True


class PgeSyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "solar.db"
        store.connect(self.db).close()
        self.script = Script()
        self.clock = Clock(local_ts(2026, 11, 20, 9))

    def make(self, **kwargs) -> PgeSync:
        sync = PgeSync(self.db, LA, self.script.client, clock=self.clock, **kwargs)
        self.addCleanup(sync.close)
        return sync

    def due(self, sync: PgeSync, now: float) -> bool:
        """Whether the daily pull is due once the clock shows ``now``."""
        self.clock.now = now
        return sync.due()

    def stored(self) -> list[tuple]:
        with contextlib.closing(store.connect(self.db)) as conn:
            return [tuple(row) for row in conn.execute("SELECT start, net_kwh, cost FROM utility_hours")]

    def save_login_data(self) -> None:
        """Leave a sign-in that PG&E takes without a code."""
        (self.dir / "solar.pge-login.json").write_text('{"token": "t1"}')

    def sign_in(self, sync: PgeSync) -> dict:
        sync.sync()
        sync.choose("Email")
        return sync.submit_code("123 456")

    def test_a_first_pull_asks_where_to_send_the_code_then_for_the_code_then_pulls(self):
        sync = self.make()
        status = sync.sync()
        self.assertEqual(status["state"], "choose")
        self.assertEqual(
            status["options"],
            [{"id": "Email", "label": "k***@example.com"}, {"id": "Phone", "label": "(***) ***-0123"}],
        )
        self.assertIsNone(status["last_sync"])
        self.assertEqual(status["last_attempt"], int(self.clock.now))
        status = sync.choose("Email")
        self.assertEqual((status["state"], status["options"]), ("code", []))
        status = sync.submit_code(" 123 456 ")
        self.assertEqual(status["state"], "idle")
        self.assertEqual(status["last_sync"], int(self.clock.now))
        self.assertIsNone(status["last_error"])
        self.assertEqual(self.stored(), [(local_ts(2026, 11, 10, 8), 1.5, 0.6)])
        calls = self.script.calls
        self.assertEqual([call[0] for call in calls], ["login", "choose", "code", "login", "hours"])
        self.assertEqual([call[1] for call in calls[:4]], [None, "Email", "123456", {"token": "t1"}])
        self.assertEqual(len(self.script.clients), 1, "the code and the pull use the client that asked")
        self.assertTrue(self.script.clients[0].closed)

    def test_the_login_data_is_saved_privately_and_skips_the_code_next_time(self):
        sync = self.make()
        self.sign_in(sync)
        path = self.dir / "solar.pge-login.json"
        self.assertTrue(private_to_this_user(path))
        self.assertEqual(json.loads(path.read_text()), {"token": "t1"})
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.startswith(".")], [])
        self.script.calls.clear()
        status = self.make().sync()
        self.assertEqual(status["state"], "idle")
        self.assertEqual(self.script.calls[0], ("login", {"token": "t1"}))
        self.assertEqual(len(self.script.clients), 2)

    def test_each_database_has_its_own_login_data_file(self):
        self.assertEqual(self.make().login_file, self.dir / "solar.pge-login.json")
        demo = PgeSync(self.dir / "demo.db", LA, self.script.client)
        self.assertEqual(demo.login_file, self.dir / "demo.pge-login.json")

    def test_protected_login_data_is_never_in_the_file_as_it_is(self):
        path = self.dir / "solar.pge-login.json"
        kept = {}

        def protect(name, secret):
            kept[name] = secret
            return "protected:x"

        with (
            mock.patch.object(vault, "protect", protect),
            mock.patch.object(
                vault, "reveal", lambda name, text: kept[name] if text == "protected:x" else text
            ),
        ):
            self.save_login_data()
            for _ in range(2):
                self.assertEqual(self.make(protect=True).sync()["state"], "idle")
                self.assertEqual(path.read_text(), "protected:x")
            path.unlink()
            self.sign_in(self.make(protect=True))
        self.assertEqual(path.read_text(), "protected:x")
        self.assertEqual(kept, {"solar.pge-login.json": '{"token": "t1"}'})

    def test_login_data_that_cannot_be_protected_is_not_saved(self):
        with (
            mock.patch.object(vault, "protect", side_effect=vault.VaultError("locked")),
            self.assertLogs("solar_monitor.pge", "WARNING") as logs,
        ):
            self.sign_in(self.make(protect=True))
        self.assertIn("(locked); PG&E may ask for a code next time", logs.output[0])
        self.assertFalse((self.dir / "solar.pge-login.json").exists())

    def test_an_unreadable_login_data_file_is_ignored(self):
        path = self.dir / "solar.pge-login.json"
        for text in ("not json", "[1, 2]", "\udcff"):
            with self.subTest(text=text):
                path.write_bytes(text.encode("utf-8", "surrogateescape"))
                self.script.calls.clear()
                status = self.make().sync()
                self.assertEqual(status["state"], "choose")
                self.assertEqual(self.script.calls[0], ("login", None))

    def test_a_wrong_code_keeps_waiting_for_the_right_one(self):
        sync = self.make()
        sync.sync()
        sync.choose("Phone")
        status = sync.submit_code("000000")
        self.assertEqual(status["state"], "code")
        self.assertEqual(status["last_error"], pge_sync.WRONG_CODE)
        self.assertFalse(status["auth_failed"])
        self.assertFalse(self.script.clients[0].closed)
        status = sync.submit_code("123456")
        self.assertEqual((status["state"], status["last_error"]), ("idle", None))
        self.assertEqual(len(self.stored()), 1)

    def test_without_options_pg_e_has_already_sent_the_code(self):
        self.script.options = {}
        sync = self.make()
        self.assertEqual(sync.sync()["state"], "code")
        self.assertEqual(sync.submit_code("123456")["state"], "idle")
        self.assertNotIn("choose", [call[0] for call in self.script.calls])

    def test_a_step_that_fails_ends_the_sign_in(self):
        steps = {"choose": lambda sync: sync.choose("Email"), "code": lambda sync: sync.submit_code("123456")}
        for state, step in steps.items():
            with self.subTest(state):
                self.script.step_error = None
                sync = self.make()
                sync.sync()
                if state == "code":
                    sync.choose("Email")
                self.script.step_error = PgeUnavailable("HTTP Error: 503")
                status = step(sync)
                self.assertEqual(status["state"], "idle")
                self.assertEqual(
                    status["last_error"], "Could not reach PG&E (HTTP Error: 503). Try again later."
                )
                self.assertTrue(self.script.clients[-1].closed)
                with self.assertRaises(Conflict):
                    step(sync)

    def test_login_data_that_cannot_be_saved_does_not_stop_the_pull(self):
        full = OSError(errno.ENOSPC, "No space left on device")
        with (
            mock.patch.object(pge_sync, "write_private", side_effect=full),
            self.assertLogs("solar_monitor.pge", "WARNING") as logs,
        ):
            status = self.sign_in(self.make())
        self.assertIn("(No space left on device); PG&E may ask for a code next time", logs.output[0])
        self.assertEqual((status["last_error"], len(self.stored())), (None, 1))

    def test_a_damaged_status_in_the_database_counts_as_none(self):
        self.save_login_data()
        for text in ("{not json", "[1]"):
            with self.subTest(text), contextlib.closing(store.connect(self.db)) as conn:
                store.set_meta(conn, pge_sync.STATUS_KEY, text)
                conn.commit()
                sync = self.make()
                self.assertIsNone(sync.status()["last_attempt"])
                self.assertEqual(sync.sync()["last_sync"], int(self.clock.now))

    def test_a_pull_before_pg_e_has_published_anything_is_a_success(self):
        self.save_login_data()
        self.script.hours = []
        status = self.make().sync()
        self.assertEqual((status["last_sync"], status["last_error"]), (int(self.clock.now), None))
        self.assertEqual(self.stored(), [])

    def test_steps_that_do_not_fit_are_conflicts_or_bad_input(self):
        sync = self.make()
        with self.assertRaises(Conflict):
            sync.submit_code("123456")
        with self.assertRaises(Conflict):
            sync.choose("Email")
        sync.sync()
        with self.assertRaises(ValueError):
            sync.choose("Fax")
        with self.assertRaises(Conflict):
            sync.submit_code("123456")
        for code in ("12ab56", "123", "12345678901", ""):
            with self.subTest(code=code), self.assertRaises(ValueError):
                sync.submit_code(code)
        sync.choose("Email")
        with self.assertRaises(Conflict):
            sync.choose("Email")
        self.assertEqual([call[0] for call in self.script.calls], ["login", "choose"])

    def test_a_code_nobody_enters_within_10_minutes_is_given_up(self):
        sync = self.make()
        sync.sync()
        sync.choose("Email")
        self.clock.now += 10 * 60 - 1
        self.assertEqual(sync.status()["state"], "code")
        self.clock.now += 1
        status = sync.status()
        self.assertEqual((status["state"], status["last_error"]), ("idle", pge_sync.CODE_TIMED_OUT))
        deadline = time.monotonic() + 5
        while not self.script.clients[0].closed and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.script.clients[0].closed)
        with self.assertRaises(Conflict):
            sync.submit_code("123456")

    def test_pressing_pull_while_a_code_is_awaited_starts_again(self):
        sync = self.make()
        sync.sync()
        status = sync.sync()
        self.assertEqual(status["state"], "choose")
        self.assertEqual(len(self.script.clients), 2)
        self.assertTrue(self.script.clients[0].closed)
        self.assertFalse(self.script.clients[1].closed)

    def test_waiting_for_a_code_clears_the_error_of_the_pull_before(self):
        self.script.login_error = PgeUnavailable("HTTP Error: 503")
        sync = self.make()
        self.assertIsNotNone(sync.sync()["last_error"])
        self.script.login_error = None
        status = sync.sync()
        self.assertEqual((status["state"], status["last_error"]), ("choose", None))

    def test_a_password_rejected_twice_in_a_row_pauses_the_daily_pull_until_a_pull_works(self):
        self.script.login_error = LoginRejected("Login failed: bad password")
        sync = self.make(auto=True)
        status = sync.sync(auto=True)
        self.assertFalse(status["auth_failed"], "once may be a fault on PG&E's side")
        self.assertEqual(status["last_error"], pge_sync.AUTH_FAILED)
        self.assertEqual(status["state"], "idle")
        self.assertTrue(self.script.clients[0].closed)
        self.assertTrue(self.due(sync, self.clock.now + 21 * 3600))
        with self.assertLogs("solar_monitor.pge", "WARNING") as logs:
            status = sync.sync(auto=True)
        self.assertIn("daily pulls are paused", logs.output[0])
        self.assertTrue(status["auth_failed"])
        self.assertFalse(self.due(sync, self.clock.now + 3 * 86400))
        self.script.login_error = None
        self.save_login_data()
        status = sync.sync()
        self.assertFalse(status["auth_failed"])
        self.assertIsNone(status["last_error"])
        self.assertTrue(self.due(sync, self.clock.now + 86400))

    def test_a_success_in_between_starts_the_count_of_rejections_again(self):
        sync = self.make(auto=True)
        self.save_login_data()
        for error in (LoginRejected("Login failed: x"), None, LoginRejected("Login failed: x")):
            self.script.login_error = error
            status = sync.sync(auto=True)
        self.assertFalse(status["auth_failed"])
        self.assertEqual(status["last_error"], pge_sync.AUTH_FAILED)

    def test_restarting_the_service_lifts_the_pause(self):
        """The message says to fix .env and restart the service, so a restart lets the daily
        pull try again.
        """
        self.script.login_error = LoginRejected("Login failed: bad password")
        sync = self.make(auto=True)
        sync.sync()
        self.assertTrue(sync.sync()["auth_failed"])
        sync.close()
        with self.assertLogs("solar_monitor.pge", "INFO"):
            restarted = self.make(auto=True)
        status = restarted.status()
        self.assertFalse(status["auth_failed"])
        self.assertEqual(status["last_error"], pge_sync.AUTH_FAILED, "what happened last stays shown")
        self.assertTrue(self.due(restarted, self.clock.now + 21 * 3600))
        self.assertFalse(restarted.sync(auto=True)["auth_failed"], "the count starts again too")

    def test_pg_e_being_unreachable_is_reported_in_plain_english(self):
        self.save_login_data()
        self.script.hours_error = PgeUnavailable("HTTP Error: 503")
        status = self.make().sync()
        self.assertEqual(status["last_error"], "Could not reach PG&E (HTTP Error: 503). Try again later.")
        self.assertIsNone(status["last_sync"])
        self.assertFalse(status["auth_failed"])
        self.script.hours_error = PgeUnavailable("Fix PGE_ACCOUNT in .env.", retryable=False)
        self.assertEqual(self.make().sync()["last_error"], "Fix PGE_ACCOUNT in .env.")

    def test_a_bug_in_a_pull_is_logged_and_reported_without_raising(self):
        self.save_login_data()
        self.script.hours_error = RuntimeError("boom")
        with self.assertLogs("solar_monitor.pge", "ERROR"):
            status = self.make().sync()
        self.assertEqual((status["state"], status["last_error"]), ("idle", pge_sync.UNEXPECTED))

    def test_a_pull_that_takes_too_long_is_given_up(self):
        self.save_login_data()
        self.script.gate = threading.Event()
        self.addCleanup(self.script.gate.set)
        status = self.make(timeout=0.2).sync()
        expected = "Could not reach PG&E (no answer within 0.2 seconds). Try again later."
        self.assertEqual(status["last_error"], expected)
        self.assertEqual(status["state"], "idle")
        self.assertTrue(self.script.clients[0].closed)

    def test_pulls_asked_for_at_once_share_one_sign_in(self):
        self.save_login_data()
        self.script.gate = threading.Event()
        self.addCleanup(self.script.gate.set)
        sync = self.make()
        results = []
        threads = [threading.Thread(target=lambda: results.append(sync.sync())) for _ in range(3)]
        threads[0].start()
        deadline = time.monotonic() + 5
        while not self.script.calls and time.monotonic() < deadline:
            time.sleep(0.01)
        for thread in threads[1:]:
            thread.start()
        self.assertEqual(sync.status()["state"], "running")
        with self.assertRaises(Conflict):
            sync.submit_code("123456")
        time.sleep(0.1)
        self.script.gate.set()
        for thread in threads:
            thread.join(10)
        self.assertEqual([status["state"] for status in results], ["idle"] * 3)
        self.assertEqual([call[0] for call in self.script.calls], ["login", "hours"])
        self.assertEqual(len(self.script.clients), 1)

    def test_the_daily_pull_never_asks_for_a_code(self):
        sync = self.make(auto=True)
        status = sync.sync(auto=True)
        self.assertEqual(status["state"], "idle")
        self.assertTrue(status["needs_code"])
        self.assertEqual([call[0] for call in self.script.calls], ["login"])
        self.assertTrue(self.script.clients[0].closed)
        self.assertFalse(self.due(sync, self.clock.now + 3 * 86400))
        sync.sync()
        sync.choose("Email")
        status = sync.submit_code("123456")
        self.assertFalse(status["needs_code"])

    def test_a_right_code_is_remembered_before_the_hours_come(self):
        sync = self.make(auto=True)
        sync.sync(auto=True)
        sync.sync()
        sync.choose("Email")
        self.script.hours_error = OSError("no answer")
        status = sync.submit_code("123456")
        self.assertIsNotNone(status["last_error"])
        self.assertFalse(status["needs_code"])

    def test_the_daily_pull_leaves_a_sign_in_waiting_for_a_code_alone(self):
        sync = self.make(auto=True)
        sync.sync()
        status = sync.sync(auto=True)
        self.assertEqual(status["state"], "choose")
        self.assertEqual(len(self.script.clients), 1)

    def test_when_the_daily_pull_is_due(self):
        sync = self.make(auto=True)
        morning = local_ts(2026, 11, 20, 6)
        self.assertTrue(self.due(sync, morning))
        self.assertFalse(self.due(sync, morning - 1), "not before 6 AM")
        self.save_login_data()
        self.clock.now = local_ts(2026, 11, 20, 12)
        sync.sync(auto=True)
        self.assertFalse(
            self.due(sync, self.clock.now + 20 * 3600 - 1), "not within 20 hours of the last try"
        )
        self.assertTrue(self.due(sync, self.clock.now + 1))
        self.assertFalse(self.due(self.make(auto=False), morning + 2 * 86400), "only with auto")
        self.assertFalse(self.due(self.make(auto=True, problem="install opower"), morning + 2 * 86400))

    def test_without_opower_nothing_is_tried_and_the_status_says_why(self):
        sync = self.make(problem=pge.INSTALL_HINT)
        status = sync.sync()
        self.assertEqual(status["problem"], pge.INSTALL_HINT)
        self.assertEqual((status["state"], status["last_attempt"]), ("idle", None))
        self.assertEqual(self.script.clients, [])

    def test_the_window_starts_45_days_back_or_at_the_pvs_s_first_reading(self):
        self.save_login_data()
        sync = self.make()
        sync.sync()
        _, start, end = self.script.calls[-1]
        self.assertEqual(end.timestamp(), self.clock.now)
        self.assertEqual(start.timestamp(), self.clock.now - 45 * 86400)
        with contextlib.closing(store.connect(self.db)) as conn:
            write_grid(conn, local_ts(2026, 11, 12, 15), [(1.0, 0.0)])
        sync.sync()
        _, start, _ = self.script.calls[-1]
        self.assertEqual(start, datetime(2026, 11, 12, tzinfo=LA))

    def test_a_full_pull_asks_for_10_years_also_after_a_code(self):
        sync = self.make()
        with contextlib.closing(store.connect(self.db)) as conn:
            write_grid(conn, local_ts(2026, 11, 12, 15), [(1.0, 0.0)])
        self.assertEqual(sync.sync(full=True)["state"], "choose")
        sync.choose("Email")
        status = sync.submit_code("123456")
        self.assertEqual(self.script.calls[-1][1].timestamp(), self.clock.now - 3650 * 86400)
        self.assertEqual(status["last_full_sync"], int(self.clock.now))
        self.clock.now += 60
        status = sync.sync()
        self.assertEqual(self.script.calls[-1][1], datetime(2026, 11, 12, tzinfo=LA))
        self.assertEqual(status["last_full_sync"], int(self.clock.now) - 60, "the next pull is a usual one")

    def test_a_new_code_keeps_the_full_pull(self):
        sync = self.make()
        sync.sync(full=True)
        self.assertIsNotNone(self.sign_in(sync)["last_full_sync"])

    def test_a_full_pull_asked_for_during_a_usual_one_runs_after_it(self):
        self.save_login_data()
        self.script.gate = threading.Event()
        self.addCleanup(self.script.gate.set)
        sync = self.make()
        threads = [threading.Thread(target=sync.sync, kwargs={"full": full}) for full in (False, True)]
        threads[0].start()
        deadline = time.monotonic() + 5
        while not self.script.calls and time.monotonic() < deadline:
            time.sleep(0.01)
        threads[1].start()
        time.sleep(0.1)
        self.script.gate.set()
        for thread in threads:
            thread.join(10)
        starts = [call[1].timestamp() for call in self.script.calls if call[0] == "hours"]
        self.assertEqual(starts, [self.clock.now - days * 86400 for days in (45, 3650)])

    def test_a_full_pull_that_fails_is_not_counted(self):
        self.save_login_data()
        self.script.hours_error = PgeUnavailable("down")
        self.assertIsNone(self.make().sync(full=True)["last_full_sync"])

    def test_a_new_pull_replaces_revised_hours(self):
        self.save_login_data()
        sync = self.make()
        sync.sync()
        self.script.hours = [dataclasses.replace(self.script.hours[0], net_kwh=-0.5, cost=None)]
        sync.sync()
        self.assertEqual(self.stored(), [(local_ts(2026, 11, 10, 8), -0.5, None)])

    def test_secrets_never_reach_the_log_or_the_status(self):
        with self.assertLogs("solar_monitor.pge", "DEBUG") as logs:
            sync = self.make()
            self.sign_in(sync)
            status = sync.status()
        text = "\n".join(logs.output) + json.dumps(status)
        self.assertNotIn("123456", text)
        self.assertNotIn("t1", text)
        self.assertIn("PG&E: stored 1 hours (2026-11-10 08:00 .. 2026-11-10 08:00)", text)


@unittest.skipUnless(HAS_OPOWER, "the opower package is not installed")
class OpowerClientTests(unittest.TestCase):
    """``OpowerClient`` against a stand-in for ``opower.Opower`` (nothing goes over the network)."""

    def setUp(self):
        import opower

        self.opower = opower
        self.created = []
        self.login_error = None
        self.reads = []
        self.handler = FakeHandler()
        self.accounts = [self.account("1111222233", "ELEC"), self.account("9999888877", "GAS")]
        self.enterContext(mock.patch("opower.Opower", self.fake_opower))

    def account(self, number: str, meter: str, resolution: str = "HOUR"):
        opower = self.opower
        return opower.Account(
            customer=opower.opower.Customer(uuid="c1"),
            uuid=f"u-{number}",
            utility_account_id=number,
            id=number,
            meter_type=opower.MeterType(meter),
            read_resolution=opower.ReadResolution(resolution),
        )

    def fake_opower(self, session, utility, username, password, totp, login_data):
        test = self

        class Fake:
            async def async_login(self):
                if test.login_error is not None:
                    raise test.login_error
                if not login_data:
                    raise test.opower.MfaChallenge("PG&E MFA required", test.handler)

            async def async_get_accounts(self):
                return test.accounts

            async def async_get_cost_reads(self, account, aggregate_type, start, end):
                test.cost_reads_call = (account, aggregate_type, start, end)
                return test.reads

        self.created.append((utility, username, password, login_data))
        return Fake()

    def run_client(self, steps, account=None):
        """Run ``steps(client)`` in a fresh event loop, closing the client afterwards."""

        async def scenario():
            client = OpowerClient("user@example.com", "secret pw", account)
            try:
                return await steps(client)
            finally:
                await client.close()

        return asyncio.run(scenario())

    def sign_in(self) -> None:
        """Sign in with saved login data, which skips the code."""
        self.run_client(lambda client: client.login({"saved": True}))

    def pull(self, account=None, window=(datetime(2026, 11, 1, tzinfo=LA), datetime(2026, 11, 2, tzinfo=LA))):
        """Sign in and pull ``window``: the hours."""

        async def steps(client):
            await client.login({"saved": True})
            return await client.hours(*window)

        return self.run_client(steps, account)

    def test_a_code_challenge_becomes_needs_code_and_the_code_returns_login_data(self):
        async def steps(client):
            with self.assertRaises(NeedsCode) as caught:
                await client.login(None)
            self.assertEqual(caught.exception.options, {"Email": "u***@example.com"})
            await client.choose("Email")
            data = await client.submit_code("123456")
            await client.login(data)
            return data

        self.assertEqual(self.run_client(steps), {"validationCookie": "v"})
        self.assertEqual(self.handler.calls, [("select", "Email"), ("submit", "123456")])
        self.assertEqual(self.created[0], ("pge", "user@example.com", "secret pw", None))
        self.assertEqual(self.created[1][3], {"validationCookie": "v"})

    def test_a_wrong_code_is_login_rejected_and_can_be_tried_again(self):
        self.handler.right_code = "654321"

        async def steps(client):
            with self.assertRaises(NeedsCode):
                await client.login(None)
            with self.assertRaises(LoginRejected):
                await client.submit_code("123456")
            return await client.submit_code("654321")

        self.assertEqual(self.run_client(steps), {"validationCookie": "v"})

    def test_opower_errors_become_this_apps_errors(self):
        import aiohttp
        from opower.exceptions import ApiException

        cases = (
            (self.opower.InvalidAuth("Login failed: wrong"), LoginRejected, "Login failed: wrong"),
            (
                self.opower.InvalidAuth("Failed to retrieve Opower token after login."),
                PgeUnavailable,
                "Failed to retrieve Opower token after login.",
            ),
            (self.opower.CannotConnect("PG&E is down"), PgeUnavailable, "PG&E is down"),
            (aiohttp.ClientConnectionError("no route"), PgeUnavailable, "no route"),
            (
                caused_by(self.opower.CannotConnect(TimeoutError()), TimeoutError()),
                PgeUnavailable,
                "no answer in time",
            ),
            (
                caused_by(ApiException("Client Error: ", url="https://x.example/"), TimeoutError()),
                PgeUnavailable,
                "no answer in time",
            ),
            (
                self.opower.CannotConnect("Could not fetch utility accounts: 2222222222, 6666666666"),
                PgeUnavailable,
                "Could not fetch utility accounts: account ending 2222, account ending 6666",
            ),
            (ApiException("HTTP Error: 500", url="https://x.example/"), PgeUnavailable, "HTTP Error: 500"),
            (KeyError("actions"), PgeUnavailable, "an unexpected reply from PG&E (KeyError)"),
        )
        for error, expected, message in cases:
            with self.subTest(error=repr(error)):
                self.login_error = error
                with self.assertRaises(expected) as caught:
                    self.sign_in()
                self.assertEqual(str(caught.exception), message)

    def test_a_certificate_python_cannot_check_is_a_setup_problem_that_says_what_to_run(self):
        import aiohttp
        from opower.exceptions import ApiException

        def through_opower(wrapper, cause):
            return caused_by(wrapper(cause), cause)

        cert = certificate_error()
        chains = {
            "wrapped by opower's sign-in": through_opower(self.opower.CannotConnect, cert),
            "wrapped by opower's data requests": caused_by(
                ApiException(f"Client Error: {cert}", url="https://pge.opower.com/ei/x?token=t"), cert
            ),
            "wrapped by opower's code step": caused_by(
                self.opower.CannotConnect(f"MFA option selection failed: {cert}"), cert
            ),
            "aiohttp's own": cert,
            "only the ssl module's": through_opower(self.opower.CannotConnect, unverified_certificate()),
        }
        for name, error in chains.items():
            with self.subTest(name):
                self.login_error = error
                with self.assertRaises(PgeUnavailable) as caught:
                    self.sign_in()
                self.assertFalse(caught.exception.retryable)
                self.assertEqual(str(caught.exception), pge.CERTIFICATE_HINT)
        key = types.SimpleNamespace(host="myaccount.pge.com", port=443, is_ssl=True, ssl=True)
        handshake = ssl.SSLError(1, "[SSL: SSLV3_ALERT_HANDSHAKE_FAILURE] handshake failure")
        refused = aiohttp.ClientConnectorSSLError(key, handshake)
        self.login_error = through_opower(self.opower.CannotConnect, refused)
        with self.assertRaises(PgeUnavailable) as caught:
            self.sign_in()
        self.assertTrue(caught.exception.retryable, "other secure-connection trouble is worth trying again")
        self.assertNotEqual(str(caught.exception), pge.CERTIFICATE_HINT)

    def test_the_places_to_send_a_code_are_shown_without_stray_spaces(self):
        self.handler.options = {"Email": "u***@example.com\n", "Phone": " (***)***-0721", "Text": "  "}

        async def steps(client):
            with self.assertRaises(NeedsCode) as caught:
                await client.login(None)
            await client.choose("Phone")
            return caught.exception.options

        options = self.run_client(steps)
        self.assertEqual(options, {"Email": "u***@example.com", "Phone": "(***)***-0721", "Text": "Text"})
        self.assertEqual(self.handler.calls, [("select", "Phone")], "the id goes back to PG&E as it came")

    def test_hourly_reads_of_the_electric_account_become_hours(self):
        tz = timezone(timedelta(hours=-8))
        start = datetime(2026, 11, 10, 8, tzinfo=tz)
        quarter = timedelta(minutes=15)
        cost_read = self.opower.CostRead
        self.reads = [cost_read(start + quarter * i, start + quarter * (i + 1), 0.5, 0.1) for i in range(4)]
        window = (datetime(2026, 10, 1, tzinfo=LA), datetime(2026, 11, 20, tzinfo=LA))
        hours = self.pull(window=window)
        self.assertEqual(
            [(h.start, h.net_kwh, h.imported_kwh, h.cost) for h in hours],
            [(local_ts(2026, 11, 10, 8), 2.0, None, 0.4)],
        )
        account, aggregate, *dates = self.cost_reads_call
        self.assertEqual(account.utility_account_id, "1111222233")
        self.assertEqual(aggregate, self.opower.AggregateType.HOUR)
        self.assertEqual(tuple(dates), window)

    def test_the_account_comes_from_pge_account_or_is_the_first_electric_one(self):
        self.accounts = [self.account("1111222233", "ELEC"), self.account("4444555566", "ELEC")]
        cases = (
            (None, "1111222233"),
            ("5566", "4444555566"),
            ("4444-5555 66", "4444555566"),
            ("1111222233", "1111222233"),
        )
        for wanted, number in cases:
            with self.subTest(wanted=wanted):
                if wanted is None:
                    with self.assertLogs("solar_monitor.pge", "WARNING") as logs:
                        self.pull(wanted)
                    self.assertIn("2 electric accounts", logs.output[0])
                    self.assertNotIn("1111222233", logs.output[0])
                else:
                    self.pull(wanted)
                self.assertEqual(self.cost_reads_call[0].utility_account_id, number)

    def test_an_account_that_does_not_match_is_a_setup_problem(self):
        self.accounts = [self.account("1111222233", "ELEC"), self.account("4444555533", "ELEC")]
        for wanted in ("7777", "33"):
            with self.subTest(wanted=wanted):
                with self.assertRaises(PgeUnavailable) as caught:
                    self.pull(wanted)
                self.assertFalse(caught.exception.retryable)
                message = str(caught.exception)
                self.assertIn("PGE_ACCOUNT", message)
                self.assertIn("account ending 2233, account ending 5533", message)
                self.assertNotIn("1111222233", message)

    def test_no_electric_account_or_only_daily_data_is_a_setup_problem(self):
        for accounts, expected in (
            ([self.account("9999888877", "GAS")], "no electric account"),
            ([self.account("1111222233", "ELEC", "DAY")], "only daily readings"),
        ):
            with self.subTest(expected=expected):
                self.accounts = accounts
                with self.assertRaises(PgeUnavailable) as caught:
                    self.pull()
                self.assertFalse(caught.exception.retryable)
                self.assertIn(expected, str(caught.exception))

    def test_the_password_is_never_in_the_clients_repr(self):
        self.assertNotIn("secret pw", repr(OpowerClient("user@example.com", "secret pw")))


SECRET_SID = "00DSESSIONSECRET0123456789"
FRONTDOOR = f"https://myaccount.pge.com/frontdoor.jsp?sid={SECRET_SID}&retURL=%2Fmyaccount%2Fs%2F"


@unittest.skipUnless(HAS_OPOWER, "the opower package is not installed")
class RealOpowerSignInTests(unittest.TestCase):
    """``OpowerClient`` through opower's real PG&E sign-in, with only its web requests replaced (no network).

    opower raises ``InvalidAuth`` for more than a wrong password; only PG&E's own answer to
    the password may count as one, and no error may carry the session token of PG&E's redirect.
    """

    def setUp(self):
        import aiohttp
        import opower.utilities.pge as opower_pge

        self.aiohttp = aiohttp
        self.login_answer = self.answer(FRONTDOOR)
        self.connect_error = None
        self.page_status = None
        self.aura_cookie = True
        self.page = "<html>maintenance</html>"
        self.enterContext(mock.patch.object(opower_pge, "_aura_apex_action_execute", self.aura))
        self.enterContext(mock.patch.object(aiohttp.ClientSession, "_request", self.request()))

    @staticmethod
    def answer(message: str) -> dict:
        """PG&E's answer to the password: a redirect to follow when it took it, else why not."""
        return {"state": "SUCCESS", "returnValue": {"returnValue": {"retMessage": message}}}

    async def aura(self, session, body):
        method = body["message"]["actions"][0]["params"]["method"]
        return {"actions": [self.login_answer if method == "login" else {"state": "SUCCESS"}]}

    def request(self):
        test = self

        class Page:
            async def text(self):
                return test.page

        async def request(session, method, url, **kwargs):
            from multidict import CIMultiDict, CIMultiDictProxy
            from yarl import URL

            if test.connect_error is not None:
                raise test.connect_error
            if test.page_status is not None:
                info = test.aiohttp.RequestInfo(URL(url), method, CIMultiDictProxy(CIMultiDict()), URL(url))
                raise test.aiohttp.ClientResponseError(info, (), status=test.page_status, message="Error")
            if test.aura_cookie:
                site = URL("https://myaccount.pge.com/")
                session.cookie_jar.update_cookies({"__Host-ERIC_PROD1": "aura"}, site)
            return Page()

        return request

    def sign_in(self):
        async def scenario():
            client = OpowerClient("user@example.com", "secret pw")
            try:
                await client.login({"browsercookie": "b", "validationCookie": "v"})
            finally:
                await client.close()

        asyncio.run(scenario())

    def outcome(self) -> Exception:
        with self.assertRaises((LoginRejected, PgeUnavailable)) as caught:
            self.sign_in()
        return caught.exception

    def pull(self) -> tuple[dict, str]:
        """The status after a pull through ``PgeSync``, and everything that was logged meanwhile."""
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "solar.db"
            store.connect(db).close()
            sync = PgeSync(db, LA, lambda: OpowerClient("user@example.com", "secret pw"), timeout=20)
            try:
                with self.assertLogs(level="DEBUG") as logs:
                    return sync.sync(), "\n".join(logs.output)
            finally:
                sync.close()

    def test_pg_e_turning_down_the_password_is_a_rejection(self):
        self.login_answer = self.answer("Invalid login")
        error = self.outcome()
        self.assertIsInstance(error, LoginRejected)
        self.assertEqual(str(error), "Login failed: Invalid login")

    def test_a_sign_in_that_pg_e_could_not_run_is_not_a_rejection(self):
        failures = {
            "with PG&E's errors": {"error": [{"message": "An internal server error has occurred"}]},
            "without a reason": {},
        }
        for name, failure in failures.items():
            with self.subTest(name):
                self.login_answer = {"state": "ERROR", **failure}
                error = self.outcome()
                self.assertIsInstance(error, PgeUnavailable)
                self.assertTrue(error.retryable)

    def test_trouble_after_pg_e_took_the_password_is_not_a_rejection(self):
        cases = {
            "the sign-in page answers 403": dict(page_status=403),
            "no Aura token after the sign-in": dict(aura_cookie=False),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.page_status, self.aura_cookie = None, True
                for key, value in change.items():
                    setattr(self, key, value)
                error = self.outcome()
                self.assertIsInstance(error, PgeUnavailable)
                self.assertTrue(error.retryable)
        with self.subTest("no Opower token on the data page"):
            self.page_status, self.aura_cookie = None, True
            with self.assertLogs("opower", "ERROR"):
                error = self.outcome()
            self.assertIsInstance(error, PgeUnavailable)
            self.assertEqual(str(error), "Failed to retrieve Opower token after login.")

    def test_an_error_answer_names_only_the_host(self):
        for status in (403, 503):
            with self.subTest(status=status):
                self.page_status = status
                error = self.outcome()
                self.assertEqual(str(error), f"myaccount.pge.com answered with error {status}")

    def test_the_session_token_of_pg_e_s_redirect_never_reaches_the_status_or_the_log(self):
        self.page_status = 503
        status, log = self.pull()
        expected = "Could not reach PG&E (myaccount.pge.com answered with error 503). Try again later."
        self.assertEqual(status["last_error"], expected)
        self.assertNotIn(SECRET_SID, log + json.dumps(status))

    def test_the_session_token_is_cut_from_every_form_of_address(self):
        redirect = self.aiohttp.NonHttpUrlRedirectClientError(f"pge://open?sid={SECRET_SID}")
        cases = {
            "a redirect to another app": dict(connect_error=redirect),
            "an address without its host": dict(
                login_answer=self.answer(f"/secur/frontdoor.jsp?sid={SECRET_SID}")
            ),
        }
        for name, change in cases.items():
            with self.subTest(name), mock.patch.multiple(self, **change):
                status, log = self.pull()
                self.assertNotIn(SECRET_SID, log + json.dumps(status))

    def test_a_traceback_of_a_failed_sign_in_has_no_session_token(self):
        self.page_status = 503
        self.assertNotIn(SECRET_SID, "".join(traceback.format_exception(self.outcome())))

    def test_a_python_without_certificates_is_told_how_to_install_them(self):
        self.connect_error = certificate_error()
        status, log = self.pull()
        self.assertEqual(status["last_error"], pge.CERTIFICATE_HINT)
        self.assertNotIn("CERTIFICATE_VERIFY_FAILED", log + json.dumps(status))
        self.assertIn(pge.CERTIFICATE_HINT, log)

    def test_pg_e_s_places_to_send_a_code_come_without_stray_spaces(self):
        """As seen on pge.com: the phone number came with a space in front of it."""
        mfa = {"retMessage": "verifymfa :", "EmailVal": "k***@example.com", "PhoneVal": " (***)***-0721"}
        self.login_answer = {"state": "SUCCESS", "returnValue": {"returnValue": mfa}}

        async def scenario():
            client = OpowerClient("user@example.com", "secret pw")
            try:
                with self.assertRaises(NeedsCode) as caught:
                    await client.login(None)
                return caught.exception.options
            finally:
                await client.close()

        self.assertEqual(asyncio.run(scenario()), {"Email": "k***@example.com", "Phone": "(***)***-0721"})

    def test_a_reply_of_another_shape_when_choosing_where_the_code_goes_is_pg_e_s_trouble(self):
        mfa = {"retMessage": "verifymfa :", "EmailVal": "k***@example.com"}
        self.login_answer = {"state": "SUCCESS", "returnValue": {"returnValue": mfa}}
        null_message = {"returnValue": {"returnValue": {"retMessage": None}}}

        async def scenario(actions: list):
            client = OpowerClient("user@example.com", "secret pw")
            try:
                with self.assertRaises(NeedsCode):
                    await client.login(None)
                with mock.patch("opower.utilities.pge._aura_apex_action_execute") as aura:
                    aura.return_value = {"actions": actions}
                    await client.choose("Email")
            finally:
                await client.close()

        for actions, kind in (([], "IndexError"), ([null_message], "AttributeError")):
            with self.subTest(kind):
                with self.assertRaises(PgeUnavailable) as caught:
                    asyncio.run(scenario(actions))
                self.assertEqual(str(caught.exception), f"an unexpected reply from PG&E ({kind})")

    def test_opower_s_own_warnings_are_kept_out_of_the_log(self):
        """opower's warnings can carry PG&E's raw replies and name full account numbers
        ("Could not get an Opower token for billing account ..."); the app logs its own summary of
        every failure instead.
        """
        import opower.utilities.pge as opower_pge

        OpowerClient("user@example.com", "secret pw")
        with self.assertNoLogs(level="WARNING"):
            opower_pge._LOGGER.warning("Could not get an Opower token for billing account %s", "1234567890-5")
        with self.assertLogs(level="ERROR"):
            opower_pge._LOGGER.error("Could not find Opower token in page content.")


class ReasonTests(unittest.TestCase):
    def test_addresses_are_cut_to_their_host(self):
        text = f"Client Error: 200, message='Attempt to decode JSON', url='{FRONTDOOR}'"
        self.assertEqual(
            pge._reason(ValueError(text), LookupError),
            "Client Error: 200, message='Attempt to decode JSON', url='myaccount.pge.com'",
        )

    def test_an_error_answer_wrapped_by_opower_is_found(self):
        class Answer(Exception):
            def __init__(self, status):
                super().__init__(f"{status}, message='x', url='{FRONTDOOR}'")
                self.status = status
                self.request_info = mock.Mock(real_url=mock.Mock(host="pge.opower.com"))

        wrapped = RuntimeError(Answer(500))
        self.assertEqual(pge._reason(wrapped, Answer), "pge.opower.com answered with error 500")
        try:
            raise RuntimeError("Client Error") from Answer(200)
        except RuntimeError as chained:
            self.assertEqual(pge._reason(chained, Answer), "an unexpected reply from pge.opower.com")


class FakeHandler:
    """A stand-in for opower's PG&E MFA handler."""

    def __init__(self):
        self.calls = []
        self.right_code = "123456"
        self.options = {"Email": "u***@example.com"}

    async def async_get_mfa_options(self):
        return dict(self.options)

    async def async_select_mfa_option(self, option_id):
        self.calls.append(("select", option_id))

    async def async_submit_mfa_code(self, code):
        self.calls.append(("submit", code))
        import opower

        if code != self.right_code:
            raise opower.InvalidAuth("Invalid MFA code: failure")
        return {"validationCookie": "v"}


class MissingOpowerTests(unittest.TestCase):
    def test_without_opower_the_problem_names_the_install_command(self):
        with mock.patch.dict(sys.modules, {"opower": None}):
            self.assertEqual(pge.opower_problem(), pge.INSTALL_HINT)

            async def steps():
                await OpowerClient("u", "p").login(None)

            with self.assertRaises(PgeUnavailable) as caught:
                asyncio.run(steps())
        self.assertFalse(caught.exception.retryable)
        self.assertIn("-m pip install opower", str(caught.exception))

    def test_a_dependency_of_opower_that_fails_while_loading_is_a_problem_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "aiohttp.py").write_text("raise RuntimeError('built for another Python')\n")
            with mock.patch.dict(sys.modules), mock.patch.object(sys, "path", [tmp, *sys.path]):
                sys.modules.pop("aiohttp", None)
                self.assertEqual(pge.opower_problem(), pge.INSTALL_HINT)

    @unittest.skipUnless(HAS_OPOWER, "the opower package is not installed")
    def test_with_opower_there_is_no_problem(self):
        self.assertIsNone(pge.opower_problem())


class DemoClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.db = Path(tmp.name) / "demo.db"
        simulate.generate(cls.db, days=6, tz_name="America/Los_Angeles", end_ts=NOW)

    def client(self) -> DemoClient:
        return DemoClient(self.db, LA, clock=lambda: NOW)

    def test_the_pretend_pg_e_asks_for_code_123456(self):
        async def steps():
            client = self.client()
            with self.assertRaises(NeedsCode) as caught:
                await client.login(None)
            self.assertEqual(caught.exception.options, pge.DEMO_OPTIONS)
            await client.choose("Email")
            with self.assertRaises(LoginRejected):
                await client.submit_code("111111")
            data = await client.submit_code("123456")
            await client.login(data)
            return data

        self.assertEqual(asyncio.run(steps()), {"demo": True})

    def test_hours_lag_behind_and_show_one_reversed_afternoon(self):
        start, end = datetime.fromtimestamp(NOW - 5 * 86400, LA), datetime.fromtimestamp(NOW, LA)
        client = self.client()
        hours = asyncio.run(client.hours(start, end))
        self.assertGreater(len(hours), 24 * 3)
        self.assertLessEqual(hours[-1].end, NOW - pge.DEMO_LAG_SECONDS)
        self.assertGreaterEqual(hours[0].start, start.timestamp())
        self.assertEqual(asyncio.run(self.client().hours(start, end)), hours, "the same every time")
        conn = sqlite3.connect(f"{self.db.as_uri()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        with tempfile.TemporaryDirectory() as tmp:
            copy = store.connect(Path(tmp) / "copy.db")
            try:
                conn.backup(copy)
                store.upsert_utility_hours(copy, [dataclasses.asdict(hour) for hour in hours], NOW)
                report = pge_view.pge_report(copy, LA, NOW, idle_status(), billing.Household())
            finally:
                copy.close()
        self.assertIn(report["summary"]["flagged"], (2, 3))
        self.assertEqual({hour["kind"] for hour in report["flagged"]}, {"reversed"})
        for hour in report["flagged"]:
            self.assertAlmostEqual(hour["diff"], -pge.DEMO_CHARGER_KWH, delta=0.5)
            self.assertIn(datetime.fromtimestamp(hour["start"], LA).hour, pge.DEMO_AFTERNOON)
        self.assertIsNotNone(report["summary"]["pge_cost"])
        self.assertIsNotNone(report["summary"]["app_cost"])

    def test_nothing_is_published_for_the_last_36_hours(self):
        start = datetime.fromtimestamp(NOW - 30 * 3600, LA)
        self.assertEqual(asyncio.run(self.client().hours(start, datetime.fromtimestamp(NOW, LA))), [])


if __name__ == "__main__":
    unittest.main()

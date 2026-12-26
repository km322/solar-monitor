"""Storage rules: livedata vs meter fallback, raw retention, and the windowed counter read."""

import contextlib
import json
import sqlite3
import tempfile
import unittest
import zlib
from pathlib import Path

from solar_monitor import store
from solar_monitor.energy import PRIOR_SAMPLES
from tests.helpers import DatabaseTestCase, iso, readings

TS = 1_780_000_000


class SiteValueTests(unittest.TestCase):
    def test_stale_livedata_falls_back_to_meters(self):
        data = readings(TS, pv_kw=2.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        row = store.site_values(data["livedata"], data["meters"], TS + 3600)
        self.assertEqual(row["source"], "meters")
        self.assertEqual(row["pv_p"], 2.0)
        self.assertEqual(row["net_p"], -1.0)
        self.assertAlmostEqual(row["site_load_p"], 1.0)
        self.assertEqual(row["site_load_en"], 50.0)
        self.assertEqual((row["ess_p"], row["soc"], row["ess_en"]), (None, None, None))

    def test_millisecond_livedata_time(self):
        data = readings(TS, pv_kw=2.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        data["livedata"]["/sys/livedata/time"] = str(TS * 1000)
        self.assertEqual(store.site_values(data["livedata"], data["meters"], TS)["source"], "livedata")

    def test_without_a_consumption_meter_the_home_and_grid_are_unknown(self):
        data = readings(TS, pv_kw=2.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        row = store.site_values({}, data["meters"][:1], TS)
        self.assertEqual((row["pv_p"], row["pv_en"], row["pvs_time"]), (2.0, 100.0, TS))
        for name in ("net_p", "site_load_p", "net_en", "site_load_en"):
            self.assertIsNone(row[name], name)
        self.assertIsNone(store.site_values({}, data["meters"][1:], TS), "no production meter")
        self.assertIsNone(store.site_values({}, [], TS))

    def test_livedata_freshness_boundary_is_twenty_minutes(self):
        data = readings(TS, pv_kw=2.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        fresh = store.site_values(data["livedata"], data["meters"], TS + 19 * 60)
        self.assertEqual((fresh["source"], fresh["pv_en"]), ("livedata", 100.0))
        self.assertEqual(
            store.site_values(data["livedata"], data["meters"], TS + 21 * 60)["source"], "meters"
        )


class ConnectTests(unittest.TestCase):
    def test_a_file_that_is_not_a_database_is_an_error_and_left_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "solar.db"
            path.write_bytes(b"not a database " * 100)
            with self.assertRaises(sqlite3.DatabaseError):
                store.connect(path)
            self.assertEqual(path.read_bytes(), b"not a database " * 100)

    def test_an_older_database_gets_the_table_it_lacks_and_keeps_its_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "solar.db"
            with contextlib.closing(store.connect(path)) as conn:
                store.set_meta(conn, "host", "192.168.1.50")
                conn.execute("DROP TABLE utility_hours")
                conn.commit()
            with contextlib.closing(store.connect(path)) as conn:
                self.assertEqual(store.get_meta(conn, "host"), "192.168.1.50")
                self.assertEqual(conn.execute("SELECT * FROM utility_hours").fetchall(), [])


class PollStatusTests(DatabaseTestCase):
    def test_no_polls_yet(self):
        self.assertIsNone(store.poll_status(self.conn))

    def test_the_newest_poll_and_the_newest_good_one(self):
        for ts, ok, error in (
            (100, 1, None),
            (200, 1, None),
            (300, 0, "PVSUnreachable: x"),
            (250, 0, "older"),
        ):
            self.conn.execute(
                "INSERT INTO polls (ts, host, ok, error) VALUES (?, 'h', ?, ?)", (ts, ok, error)
            )
        self.assertEqual(
            store.poll_status(self.conn),
            {"ts": 300, "ok": False, "error": "PVSUnreachable: x", "last_good": 200},
        )

    def test_failures_only(self):
        self.conn.execute("INSERT INTO polls (ts, host, ok, error) VALUES (100, 'h', 0, 'e')")
        self.assertEqual(
            store.poll_status(self.conn), {"ts": 100, "ok": False, "error": "e", "last_good": None}
        )


class RecordPollTests(DatabaseTestCase):
    def test_every_live_value_goes_to_its_own_column(self):
        names = ("pv_p", "net_p", "site_load_p", "ess_p", "soc", "pv_en", "net_en", "site_load_en", "ess_en")
        values = {name: float(number) for number, name in enumerate(names, 1)}
        livedata = {f"/sys/livedata/{name}": str(value) for name, value in values.items()}
        livedata["/sys/livedata/time"] = str(TS - 30)
        store.record_poll(self.conn, TS, "h", {"livedata": livedata})
        row = dict(self.conn.execute("SELECT * FROM site").fetchone())
        self.assertEqual(row, {"ts": TS, "source": "livedata", "pvs_time": TS - 30, **values})

    def test_a_reading_already_stored_is_not_new(self):
        data = readings(TS, 1, 1, 100, 50, 0, {"A": (0.3, 10.0), "B": (0.3, 20.0)})
        self.assertEqual(store.record_poll(self.conn, TS, "h", data), {"panels": 2, "meters": 2})
        data["inverters"][0]["msmtEps"] = iso(TS + 300)
        self.assertEqual(store.record_poll(self.conn, TS + 60, "h", data), {"panels": 1, "meters": 0})

    def test_a_device_without_a_serial_or_a_time_is_left_out(self):
        data = readings(TS, 1, 1, 100, 50, 0, {"A": (0.3, 10.0), "B": (0.3, 20.0)})
        del data["meters"][0]["sn"], data["inverters"][0]["sn"]
        data["meters"][1]["msmtEps"] = data["inverters"][1]["msmtEps"] = "yesterday"
        self.assertEqual(store.record_poll(self.conn, TS, "h", data), {"panels": 0, "meters": 0})

    def test_a_failed_poll_stores_no_readings(self):
        data = readings(TS, 1, 1, 100, 50, 0, {"A": (0.3, 10.0)})
        self.assertEqual(
            store.record_poll(self.conn, TS, "h", data, "PVSError: x"), {"panels": 0, "meters": 0}
        )
        self.assertIsNone(self.conn.execute("SELECT 1 FROM site").fetchone())
        poll = self.conn.execute("SELECT ok, error, sw_rev FROM polls").fetchone()
        self.assertEqual(tuple(poll), (0, "PVSError: x", "2025.09.04.61845"))


class RawRetentionTests(DatabaseTestCase):
    def test_old_raw_bodies_pruned_but_parsed_rows_kept(self):
        old = TS - (store.RAW_RETENTION_DAYS + 1) * 86400
        for ts in (old, TS):
            self.poll(ts, pv_kw=1, load_kw=1, pv_en=1, load_en=1, net_en=0)
        store.prune_raw(self.conn, TS)
        rows = self.conn.execute("SELECT ts, raw IS NULL FROM polls ORDER BY ts").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(old, 1), (TS, 0)])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM site").fetchone()[0], 2)
        latest = self.conn.execute("SELECT * FROM polls WHERE ts = ?", (TS,)).fetchone()
        self.assertIn("livedata", json.loads(zlib.decompress(latest["raw"])))


class WindowSampleTests(DatabaseTestCase):
    """Ten site readings 5 minutes apart, read through a window over the middle four."""

    def setUp(self):
        super().setUp()
        self.times = [TS + i * 300 for i in range(10)]
        for i, ts in enumerate(self.times):
            self.poll(ts, pv_kw=1, load_kw=1, pv_en=100 + i, load_en=50, net_en=0)

    def test_three_samples_before_the_window_and_one_after(self):
        self.assertEqual(PRIOR_SAMPLES, 3)
        rows = store.window_samples(
            self.conn, "site", "ts", ("pv_en", "source"), self.times[4], self.times[7]
        )
        self.assertEqual([r[0] for r in rows], self.times[1:9])
        self.assertEqual(rows[0], (self.times[1], 101.0, "livedata"))

    def test_window_at_the_edges_of_the_data(self):
        rows = store.window_samples(self.conn, "site", "ts", ("pv_en",), self.times[0] - 600, self.times[1])
        self.assertEqual([r[0] for r in rows], self.times[:3])
        rows = store.window_samples(self.conn, "site", "ts", ("pv_en",), self.times[8], self.times[9] + 600)
        self.assertEqual([r[0] for r in rows], self.times[5:])

    def test_where_narrows_every_part(self):
        rows = store.window_samples(
            self.conn,
            "meter_readings",
            "msmt",
            ("net_kwh",),
            self.times[4],
            self.times[5],
            "role = ?",
            ("consumption",),
        )
        self.assertEqual([r[0] for r in rows], self.times[1:7])
        self.assertTrue(all(r[1] == 0.0 for r in rows))

    def test_meter_windows_by_role_use_an_index_not_a_table_scan(self):
        plan = self.conn.execute(
            "EXPLAIN QUERY PLAN SELECT msmt, net_kwh FROM meter_readings"
            " WHERE role = ? AND msmt >= ? AND msmt <= ? ORDER BY msmt",
            ("consumption", TS, TS + 3600),
        ).fetchall()
        details = " ".join(row["detail"] for row in plan)
        self.assertIn("USING INDEX meter_readings_role_msmt", details)
        self.assertNotIn("TEMP B-TREE", details)


if __name__ == "__main__":
    unittest.main()

"""Storage rules: livedata vs meter fallback, raw retention, and the windowed counter read."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from solar_monitor import store
from solar_monitor.energy import PRIOR_SAMPLES
from tests.helpers import DatabaseTestCase, readings

TS = 1_780_000_000


class SiteValueTests(unittest.TestCase):
    def test_fresh_livedata_is_used(self):
        data = readings(TS, pv_kw=2.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        row = store.site_values(data["livedata"], data["meters"], TS + 30)
        self.assertEqual(row["source"], "livedata")
        self.assertEqual(row["pv_en"], 100.0)

    def test_stale_livedata_falls_back_to_meters(self):
        data = readings(TS, pv_kw=2.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        row = store.site_values(data["livedata"], data["meters"], TS + 3600)
        self.assertEqual(row["source"], "meters")
        self.assertEqual(row["pv_p"], 2.0)
        self.assertEqual(row["net_p"], -1.0)
        self.assertAlmostEqual(row["site_load_p"], 1.0)
        self.assertEqual(row["site_load_en"], 50.0)

    def test_millisecond_livedata_time(self):
        data = readings(TS, pv_kw=2.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        data["livedata"]["/sys/livedata/time"] = str(TS * 1000)
        self.assertEqual(store.site_values(data["livedata"], data["meters"], TS)["source"], "livedata")

    def test_livedata_without_grid_values_uses_the_consumption_meter(self):
        data = readings(TS, pv_kw=2.0, load_kw=3.0, pv_en=100, load_en=150, net_en=50)
        for name in ("net_p", "net_en", "site_load_p", "site_load_en"):
            data["livedata"][f"/sys/livedata/{name}"] = "nan"
        row = store.site_values(data["livedata"], data["meters"], TS + 30)
        self.assertEqual(row["source"], "meters")
        self.assertEqual((row["pv_p"], row["net_p"], row["site_load_p"]), (2.0, 1.0, 3.0))
        self.assertEqual((row["pv_en"], row["net_en"], row["site_load_en"]), (100.0, 50.0, 150.0))

    def test_livedata_without_grid_values_and_no_consumption_meter_is_still_used(self):
        data = readings(TS, pv_kw=2.0, load_kw=3.0, pv_en=100, load_en=150, net_en=50)
        for name in ("net_p", "net_en", "site_load_p", "site_load_en"):
            del data["livedata"][f"/sys/livedata/{name}"]
        production_only = [m for m in data["meters"] if m["sn"].endswith("p")]
        row = store.site_values(data["livedata"], production_only, TS + 30)
        self.assertEqual(row["source"], "livedata")
        self.assertIsNone(row["net_p"])

    def test_no_production_meter_and_no_livedata(self):
        self.assertIsNone(store.site_values({}, [], TS))

    def test_livedata_freshness_boundary_is_twenty_minutes(self):
        data = readings(TS, pv_kw=2.0, load_kw=1.0, pv_en=100, load_en=50, net_en=-50)
        self.assertEqual(
            store.site_values(data["livedata"], data["meters"], TS + 19 * 60)["source"], "livedata"
        )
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


class RawRetentionTests(DatabaseTestCase):
    def test_old_raw_bodies_pruned_but_parsed_rows_kept(self):
        old = TS - (store.RAW_RETENTION_DAYS + 1) * 86400
        for ts in (old, TS):
            self.poll(ts, pv_kw=1, load_kw=1, pv_en=1, load_en=1, net_en=0)
        self.assertEqual(store.prune_raw(self.conn, TS), 1)
        rows = self.conn.execute("SELECT ts, raw IS NULL FROM polls ORDER BY ts").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(old, 1), (TS, 0)])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM site").fetchone()[0], 2)
        latest = self.conn.execute("SELECT * FROM polls WHERE ts = ?", (TS,)).fetchone()
        self.assertIn("livedata", store.raw_readings(latest))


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

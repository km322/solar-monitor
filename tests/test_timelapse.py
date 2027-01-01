"""One day of every panel, frame by frame, against the numbers of the Panels screen."""

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from solar_monitor import api, store
from solar_monitor.dev import simulate
from solar_monitor.energy import midnight
from tests.helpers import LA, DatabaseTestCase, local_ts

DAY = date(2026, 6, 10)
MIDNIGHT = local_ts(2026, 6, 10)
NOON = MIDNIGHT + 12 * 3600
EVENING = MIDNIGHT - 7 * 3600


def column(data: dict, sn: str, key: str) -> list[float | None]:
    """One panel's ``power_w`` or ``energy_kwh`` through the frames."""
    index = [panel["sn"] for panel in data["panels"]].index(sn)
    return [frame[key][index] for frame in data["frames"]]


class SimulatedDaysTests(unittest.TestCase):
    """The demo's panels in the weeks the clocks change, one of them dead and one silent for three days."""

    def test_every_day_ends_with_the_energy_the_panels_screen_shows(self):
        for now_ts in (local_ts(2026, 3, 10, 12, 7), local_ts(2026, 11, 3, 12, 7)):
            with self.subTest(now_ts=now_ts), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "demo.db"
                simulate.generate(path, days=8, tz_name=str(LA), end_ts=now_ts)
                conn = store.connect(path)
                try:
                    self.check_days(conn, now_ts)
                finally:
                    conn.close()

    def check_days(self, conn, now_ts):
        screen = api.panels(conn, LA, now_ts)
        shown = {panel["sn"]: panel["today_kwh"] for panel in screen["panels"]}
        details = {sn: api.panel_detail(conn, sn, LA, now_ts) for sn in shown}
        days = [entry["date"] for entry in details[next(iter(shown))]["daily"]]
        for index, day in enumerate(days):
            data = api.timelapse(conn, date.fromisoformat(day), LA, now_ts)
            self.assertEqual(data["scale"], screen["scale"])
            ends = {panel["sn"]: column(data, panel["sn"], "energy_kwh")[-1] for panel in data["panels"]}
            self.assertEqual(ends, {sn: details[sn]["daily"][index]["kwh"] for sn in shown}, day)
            self.assertGreater(sum(kwh is not None and kwh > 0.1 for kwh in ends.values()), 10, day)
            for sn in shown:
                known = [kwh for kwh in column(data, sn, "energy_kwh") if kwh is not None]
                self.assertEqual(known, sorted(known), (day, sn))
        self.assertEqual(ends, shown)
        self.assertIsNone(ends[simulate._serial(simulate.SILENT_PANEL)])


class FrameTests(DatabaseTestCase):
    def read(self, ts, **panels):
        """Store one reading of each panel: ``A=(kW, lifetime kWh)``."""
        self.poll(ts, pv_kw=1, load_kw=1, pv_en=100, load_en=50, net_en=0, panels=panels)

    def timelapse(self, day=DAY, now_ts=NOON, order=()):
        return api.timelapse(self.conn, day, LA, now_ts, order)

    def today_kwh(self, now_ts=NOON):
        return {panel["sn"]: panel["today_kwh"] for panel in api.panels(self.conn, LA, now_ts)["panels"]}

    def test_the_whole_answer(self):
        self.read(EVENING, A=(0.01, 100.0), B=(0.01, 200.0))
        self.read(NOON - 600, A=(0.2124, 100.11))
        self.read(NOON - 300, A=(0.3, 100.135), B=(0.25, 200.2))
        self.read(NOON, B=(0.31, 200.225))
        self.assertEqual(
            self.timelapse(),
            {
                "date": "2026-06-10",
                "title": "Wednesday, June 10, 2026",
                "first": "2026-06-09",
                "prev": "2026-06-09",
                "next": None,
                "panels": [{"sn": "A", "number": 1}, {"sn": "B", "number": 2}],
                "frames": [
                    {"t": NOON - 600, "power_w": [212.4, None], "energy_kwh": [0.11, None]},
                    {"t": NOON - 300, "power_w": [300.0, 250.0], "energy_kwh": [0.135, 0.2]},
                    {"t": NOON, "power_w": [None, 310.0], "energy_kwh": [0.135, 0.225]},
                ],
                "scale": {"power_w_max": 320.0, "today_kwh_max": 1.92},
            },
        )

    def test_an_empty_database(self):
        self.assertEqual(
            self.timelapse(),
            {
                "date": "2026-06-10",
                "title": "Wednesday, June 10, 2026",
                "first": None,
                "prev": None,
                "next": None,
                "panels": [],
                "frames": [],
                "scale": {"power_w_max": None, "today_kwh_max": None},
            },
        )

    def test_previous_and_next_skip_days_without_readings(self):
        days = [DAY - timedelta(days=9), DAY - timedelta(days=4), DAY]
        self.read(midnight(days[0], LA), A=(0.1, 100.0))
        self.read(midnight(days[1] + timedelta(days=1), LA) - 1, A=(0.1, 101.0))
        self.read(MIDNIGHT, A=(0.1, 102.0))
        first, middle, last = (day.isoformat() for day in days)
        for day, frames, neighbours in (
            (days[0], 1, (None, middle)),
            (days[0] - timedelta(days=1), 0, (None, first)),
            (days[1], 1, (first, last)),
            (days[1] + timedelta(days=1), 0, (middle, last)),
            (days[2], 1, (middle, None)),
        ):
            with self.subTest(day=day):
                data = self.timelapse(day)
                self.assertEqual(len(data["frames"]), frames)
                self.assertEqual((data["prev"], data["next"]), neighbours)
                self.assertEqual(data["first"], first)

    def test_a_reading_from_the_future_is_left_out(self):
        self.read(NOON - 86400, A=(0.1, 100.0))
        self.read(NOON + 300, A=(0.1, 101.0))
        self.assertIsNone(self.timelapse(DAY - timedelta(days=1))["next"])
        self.assertEqual(self.timelapse()["frames"], [])

    def test_days_when_the_clocks_change_are_whole(self):
        for number, (day, hours) in enumerate(((date(2026, 3, 8), 23), (date(2026, 11, 1), 25))):
            with self.subTest(day=day):
                start = midnight(day, LA)
                for i in range(-1, hours * 12 + 1):
                    self.read(start + i * 300, A=(0.12, 1000 * number + 100 + i * 0.01))
                data = self.timelapse(day, start + 3 * 86400)
                times = [frame["t"] for frame in data["frames"]]
                self.assertEqual(times, list(range(start, start + hours * 3600, 300)))
                self.assertEqual(column(data, "A", "energy_kwh")[-1], round(hours * 0.12 - 0.01, 6))

    def test_an_outage_has_no_frames_and_its_energy_comes_with_the_next_reading(self):
        for ts, lifetime in ((EVENING, 100.0), (NOON - 14400, 100.1), (NOON - 14100, 100.12)):
            self.read(ts, A=(0.3, lifetime))
        self.read(NOON - 300, A=(0.3, 101.3))
        self.read(NOON, A=(0.3, 101.32))
        data = self.timelapse()
        self.assertEqual(
            [frame["t"] for frame in data["frames"]], [NOON - 14400, NOON - 14100, NOON - 300, NOON]
        )
        self.assertEqual(column(data, "A", "energy_kwh"), [0.1, 0.12, 1.3, 1.32])
        self.assertEqual(self.today_kwh(), {"A": 1.32})

    def test_the_later_of_two_readings_in_a_slot_counts(self):
        self.read(NOON - 3000, A=(0.1, 100.0))
        self.read(NOON - 2940, A=(0.2, 100.01))
        self.read(NOON - 2701, A=(0.3, 100.02))
        self.read(NOON - 2700, A=(0.4, 100.03))
        self.assertEqual(
            self.timelapse()["frames"],
            [
                {"t": NOON - 3000, "power_w": [300.0], "energy_kwh": [0.02]},
                {"t": NOON - 2700, "power_w": [400.0], "energy_kwh": [0.03]},
            ],
        )

    def test_a_reading_without_its_power_shows_zero_as_on_the_panels_screen(self):
        self.read(NOON - 300, A=(0.3, 100.0), B=(0.3, 200.0))
        self.read(NOON, A=(float("nan"), 100.02), B=(0.3, 200.02))
        shown = {panel["sn"]: panel["power_w"] for panel in api.panels(self.conn, LA, NOON)["panels"]}
        self.assertEqual(shown, {"A": 0, "B": 300.0})
        self.assertEqual(self.timelapse()["frames"][-1]["power_w"], [0, 300.0])

    def test_bad_reads_and_counter_resets_never_lower_the_energy(self):
        for name, before, lifetimes, expected in (
            ("bad read", [99.9, 100.0], [100.1, 0.0, 100.3, 100.4], [0.1, 0.1, 0.3, 0.4]),
            ("bad read first", [99.9, 100.0], [0.0, 100.2, 100.3, 100.4], [0.0, 0.2, 0.3, 0.4]),
            ("bad read last", [99.9, 100.0], [100.1, 100.2, 100.3, 0.0], [0.1, 0.2, 0.3, 0.3]),
            ("no counter", [99.9, 100.0], [100.1, float("nan"), 100.3, 100.4], [0.1, 0.1, 0.3, 0.4]),
            ("reset", [99.9, 100.0], [100.1, 0.05, 0.1, 0.15], [0.1, 0.1, 0.15, 0.2]),
            ("reset overnight", [99.9, 100.0], [0.05, 0.1, 0.15, 0.2], [0.0, 0.05, 0.1, 0.15]),
            ("impossible jump", [99.9, 100.0], [100.1, 101.1, 101.2, 101.3], [0.1, 0.1, 0.2, 0.3]),
            ("first readings", [], [100.0, 100.1, 100.2, 100.3], [None, 0.1, 0.2, 0.3]),
        ):
            with self.subTest(name):
                self.conn.execute("DELETE FROM panel_readings")
                for i, lifetime in enumerate(before):
                    self.read(EVENING + i * 900, A=(0.3, lifetime))
                for i, lifetime in enumerate(lifetimes):
                    self.read(NOON - 3600 + i * 900, A=(0.3, lifetime))
                self.assertEqual(column(self.timelapse(), "A", "energy_kwh"), expected)
                self.assertEqual(self.today_kwh(), {"A": expected[-1]})

    def test_a_long_history_does_not_slow_it_down(self):
        for i in range(12):
            self.read(NOON - i * 300, A=(0.3, 200.0 - i * 0.02))
        before = self.database_work()
        old = ((EVENING - 60 * 86400 - i * 300, 100 - i * 0.001) for i in range(20000))
        self.conn.executemany(
            "INSERT INTO panel_readings (sn, msmt, p_kw, lifetime_kwh) VALUES ('A', ?, 0.1, ?)", old
        )
        self.assertLess(self.database_work(), before * 1.5)

    def database_work(self) -> int:
        """How much SQLite does for one answer, in hundreds of its own steps."""
        self.timelapse()
        steps = []
        self.conn.set_progress_handler(lambda: steps.append(1), 100)
        self.timelapse()
        self.conn.set_progress_handler(None, 0)
        return len(steps)

    def test_a_replacement_takes_the_place_of_the_panel_it_replaced(self):
        self.read(NOON - 3 * 86400, A=(0.3, 100.0))
        self.read(NOON - 3 * 86400 + 300, A=(0.3, 100.02), B=(0.3, 200.0))
        self.read(NOON - 300, B=(0.3, 202.0), Z=(0.2, 1.0))
        self.read(NOON, B=(0.3, 202.02), Z=(0.2, 1.01))
        data = self.timelapse()
        self.assertEqual(data["panels"], [{"sn": "Z", "number": 1}, {"sn": "B", "number": 2}])
        numbered = self.timelapse(order=["B"])
        self.assertEqual(numbered["panels"], [{"sn": "B", "number": 1}, {"sn": "Z", "number": 2}])
        self.assertEqual(column(numbered, "Z", "energy_kwh"), column(data, "Z", "energy_kwh"))
        self.assertEqual(column(data, "Z", "energy_kwh"), [None, 0.01])
        before = self.timelapse(DAY - timedelta(days=3))
        self.assertEqual(
            before["frames"],
            [{"t": NOON - 3 * 86400 + 300, "power_w": [None, 300.0], "energy_kwh": [None, None]}],
        )


if __name__ == "__main__":
    unittest.main()

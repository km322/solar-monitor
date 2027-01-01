"""Compare the board's answers with the Python app's, over the same made-up histories.

``make -C esp/esp32/components/solar_core host`` builds the board's side, then
``python3 esp/esp32/tools/contract_test.py`` runs every group of DESIGN.md section 8, and
``contract_test.py 7 8`` only those two. Each case runs in a process of its own.
"""

import argparse
import dataclasses
import functools
import http.client
import json
import logging
import random
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

import pge_try
from made_up_home import POLL_OFFSET, POLL_SECONDS, UNIT, Home, Reading
from practice_pge import DAY, HOUR, Meter, PracticePge, practice_accounts
from relay import Internet, Reply, next_line

from solar_monitor import api, pge, pge_sync, store, update, web
from solar_monitor.api import pge_view, scales
from solar_monitor.live import LiveFeed

HOST_PROGRAM = REPO / "esp/esp32/components/solar_core/build/host"
FLASH_SECTORS = 248
SERIES = ("production", "consumption", "net")
SITE_KWH = 0.000002
PANEL_KWH = 0.00002
PANEL_WATTS = 0.05
STORED_HOUR_KWH = 0.0015
STORED_PANEL_KWH = 0.001
TOLERANCE = {
    **{f"{part}.{series}": SITE_KWH for part in (".today", ".buckets", ".totals") for series in SERIES},
    ".scale.max_kwh": SITE_KWH,
    **dict.fromkeys((".panels.today_kwh", ".today_kwh", ".details.lifetime_kwh"), PANEL_KWH),
    **dict.fromkeys((".scale.today_kwh_max", ".scale.daily_kwh_max", ".frames.energy_kwh"), PANEL_KWH),
    **dict.fromkeys((".panels.power_w", ".total_power_w", ".scale.power_w_max"), PANEL_WATTS),
    **dict.fromkeys((".today_curve.w", ".peak_w_today", ".frames.power_w"), PANEL_WATTS),
    **dict.fromkeys((".daily.kwh", ".seven_day_average_kwh"), STORED_PANEL_KWH),
    **dict.fromkeys((".days.pvs_net", ".flagged.pvs_net"), 2 * STORED_HOUR_KWH),
    **dict.fromkeys((".days.diff", ".flagged.diff"), 2 * STORED_HOUR_KWH),
    ".summary.pvs_net": 10 * STORED_HOUR_KWH,
}
"""How far each number may be from the Python app's, by its place. DESIGN.md section 1 says why."""
STORED_HOURS = {
    ".buckets.production": STORED_HOUR_KWH,
    ".buckets.consumption": STORED_HOUR_KWH,
    ".buckets.net": 2 * STORED_HOUR_KWH,
    ".totals.net": 2 * STORED_HOUR_KWH,
}
"""Likewise for the day chart of a day that the board has written to its flash."""
SITE_VALUES = ("solar_kw", "home_kw", "grid_kw", "solar_kwh", "home_kwh", "grid_kwh")
COUNTERS = ("solar_kwh", "home_kwh", "grid_kwh")
Change = Callable[[Reading], None]
Problems = list[str]


def to_bytes(text: str) -> bytes:
    """UTF-8, where ``\\udc80`` to ``\\udcff`` stand for single bytes that are not."""
    return text.encode("utf-8", "surrogateescape")


class Board:
    """``tests/host``: all of the board's code that decides something, with simulated flash."""

    def __init__(self, zone: str, login: tuple[str, str] = ("", ""), sectors: int = FLASH_SECTORS):
        self.process = subprocess.Popen(
            [HOST_PROGRAM, str(sectors)], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        self.internet: Internet | None = None
        self.start(zone, login)

    def command(self, *words: object) -> str:
        self.process.stdin.write(to_bytes("\t".join(map(str, words))) + b"\n")
        self.process.stdin.flush()
        return next_line(self.process, self.internet)

    def start(
        self,
        zone: str,
        login: tuple[str, str] = ("", ""),
        address: str = "192.168.1.50",
        pge_login: tuple[str, ...] = (),
    ) -> int:
        """Turn the board on; the flash keeps what it has. Returns the writes and erases so far."""
        return int(self.command("start", zone, address, *login, *pge_login))

    def poll(self, reading: Reading) -> bool:
        """False if the power went while the reading was being stored."""
        reply = self.command("poll", reading.ts, *reading.for_board())
        return reply.split(" ")[1] == "1"

    def ask(
        self, now: int, path: str, method: str = "GET", **headers: str
    ) -> tuple[int, dict[str, str], str]:
        """Status, headers and body. ``body`` among the headers is what a POST sends."""
        sent = {"Host": "localhost", **headers}
        sizes = self.command("ask", now, method, path, *(f"{name}={value}" for name, value in sent.items()))
        head_size, body_size = map(int, sizes.split())
        head = self.process.stdout.read(head_size).decode()
        body = self.process.stdout.read(body_size).decode()
        received = dict(line.split(": ", 1) for line in head.splitlines())
        return int(received.pop("Status")), received, body

    def close(self) -> None:
        self.process.stdin.close()
        self.process.wait(10)
        self.process.stdout.close()


class PythonApp:
    """The Python app's own store and answers."""

    def __init__(self, zone: str, database: Path = Path(":memory:")):
        self.zone = ZoneInfo(zone)
        self.conn = store.connect(database)

    def poll(self, reading: Reading) -> None:
        store.record_poll(self.conn, reading.ts, "192.168.1.50", reading.for_python())

    def fail(self, now: int) -> None:
        store.record_poll(self.conn, now, None, None, error="PVSUnreachable: no answer")

    def ask(self, now: int, path: str) -> object:
        scales._scale_cache.clear()
        url = urlsplit(path)
        if url.path == "/api/now":
            return api.now(self.conn, self.zone, now, "Test Home")
        if url.path == "/api/panels":
            return api.panels(self.conn, self.zone, now)
        query, today = parse_qs(url.query), datetime.fromtimestamp(now, self.zone).date()
        if url.path == "/api/history":
            kind, anchor = web.parse_history_query(query, today)
            return api.history(self.conn, kind, anchor, self.zone, today)
        if url.path == "/api/timelapse":
            return api.timelapse(self.conn, web.parse_date(query, today), self.zone, now)
        return api.panel_detail(self.conn, url.path.rpartition("/")[2], self.zone, now)


def differences(
    expected: object, got: object, tolerance: dict[str, float] = TOLERANCE, where: str = "", parts: int = 1
) -> Iterable[str]:
    """Where the two answers differ, each as one line. ``parts``: the numbers that one beside them adds up."""
    if type(expected) is not type(got):
        yield f"{where}: expected {expected!r}, got {got!r}"
    elif isinstance(expected, dict):
        if list(expected) != list(got):
            yield f"{where}: expected members {list(expected)}, got {list(got)}"
            return
        parts = max(1, len(expected.get("panels", ())))
        for name in expected:
            yield from differences(expected[name], got[name], tolerance, f"{where}.{name}", parts)
    elif isinstance(expected, list):
        if len(expected) != len(got):
            yield f"{where}: expected {len(expected)} entries, got {len(got)}"
            return
        for index, pair in enumerate(zip(expected, got, strict=True)):
            yield from differences(*pair, tolerance, f"{where}[{index}]")
    elif expected != got:
        allowed = tolerance.get(re.sub(r"\[\d+]", "", where))
        if allowed is None or abs(expected - got) > allowed * parts * 1.01:
            yield f"{where}: expected {expected!r}, got {got!r}"


class Case:
    """One home watched by both the Python app and the board."""

    def __init__(
        self,
        start: str,
        panels: int = 3,
        zone: str = "America/Los_Angeles",
        database: Path = Path(":memory:"),
        **board: object,
    ):
        self.zone = ZoneInfo(zone)
        self.board = Board(zone, **board)
        self.python = PythonApp(zone, database)
        self.first = self.now = self.at(start)
        self.home = Home(self.now, self.zone, panels)
        self.problems: Problems = []
        self.adjust: Callable[[object], None] | None = None
        """Turns Python's answer into the board's own, where DESIGN.md says that they differ."""
        self.tolerance: dict[str, float] = {}
        """Where this case allows more than ``TOLERANCE``."""

    def at(self, moment: str) -> int:
        return int(datetime.fromisoformat(moment).replace(tzinfo=self.zone).timestamp())

    def day(self, ts: int) -> date:
        return datetime.fromtimestamp(ts, self.zone).date()

    def run(self, until: str | int, change: Change | None = None) -> None:
        """Poll every 5 minutes until then; ``change`` edits each reading first."""
        end = self.at(until) if isinstance(until, str) else until
        ts = (self.now - POLL_OFFSET) // POLL_SECONDS * POLL_SECONDS + POLL_OFFSET + POLL_SECONDS
        while ts <= end:
            self.poll(ts, change)
            ts += POLL_SECONDS
        self.now = end

    def poll(self, ts: int, change: Change | None = None) -> None:
        self.home.pass_to(ts)
        reading = self.home.reading()
        if change:
            change(reading)
        self.python.poll(reading)
        self.board.poll(reading)
        self.now = ts

    def polls(self, count: int, change: Change | None = None) -> None:
        self.run(self.now + count * POLL_SECONDS, change)

    def skip(self, until: str, step: int = POLL_SECONDS) -> None:
        """An outage of the logger."""
        self.now = self.at(until)
        self.home.pass_to(self.now, step)

    def fail(self) -> None:
        self.board.command("fail", self.now)
        self.python.fail(self.now)

    def answer(self, path: str) -> dict:
        """The board's own answer."""
        status, _, body = self.board.ask(self.now, path)
        self.expect(status, 200, path)
        return json.loads(body)

    def expect(self, got: object, wanted: object, what: str) -> None:
        if got != wanted:
            self.problems.append(f"{what}: expected {wanted!r}, got {got!r}")

    def compare(self, *paths: str) -> None:
        """Ask both now, for ``paths`` or else for every address."""
        moment = datetime.fromtimestamp(self.now, self.zone).strftime("%Y-%m-%d %H:%M")
        for path in paths or self.addresses():
            expected = self.python.ask(self.now, path)
            if self.adjust:
                self.adjust(expected)
            _, _, body = self.board.ask(self.now, path)
            got = json.loads(body)
            is_stored_day = "range=day&" in path and str(self.day(self.now)) not in path
            tolerance = TOLERANCE | (STORED_HOURS if is_stored_day else {}) | self.tolerance
            found = [f"{moment} {path} {line}" for line in differences(expected, got, tolerance)]
            if expected == got and body != json.dumps(expected):
                found = [f"{moment} {path}: the numbers are written differently"]
            self.problems += found

    def addresses(self) -> list[str]:
        """Every address, with each period from the one before the first reading to today."""
        serials = [row[0] for row in self.python.conn.execute("SELECT sn FROM panels ORDER BY sn")]
        today, day = self.day(self.now), self.day(self.first) - timedelta(days=1)
        periods = {"range=lifetime": None}
        days = []
        while day <= today:
            days.append(day)
            for kind, start in (
                ("day", day),
                ("week", day - timedelta(days=(day.weekday() + 1) % 7)),
                ("month", day.replace(day=1)),
                ("year", day.replace(month=1, day=1)),
            ):
                periods[f"range={kind}&date={start}"] = None
            day += timedelta(days=1)
        return [
            "/api/now",
            "/api/panels",
            *(f"/api/panels/{serial}" for serial in serials),
            *(f"/api/history?{period}" for period in periods),
            *(f"/api/timelapse?date={day}" for day in days),
        ]

    def energy(self, series: str, period: str = "range=lifetime") -> int:
        """The board's total for a period, in millionths."""
        return round(self.answer(f"/api/history?{period}")["totals"][series] * UNIT)

    def expect_energy(self, got: int, wanted: int, what: str, most: float = SITE_KWH) -> None:
        if abs(got - wanted) > most * UNIT:
            self.problems.append(f"{what}: expected {wanted} millionths of a kWh, got {got}")

    def restart(self, zone: str | None = None, **settings: object) -> int:
        return self.board.start(zone or self.zone.key, **settings)

    def finish(self) -> Problems:
        """After a restart the board must still answer the same."""
        before = {path: self.board.ask(self.now, path) for path in self.addresses()}
        self.restart()
        for path, answer in before.items():
            self.expect(self.board.ask(self.now, path), answer, f"after a restart, {path}")
        return self.close()

    def close(self) -> Problems:
        self.board.close()
        self.python.conn.close()
        return self.problems


CASES: list[tuple[int, str, Callable[..., Problems], tuple]] = []


def case(group: int, *variants: tuple):
    """Register a function as a case of ``group``, once for each tuple of arguments."""

    def register(function: Callable[..., Problems]):
        for arguments in variants or ((),):
            words = " ".join(str(argument) for argument in arguments)
            CASES.append((group, f"{function.__name__} {words}".strip(), function, arguments))
        return function

    return register


@case(1, ("2026-06-03", 20), ("2026-12-09", 20), ("2026-06-03", 48), ("2026-12-09", 48))
def normal_days(first_day: str, panels: int) -> Problems:
    c = Case(f"{first_day} 10:02", panels)
    c.run(c.now + 7 * 86400)
    today = f"/api/history?range=day&date={c.day(c.now) + timedelta(days=1)}"
    for _ in range(24):
        c.run(c.now + 3600)
        c.compare("/api/now", "/api/panels", "/api/panels/E00000000000001", "/api/history?range=day", today)
    c.compare()
    return c.finish()


@case(2)
def night_and_sunrise() -> Problems:
    c = Case("2026-11-10 09:00", 20)
    for moment in ("2026-11-10 17:32", "2026-11-10 23:58", "2026-11-11 00:01", "2026-11-11 04:00"):
        c.run(moment)
        c.compare()
    c.run("2026-11-11 05:40")
    for _ in range(24):
        c.polls(1)
        c.compare("/api/now", "/api/panels", "/api/panels/E00000000000020")
    return c.finish()


@case(3)
def new_install() -> Problems:
    c = Case("2026-11-28 13:01", 4)
    c.compare()
    c.fail()
    c.compare()
    c.polls(1)
    c.compare()
    c.polls(1)
    c.compare()
    c.home.add_panel("E00000000000099")
    c.polls(1)
    c.compare()
    for moment in ("2026-11-29 00:03", "2026-12-01 09:00", "2026-12-06 12:00"):
        c.run(moment)
        c.compare()
    return c.finish()


@case(
    4,
    ("2026-07-08 13:05", "2026-07-08 13:25"),
    ("2026-07-08 23:50", "2026-07-09 00:10"),
    ("2026-07-08 09:05", "2026-07-08 15:05"),
    ("2026-07-08 23:40", "2026-07-09 06:10"),
)
def outage(start: str, end: str) -> Problems:
    c = Case("2026-07-07 08:00")
    c.run(start)
    c.skip(end)
    c.compare()
    c.polls(1)
    c.compare()
    c.run("2026-07-10 12:00")
    c.compare()
    return c.finish()


@case(4)
def outage_of_four_days_with_panels_that_stopped() -> Problems:
    c = Case("2026-07-05 08:00", 5)
    panels = list(c.home.panels.values())
    c.run("2026-07-06 12:00")
    panels[0].reports = False
    c.run("2026-07-07 12:00")
    panels[1].reports = False
    c.run("2026-07-08 12:00")
    c.skip("2026-07-12 12:00")
    panels[0].reports = True
    c.run("2026-07-14 12:00")
    c.compare()
    panels[1].reports = True
    c.run("2026-07-16 12:00")
    c.compare()
    return c.finish()


@case(5)
def offline_now() -> Problems:
    c = Case("2026-09-01 08:00")
    c.run("2026-09-03 12:00")
    last = c.now // POLL_SECONDS * POLL_SECONDS - POLL_SECONDS + POLL_OFFSET
    for seconds in (19 * 60, 20 * 60, 20 * 60 + 1, 21 * 60, 24 * 3600, 24 * 3600 + 1, 25 * 3600):
        c.now = last + seconds
        c.fail()
        c.compare()
    return c.finish()


@case(6, ("2026-03-08", False), ("2026-03-08", True), ("2026-11-01", False), ("2026-11-01", True))
def daylight_saving(change_day: str, with_outage: bool) -> Problems:
    before = date.fromisoformat(change_day) - timedelta(days=1)
    c = Case(f"{before} 12:00")
    c.run(f"{change_day} 00:40")
    if with_outage:
        c.skip(f"{change_day} 05:10")
    c.run(f"{change_day} 12:00")
    c.compare()
    c.run(f"{date.fromisoformat(change_day) + timedelta(days=2)} 12:00")
    c.compare()
    return c.finish()


@case(
    7,
    *(((counter,), hour) for counter in COUNTERS for hour in ("03:00", "13:00", "23:58")),
    (COUNTERS, "03:00"),
    (COUNTERS, "13:00"),
    (COUNTERS, "23:58"),
)
def reset(counters: tuple[str, ...], hour: str) -> Problems:
    c = Case("2026-08-04 08:00")
    c.run(f"2026-08-05 {hour}")
    for counter in counters:
        setattr(c.home, counter, 0)
    c.run("2026-08-07 12:00")
    c.compare()
    return c.finish()


@case(7)
def reset_of_one_panel() -> Problems:
    c = Case("2026-08-04 08:00")
    c.run("2026-08-05 13:00")
    c.home.panels["E00000000000002"].kwh = 0
    c.run("2026-08-05 17:00")
    c.compare()
    c.run("2026-08-07 12:00")
    c.compare()
    return c.finish()


@case(7)
def counter_that_passes_its_old_value_again() -> Problems:
    """The energy since the reset still counts."""
    c = Case("2026-08-04 08:00")
    c.home.solar_kwh = 3 * UNIT
    c.polls(1)
    first = c.home.solar_kwh
    c.run("2026-08-04 13:00")
    before = c.home.solar_kwh
    c.home.solar_kwh = 0
    c.polls(1)
    after = c.home.solar_kwh
    c.run("2026-08-04 16:00")
    c.compare()
    c.run("2026-08-06 12:00")
    c.compare()
    c.expect(c.home.solar_kwh > before, True, "the counter passed its old value")
    c.expect_energy(c.energy("production"), before - first + c.home.solar_kwh - after, "solar")
    return c.finish()


@case(
    8,
    *(
        (count, kwh, kind)
        for count in (1, 3, 7, 24)
        for kwh in (0, 20_000)
        for kind in ("solar", "home", "all")
    ),
)
def bad_reads(count: int, kwh: int, kind: str) -> Problems:
    """During them, right after them and for days after them."""
    names = COUNTERS if kind == "all" else (f"{kind}_kwh",)

    def break_it(reading: Reading) -> None:
        for name in names:
            setattr(reading, name, kwh)

    c = Case("2026-08-04 08:00")
    c.run("2026-08-05 13:20")
    c.polls(count, break_it)
    c.polls(1)
    c.compare()
    c.run("2026-08-07 12:00")
    c.compare()
    return c.finish()


@case(8, (0, 5_000), (20_000, 5_000), (0, 5), (400_000, 5), (600_000, 5))
def bad_first_reading(kwh: int, counters: int) -> Problems:
    """``counters``: the kWh they really show. A nearly new PVS's could have gone up that much in an hour."""
    c = Case("2026-08-04 08:00")
    c.home.solar_kwh = c.home.home_kwh = c.home.grid_kwh = counters * UNIT
    c.polls(1, lambda reading: [setattr(reading, name, kwh) for name in COUNTERS])
    c.compare()
    c.skip("2026-08-04 09:10")
    c.polls(1)
    c.compare()
    c.run("2026-08-05 13:20")
    c.compare()
    return c.finish()


@case(8, (1,), (7,))
def bad_reads_over_midnight(count: int) -> Problems:
    """Python's own day chart does not agree with its week chart then, the board's does."""
    c = Case("2026-08-04 08:00")
    c.run(c.at("2026-08-06") - (count + 1) // 2 * POLL_SECONDS)
    c.polls(count, lambda reading: [setattr(reading, name, 0) for name in COUNTERS])
    c.run("2026-08-07 12:00")
    c.compare(*(path for path in c.addresses() if "range=day" not in path))
    week = c.answer("/api/history?range=week&date=2026-08-02")["buckets"]
    for bucket in week[2:6]:
        hours = f"range=day&date={c.day(bucket['start'])}"
        for series in ("production", "consumption", "net"):
            c.expect_energy(c.energy(series, hours), round(bucket[series] * UNIT), f"{hours} {series}")
    return c.finish()


@case(8)
def bad_reads_for_three_hours() -> Problems:
    """Too long for the board, which takes them for a reset: their energy is lost, all other is there."""
    c = Case("2026-08-04 08:00")
    c.polls(1)
    first = c.home.solar_kwh
    c.run("2026-08-05 11:00")
    before = c.home.solar_kwh
    c.polls(36, lambda reading: setattr(reading, "solar_kwh", 0))
    c.polls(1)
    after = c.home.solar_kwh
    c.run("2026-08-07 12:00")
    c.expect_energy(c.energy("production"), before - first + c.home.solar_kwh - after, "solar")
    c.compare("/api/now", "/api/panels", "/api/history?range=day")
    return c.finish()


def bad_panel(reading: Reading, kwh: int = 0) -> None:
    measured, kw, _ = reading.panels["E00000000000002"]
    reading.panels["E00000000000002"] = (measured, kw, kwh)


@case(8, (0,), (60_000,))
def bad_reads_of_one_panel(step: int) -> Problems:
    """Each is ``step`` more than the one before: until the counter is back, that is energy."""
    c = Case("2026-08-04 08:00")
    c.run("2026-08-05 13:20")
    for count in range(3):
        c.polls(1, lambda reading, kwh=count * step: bad_panel(reading, kwh))
        c.compare("/api/panels", "/api/timelapse")
    c.run("2026-08-07 12:00")
    c.compare()
    return c.finish()


@case(8)
def bad_first_reading_of_a_panel() -> Problems:
    c = Case("2026-08-04 05:50")
    for panel in c.home.panels.values():
        panel.kwh = 3 * UNIT
    c.polls(1, lambda reading: reading.panels.update(E00000000000002=(reading.ts - 45, 0, 0)))
    c.skip("2026-08-04 13:20")
    c.polls(1)
    c.compare()
    c.run("2026-08-06 12:00")
    c.compare()
    return c.finish()


@case(8)
def bad_reads_of_one_panel_over_midnight() -> Problems:
    """They stay a reset for the board: the first good reading of the new day does not count."""
    c = Case("2026-08-04 08:00")
    panel = c.home.panels["E00000000000002"]
    c.run("2026-08-04 23:59")
    midnight = panel.kwh
    c.run("2026-08-05 17:00")
    before = panel.kwh
    c.run("2026-08-06 08:00", bad_panel)
    c.polls(1)
    after = panel.kwh
    c.run("2026-08-06 20:00")
    days = {day["date"]: day["kwh"] for day in c.answer("/api/panels/E00000000000002")["daily"]}
    c.expect_energy(round(days["2026-08-06"] * UNIT), panel.kwh - after, "the day after", PANEL_KWH)
    c.expect_energy(
        round(days["2026-08-05"] * UNIT), before - midnight, "the day before", STORED_PANEL_KWH + PANEL_KWH
    )
    return c.finish()


@case(8)
def late_reading_of_a_stored_day() -> Problems:
    """A panel's evening reading that comes after 3 AM counts for Python only."""
    c = Case("2026-08-04 08:00")
    panel = c.home.panels["E00000000000002"]
    c.run("2026-08-04 15:00")
    c.polls(1)
    panel.reports = False
    c.run("2026-08-05 03:30")
    path = "/api/panels/E00000000000002"
    on_time = c.answer(path)["daily"][-2]
    evening = c.at("2026-08-04 20:00")
    c.polls(1, lambda reading: reading.panels.update(E00000000000002=(evening, 0, panel.kwh)))
    python, board = c.python.ask(c.now, path)["daily"][-2], c.answer(path)["daily"][-2]
    c.expect(python["kwh"] > on_time["kwh"], True, "Python counts the late reading")
    c.expect(board, on_time, "the day as it was stored")
    panel.reports = True
    c.run("2026-08-05 12:00")
    c.compare("/api/now", "/api/panels")
    return c.finish()


@case(9)
def panel_day_without_any_energy_value() -> Problems:
    """Python looks for the value before the day in 3 readings only, the board in all of them."""
    c = Case("2026-08-04 23:29")
    path, last = "/api/panels/E00000000000002", c.home.panels["E00000000000002"].kwh
    c.polls(2, lambda reading: reading.panels.update(E00000000000002=(reading.ts - 45, 0, last)))
    c.polls(7, lambda reading: reading.panels.update(E00000000000002=(reading.ts - 45, 0, None)))
    c.expect(c.python.ask(c.now, path)["daily"][-1]["kwh"], None, "Python's value")
    c.expect(c.answer(path)["daily"][-1]["kwh"], 0.0, "the board's value")
    return c.finish()


@case(9, *((name,) for name in SITE_VALUES))
def missing_value(name: str) -> Problems:
    c = Case("2026-08-04 08:00")
    c.run("2026-08-05 13:20")
    c.polls(1, lambda reading: setattr(reading, name, None))
    c.compare()
    c.polls(2)
    c.polls(5, lambda reading: setattr(reading, name, None))
    c.compare()
    c.run("2026-08-07 12:00")
    c.compare()
    return c.finish()


@case(9)
def solar_meter_only() -> Problems:
    def leave_out_the_rest(reading: Reading) -> None:
        reading.has_live = reading.has_consumption_meter = False

    c = Case("2026-08-04 08:00")
    c.run("2026-08-06 13:20", leave_out_the_rest)
    c.compare()
    return c.finish()


@case(10, (False,), (True,))
def change_of_source(with_outage: bool) -> Problems:
    c = Case("2026-08-04 08:00")
    unread = (c.at("2026-08-06"), c.at("2026-08-09"))

    def not_estimated_without_readings(answer: dict) -> None:
        for bucket in answer.get("buckets", []):
            if with_outage and any(day <= bucket["start"] and bucket["end"] <= day + 86400 for day in unread):
                bucket["estimated"] = False

    c.adjust = not_estimated_without_readings
    c.run("2026-08-05 13:20")
    c.home.source_live = False
    if with_outage:
        c.skip("2026-08-07 13:20")
    c.run("2026-08-08 09:00")
    c.compare()
    c.home.source_live = True
    if with_outage:
        c.skip("2026-08-10 09:00")
    c.run("2026-08-11 12:00")
    c.compare()
    return c.finish()


@case(11, (0.2,), (0.3,), (1,), (23,), (25,), (47,), (49,))
def silent_panel(hours: float) -> Problems:
    c = Case("2026-08-01 08:00", 6)
    c.run(c.at("2026-08-06 13:03") - int(hours * 3600))
    c.home.panels["E00000000000002"].reports = False
    c.run("2026-08-06 13:03")
    c.compare()
    return c.finish()


@case(11, (1,), (3,), (40,))
def panel_whose_readings_come_late(polls: int) -> Problems:
    """Each frame of a replay still has all its readings."""
    c = Case("2026-08-04 08:00")
    waiting = deque()

    def delay(reading: Reading) -> None:
        waiting.append(reading.panels["E00000000000002"])
        reading.panels["E00000000000002"] = waiting[max(0, len(waiting) - 1 - polls)]

    c.run("2026-08-05 13:20", delay)
    c.compare()
    c.skip("2026-08-05 15:00")
    c.run("2026-08-06 12:00", delay)
    c.compare()
    return c.finish()


@case(11)
def panel_that_makes_nothing_turns_red() -> Problems:
    c = Case("2026-08-01 08:00", 6)
    c.run("2026-08-04 12:00")
    c.home.panels["E00000000000002"].works = False
    seen = set()
    while c.now < c.at("2026-08-06 20:00"):
        c.polls(6)
        c.compare("/api/panels")
        seen |= {panel["status"] for panel in c.answer("/api/panels")["panels"] if panel["number"] == 2}
    c.expect("red" in seen and "grey" in seen, True, f"both states were tested, not only {seen}")
    c.compare()
    return c.finish()


@case(11)
def red_after_a_restart_with_few_readings_kept() -> Problems:
    """A small flash forgets the sunny hours that made the panel red, so the count starts over."""
    c = Case("2026-08-01 08:00", 20, sectors=16)

    def status() -> str:
        return c.answer("/api/panels")["panels"][1]["status"]

    c.run("2026-08-02 12:00")
    c.home.panels["E00000000000002"].works = False
    c.run("2026-08-05 13:00")
    c.expect(status(), "red", "before the restart")
    c.restart()
    c.expect(status(), "grey", "after the restart")
    c.run("2026-08-07 13:00")
    c.expect(status(), "red", "two sunny days later")
    return c.close()


@case(11)
def replaced_and_added_panels() -> Problems:
    c = Case("2026-08-01 08:00", 6)
    c.run("2026-08-03 12:00")
    c.home.panels["E00000000000002"].reports = False
    c.run("2026-08-03 14:00")
    c.home.add_panel("E00000000000102")
    for moment in ("2026-08-04 10:00", "2026-08-04 11:50", "2026-08-04 12:10", "2026-08-05 09:00"):
        c.run(moment)
        c.compare("/api/now", "/api/panels", "/api/history?range=day")
    c.home.add_panel("E00000000000103")
    for serial in ("E00000000000004", "E00000000000005"):
        c.home.panels[serial].reports = False
    c.run("2026-08-05 15:00")
    c.home.add_panel("E00000000000104")
    c.home.add_panel("E00000000000105")
    c.run("2026-08-07 12:00")
    c.compare()
    return c.finish()


@case(11)
def a_big_roof_with_many_replaced_panels() -> Problems:
    c = Case("2026-08-01 08:00", 48)
    c.run("2026-08-02 12:00")
    for number in range(1, 17):
        c.home.panels[f"E{number:014d}"].reports = False
    c.run("2026-08-02 14:00")
    for number in range(101, 117):
        c.home.add_panel(f"E{number:014d}")
    c.run("2026-08-04 12:00")
    c.compare()
    return c.finish()


@case(12, ("2026-08-03 14:00",), ("2026-08-06 09:00",), ("2026-08-10 11:30",), ("2026-08-11 13:00",))
def home_below_zero_until(asked: str) -> Problems:
    """Now, and then some hours, 3 days, 6 days 23 hours and 8 days later."""
    c = Case("2026-08-01 08:00")
    c.run("2026-08-03 12:33")
    c.polls(3, lambda reading: setattr(reading, "home_kw", -7_123_456))
    c.compare()
    c.run(asked)
    c.compare()
    return c.finish()


@case(13)
def scale_of_an_estimated_best_hour() -> Problems:
    c = Case("2026-08-01 08:00")
    c.run("2026-08-02 08:00")
    c.home.home_kwh += 50 * UNIT
    c.skip("2026-08-02 14:00")
    c.run("2026-08-04 12:00")
    c.compare()
    return c.finish()


@case(13, (730,), (731,))
def scale_of_an_old_best_day(days: int) -> Problems:
    c = Case("2026-08-01 08:00")
    c.run("2026-08-03 00:10")
    for _ in range(24):
        c.home.home_kwh += 8 * UNIT
        c.polls(12)
    best = c.day(c.now) - timedelta(days=1)
    c.run("2026-08-05 12:00")
    c.skip(f"{best + timedelta(days=days)} 09:00", step=86400)
    c.run(c.now + 4 * 3600)
    c.compare(
        "/api/now",
        "/api/panels",
        *(f"/api/history?range={kind}" for kind in api.RANGES),
        f"/api/history?range=week&date={best}",
    )
    return c.finish()


@case(14, (12, 0), (1_000_000, 5_000_000), (123_456_789_123, 987_654_321))
def numbers(kwh: int, kw: int) -> Problems:
    def change(reading: Reading) -> None:
        reading.solar_kw, reading.home_kw, reading.grid_kw = kw, kw + 12, 12

    c = Case("2026-08-01 08:00")
    c.home.solar_kwh = c.home.home_kwh = c.home.grid_kwh = kwh
    c.run("2026-08-02 13:00", change)
    c.compare()
    return c.finish()


@case(12)
def home_below_zero_just_over_a_week_ago() -> Problems:
    """The board counts whole hours, so it warns up to an hour longer."""
    c = Case("2026-08-01 08:00")
    c.run("2026-08-03 12:33")
    c.polls(1, lambda reading: setattr(reading, "home_kw", -UNIT))
    c.run("2026-08-10 12:55")
    c.expect(c.python.ask(c.now, "/api/now")["home_alert"], None, "Python's warning")
    c.expect(c.answer("/api/now")["home_alert"]["count"], 1, "the board's warning")
    c.run("2026-08-10 13:05")
    c.compare("/api/now")
    return c.finish()


@case(13, (28,), (32,))
def scale_of_an_old_best_panel_day(days: int) -> Problems:
    c = Case("2026-06-20 02:00")
    c.home.panels["E00000000000002"].share = 2
    c.run("2026-06-21 02:00")
    c.home.panels["E00000000000002"].share = 0.9
    c.run("2026-06-22 02:00")
    c.skip(f"{date(2026, 6, 20) + timedelta(days=days)} 13:00", step=86400)
    c.run(c.now + 2 * 3600)
    c.compare("/api/panels", "/api/panels/E00000000000001", "/api/panels/E00000000000002")
    return c.finish()


@case(15, (0,), (1,), (2,), (3,), (4,))
def power_cuts(damage: int) -> Problems:
    """At every write and erase from evening until a day is stored: at most that one reading is missing."""
    zone = "America/Los_Angeles"
    c = Case("2026-08-04 18:00")
    readings: list[Reading] = []

    def play(cut: tuple[int, int] | None = None, without: int | None = None) -> tuple[int, dict[str, str]]:
        """The number of the reading that the cut hit, and the answers at the end."""
        board = Board(zone, sectors=16)
        hit = -1
        for index, reading in enumerate(readings):
            if index == cut_from and cut:
                board.command("cut", *cut)
            if index != without and not board.poll(reading):
                hit = index
                board.start(zone)
        if cut and hit < 0:
            board.close()
            return hit, {}
        board.start(zone)
        answers = {path: board.ask(c.now, path)[2] for path in paths}
        board.close()
        return hit, answers

    def keep(reading: Reading) -> None:
        if c.at("2026-08-04 23:52") < reading.ts < c.at("2026-08-05 00:12"):
            reading.solar_kwh = reading.home_kwh = reading.grid_kwh = 0
        readings.append(reading)

    c.run("2026-08-04 19:00", keep)
    cut_from = len(readings)
    c.home.add_panel("E00000000000099")
    c.run("2026-08-05 03:30", keep)
    paths = c.addresses()
    whole = play()[1]
    missing: dict[int, dict[str, str]] = {}
    operation = 1
    while (played := play((operation, damage)))[0] >= 0:
        hit, answers = played
        if answers != whole:
            if hit not in missing:
                missing[hit] = play(without=hit)[1]
            c.expect(
                answers == missing[hit], True, f"the same answers after cut {operation} at reading {hit}"
            )
        operation += 1
    c.expect(operation > len(readings) - cut_from, True, "every reading was cut")
    return c.finish()


@case(16)
def full_rings() -> Problems:
    """13 years of days on a smaller flash: the oldest are gone, everything since is right."""
    c = Case("2026-08-01 08:00", 8, sectors=128)
    c.home.pass_to(c.at("2026-08-01 11:50"))
    for days in range(13 * 365):
        day = date(2026, 8, 1) + timedelta(days=days)
        c.skip(f"{day} 11:50", step=6 * 3600)
        c.polls(3)
    c.run(c.now + 86400)
    kept = c.now
    for kind in ("lifetime", "year", "month", "week"):
        buckets = c.answer(f"/api/history?range={kind}&date={c.day(kept)}")["buckets"]
        kept = next(bucket["start"] for bucket in buckets if bucket["has_data"])
    c.expect(c.first + 365 * 86400 < kept < c.now - 3 * 365 * 86400, True, "the first day moved on")
    before = c.python.conn.execute("SELECT MAX(ts) FROM site WHERE ts < ?", (kept,)).fetchone()[0]
    c.python.conn.execute("DELETE FROM site WHERE ts < ?", (before,))
    c.python.conn.execute("UPDATE site SET ts = ? WHERE ts = ?", (kept, before))
    replayed = date.fromisoformat(c.answer("/api/timelapse")["first"])
    c.adjust = lambda answer: answer.update(first=str(replayed), prev=None)
    c.compare(f"/api/timelapse?date={replayed}")
    gone = c.answer(f"/api/timelapse?date={replayed - timedelta(days=1)}")
    c.expect((gone["frames"], gone["next"]), ([], str(replayed)), "a day whose readings are gone")
    c.adjust = None
    c.python.conn.execute("DELETE FROM panel_readings WHERE msmt < ?", (c.at(str(replayed)),))
    c.first = c.now - 100 * 86400
    c.compare()
    c.first = c.now
    c.compare(*(f"/api/history?range=year&date={year}-01-01" for year in range(c.day(kept).year + 1, 2039)))
    return c.finish()


@case(17, ("America/New_York",), ("Pacific/Honolulu",))
def another_time_zone(zone: str) -> Problems:
    """Hours already stored stay the hours they were: a day of the new zone has those of two stored days. The
    best day so far stays one of the old zone.
    """
    c = Case("2026-08-01 08:00")
    c.run("2026-08-03 11:58")
    c.home.home_kwh += 5 * UNIT
    c.run("2026-08-05 13:00")
    best_day = c.answer("/api/history?range=week")["scale"]

    def keep_best_day(answer: dict) -> None:
        if answer.get("range") == "week":
            answer["scale"] = best_day

    c.compare("/api/history?range=week")
    c.adjust = keep_best_day
    c.tolerance = {place: 2 * STORED_HOUR_KWH for place, most in TOLERANCE.items() if most == SITE_KWH}
    c.restart(zone)
    c.zone = c.python.zone = ZoneInfo(zone)
    c.run(c.now + 2 * 86400)
    c.compare("/api/now", *(path for path in c.addresses() if "history" in path or "timelapse" in path))
    return c.finish()


@case(17)
def another_pvs_address() -> Problems:
    c = Case("2026-08-01 08:00")
    c.run("2026-08-02 13:00")
    c.restart(address="192.168.1.77")
    c.run("2026-08-03 13:00")
    c.compare()
    return c.finish()


METHODS = ("GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS")
ADDRESSES = (
    *("/", "/index.html", "/login", "/logout", "/nothing", "/%2e%2e/config.toml"),
    *(f"/static/{name}" for name in web.static_files()),
    *("/static/", "/static/../web.py", "/static/%2e%2e/web.py", "/static/app.js%00.png", "/static//app.js"),
    *("/static/%5c..%5cweb.py", "/static/%5c%5cexample.com%5cshare%5cx", "/static/app%2Ejs"),
    *("/api/", "/api/nothing", "/api/session", "/api/now", "/api/panels", "/api/panels/", "/api/panels/nope"),
    *("/api/panels/E00000000000001", "/api/panels/E0000000000000%31?x=1", "/api/check", "/api/pge"),
    *("/api/pge/sync", "/api/pge/mfa", "/api/roof", "/api/update", "/api/update/install"),
    *("/api/history", "/api/history?range=week", "/api/history?range=day&date=2999-01-01"),
    *("/api/history?range=decade", "/api/history?range=day&date=not-a-date", "/api/history?date=1999-12-31"),
    *("/api/history?range=month&date=0001-01-15", "/api/history?range=ye%61r&range=day&date="),
    *("/api/timelapse", "/api/timelapse/", "/api/timelapse?date=2026-08-01", "/api/timelapse?date="),
    *("/api/timelapse?date=2999-01-01&range=decade", "/api/timelapse?date=1999-12-31"),
    "/api/timelapse?date=2026-13-01",
)
HOST_NAMES = (
    *("127.0.0.1", "127.0.0.1:80", "192.168.4.20:8080", "[::1]", "[fe80::1]:80", "localhost", "LOCALHOST:80"),
    *("Solar-Monitor.local", "solar-monitor.local:80", "solar-monitor.local.", "attacker.example", ""),
    *("local", "rebind.attacker.example.com:80", "localhost.attacker.example", "127.0.0.1.attacker.example"),
    *("solar-monitor.local.attacker.example", "[not-an-ip]"),
)
ORIGINS = (
    {},
    {"Origin": "http://localhost"},
    {"Origin": "https://localhost"},
    {"Origin": "http://LOCALHOST"},
    {"Origin": "http://localhost:81"},
    {"Origin": "http://attacker.example"},
    {"Origin": "null"},
    {"Origin": "http://attacker.example", "Sec-Fetch-Site": "same-origin"},
    {"Sec-Fetch-Site": "same-origin"},
    {"Sec-Fetch-Site": "none"},
    {"Sec-Fetch-Site": "same-site"},
    {"Sec-Fetch-Site": "cross-site"},
)
LOGIN = ("Family", "sun shine 42")
JSON = {"Content-Type": "application/json"}
NO_ROOF = '{"layout": null}'


def roof_section(panel: dict | None = None, **changes: object) -> dict:
    """A section with one panel."""
    cell = {"sn": "E00000000000001", "row": 0, "col": 0.5, **(panel or {})}
    made = {"name": "Garage", "faces": 180, "tilt": 20, "panels": "portrait", "x": 0.0, "y": -1.5}
    return {**made, "cells": [cell], **changes}


def roof_sections(*panel_counts: int) -> list[dict]:
    """Sections with that many panels each."""
    serials = (f"E{number:014d}" for number in range(1, 1000))
    return [
        roof_section(cells=[{"sn": next(serials), "row": i // 8, "col": i % 8} for i in range(count)])
        for count in panel_counts
    ]


def roof_body(*sections: dict, **changes: object) -> str:
    """A POST /api/roof with ``sections``, or else with ``roof_section(**changes)``."""
    layout = {"sections": sections or [roof_section(**changes)]}
    return json.dumps({"layout": layout}, ensure_ascii=False)


def numbered_roof(numbers: object) -> str:
    """A POST /api/roof with the order of the panels' numbers."""
    return json.dumps({"layout": {"sections": [roof_section()], "numbers": numbers}})


VALID_ROOFS = (
    NO_ROOF,
    ' {"layout"\r: { "sections" : [ ] } } ',
    roof_body().ljust(8192),
    *(roof_body(*roof_sections(*counts)) for counts in ((64,), (6,) * 10, (0,) * 12)),
    *(roof_body(name=name) for name in ("x", "x" * 40, "Süd ☀ 屋根", "🏠" * 40, '"\\/<b>\n\0')),
    *(roof_body(name="NAME").replace("NAME", name) for name in (r"\ud83c\udfe0" * 40, r"\ud83c")),
    *(roof_body(faces=0, tilt=60, x=x, y=-x, panels="landscape") for x in (100, -100, 1e-7)),
    *(
        roof_body(x="X").replace('"X"', x)
        for x in ("-0", "1e2", "100.000", "0.1E+3", "0.00000000000000000001", "1e-999999999", "0E+999999999")
    ),
    *(roof_body(panel={"sn": "a-Z0" * 8, "row": row, "col": 63}) for row in (0, 0.5, 62.5)),
    roof_body().replace('"sn"', r'"\u0073n"'),
    *(numbered_roof(numbers) for numbers in ([], ["E00000000000002"], ["gone", "E00000000000002", "x"])),
    numbered_roof([f"E{number}" for number in range(64)]),
    numbered_roof(["X", "E00000000000001"]).replace("X", r"\u004500000000000002"),
)
INVALID_ROOFS = (
    *("", "null", "[]", "{}", "layout=1", NO_ROOF + "}", NO_ROOF[:-1], "\ufeff" + NO_ROOF, "[" * 8192),
    *('{"layout": 1}', '{"layout": {}}', '{"layout": null, "layout": null}', '{"layout": null, "more": 1}'),
    *(roof_body(*roof_sections(*counts)) for counts in ((65,), (33, 32), (0,) * 13)),
    roof_body(*roof_sections(2), *roof_sections(1)),
    *(roof_body(name=name) for name in ("", "x" * 41, "🏠" * 41, 7, None)),
    *(
        roof_body(name="NAME").replace("NAME", name)
        for name in ("\r", "\udce9", r"\x41", r"\u12g4", "\udced\udca0\udc80")
    ),
    *(roof_body(faces=faces) for faces in (-1, 359.5, 360, "180", None, True)),
    *(roof_body(tilt=tilt) for tilt in (-0.5, 60.1, None)),
    *(roof_body(panels=panels) for panels in ("Portrait", "", None)),
    *(roof_body(x=x) for x in (100.5, -101, float("nan"), float("inf"))),
    *(
        roof_body(x="X").replace('"X"', x)
        for x in (
            "100.00000000000000000001",
            "1e9999",
            "1e-1000000000",
            "0E+0000000001",
            "01",
            ".5",
            "1.",
            "+1",
        )
    ),
    *(roof_body(panel={"sn": serial}) for serial in ("", "x" * 33, "a b", "a_b", "é", "A\n", 1234)),
    *(
        roof_body(panel={place: value})
        for place in ("row", "col")
        for value in (-0.5, 0.25, 63.5, 64, "1", None)
    ),
    *(numbered_roof(numbers) for numbers in (None, {}, "A", [1], [None], [""], ["a b"], ["A", "A"])),
    numbered_roof([f"E{number}" for number in range(65)]),
    *(roof_body(color="red"), roof_body(panel={"z": 1}), roof_body(cells=None), roof_body(cells=[[]])),
    roof_body().replace('"tilt": 20, ', ""),
    roof_body().replace('"tilt": 20', '"tilt": 20, "tilt": 20'),
)
Answer = tuple[int, dict[str, str], str]


def request(
    server: str, method: str, path: str, body: str = "", **headers: str
) -> tuple[int, dict[str, str], bytes]:
    """Ask a real web server. Redirects are not followed."""
    sent = to_bytes(body)
    connection = http.client.HTTPConnection(server, timeout=30)
    connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    for name, value in {"Host": "localhost", **headers}.items():
        connection.putheader(name, value)
    if body:
        connection.putheader("Content-Length", str(len(sent)))
    connection.endheaders(sent)
    reply = connection.getresponse()
    received = reply.read()
    connection.close()
    return reply.status, dict(reply.getheaders()), received


def unsigned_cookie(headers: dict[str, str]) -> str:
    """Set-Cookie without the signed value, which differs between the two."""
    return re.sub(r"=\d+\.[^;]+", "=...", headers.get("Set-Cookie", ""))


class WaitingUpdater(update.Updater):
    """Finds a version that is always newer, and never goes on with its download."""

    def __init__(self, database: Path):
        super().__init__(SimpleNamespace(newest=lambda: "99.0.0"), database, Path("config.toml"))

    def _prepare(self, version: str) -> None:
        pass


class WebPair:
    """The Python app's web server and the board's, with the same history and settings."""

    def __init__(self, login: tuple[str, str] | None = None, pge: PracticePge | None = None):
        self.folder = tempfile.TemporaryDirectory()
        database = Path(self.folder.name) / "solar.db"
        self.case = Case("2026-08-01 08:00", 2, database=database)
        self.case.run("2026-08-02 13:00")
        self.pge = pge
        if pge:
            make_client = functools.partial(PracticeClient, pge)
            self.sync = pge_sync.PgeSync(database, self.case.zone, make_client, lambda: self.case.now, True)
            self.case.board.internet = pge.answer
            self.case.adjust = use_board_words
        self.login = {"login": login or ("", ""), "pge_login": (*PGE_LOGIN, "") if pge else ()}
        self.server = web.make_server(
            database,
            self.case.zone,
            "127.0.0.1",
            0,
            "Test Home",
            clock=lambda: self.case.now,
            login=login,
            check=lambda: {},
            pge=self.sync if pge else None,
            live=object(),
            home_url="http://solar-monitor.local",
            update=WaitingUpdater(database),
        )
        self.address = f"127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.case.restart(**self.login)
        self.cookies = ("", "")

    def ask(self, method: str, path: str, body: str = "", **headers: str) -> tuple[Answer, Answer]:
        """Both answers, compared. Static files are compared by ``web_test.py``, on the real firmware."""
        what = f"{method} {path} {headers} {body[:60]}"
        python_cookie, board_cookie = ({"Cookie": cookie, **headers} for cookie in self.cookies)
        status, received, content = request(self.address, method, path, body, **python_cookie)
        expected = status, received, content.decode("utf-8", "replace")
        got = self.case.board.ask(self.case.now, path, method, **board_cookie, body=body)
        self.case.expect(got[0], expected[0], f"{what} status")
        if expected[0] == 303:
            self.case.expect(got[1].get("Location"), expected[1]["Location"], f"{what} Location")
        elif expected[0] != 501:
            for name in ("Content-Type", "Cache-Control"):
                self.case.expect(got[1].get(name), expected[1].get(name), f"{what} {name}")
        self.case.expect(
            *(unsigned_cookie(headers) for _, headers, _ in (got, expected)), f"{what} Set-Cookie"
        )
        own = expected[0] in (501, 421) or expected[1]["Cache-Control"] == "no-cache" or path == "/api/check"
        if not own and expected[2].startswith("{"):
            wanted, answer = json.loads(expected[2]), json.loads(got[2])
            if self.case.adjust:
                self.case.adjust(wanted)
            self.case.problems += [f"{what} {line}" for line in differences(wanted, answer)]
        elif not own:
            self.case.expect(got[2], expected[2], f"{what} body")
        return expected, got

    def sign_in(self, username: str = LOGIN[0], password: str = LOGIN[1], remember: bool = False) -> int:
        """The status. A session is kept for the requests that follow."""
        fields = {"username": username, "password": password, "remember": int(remember)}
        answers = self.ask("POST", "/login", urlencode(fields))
        cookies = tuple(answer[1].get("Set-Cookie", "").partition(";")[0] for answer in answers)
        if all(cookies):
            self.cookies = cookies
        return answers[0][0]

    def work(self, after_poll: bool = False) -> None:
        """What the board and the service do by themselves in the meantime."""
        self.sync.expire()
        if after_poll and self.sync.due():
            self.sync.sync(auto=True)
        self.case.board.command("pge", self.case.now, int(after_poll))
        self.case.board.command("pge", self.case.now, 0)

    def pge_step(self, path: str, body: str = "") -> dict:
        """A POST of the PG&E window, and where both stand once it is done."""
        board = self.case.board
        reply = request(self.address, "POST", path, body)
        status, _, text = board.ask(self.case.now, path, "POST", body=body)
        self.case.expect(status, reply[0], f"{path} {body}")
        if status == 200:
            self.case.expect(json.loads(text)["status"]["state"], "running", f"{path} {body}")
        else:
            self.case.expect(json.loads(text), json.loads(reply[2]), f"{path} {body}")
        self.work()
        return self.pge_status()

    def pge_status(self) -> dict:
        self.ask("GET", "/api/now")
        return json.loads(self.ask("GET", "/api/pge")[1][2])["status"]

    def finish(self) -> Problems:
        if self.pge:
            self.sync.close()
        self.server.shutdown()
        self.server.server_close()
        problems = self.case.close()
        self.folder.cleanup()
        return problems


class PracticeClient:
    """For the Python app, what the package opower would read from the same pretend PG&E."""

    def __init__(self, practice: PracticePge):
        self.practice = practice

    async def login(self, login_data: dict | None) -> None:
        if "login" in self.practice.faults:
            raise pge.PgeUnavailable("myaccount.pge.com answered with error 503")
        if (self.practice.username, self.practice.password) != PGE_LOGIN:
            raise pge.LoginRejected("no")
        if self.practice.wants_code and login_data is None:
            places = self.practice.places
            raise pge.NeedsCode(
                {name.removesuffix("Val"): place.strip() for name, place in places.items() if place}
            )

    async def choose(self, option_id: str) -> None:
        pass

    async def submit_code(self, code: str) -> dict:
        if code != self.practice.code:
            raise pge.LoginRejected("no")
        return {"saved": True}

    async def hours(self, start: datetime, end: datetime) -> list[pge.UtilityHour]:
        (meter,) = next(iter(self.practice.accounts.values()))
        midnight = int(start.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        reads = meter.reads(midnight, int(end.timestamp()), meter.measured_until)
        return [
            pge.UtilityHour(at, at + HOUR, energy and energy[0] - energy[1])
            for at, energy in reads
            if at < meter.measured_until
        ]

    async def close(self) -> None:
        pass


PGE_LOGIN = ("family", "sun shine 42")


def use_board_words(answer: dict) -> None:
    """The board has a setup page where the computer has .env, and can't pull all historical data."""
    status = ("status" in answer and answer or answer.get("pge_check") or {}).get("status", {})
    if status.get("last_error") == pge_sync.AUTH_FAILED:
        status["last_error"] = (
            "PG&E did not accept the username or password. To correct them, hold the board's BOOT button for "
            "5 seconds and use its setup page."
        )
    if "can_pull_all" in answer:
        answer["can_pull_all"] = False


@case(18, (None, False), (LOGIN, False), (LOGIN, True))
def every_method_at_every_address(login: tuple[str, str] | None, signed_in: bool) -> Problems:
    """None of them changes anything on the flash."""
    pair = WebPair(login)
    writes = pair.case.restart(**pair.login)
    if signed_in:
        pair.sign_in()
    for method in METHODS:
        for path in ADDRESSES:
            if (method, path) != ("POST", "/logout"):
                pair.ask(method, path)
    pair.ask("POST", "/logout")
    pair.case.expect(pair.case.restart(), writes, "writes to the flash")
    return pair.finish()


@case(18)
def host_names_and_origins() -> Problems:
    pair = WebPair()
    for host in HOST_NAMES:
        for path in ("/", "/static/app.js", "/nothing", "/api/now", "/api/nothing"):
            pair.ask("GET", path, Host=host)
        pair.ask("POST", "/logout", Host=host)
    for headers in ORIGINS:
        for path in ("/login", "/logout", "/api/check", "/api/roof", "/api/update/check", "/api/now"):
            pair.ask("POST", path, **headers)
    for path in ("/login", "/api/check"):
        pair.ask("POST", path, "username=" + "x" * 5000)
    _, (status, _, page) = pair.ask("GET", "/", Host="solar-monitor.lan")
    pair.case.expect(status, 421, "another host name")
    pair.case.expect('<a href="http://solar-monitor.local/">' in page, True, "the page names the address")
    _, (_, _, body) = pair.ask("POST", "/api/check")
    pair.case.expect(next(iter(json.loads(body))), "steps", "the first member of the connection test")
    return pair.finish()


@case(18)
def signing_in() -> Problems:
    pair = WebPair(LOGIN)
    case = pair.case
    for username, password in (("family", "wrong"), ('"<b>&', "sun shine 42"), ("", ""), ("someone", "x")):
        case.expect(pair.sign_in(username, password, remember=True), 200, "a wrong try")
    case.expect(pair.sign_in(" FAMILY "), 303, "any case and spaces around the username")
    case.expect(pair.sign_in(password="Sun shine 42"), 200, "another case of the password")
    case.now += 12 * 3600 - 1
    pair.ask("GET", "/api/now")
    pair.ask("GET", "/login")
    case.now += 1
    case.expect(pair.ask("GET", "/api/now")[0][0], 401, "after 12 hours")
    pair.sign_in(remember=True)
    case.restart(login=LOGIN)
    case.now += 7 * 86400 - 1
    case.expect(pair.ask("GET", "/api/now")[0][0], 200, "just before a week")
    case.now += 1
    case.expect(pair.ask("GET", "/api/now")[0][0], 401, "after a week")
    pair.sign_in()
    for cookie in ("solar_session=", "solar_session=1", "solar_session=9999999999.abc", "other=1"):
        pair.ask("GET", "/api/now", Cookie=cookie)
    for wrong_try in range(6):
        case.expect(pair.sign_in(password="no"), 200 if wrong_try < 4 else 429, f"wrong try {wrong_try + 1}")
    case.expect(pair.sign_in(), 429, "the right password while locked out")
    case.now += 15 * 60
    case.expect(pair.sign_in(), 303, "after 15 minutes")
    case.restart(login=(LOGIN[0], "a new password"))
    status = case.board.ask(case.now, "/api/now", Cookie=pair.cookies[1])[0]
    case.expect(status, 401, "after a new password")
    return pair.finish()


@case(18, (None,), (LOGIN,))
def update_button(login: tuple[str, str] | None) -> Problems:
    """The same texts, also while an update runs."""
    pair = WebPair(login)
    if login:
        pair.sign_in()
    for method, path, body, status in (
        ("GET", "/api/update", "", 200),
        ("POST", "/api/update/install", "version=99.0.0", 409),
        ("POST", "/api/update/check", "", 200),
        ("POST", "/api/update/install", "version=98.0.0", 409),
        ("POST", "/api/update/install", "version=99.0.0", 200),
        ("POST", "/api/update/install", "version=98.0.0", 200),
        ("POST", "/api/update/check", "", 200),
        ("GET", "/api/update", "", 200),
    ):
        expected, got = pair.ask(method, path, body)
        pair.case.expect(expected[0], status, f"{method} {path} {body}")
        pair.case.expect(got[2], expected[2], f"{method} {path} {body}, the same text")
    return pair.finish()


@case(18, (None,), (LOGIN,))
def roof_layouts(login: tuple[str, str] | None) -> Problems:
    """Kept through a restart, and nothing else on the flash is written."""
    pair = WebPair(login)
    case = pair.case

    def post(body: str, wanted: int, what: str, **headers: str) -> None:
        expected, got = pair.ask("POST", "/api/roof", body, **{**JSON, **headers})
        case.expect(expected[0], wanted, f"{what} {body[:200]!r}")
        case.expect(got[2], expected[2], f"{what} {body[:200]!r}, the same text")
        pair.ask("GET", "/api/roof")

    pair.ask("GET", "/api/roof")
    writes = case.restart(**pair.login)
    if login:
        post(roof_body(), 401, "signed out")
        pair.sign_in()
    post(roof_body(), 200, "the first one")
    for headers in ({"Origin": "http://attacker.example"}, {"Sec-Fetch-Site": "cross-site"}):
        post(NO_ROOF, 403, "another website", **headers)
    post(NO_ROOF, 421, "another host name", Host="attacker.example")
    post(NO_ROOF.ljust(8193), 413, "too long")
    for kind in (
        "text/plain",
        "application/x-www-form-urlencoded",
        "application/jsonp",
        "application/json/x",
        "",
    ):
        post(NO_ROOF, 415, "another content type", **{"Content-Type": kind})
    post(roof_body(), 200, "the same again", **{"Content-Type": "Application/JSON; charset=utf-8"})
    case.expect(case.restart(**pair.login), writes + 1, "writes to the flash")
    case.expect(pair.ask("GET", "/api/roof")[1][2], roof_body(), "after a restart")
    for body in VALID_ROOFS:
        post(body, 200, "valid")
        for path in ("/api/panels", "/api/timelapse"):
            (_, _, answer), _ = pair.ask("GET", path)
            numbers = {panel["sn"]: panel["number"] for panel in json.loads(answer)["panels"]}
    case.expect(numbers, {"E00000000000002": 1, "E00000000000001": 2}, "the numbers of the last roof")
    for body in INVALID_ROOFS:
        post(body, 400, "invalid")
    return pair.finish()


@case(18)
def roof_layouts_changed_at_random() -> Problems:
    """Both must agree on which of them are still valid."""
    pair = WebPair()
    chance = random.Random(18)
    statuses = []
    for _ in range(3000):
        text = list(
            roof_body(name=chance.choice(("Süd", r"\ud83c")), panel={"row": chance.choice((1.5, 10))})
        )
        for _ in range(chance.randint(1, 3)):
            at = chance.randrange(len(text))
            text[at : at + chance.randint(0, 2)] = chance.choice('{}[]",:\\u0159.-eE x☀\udced')
        statuses.append(pair.ask("POST", "/api/roof", "".join(text), **JSON)[0][0])
        if statuses[-1] == 200:
            pair.ask("GET", "/api/roof")
    pair.case.expect(set(statuses), {200, 400}, "both kinds were tested")
    return pair.finish()


@case(18)
def live_readings() -> Problems:
    """The board's first answer is never live, the next ones are the Python app's."""
    c = Case("2026-08-01 08:00")
    c.run("2026-08-01 13:00")
    reading = c.home.reading()
    client = SimpleNamespace(livedata=reading.live)
    feed = LiveFeed(lambda: "192.168.1.50", None, lambda: c.now, lambda *_, **__: client, lambda: c.now)
    c.expect(c.answer("/api/live"), {"ok": False}, "the first answer")
    for changes in (
        {},
        {"home_kw": -7 * UNIT},
        {"solar_kw": 0, "grid_kw": 2_345_678},
        {"grid_kw": None, "home_kw": None},
        {"solar_kw": -12, "grid_kw": 49_999},
    ):
        c.now += 5
        changed = dataclasses.replace(reading, live_time=c.now - 60, **changes)
        client.livedata = changed.live
        c.board.command("live", c.now, changed.for_board()[0])
        c.expect(json.dumps(c.answer("/api/live")), json.dumps(feed.read()), f"live reading with {changes}")
    c.now += 1
    c.expect(c.answer("/api/live"), {"ok": False}, "a reading of 61 seconds ago")
    return c.finish()


@case(19)
def signing_in_to_pge() -> Problems:
    """Each step of the PG&E window, in an order that fits and in others."""
    practice = PracticePge({"1111111111": [Meter("2222222222")]})
    pair = WebPair(pge=practice)
    case = pair.case
    practice.accounts["1111111111"][0].measured_until = case.at("2026-08-02 05:00")

    def expect(status: dict, **wanted: object) -> None:
        case.expect({name: status[name] for name in wanted}, wanted, str(datetime.fromtimestamp(case.now)))

    def send_all_wrong() -> None:
        for body in (
            "",
            "option=Email&code=123456",
            "code=12",
            "code=12345678901",
            "code=12a4",
            "option=Fax",
        ):
            pair.pge_step("/api/pge/mfa", body)

    for headers in ({"Origin": "http://attacker.example"}, {"Sec-Fetch-Site": "cross-site"}):
        for path in ("/api/pge/sync", "/api/pge/mfa"):
            pair.ask("POST", path, **headers)
    pair.ask("GET", "/api/session")
    pair.ask("POST", "/api/pge")
    expect(pair.pge_status(), state="idle", last_attempt=None)
    send_all_wrong()
    pair.pge_step("/api/pge/mfa", "option=Email")
    expect(pair.pge_step("/api/pge/sync"), state="choose", last_attempt=case.now, last_sync=None)
    send_all_wrong()
    pair.pge_step("/api/pge/mfa", "code=123456")
    expect(pair.pge_step("/api/pge/mfa", "option=Phone"), state="code", options=[])
    send_all_wrong()
    pair.pge_step("/api/pge/mfa", "option=Email")
    expect(pair.pge_step("/api/pge/mfa", "code=654321"), state="code", last_error=pge_sync.WRONG_CODE)
    expect(pair.pge_step("/api/pge/sync"), state="choose", last_error=None)
    case.now += pge_sync.CODE_WAIT_SECONDS
    pair.work()
    expect(pair.pge_status(), state="idle", last_error=pge_sync.CODE_TIMED_OUT)
    pair.pge_step("/api/pge/sync")
    pair.pge_step("/api/pge/mfa", "option=Email")
    expect(pair.pge_step("/api/pge/mfa", "code=+123+456"), state="idle", last_sync=case.now, last_error=None)
    first_sync = case.now

    practice.faults["login"] = lambda _: Reply(503)
    pair.pge_step("/api/pge/sync")
    del practice.faults["login"]
    case.now = first_sync + pge_sync.DAILY_GAP_SECONDS - 1
    pair.work(after_poll=True)
    expect(pair.pge_status(), last_attempt=first_sync, last_sync=first_sync)
    case.now += 1
    pair.work(after_poll=True)
    expect(pair.pge_status(), last_attempt=case.now, last_sync=case.now)

    def next_day(hour: str) -> dict:
        case.now = case.at(f"{case.day(case.now) + timedelta(days=1)} {hour}")
        pair.work(after_poll=True)
        return pair.pge_status()

    practice.password = "another one"
    expect(next_day("06:00"), auth_failed=False, last_attempt=case.now)
    expect(next_day("05:59"), auth_failed=False, last_attempt=case.now - 86340)
    expect(next_day("06:00"), auth_failed=True, last_attempt=case.now)
    paused_at = case.now
    expect(next_day("12:00"), auth_failed=True, last_attempt=paused_at)
    case.restart(**pair.login)
    expect(pair.pge_status(), auth_failed=True, last_attempt=paused_at)
    expect(pair.pge_step("/api/pge/sync"), auth_failed=True, last_attempt=case.now)
    practice.password = PGE_LOGIN[1]
    expect(pair.pge_step("/api/pge/sync"), auth_failed=False, last_sync=case.now)

    pair.sync.login_file.unlink()
    practice.saved_login = None
    expect(next_day("08:00"), state="idle", needs_code=True)
    asked_at = case.now
    expect(next_day("08:00"), state="idle", needs_code=True, last_attempt=asked_at)
    return pair.finish()


@case(19)
def hours_of_both_meters() -> Problems:
    """Two months with outages, a clock change, a backwards sensor for some days and hours that PG&E lacks.

    No hour is so close to the limit for "flagged" that the board's whole Wh could decide it.
    """
    pvs: dict[int, dict] = {}
    backwards = [0, 0]

    def energy(start: int, _: int) -> tuple[float, float] | None:
        chance = random.Random(start)
        net = pvs[start]["net"] if start in pvs else chance.uniform(-3, 2)
        if chance.random() < 0.03:
            return None
        if backwards[0] <= start < backwards[1]:
            net = -net
        wrong_by = net * chance.uniform(-0.5, 0.5)
        if abs(abs(wrong_by) - pge_view.TOLERANCE_KWH) < 2 * STORED_HOUR_KWH:
            wrong_by = 0
        return max(0.0, round(net + wrong_by, 4)), max(0.0, round(-net, 4))

    meter = Meter("2222222222", energy)
    practice = PracticePge({"1111111111": [meter]})
    practice.wants_code = False
    pair = WebPair(pge=practice)
    case = pair.case

    def pull() -> None:
        pvs.update(pge_view.pvs_hours(case.python.conn, case.zone, case.day(case.first), case.day(case.now)))
        meter.measured_until = case.now // HOUR * HOUR - 30 * HOUR
        case.expect(pair.pge_step("/api/pge/sync")["last_sync"], case.now, "the pull")

    pull()
    case.run("2026-09-10 12:20")
    case.skip("2026-09-10 15:40")
    case.run("2026-09-12 00:00")
    pull()
    case.skip("2026-09-15 08:00")
    case.run("2026-10-01 12:00")
    pull()
    case.home.grid_sensor_is_backwards = True
    backwards[:] = case.now, case.at("2026-10-04 12:00")
    case.run(backwards[1])
    pull()
    case.home.grid_sensor_is_backwards = False
    for _ in range(10):
        case.run(case.now + 86400 * 4)
        pull()
    case.skip("2026-11-20 08:00")
    pull()
    before = case.answer("/api/pge")
    kinds = {hour["kind"] for hour in before["flagged"]}
    case.expect(kinds, {"reversed", "pvs_high", "pvs_low"}, "flagged hours")
    case.restart(**pair.login)
    case.expect(case.answer("/api/pge"), before, "after a restart")
    return pair.finish()


@case(19, (None,), ("customers",))
def trying_it_from_a_computer(fault: str | None) -> Problems:
    """tools/pge_try.py reads every hour, and its report tells nothing secret or personal."""
    now = int(datetime(2026, 9, 10, 12, tzinfo=pge_try.ZONE).timestamp())
    account, meters = next(iter(practice_accounts(now).items()))
    login = [*PGE_LOGIN, meters[1].number]
    practice = PracticePge({account: meters})
    personal = f"{login} f***@example.com https://{practice.customer(account)}.example/{account}?sid=1"
    practice.faults[fault or ""] = lambda _: Reply(200, json.dumps({"message": personal}).encode())
    answers = iter(("fax", "email", "999999", practice.code))
    report = pge_try.Report(practice.answer, login)
    hours = pge_try.pull(report, login, lambda _: next(answers), now)

    first = int(datetime(2026, 7, 27, tzinfo=pge_try.ZONE).timestamp())
    reads = meters[1].reads(first, now + DAY, meters[1].measured_until) if fault is None else []
    wanted = {at: round(kwh[0] - kwh[1], 4) for at, kwh in reads if at < meters[1].measured_until}
    problems = list(differences(wanted, hours))
    secrets = [*login, account, practice.code, practice.customer(account), *practice.tokens, *practice.visits]
    text = "\n".join(report.lines)
    problems += [f"the report has {secret}" for secret in [*secrets, "***@"] if secret in text]
    ending = "message: " if fault else "It worked: "
    return problems if ending in text else [*problems, text]


def run_case(index: int) -> tuple[Problems, float]:
    logging.disable()
    _, _, function, arguments = CASES[index]
    started = time.monotonic()
    return function(*arguments), time.monotonic() - started


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("groups", nargs="*", type=int, help="all of them if none is named")
    args = parser.parse_args()
    chosen = [i for i, (group, *_) in enumerate(CASES) if not args.groups or group in args.groups]
    failed = 0
    with ProcessPoolExecutor() as pool:
        longest_first = sorted(chosen, key=lambda i: CASES[i][0] not in (1, 15, 16))
        running = {index: pool.submit(run_case, index) for index in longest_first}
        for index in chosen:
            group, name, *_ = CASES[index]
            problems, seconds = running[index].result()
            result = f"{len(problems)} differences" if problems else "ok"
            print(f"{group:2} {name}: {result} ({seconds:.1f} s)")
            for problem in problems[:10]:
                print("     ", problem)
            failed += bool(problems)
    print(f"{len(chosen)} cases, {failed} failed")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

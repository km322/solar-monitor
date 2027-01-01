"""Compare the board's energy math with the Python app's over made-up and random histories.

``make -C esp/esp32/components/solar_core host`` builds the board's side. Both get every history and are asked
at several moments for every hour, every day and every panel's days. Hours and days are compared with one pass
of the Python app over all readings, because its day chart is less exact next to midnight. ``DESIGN.md``
section 1 lists the faults where the energy may differ; the random histories stay clear of them.
"""

import json
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from random import Random
from zoneinfo import ZoneInfo

from contract_test import COUNTERS, PANEL_KWH, SITE_KWH, STORED_HOURS, STORED_PANEL_KWH, Board, PythonApp
from made_up_home import POLL_OFFSET, POLL_SECONDS, Home, Reading

from solar_monitor.api.common import fill_site_buckets, precise
from solar_monitor.energy import local_date, span_buckets

ZONE = ZoneInfo("America/Los_Angeles")
HOUR = 3600
RANDOM_HISTORIES = 200
FAULTS = ("outage", "outage", "bad", "bad", "reset", "source", "missing", "panel_bad", "panel_reset")


@dataclass
class History:
    name: str
    readings: list[Reading]
    asked: list[int]


def at(day: date, hour: int = 0, minute: int = 0) -> int:
    return int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=ZONE).timestamp())


def make(first: date, days: int, panels: int, seed: int = 7) -> list[Reading]:
    """Every poll from 7 AM on the first day to 3 PM on the last."""
    home = Home(at(first, 7), ZONE, panels, random=Random(seed))
    readings = []
    for ts in range(at(first, 7) + POLL_OFFSET, at(first + timedelta(days=days), 15), POLL_SECONDS):
        home.pass_to(ts)
        readings.append(home.reading())
    return readings


def without(readings: list[Reading], start: int, end: int) -> list[Reading]:
    return [r for r in readings if not start <= r.ts < end]


def from_time(readings: list[Reading], start: int, count: int | None = None) -> list[Reading]:
    later = [r for r in readings if r.ts >= start]
    return later if count is None else later[:count]


def restarted(value: int | None, base: int) -> int | None:
    """``value`` after its counter started over at ``base``; missing and bad values stay."""
    return value - base if value and value >= base else value


def restart_counter(readings: list[Reading], start: int, counter: str) -> None:
    changed = from_time(readings, start)
    base = getattr(changed[0], counter)
    for reading in changed:
        setattr(reading, counter, restarted(getattr(reading, counter), base))


def set_panel(reading: Reading, serial: str, kwh: Callable[[int], int | None]) -> None:
    measured, kw, before = reading.panels[serial]
    reading.panels[serial] = (measured, kw, kwh(before))


def restart_panel(readings: list[Reading], start: int, serial: str) -> None:
    changed = from_time(readings, start)
    base = changed[0].panels[serial][2]
    for reading in changed:
        set_panel(reading, serial, lambda kwh: restarted(kwh, base))


def without_home_meter(readings: list[Reading]) -> list[Reading]:
    for reading in readings:
        reading.has_live = reading.has_consumption_meter = False
    return readings


def scenarios() -> Iterator[History]:
    """The situations of ``DESIGN.md`` section 1, "How far this is checked"."""
    june, noon = date(2026, 6, 8), 12

    def day(number: int, hour: int = 0, minute: int = 0) -> int:
        return at(june + timedelta(days=number), hour, minute)

    yield History("normal days", make(june, 8, 20), [day(0, noon), day(4, 0, 2), day(6, 10), day(8, 15)])
    for name, first in (("clocks forward", date(2026, 3, 5)), ("clocks back", date(2026, 10, 29))):
        change = at(first + timedelta(days=3), 23, 59)
        yield History(
            name, make(first, 6, 6), [change, change + 12 * HOUR, at(first + timedelta(days=6), 14)]
        )

    for name, start, end in (
        ("20 minutes without polls", day(2, 0, 10), day(2, 0, 30)),
        ("6 hours without polls", day(2, 9), day(2, 15)),
        ("4 days without polls", day(2, 13), day(6, 2)),
        ("no polls over midnight", day(2, 23, 40), day(3, 0, 10)),
    ):
        readings = without(make(june, 8, 8), start, end)
        yield History(name, readings, [end + 600, end + 5 * HOUR, day(7, noon), day(8, 14)])

    for hour in (3, 13, 23):
        readings = make(june, 6, 6)
        for counter in COUNTERS:
            restart_counter(readings, day(3, hour), counter)
        asked = [day(3, hour, 10), day(3, hour) + 2 * HOUR, day(4, noon), day(6, 14)]
        yield History(f"counters start over at {hour}:00", readings, asked)
    readings = make(june, 6, 6)
    restart_panel(readings, day(3, noon), "E00000000000002")
    yield History("one panel's counter starts over", readings, [day(3, noon, 10), day(4, noon), day(6, 14)])

    for name, hour, count, counters in (
        ("one bad read", 12, 1, COUNTERS),
        ("3 bad reads, solar", 12, 3, COUNTERS[:1]),
        ("7 bad reads, home", 12, 7, COUNTERS[1:2]),
        ("24 bad reads", 11, 24, COUNTERS),
        ("20 bad reads over midnight", 23, 20, COUNTERS[:2]),
    ):
        readings = make(june, 6, 6)
        bad = from_time(readings, day(3, hour, 31), count)
        for reading in bad:
            for counter in counters:
                setattr(reading, counter, 0)
            if counters == COUNTERS:
                for serial in reading.panels:
                    set_panel(reading, serial, lambda _: 0)
        yield History(name, readings, [bad[0].ts + 10, bad[-1].ts + 400, day(4, noon), day(6, 14)])

    readings = make(june, 6, 6)
    random = Random(5)
    for reading in readings:
        for counter in COUNTERS[1:]:
            if random.random() < 0.03:
                setattr(reading, counter, None)
        for serial in reading.panels:
            if random.random() < 0.03:
                set_panel(reading, serial, lambda _: None)
    yield History("values missing", readings, [day(1, noon), day(4, noon), day(6, 14)])
    yield History("no home meter", without_home_meter(make(june, 4, 6)), [day(1, noon), day(4, noon)])

    for name, off_from in (("meters for a day", None), ("change of source in an outage", day(2, 9))):
        readings = make(june, 6, 6)
        for reading in readings:
            reading.has_live = not day(2, 7, 30) <= reading.ts < day(2, 16, 20)
        if off_from:
            readings = without(readings, off_from, day(4, 15))
        yield History(name, readings, [day(3, noon), day(4, 15, 30), day(6, 14)])

    readings = make(june, 13, 8)
    dead, silent, new = "E00000000000002", "E00000000000003", "E00000000000008"
    stopped = from_time(readings, day(7, 14))[0].panels
    for reading in readings:
        if reading.ts < day(4, noon):
            reading.panels.pop(new, None)
        if reading.ts >= day(7, 14):
            reading.panels[silent] = stopped[silent]
            reading.panels[dead] = (reading.panels[dead][0], 0, stopped[dead][2])
    asked = [day(7, 14) + hours * HOUR for hours in (1, 6, 20, 26, 44, 47, 50, 68, 94, 120, 143)]
    yield History("dead, silent and new panels", readings, asked)


def random_history(seed: int) -> History:
    """A week with three to seven faults."""
    random = Random(seed)
    first = date(2026, random.choice([3, 6, 10, 12]), random.randint(1, 27))
    days = 7
    readings = make(first, days, 5, seed)

    def moment() -> int:
        return at(
            first + timedelta(days=random.randrange(1, days)), random.randrange(24), random.randrange(60)
        )

    done: set[str] = set()
    for _ in range(random.randint(3, 7)):
        fault, start = random.choice(FAULTS), moment()
        some = from_time(readings, start, random.choice([1, 2, 5, 12]))
        serial = f"E{random.randint(1, 5):014d}"
        if not some:
            continue
        if fault == "outage":
            minutes = random.choice([5, 15, 20, 25, 30, 150, 1000, 3500])
            readings = without(readings, start, start + minutes * 60)
        elif fault == "bad":
            for counter in random.choice([COUNTERS, COUNTERS[:1], COUNTERS[1:2], COUNTERS[2:]]):
                for reading in some:
                    setattr(reading, counter, 0)
        elif fault == "reset":
            counter = random.choice(COUNTERS[:2])
            if counter not in done and getattr(some[0], counter):
                restart_counter(readings, start, counter)
                done.add(counter)
        elif fault == "source":
            for reading in some:
                reading.has_live = False
        elif fault == "missing":
            for reading in some:
                setattr(reading, random.choice(COUNTERS[1:]), None)
        elif fault == "panel_bad":
            by_day = at(local_date(start, ZONE), random.randrange(9, 14))
            for reading in from_time(readings, by_day, len(some)):
                set_panel(reading, serial, lambda _: 0)
        elif serial not in done and some[0].panels[serial][2]:
            restart_panel(readings, start, serial)
            done.add(serial)
    return History(f"random {seed}", readings, sorted(moment() for _ in range(3)) + [readings[-1].ts])


class Comparison:
    def __init__(self) -> None:
        self.values = 0
        self.differences: list[str] = []

    def expect(self, what: str, python: object, board: object, tolerance: float = SITE_KWH) -> None:
        self.values += 1
        numbers = isinstance(python, float) and isinstance(board, float)
        if abs(python - board) > tolerance * 1.05 if numbers else python != board:
            self.differences.append(f"{what}: Python {python}, board {board}")

    def buckets(self, what: str, python: list[dict], board: list[dict], stored_until: int = 0) -> None:
        """Whether a bucket without data is "estimated" is never shown."""
        for expected, found in zip(python, board, strict=True):
            place = f"{what} {datetime.fromtimestamp(expected['start'], ZONE):%b %d %H:%M}"
            stored = STORED_HOURS if expected["start"] < stored_until else {}
            for name, value in expected.items():
                if name != "estimated" or expected["has_data"]:
                    tolerance = stored.get(f".buckets.{name}", SITE_KWH)
                    self.expect(f"{place} {name}", value, found[name], tolerance)


def python_buckets(python: PythonApp, kind: str, first: date, last: date) -> list[dict]:
    buckets = span_buckets(kind, first, last, ZONE)
    fill_site_buckets(python.conn, buckets)
    return [
        {
            "start": bucket.start,
            "production": precise(bucket.values.get("production")),
            "consumption": precise(bucket.values.get("consumption")),
            "net": precise(bucket.values.get("net")),
            "estimated": bucket.estimated,
            "has_data": bucket.has_data,
            "complete": bucket.covered >= bucket.end - bucket.start,
        }
        for bucket in buckets
    ]


def compare_answers(result: Comparison, python: PythonApp, board: Board, now: int, first: date) -> None:
    today = local_date(now, ZONE)
    asked = f"{datetime.fromtimestamp(now, ZONE):%b %d %H:%M}"

    def ask_board(path: str) -> dict:
        return json.loads(board.ask(now, path)[2])

    days = [first + timedelta(days=number) for number in range((today - first).days + 1)]
    sundays = sorted({day - timedelta(days=(day.weekday() + 1) % 7) for day in days})
    for kind, starts in (("day", days), ("week", sundays)):
        answers = [ask_board(f"/api/history?range={kind}&date={start}") for start in starts]
        found = [bucket for answer in answers for bucket in answer["buckets"]]
        stored_until = at(today) if kind == "day" else 0
        result.buckets(f"{asked}, {kind}", python_buckets(python, kind, first, today), found, stored_until)
    for kind in ("month", "year", "lifetime"):
        path = f"/api/history?range={kind}"
        expected, found = python.ask(now, path), ask_board(path)
        result.buckets(f"{asked}, {kind}", expected["buckets"], found["buckets"])
        for name, value in expected["totals"].items():
            result.expect(f"{asked}, {kind} total {name}", value, found["totals"][name])
    cards = zip(python.ask(now, "/api/panels")["panels"], ask_board("/api/panels")["panels"], strict=True)
    for expected, found in cards:
        serial = expected["sn"]
        for name in ("sn", "today_kwh", "status"):
            result.expect(f"{asked}, {serial} {name}", expected[name], found[name], PANEL_KWH)
        path = f"/api/panels/{serial}"
        days = zip(python.ask(now, path)["daily"], ask_board(path)["daily"], strict=True)
        for expected_day, found_day in days:
            for name, value in expected_day.items():
                what = f"{asked}, {serial} {expected_day['date']} {name}"
                result.expect(what, value, found_day[name], STORED_PANEL_KWH + PANEL_KWH)


def compare(history: History) -> tuple[str, int, list[str]]:
    """The board is restarted before every other question."""
    result = Comparison()
    python, board = PythonApp(ZONE.key), Board(ZONE.key)
    waiting = iter(history.readings)
    reading = next(waiting)
    for number, now in enumerate(history.asked):
        while reading and reading.ts <= now:
            python.poll(reading)
            board.poll(reading)
            reading = next(waiting, None)
        if number % 2:
            board.start(ZONE.key)
        compare_answers(result, python, board, now, local_date(history.readings[0].ts, ZONE))
    board.close()
    return history.name, result.values, result.differences


def compare_random(seed: int) -> tuple[str, int, list[str]]:
    return compare(random_history(seed))


def main() -> None:
    different = 0
    with ProcessPoolExecutor() as pool:
        jobs = [pool.submit(compare, history) for history in scenarios()]
        jobs += [pool.submit(compare_random, number) for number in range(1, RANDOM_HISTORIES + 1)]
        for job in jobs:
            name, values, differences = job.result()
            different += bool(differences)
            print(f"{name}: {values} values, {len(differences)} different")
            for difference in differences[:5]:
                print(f"    {difference}")
    print(f"{len(jobs)} histories, {different} with differences")
    if different:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

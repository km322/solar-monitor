"""Share a logger outage's energy over PG&E's hourly meter data, as an estimate marked "filled".

The PVS keeps counting while the logger is offline, so an outage's totals are exact; only when the
energy flowed is lost. PG&E's hours (``utility_hours``) decide the shape and never change a total:

* Grid: PG&E's import and export, each scaled to the PVS's total.
* Solar: at least what the hour sent out, at most what the panels made at that time of day on the
  ``SOLAR_CAP_DAYS`` days either side. Between those, home use is even over the outage.
* Only clock hours the outage covers whole are filled, and only when PG&E has every hour of it with
  numbers that fit the PVS's.

Nothing is written to the database, so the check against PG&E never compares PG&E with itself.
"""

from __future__ import annotations

import bisect
import math
import sqlite3
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from .energy import GAP_SECONDS, SITE_MAX_KW, Bucket, distribute
from .store import Version

SOLAR_CAP_DAYS = 7
CAP_NOISE_KWH = 0.04
CAP_ROBUST_DAYS = 3
SLACK_KWH = 0.05
SLACK_KWH_PER_HOUR = 0.01
DAY_SECONDS = 86400
HOUR_LOOKBACK_SECONDS = DAY_SECONDS
SOLVE_STEPS = 100


@dataclass(frozen=True)
class Piece:
    """The part of one PG&E hour that an outage covers, all of it when ``whole``, with its energy (kWh)."""

    start: int
    end: int
    solar: float
    imported: float
    exported: float
    whole: bool

    @property
    def net(self) -> float:
        """Bought minus sent out."""
        return self.imported - self.exported

    @property
    def home(self) -> float:
        """What the home used."""
        return self.solar + self.net


@dataclass
class _Slice:
    """The ``fraction`` of one PG&E hour that an outage covers, with that share of PG&E's energy (kWh)."""

    start: int
    end: int
    fraction: float
    imported: float
    exported: float


class SettledPast:
    """What the settled readings (``store.SETTLED_SECONDS``) add up to, kept until something changes them.

    That is a late reading, a PG&E pull that has other hours for one of the ``outages`` among them, or
    another history in the database's place, such as a backup.
    """

    def __init__(self, tz: ZoneInfo, seen: Version):
        self.tz = tz
        self.seen = seen
        self.outages: dict[tuple[int, int], list[tuple]] = {}

    def note_outages(self, conn: sqlite3.Connection, deltas: list[tuple[int, int, float]]) -> None:
        """Remember PG&E's hours of every outage in ``deltas``."""
        for t0, t1, _ in deltas:
            if t1 - t0 > GAP_SECONDS:
                self.outages[t0, t1] = pge_hours(conn, t0, t1)

    def holds(self, conn: sqlite3.Connection, tz: ZoneInfo, now: Version) -> bool:
        """Whether this is still right for the database as it is ``now``."""
        polled = conn.execute("SELECT (SELECT ts FROM polls WHERE id = ?)", (self.seen.poll,)).fetchone()[0]
        if (self.tz, self.seen.path, self.seen.late, self.seen.polled) != (tz, now.path, now.late, polled):
            return False
        if self.seen.pulls != now.pulls and any(
            pge_hours(conn, *outage) != hours for outage, hours in self.outages.items()
        ):
            return False
        self.seen = now
        return True


def fill_outage(
    conn: sqlite3.Connection,
    t0: int,
    t1: int,
    solar: float,
    imported: float | None = None,
    exported: float | None = None,
    net: float | None = None,
) -> list[Piece] | None:
    """An outage's energy from ``t0`` to ``t1`` shared over PG&E's hours, or None when it can't be filled.

    The grid's total is either ``imported`` and ``exported`` or only ``net``.
    """
    slices = _pge_slices(conn, t0, t1)
    if slices is None or not any(s.fraction == 1 for s in slices):
        return None
    slack = _slack(t0, t1)
    if net is not None:
        imported, exported = _split_net(slices, net)
    if not (_scale(slices, "imported", imported, slack) and _scale(slices, "exported", exported, slack)):
        return None
    shares = _share_solar(slices, solar, _solar_caps(conn, slices, t0, t1), slack)
    if shares is None:
        return None
    pieces = [
        Piece(s.start, s.end, share, s.imported, s.exported, s.fraction == 1)
        for s, share in zip(slices, shares, strict=True)
    ]
    values = [v for p in pieces for v in (p.solar, p.imported, p.exported)]
    return pieces if all(math.isfinite(v) for v in values) else None


def fill_outages(
    conn: sqlite3.Connection, solar: list[tuple[int, int, float]], *grid: list[tuple[int, int, float]]
) -> dict[tuple[int, int], list[Piece]]:
    """The pieces of every outage (a gap in all the series) that PG&E's hours can fill, by its interval.

    ``grid`` is either home use, or gross import and export.
    """
    gaps = [{(t0, t1): kwh for t0, t1, kwh in deltas if t1 - t0 > GAP_SECONDS} for deltas in (solar, *grid)]
    filled = {}
    for key, kwh in gaps[0].items():
        if all(key in g for g in gaps[1:]):
            if len(grid) == 1:
                totals = {"net": gaps[1][key] - kwh}
            else:
                totals = {"imported": gaps[1][key], "exported": gaps[2][key]}
            pieces = fill_outage(conn, *key, kwh, **totals)
            if pieces is not None:
                filled[key] = pieces
    return filled


def add_pieces(
    filled: dict[tuple[int, int], list[Piece]],
    buckets: list[Bucket],
    values: dict[str, str],
    spread_gaps: bool = False,
) -> None:
    """Add filled outages to the buckets: whole hours as filled, partly covered ones as estimated.

    ``values`` maps a bucket series to the ``Piece`` property it takes (``{"production": "solar"}``).
    """
    starts = [b.start for b in buckets]
    for pieces in filled.values():
        for piece in pieces:
            if not piece.whole:
                continue
            for index in range(max(0, bisect.bisect_right(starts, piece.start) - 1), len(buckets)):
                bucket = buckets[index]
                if bucket.start >= piece.end:
                    break
                overlap = min(piece.end, bucket.end) - max(piece.start, bucket.start)
                if overlap <= 0:
                    continue
                share = overlap / (piece.end - piece.start)
                for series, name in values.items():
                    kwh = getattr(piece, name) * share
                    bucket.values[series] = bucket.values.get(series, 0.0) + kwh
                    bucket.filled[series] = bucket.filled.get(series, 0.0) + kwh
                bucket.has_data = True
                bucket.covered += overlap
        for series, name in values.items():
            edges = [(p.start, p.end, getattr(p, name)) for p in pieces if not p.whole]
            distribute(edges, buckets, series, gap_seconds=0, spread_gaps=spread_gaps)


def _slack(t0: int, t1: int) -> float:
    """The energy (kWh) that may be counter noise over an outage: the PVS's counters creep at night."""
    return max(SLACK_KWH, SLACK_KWH_PER_HOUR * (t1 - t0) / 3600)


def pge_hours(conn: sqlite3.Connection, t0: int, t1: int) -> list[tuple]:
    """PG&E's hours that overlap ``t0``-``t1``: start, end, net, import and export.

    ``HOUR_LOOKBACK_SECONDS`` lets the primary key bound the lookup on both sides.
    """
    cursor = conn.cursor()
    cursor.row_factory = None
    return cursor.execute(
        'SELECT start, "end", net_kwh, imported_kwh, exported_kwh FROM utility_hours'
        ' WHERE start > ? AND start < ? AND "end" > ? ORDER BY start',
        (t0 - HOUR_LOOKBACK_SECONDS, t1, t0),
    ).fetchall()


def _pge_slices(conn: sqlite3.Connection, t0: int, t1: int) -> list[_Slice] | None:
    """PG&E's hours cut to ``t0``-``t1``, or None unless they cover all of it with sound numbers.

    An hour without PG&E's import and export gets them from its net.
    """
    rows = pge_hours(conn, t0, t1)
    if not rows or rows[0][0] > t0 or rows[-1][1] < t1:
        return None
    slices = []
    previous_end = None
    for start, end, net_kwh, imported, exported in rows:
        if net_kwh is None or end <= start or (previous_end is not None and start != previous_end):
            return None
        previous_end = end
        if imported is None or exported is None:
            imported, exported = max(net_kwh, 0.0), max(-net_kwh, 0.0)
        numbers = (net_kwh, imported, exported)
        if not all(math.isfinite(v) for v in numbers) or imported < 0 or exported < 0:
            return None
        lo, hi = max(start, t0), min(end, t1)
        fraction = (hi - lo) / (end - start)
        slices.append(_Slice(lo, hi, fraction, imported * fraction, exported * fraction))
    return slices


def _split_net(slices: list[_Slice], net: float) -> tuple[float, float]:
    """The import and export (kWh) that make up ``net``, each close to what PG&E saw.

    The difference from PG&E's own net is shared by how much PG&E saw of each, so a direction it saw
    none of stays at none.
    """
    pge_in = sum(s.imported for s in slices)
    pge_out = sum(s.exported for s in slices)
    seen = pge_in + pge_out
    if seen <= 0:
        return max(net, 0.0), max(-net, 0.0)
    gap = net - (pge_in - pge_out)
    bought, sent = pge_in + gap * pge_in / seen, pge_out - gap * pge_out / seen
    if bought < 0:
        return 0.0, -net
    if sent < 0:
        return net, 0.0
    return bought, sent


def _scale(slices: list[_Slice], name: str, target: float, slack: float) -> bool:
    """Scale one direction to add up to ``target``; False when only the PVS saw any, over ``slack``."""
    total = sum(getattr(s, name) for s in slices)
    if total <= 0:
        if target > slack:
            return False
        span = sum(s.end - s.start for s in slices)
        for s in slices:
            setattr(s, name, target * (s.end - s.start) / span)
        return True
    factor = target / total
    for s in slices:
        setattr(s, name, getattr(s, name) * factor)
    return True


def _solar_caps(conn: sqlite3.Connection, slices: list[_Slice], t0: int, t1: int) -> list[float]:
    """The most solar (kWh) the panels made at each slice's time of day, on the days around the outage."""
    reach = SOLAR_CAP_DAYS * DAY_SECONDS
    rows = conn.execute(
        "SELECT ts, pv_p FROM site WHERE ts >= ? AND ts < ? AND pv_p IS NOT NULL ORDER BY ts",
        (t0 - reach, t1 + reach),
    ).fetchall()
    times = [ts for ts, _ in rows]
    power = [0.0]
    for _, kw in rows:
        power.append(power[-1] + min(max(kw, 0.0), SITE_MAX_KW))
    return [_slice_cap(s, times, power) for s in slices]


def _slice_cap(s: _Slice, times: list[int], power: list[float]) -> float:
    """One slice's cap (kWh), 0 without readings or under ``CAP_NOISE_KWH``.

    ``power`` is the running sum of the readings (kW) at ``times``. From ``CAP_ROBUST_DAYS`` days on, the
    second-best day counts, so one spurious reading can't lift the cap.
    """
    length = s.end - s.start
    days = []
    for day in range(-SOLAR_CAP_DAYS, SOLAR_CAP_DAYS + 1):
        a = bisect.bisect_left(times, s.start + day * DAY_SECONDS)
        b = bisect.bisect_left(times, s.end + day * DAY_SECONDS)
        if day != 0 and b > a:
            days.append((power[b] - power[a]) / (b - a) * length / 3600)
    if not days:
        return 0.0
    days.sort(reverse=True)
    best = days[1] if len(days) >= CAP_ROBUST_DAYS else days[0]
    return best if best >= CAP_NOISE_KWH * length / 3600 else 0.0


def _share_solar(slices: list[_Slice], solar: float, caps: list[float], slack: float) -> list[float] | None:
    """Each slice's solar, adding up to ``solar``, between what it sent out and its cap.

    None when it can't be: less solar than was sent out, or solar at night, by more than ``slack``.
    Solar beyond the caps goes on top of them in proportion, or by what was sent out without any.
    """
    floors = [s.exported for s in slices]
    tops = [max(cap, floor) for cap, floor in zip(caps, floors, strict=True)]
    sent = sum(floors)
    if solar < sent:
        return [floor * solar / sent for floor in floors] if sent - solar <= slack else None
    room = sum(tops)
    if solar >= room:
        if sum(caps) > 0:
            weights = caps
        elif sent > slack:
            weights = floors
        elif solar - room <= slack:
            weights = [s.end - s.start for s in slices]
        else:
            return None
        total = sum(weights)
        return [top + (solar - room) * w / total for top, w in zip(tops, weights, strict=True)]

    def amounts(level: float) -> list[float]:
        """Each slice's solar when the home uses ``level`` kWh an hour."""
        return [
            min(top, floor + max(level * s.fraction - s.imported, 0.0))
            for s, floor, top in zip(slices, floors, tops, strict=True)
        ]

    low = 0.0
    high = max(
        (top - floor + s.imported) / s.fraction for s, floor, top in zip(slices, floors, tops, strict=True)
    )
    for _ in range(SOLVE_STEPS):
        middle = (low + high) / 2
        if sum(amounts(middle)) < solar:
            low = middle
        else:
            high = middle
    return amounts(high)

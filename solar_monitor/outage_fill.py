"""Fill logger outages with PG&E's hourly meter data, as an estimate marked "filled".

The PVS keeps counting while the logger is offline, so an outage's totals are exact; only when
the energy flowed is lost. ``fill_outage`` shares it over PG&E's hours (``utility_hours``):

* Totals never change; PG&E's hours only decide the shape.
* Grid: each hour gets PG&E's import and export, each direction scaled to the PVS's total.
* Solar: at least what the hour sent out, at most what the panels made then on the
  ``SOLAR_CAP_DAYS`` days either side (``_solar_caps``); between those, daytime home use is even.
* Only whole clock hours the outage covers are filled; partly covered hours stay estimated.
* None (not filled) unless PG&E has every hour with sane numbers that fit the PVS's.

Nothing is written to the database, so the check against PG&E (``api.pge_view``) never
compares PG&E with itself.
"""

from __future__ import annotations

import bisect
import math
import sqlite3
from dataclasses import dataclass

from .energy import GAP_SECONDS, SITE_MAX_KW, Bucket, distribute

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
    """The part ``start``-``end`` of one PG&E hour that an outage covers, with its energy share (kWh).

    ``whole`` is True when the outage covers all of that hour, the only pieces shown as filled.
    """

    start: int
    end: int
    solar: float
    imported: float
    exported: float
    whole: bool

    @property
    def net(self) -> float:
        """Grid energy: bought minus sent out."""
        return self.imported - self.exported

    @property
    def home(self) -> float:
        """Home use: solar plus grid energy."""
        return self.solar + self.net


@dataclass
class _Slice:
    start: int
    end: int
    fraction: float
    imported: float
    exported: float


def fill_outage(
    conn: sqlite3.Connection,
    t0: int,
    t1: int,
    solar: float,
    imported: float | None = None,
    exported: float | None = None,
    net: float | None = None,
) -> list[Piece] | None:
    """Share an outage's energy from ``t0`` to ``t1`` over PG&E's hours, or None when it can't be filled.

    ``solar`` is the solar energy across the outage. The grid side is either ``imported`` and
    ``exported`` (the consumption meter's gross counters, for money) or only ``net`` (for the
    energy charts); with only ``net`` the difference from PG&E's own net is shared between the
    two directions in proportion to what PG&E saw of each, so a direction PG&E saw none of
    stays at none. None also when the outage covers no whole hour.
    """
    totals = [value for value in (solar, imported, exported, net) if value is not None]
    if t1 <= t0 or solar < 0 or not all(math.isfinite(value) for value in totals):
        return None
    slices = _pge_slices(conn, t0, t1)
    if slices is None or not any(s.fraction == 1 for s in slices):
        return None
    slack = _slack(t0, t1)
    targets = _grid_targets(slices, imported, exported, net)
    if targets is None:
        return None
    if not (_scale(slices, "imported", targets[0], slack) and _scale(slices, "exported", targets[1], slack)):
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
    """The outages (intervals over ``GAP_SECONDS`` in every series) that PG&E's hours can fill, with pieces.

    ``grid`` is either home use (the grid's net is home use minus solar) or the gross import and export.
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
    covered: list[int] | None = None,
    spread_gaps: bool = False,
) -> None:
    """Add filled outages to the buckets: whole hours as filled, hours they cover only partly as estimated.

    ``values`` maps a bucket series to the ``Piece`` property it takes (``{"production": "solar"}``).
    A whole hour's share also goes in ``Bucket.filled``, and its seconds in ``covered``.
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
                if covered is not None:
                    covered[index] += overlap
        for series, name in values.items():
            edges = [(p.start, p.end, getattr(p, name)) for p in pieces if not p.whole]
            distribute(edges, buckets, series, gap_seconds=0, spread_gaps=spread_gaps)


def _slack(t0: int, t1: int) -> float:
    """How much energy (kWh) over an outage may be counter noise: the PVS's counters creep at night."""
    return max(SLACK_KWH, SLACK_KWH_PER_HOUR * (t1 - t0) / 3600)


def _pge_slices(conn: sqlite3.Connection, t0: int, t1: int) -> list[_Slice] | None:
    """PG&E's hours that overlap ``t0``-``t1``, cut to it, or None unless they cover all of it without a hole.

    An hour without PG&E's import/export split gets it from its net (bought when positive, sent
    out when negative). An hour with a number that is not finite, or below zero, makes it None.
    Only hours starting less than ``HOUR_LOOKBACK_SECONDS`` before ``t0`` are read, so the
    primary key bounds the lookup on both sides.
    """
    rows = conn.execute(
        'SELECT start, "end", net_kwh, imported_kwh, exported_kwh FROM utility_hours'
        ' WHERE start > ? AND start < ? AND "end" > ? ORDER BY start',
        (t0 - HOUR_LOOKBACK_SECONDS, t1, t0),
    ).fetchall()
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


def _grid_targets(
    slices: list[_Slice], imported: float | None, exported: float | None, net: float | None
) -> tuple[float, float] | None:
    """The import and export totals the slices must add up to, or None when they make no sense."""
    if imported is not None and exported is not None:
        return (imported, exported) if imported >= 0 and exported >= 0 else None
    pge_in = sum(s.imported for s in slices)
    pge_out = sum(s.exported for s in slices)
    seen = pge_in + pge_out
    if seen <= 0:
        return (max(net, 0.0), max(-net, 0.0))
    gap = net - (pge_in - pge_out)
    bought, sent = pge_in + gap * pge_in / seen, pge_out - gap * pge_out / seen
    if bought < 0:
        bought, sent = 0.0, -net
    elif sent < 0:
        bought, sent = net, 0.0
    return bought, sent


def _scale(slices: list[_Slice], name: str, target: float, slack: float) -> bool:
    """Scale one direction of the slices to add up to ``target``.

    False when PG&E saw none of that direction but the PVS saw more than ``slack``.
    """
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


def _solar_caps(conn: sqlite3.Connection, slices: list[_Slice], t0: int, t1: int) -> list[float | None]:
    """The most solar (kWh) the PVS made in each slice's time of day, ``SOLAR_CAP_DAYS`` days either side.

    A day's energy for a slice is the mean of its ``pv_p`` readings in that window times the
    slice's length. Under ``CAP_NOISE_KWH`` counts as none. None when no day around has a reading.
    """
    reach = SOLAR_CAP_DAYS * DAY_SECONDS
    lo, hi = t0 - reach, t1 + reach
    rows = conn.execute(
        "SELECT ts, pv_p FROM site WHERE ts >= ? AND ts < ? AND pv_p IS NOT NULL ORDER BY ts", (lo, hi)
    ).fetchall()
    times = [ts for ts, _ in rows]
    power = [0.0]
    for _, kw in rows:
        power.append(power[-1] + min(max(kw, 0.0), SITE_MAX_KW))
    return [_slice_cap(s, times, power) for s in slices]


def _slice_cap(s: _Slice, times: list[int], power: list[float]) -> float | None:
    """One slice's cap from sorted reading ``times`` and ``power``, the running sum of their power.

    With ``CAP_ROBUST_DAYS`` days or more it takes the second-best, so one spurious reading can't lift it.
    """
    length = s.end - s.start
    days = []
    for day in range(-SOLAR_CAP_DAYS, SOLAR_CAP_DAYS + 1):
        if day == 0:
            continue
        a = bisect.bisect_left(times, s.start + day * DAY_SECONDS)
        b = bisect.bisect_left(times, s.end + day * DAY_SECONDS)
        if b <= a:
            continue
        days.append((power[b] - power[a]) / (b - a) * length / 3600)
    if not days:
        return None
    days.sort(reverse=True)
    best = days[1] if len(days) >= CAP_ROBUST_DAYS else days[0]
    return best if best >= CAP_NOISE_KWH * length / 3600 else 0.0


def _share_solar(
    slices: list[_Slice], solar: float, caps: list[float | None], slack: float
) -> list[float] | None:
    """Each slice's solar, adding up to ``solar``, between what it sent out and its cap (see the module).

    Less solar than was sent out, by more than ``slack``, is a contradiction. Solar beyond what
    the slices can hold goes on top of them in proportion to their caps, or else to what was sent
    out; at night, up to ``slack`` of it is counter noise, spread by time, and more is None.
    """
    floors = [s.exported for s in slices]
    tops = [max(cap if cap is not None else 0.0, floor) for cap, floor in zip(caps, floors, strict=True)]
    sent = sum(floors)
    if solar < sent:
        return [floor * solar / sent for floor in floors] if sent - solar <= slack else None
    room = sum(tops)
    if solar >= room:
        sun = [max(cap, 0.0) if cap is not None else 0.0 for cap in caps]
        weights = sun if sum(sun) > 0 else floors if sent > slack else None
        if weights is None:
            if solar - room > slack:
                return None
            weights = [s.end - s.start for s in slices]
        total = sum(weights)
        return [top + (solar - room) * w / total for top, w in zip(tops, weights, strict=True)]

    def amounts(level: float) -> list[float]:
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

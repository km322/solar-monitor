"""Fill logger outages with PG&E's hourly meter data, as an estimate marked "filled".

While the logger is offline the PVS keeps counting, so its lifetime counters still give the
exact energy across an outage; only when it flowed is lost (``energy.distribute`` puts it all
in the hour the readings resume, or spreads it evenly for money). PG&E's hourly data, pulled
for the check against PG&E (``utility_hours``), says how much the house bought and sent out
in each of those hours. ``fill_outage`` uses it to share the outage's energy over its hours:

* Totals never change. The outage's solar, home and grid energy stay what the PVS's counters
  say; PG&E's hours only decide the shape. (PG&E's meter reads about 2% above the PVS's.)
* Grid: each hour gets PG&E's import and export for the part of it the outage covers, each
  direction scaled so it adds up to the PVS's own total.
* Solar and home use: PG&E's meter cannot see solar the house uses as it is made. Each hour's
  solar is at least what was sent out (there is no battery) and at most what the panels made at
  that time of day on the ``SOLAR_CAP_DAYS`` days either side (``_solar_caps``), so hours
  without sun get none and their home use is exactly what was bought. Between those bounds home
  use is taken as one even level unless the grid alone brought in more: an hour's solar is what
  was sent out plus whatever of that level the import does not cover. The level is set so solar
  adds up to the PVS's total; if even the caps fall short (a sunnier day than any around it),
  solar is shared in proportion to them. So solar follows what PG&E saw go out and the shape of
  nearby days, and only the split of daytime home use is a guess.
* Only whole clock hours are filled. The pieces of the hours an outage covers only partly (where
  it starts and ends, or a short outage inside one hour) keep the share the model gives them,
  so the totals still hold, but callers show them as before, estimated (``edge_deltas``); an
  outage with no whole hour in it is not filled at all.
* An outage is filled only when PG&E has published every hour it touches with finite, positive
  numbers and they fit the PVS's (at least as much solar as was sent out); otherwise
  ``fill_outage`` returns None and the outage stays as before, flagged estimated.

The filled values exist only in what the dashboard computes. Nothing is written to the
database, so the check against PG&E (``api.pge_view``), which reads the PVS's own readings,
never compares PG&E with itself.
"""

from __future__ import annotations

import bisect
import math
import sqlite3
import threading
from dataclasses import dataclass

from .energy import SITE_MAX_KW, Bucket

SOLAR_CAP_DAYS = 7
CAP_MIN_WINDOW_SECONDS = 600
CAP_NOISE_KWH = 0.04
CAP_ROBUST_DAYS = 3
SLACK_KWH = 0.05
SLACK_KWH_PER_HOUR = 0.01
FLOAT_SLACK_KWH = 1e-6
WHOLE_FRACTION = 1 - 1e-9
DAY_SECONDS = 86400
HOUR_LOOKBACK_SECONDS = DAY_SECONDS
SOLVE_STEPS = 100
CAP_CACHE_SIZE = 4096

_cap_cache: dict[tuple, list[float | None]] = {}
_cap_cache_lock = threading.Lock()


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
    whole: bool = True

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
    ``exported`` (the consumption meter's gross counters, for money) or only ``net`` (bought
    minus sent out, for the energy charts); with only ``net`` the difference from PG&E's own
    net is shared between the two directions in proportion to what PG&E saw of each, so a
    direction PG&E saw none of (nothing sent out at night) stays at none. The pieces add up
    exactly to these totals (up to float rounding); every piece's solar is at least what it
    sent out, so its home use is at least what it bought. None also when the outage covers no
    whole hour.
    """
    totals = [value for value in (solar, imported, exported, net) if value is not None]
    if t1 <= t0 or solar < 0 or not all(math.isfinite(value) for value in totals):
        return None
    slices = _pge_slices(conn, t0, t1)
    if slices is None:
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
        Piece(s.start, s.end, share, s.imported, s.exported, s.fraction >= WHOLE_FRACTION)
        for s, share in zip(slices, shares, strict=True)
    ]
    if not any(p.whole for p in pieces):
        return None
    values = [v for p in pieces for v in (p.solar, p.imported, p.exported)]
    if not all(math.isfinite(v) for v in values) or any(p.home < -slack for p in pieces):
        return None
    return pieces


def add_pieces(
    pieces: list[Piece], buckets: list[Bucket], values: dict[str, str], covered: list[int] | None = None
) -> None:
    """Add filled pieces to the buckets they overlap, in proportion to time.

    ``values`` maps a bucket series to the ``Piece`` property it takes (``{"production": "solar"}``).
    Each series' filled share is also kept in ``Bucket.filled``, so the dashboard can show it apart.
    ``covered`` (seconds per bucket, as ``api.common.fill_site_buckets`` counts them) gets the
    seconds the pieces span: a filled hour counts as covered.
    """
    if not buckets:
        return
    starts = [b.start for b in buckets]
    for piece in pieces:
        length = piece.end - piece.start
        if length <= 0:
            continue
        for index in range(max(0, bisect.bisect_right(starts, piece.start) - 1), len(buckets)):
            bucket = buckets[index]
            if bucket.start >= piece.end:
                break
            overlap = min(piece.end, bucket.end) - max(piece.start, bucket.start)
            if overlap <= 0:
                continue
            share = overlap / length
            for series, name in values.items():
                kwh = getattr(piece, name) * share
                bucket.values[series] = bucket.values.get(series, 0.0) + kwh
                bucket.filled[series] = bucket.filled.get(series, 0.0) + kwh
            bucket.has_data = True
            if covered is not None:
                covered[index] += overlap


def edge_deltas(pieces: list[Piece], name: str) -> list[tuple[int, int, float]]:
    """``(start, end, kWh)`` of the ``Piece`` property ``name`` for the pieces that are not whole hours.

    Callers hand them to ``energy.distribute`` with ``gap_seconds=0``, so they show exactly as an
    outage did before the fill: estimated.
    """
    return [(p.start, p.end, getattr(p, name)) for p in pieces if not p.whole]


def clear_cap_cache() -> None:
    """Forget the cached solar caps (for tests)."""
    with _cap_cache_lock:
        _cap_cache.clear()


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
    if net is None:
        return None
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
    return (bought, sent) if bought >= 0 and sent >= 0 else None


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

    A day's energy for a slice is the mean of its ``pv_p`` readings in that window (widened to
    ``CAP_MIN_WINDOW_SECONDS`` so a few seconds' slice still holds a reading) times the slice's
    length. Under ``CAP_NOISE_KWH`` counts as none. None when no day around has a reading in
    the window. Caps whose days are all in the past (``t1`` plus the days searched is before the
    newest reading) never change, so they are cached per database file (not for one in memory).
    """
    database = conn.execute("PRAGMA database_list").fetchone()[2]
    key = (database, t0, t1, tuple((s.start, s.end) for s in slices))
    with _cap_cache_lock:
        cached = _cap_cache.get(key)
    if cached is not None:
        return cached
    reach = SOLAR_CAP_DAYS * DAY_SECONDS + CAP_MIN_WINDOW_SECONDS
    lo, hi = t0 - reach, t1 + reach
    rows = conn.execute(
        "SELECT ts, pv_p FROM site WHERE ts >= ? AND ts < ? AND pv_p IS NOT NULL ORDER BY ts", (lo, hi)
    ).fetchall()
    times = [ts for ts, _ in rows]
    power = [0.0]
    for _, kw in rows:
        power.append(power[-1] + min(max(kw, 0.0), SITE_MAX_KW))
    caps = [_slice_cap(s, times, power) for s in slices]
    newest = conn.execute("SELECT MAX(ts) FROM site").fetchone()[0]
    if database and newest is not None and hi <= newest:
        with _cap_cache_lock:
            if len(_cap_cache) >= CAP_CACHE_SIZE:
                _cap_cache.clear()
            _cap_cache[key] = caps
    return caps


def _slice_cap(s: _Slice, times: list[int], power: list[float]) -> float | None:
    """One slice's cap from sorted reading ``times`` and ``power``, the running sum of their power.

    ``power[i]`` is the sum of the readings before index ``i``. With ``CAP_ROBUST_DAYS`` days or
    more to choose from, the second-highest day is taken, so one day with a spurious reading
    cannot lift the cap; with fewer, the highest.
    """
    length = s.end - s.start
    widen = max(0, CAP_MIN_WINDOW_SECONDS - length) / 2
    days = []
    for day in range(-SOLAR_CAP_DAYS, SOLAR_CAP_DAYS + 1):
        if day == 0:
            continue
        a = bisect.bisect_left(times, s.start + day * DAY_SECONDS - widen)
        b = bisect.bisect_left(times, s.end + day * DAY_SECONDS + widen)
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

    A slice whose cap is unknown may hold no more than it sent out. Less solar than was sent
    out altogether, by more than ``slack``, is a contradiction (within it, what was sent out is
    shared down to the solar there is). Solar beyond what the slices can hold (their tops) is
    added on top of them in proportion to their caps (a sunnier day than any around it), or,
    when every cap is zero or unknown, to what was sent out. When that is no more than
    ``slack`` either (night), more than ``slack`` beyond the room is a contradiction, and less
    is counter noise, spread over the outage by time.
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
    shares = amounts(high)
    extra = sum(shares) - solar
    above = [share - floor for share, floor in zip(shares, floors, strict=True)]
    spare = sum(above)
    if spare > 0:
        shares = [floor + part * (1 - extra / spare) for floor, part in zip(floors, above, strict=True)]
    return shares

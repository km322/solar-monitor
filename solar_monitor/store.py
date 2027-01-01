"""SQLite storage for PVS readings. All times are unix seconds (UTC).

* ``polls``: one row per attempt, with the raw answers (compressed), so that readings can be worked out
  again if a firmware update changes their meaning. The raw answers are kept ``RAW_RETENTION_DAYS``.
* ``site``: the whole system's power and lifetime energy counters.
* ``panel_readings`` and ``meter_readings``: one row per serial and measurement time, because the devices
  only refresh every 5 minutes.
* ``utility_hours``: PG&E's own hourly meter data (``pge_sync``), one row per local clock hour.
"""

from __future__ import annotations

import json
import sqlite3
import zlib
from collections import defaultdict
from collections.abc import Iterable, Mapping
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

from .energy import PRIOR_SAMPLES
from .pvs import livedata_time, meter_role, parse_msmt, to_float

RAW_RETENTION_DAYS = 30
LIVEDATA_MAX_AGE = 20 * 60
SITE_VALUES = ("pv_p", "net_p", "site_load_p", "ess_p", "soc", "pv_en", "net_en", "site_load_en", "ess_en")
"""The columns of ``site`` that have the same name in the PVS's live data."""
LATE_SECONDS = 86400
"""A new reading this much older than the newest one is a late one."""
SETTLED_SECONDS = 8 * 86400
"""What readings this much older than the newest one add up to can be kept, until a late one comes.

An outage's share of solar takes the readings of the week after it (``outage_fill.SOLAR_CAP_DAYS``).
"""
NEGATIVE_HOME_KW = -0.1
"""Home usage below this is a current sensor reading backwards; between it and zero is meter noise."""
OLD_OUTAGE_SECONDS = 2 * 86400
"""An outage that ended this long ago is no news any more, for example when email alerts were off then."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS polls (
    id INTEGER PRIMARY KEY,
    ts INTEGER NOT NULL,
    host TEXT,
    ok INTEGER NOT NULL,
    error TEXT,
    sw_rev TEXT,
    uptime REAL,
    raw BLOB
);
CREATE INDEX IF NOT EXISTS polls_ts ON polls (ts);
CREATE TABLE IF NOT EXISTS site (
    ts INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    pvs_time INTEGER,
    pv_p REAL, net_p REAL, site_load_p REAL, ess_p REAL, soc REAL,
    pv_en REAL, net_en REAL, site_load_en REAL, ess_en REAL
);
CREATE TABLE IF NOT EXISTS panels (
    sn TEXT PRIMARY KEY,
    model TEXT,
    first_seen INTEGER,
    last_seen INTEGER
);
CREATE TABLE IF NOT EXISTS panel_readings (
    sn TEXT NOT NULL,
    msmt INTEGER NOT NULL,
    p_kw REAL, lifetime_kwh REAL, temp_c REAL,
    v_dc REAL, i_dc REAL, p_dc_kw REAL, v_ac REAL, i_ac REAL, freq_hz REAL,
    PRIMARY KEY (sn, msmt)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS panel_readings_msmt ON panel_readings (msmt);
CREATE TABLE IF NOT EXISTS meter_readings (
    sn TEXT NOT NULL,
    msmt INTEGER NOT NULL,
    role TEXT,
    p_kw REAL, pos_kwh REAL, neg_kwh REAL, net_kwh REAL,
    PRIMARY KEY (sn, msmt)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS meter_readings_role_msmt ON meter_readings (role, msmt);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    ts INTEGER NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS events_ts ON events (ts);
CREATE TABLE IF NOT EXISTS utility_hours (
    start INTEGER PRIMARY KEY,
    end INTEGER NOT NULL,
    net_kwh REAL,
    imported_kwh REAL, exported_kwh REAL,
    cost REAL,
    fetched INTEGER NOT NULL
);
"""
UTILITY_HOUR_FIELDS = ("start", "end", "net_kwh", "imported_kwh", "exported_kwh", "cost")
LATE_READINGS = "late_readings"
PGE_PULLS = "pge_pulls"


class Version(NamedTuple):
    """What a database holds: every late reading, PG&E pull or poll changes it."""

    path: str
    late: str | None
    pulls: str | None
    poll: int | None
    polled: int | None


class Outage(NamedTuple):
    """A time without a good poll: from the last one before it to the first one after it, or to now.

    ``error`` is what the last failed poll said, or None when no polls were recorded for a long part of it.
    """

    start: int
    end: int
    error: str | None


def connect(path: Path) -> sqlite3.Connection:
    """Open the database, made if needed. A connection is only for the thread that opened it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.executescript(SCHEMA)
    except BaseException:
        conn.close()
        raise
    return conn


def connect_readonly(path: Path) -> sqlite3.Connection:
    """Open the database so that nothing can change its data. One that doesn't exist is an error."""
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str | None) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


def add_event(conn: sqlite3.Connection, ts: int, kind: str, detail: str = "") -> None:
    conn.execute("INSERT INTO events (ts, kind, detail) VALUES (?, ?, ?)", (ts, kind, detail))


def _count(conn: sqlite3.Connection, key: str) -> None:
    """Add one to a counter in ``meta``."""
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, 1) ON CONFLICT (key) DO UPDATE SET value = value + 1",
        (key,),
    )


def version(conn: sqlite3.Connection) -> Version | None:
    """The database's ``Version``, or None for one in memory: nothing worked out from it is kept."""
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    if not path:
        return None
    poll = conn.execute("SELECT id, ts FROM polls ORDER BY id DESC LIMIT 1").fetchone() or (None, None)
    return Version(path, get_meta(conn, LATE_READINGS), get_meta(conn, PGE_PULLS), *poll)


def poll_status(conn: sqlite3.Connection) -> dict | None:
    """The newest poll (``ts``, ``ok``, ``error``) and the time of the ``last_good`` one; None before any."""
    newest = conn.execute("SELECT ts, ok, error FROM polls ORDER BY ts DESC LIMIT 1").fetchone()
    if newest is None:
        return None
    good = conn.execute("SELECT MAX(ts) FROM polls WHERE ok").fetchone()[0]
    return {"ts": newest[0], "ok": bool(newest[1]), "error": newest[2], "last_good": good}


def site_values(livedata: dict[str, str], meters: list[dict[str, str]], poll_ts: int) -> dict | None:
    """The whole-system row: the PVS's live data while it is recent, otherwise worked out from the meters.

    With the meters, solar is the production meter, the grid the consumption meter, and home usage their sum.
    """
    live = {name: to_float(livedata.get(f"/sys/livedata/{name}")) for name in SITE_VALUES}
    pvs_time = livedata_time(livedata.get("/sys/livedata/time"))
    if pvs_time and abs(poll_ts - pvs_time) <= LIVEDATA_MAX_AGE and live["pv_en"] is not None:
        return {"source": "livedata", "pvs_time": int(pvs_time), **live}
    roles = {meter_role(m): m for m in meters}
    production, consumption = roles.get("production"), roles.get("consumption", {})
    if not production:
        return None
    pv_p, net_p = to_float(production.get("p3phsumKw")), to_float(consumption.get("p3phsumKw"))
    pv_en = to_float(production.get("netLtea3phsumKwh"))
    net_en = to_float(consumption.get("netLtea3phsumKwh"))
    return {
        **dict.fromkeys(SITE_VALUES),
        "source": "meters",
        "pvs_time": parse_msmt(production.get("msmtEps")),
        "pv_p": pv_p,
        "net_p": net_p,
        "site_load_p": pv_p + net_p if pv_p is not None and net_p is not None else None,
        "pv_en": pv_en,
        "net_en": net_en,
        "site_load_en": pv_en + net_en if pv_en is not None and net_en is not None else None,
    }


def record_poll(
    conn: sqlite3.Connection,
    ts: int,
    host: str | None,
    readings: dict | None,
    error: str | None = None,
) -> dict:
    """Store one poll, good or failed. Returns how many ``panels`` and ``meters`` readings were new."""
    readings = readings or {}
    gateway = readings.get("gateway") or {}
    raw = zlib.compress(json.dumps(readings, sort_keys=True).encode()) if readings else None
    conn.execute(
        "INSERT INTO polls (ts, host, ok, error, sw_rev, uptime, raw) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            ts,
            host,
            0 if error else 1,
            error,
            gateway.get("/sys/info/sw_rev"),
            to_float(gateway.get("/sys/info/uptime")),
            raw,
        ),
    )
    counts = {"panels": 0, "meters": 0}
    if not error:
        newest = conn.execute("SELECT MAX(ts) FROM site").fetchone()[0] or ts
        meters = readings.get("meters") or []
        site = site_values(readings.get("livedata") or {}, meters, ts)
        if site:
            _insert_site(conn, ts, site)
        times = _insert_meters(conn, meters)
        counts["meters"] = len(times)
        if min([ts, *times]) < newest - LATE_SECONDS:
            _count(conn, LATE_READINGS)
        counts["panels"] = _insert_panels(conn, readings.get("inverters") or [])
    conn.commit()
    return counts


def _insert_site(conn: sqlite3.Connection, ts: int, site: dict) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO site (ts, source, pvs_time, pv_p, net_p, site_load_p, ess_p, soc,"
        " pv_en, net_en, site_load_en, ess_en) VALUES (:ts, :source, :pvs_time, :pv_p, :net_p,"
        " :site_load_p, :ess_p, :soc, :pv_en, :net_en, :site_load_en, :ess_en)",
        {"ts": ts, **site},
    )


def _insert_meters(conn: sqlite3.Connection, meters: list[dict[str, str]]) -> list[int]:
    """Store each meter's new readings. Returns the times of those that were new."""
    added = []
    for meter in meters:
        msmt = parse_msmt(meter.get("msmtEps"))
        if not meter.get("sn") or msmt is None:
            continue
        cursor = conn.execute(
            "INSERT OR IGNORE INTO meter_readings (sn, msmt, role, p_kw, pos_kwh, neg_kwh, net_kwh)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                meter["sn"],
                msmt,
                meter_role(meter),
                to_float(meter.get("p3phsumKw")),
                to_float(meter.get("posLtea3phsumKwh")),
                to_float(meter.get("negLtea3phsumKwh")),
                to_float(meter.get("netLtea3phsumKwh")),
            ),
        )
        if cursor.rowcount:
            added.append(msmt)
    return added


def _insert_panels(conn: sqlite3.Connection, inverters: list[dict[str, str]]) -> int:
    """Register each panel and store its new readings. Returns how many readings were new."""
    added = 0
    for inverter in inverters:
        sn = inverter.get("sn")
        msmt = parse_msmt(inverter.get("msmtEps"))
        if not sn or msmt is None:
            continue
        conn.execute(
            "INSERT INTO panels (sn, model, first_seen, last_seen) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (sn) DO UPDATE SET model = excluded.model,"
            " last_seen = MAX(panels.last_seen, excluded.last_seen)",
            (sn, inverter.get("prodMdlNm"), msmt, msmt),
        )
        cursor = conn.execute(
            "INSERT OR IGNORE INTO panel_readings (sn, msmt, p_kw, lifetime_kwh, temp_c, v_dc, i_dc,"
            " p_dc_kw, v_ac, i_ac, freq_hz) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sn,
                msmt,
                to_float(inverter.get("p3phsumKw")),
                to_float(inverter.get("ltea3phsumKwh")),
                to_float(inverter.get("tHtsnkDegc")),
                to_float(inverter.get("vMppt1V")),
                to_float(inverter.get("iMppt1A")),
                to_float(inverter.get("pMppt1Kw")),
                to_float(inverter.get("vln3phavgV")),
                to_float(inverter.get("i3phsumA")),
                to_float(inverter.get("freqHz")),
            ),
        )
        added += cursor.rowcount
    return added


def _kept_if_missing(column: str) -> str:
    """Upsert SQL for ``column``: the pulled value, or the stored one when the pull lacks it.

    opower leaves these out without a word when one of PG&E's endpoints fails. Once PG&E has revised the
    hour's net, the stored value no longer fits it and is dropped.
    """
    return (
        f"{column} = CASE WHEN excluded.{column} IS NULL AND excluded.net_kwh IS utility_hours.net_kwh"
        f" THEN utility_hours.{column} ELSE excluded.{column} END"
    )


def upsert_utility_hours(conn: sqlite3.Connection, hours: Iterable[Mapping], fetched: int) -> None:
    """Store PG&E hours (mappings with ``UTILITY_HOUR_FIELDS``), replacing those PG&E has revised.

    ``net_kwh`` is import minus export. Fields PG&E does not publish are None or left out.
    """
    rows = [{**dict.fromkeys(UTILITY_HOUR_FIELDS), **hour, "fetched": fetched} for hour in hours]
    kept = ", ".join(_kept_if_missing(column) for column in ("imported_kwh", "exported_kwh", "cost"))
    conn.executemany(
        "INSERT INTO utility_hours (start, end, net_kwh, imported_kwh, exported_kwh, cost, fetched)"
        " VALUES (:start, :end, :net_kwh, :imported_kwh, :exported_kwh, :cost, :fetched)"
        f" ON CONFLICT (start) DO UPDATE SET end = excluded.end, net_kwh = excluded.net_kwh, {kept},"
        " fetched = excluded.fetched",
        rows,
    )
    _count(conn, PGE_PULLS)
    conn.commit()


def home_below_zero(conn: sqlite3.Connection, since: int) -> dict | None:
    """The readings below ``NEGATIVE_HOME_KW`` from ``since`` on: how many, the lowest (kW) and the last."""
    row = conn.execute(
        "SELECT COUNT(*), MIN(site_load_p), MAX(ts) FROM site WHERE ts >= ? AND site_load_p < ?",
        (since, NEGATIVE_HOME_KW),
    ).fetchone()
    if not row[0]:
        return None
    return {"count": row[0], "lowest": row[1], "last_ts": row[2]}


def home_below_zero_started(conn: sqlite3.Connection, ts: int) -> float | None:
    """The home usage stored for ``ts`` if it is the first of a run below ``NEGATIVE_HOME_KW``.

    The stored rows say so, so a logger restarted in the middle of a run does not report it again.
    """
    row = conn.execute("SELECT site_load_p FROM site WHERE ts = ?", (ts,)).fetchone()
    load = row[0] if row else None
    if load is None or load >= NEGATIVE_HOME_KW:
        return None
    previous = conn.execute(
        "SELECT site_load_p FROM site WHERE ts < ? ORDER BY ts DESC LIMIT 1", (ts,)
    ).fetchone()
    if previous is not None and previous[0] is not None and previous[0] < NEGATIVE_HOME_KW:
        return None
    return load


def next_outage(conn: sqlite3.Connection, after: int, now: int, seconds: int) -> Outage | None:
    """The first outage of at least ``seconds`` that began later than ``after`` and is still news."""
    row = conn.execute(
        """
        WITH good AS (SELECT ts FROM polls WHERE ok AND ts BETWEEN ? AND ? UNION SELECT ?),
             gaps AS (SELECT LAG(ts) OVER (ORDER BY ts) AS began, ts AS ended FROM good)
        SELECT began, ended FROM gaps
        WHERE began > ? AND ended - began >= ? AND ended > ? ORDER BY ended LIMIT 1
        """,
        (after, now, now, after, seconds, now - OLD_OUTAGE_SECONDS),
    ).fetchone()
    if row is None:
        return None
    polls = conn.execute(
        "SELECT ts, error FROM polls WHERE ts BETWEEN ? AND ? ORDER BY ts", tuple(row)
    ).fetchall()
    was_off = row["ended"] < now and any(b["ts"] - a["ts"] >= seconds for a, b in pairwise(polls))
    errors = [poll["error"] for poll in polls if poll["error"]]
    return Outage(*row, errors[-1] if errors and not was_off else None)


def panel_hours(conn: sqlite3.Connection, start: int, above_kw: float) -> defaultdict[str, set[int]]:
    """The hours since ``start``, counted from 1970, in which each panel made more than ``above_kw``."""
    hours = defaultdict(set)
    for sn, hour in conn.execute(
        "SELECT sn, msmt / 3600 FROM panel_readings WHERE msmt >= ? AND p_kw > ?", (start, above_kw)
    ):
        hours[sn].add(hour)
    return hours


def last_power(conn: sqlite3.Connection, sn: str, above_kw: float) -> int | None:
    """When the panel ``sn`` last made more than ``above_kw``."""
    return conn.execute(
        "SELECT MAX(msmt) FROM panel_readings WHERE sn = ? AND p_kw > ?", (sn, above_kw)
    ).fetchone()[0]


def window_samples(
    conn: sqlite3.Connection,
    table: str,
    time_column: str,
    columns: tuple[str, ...],
    start: int,
    end: int,
    where: str = "",
    params: tuple = (),
) -> list[tuple]:
    """Rows ``(time, *columns)`` with time in ``[start, end]``, plus neighbours, oldest first.

    The ``PRIOR_SAMPLES`` rows before the window let the bad-read filter judge its first sample, and the row
    after it lets the last interval be split at the window's end. ``table``, the column names and ``where``
    become part of the SQL, so they must never come from a request.
    """
    selected = ", ".join((time_column, *columns))
    condition = f"{where} AND " if where else ""
    cursor = conn.cursor()
    cursor.row_factory = None
    return cursor.execute(
        f"""
        SELECT {selected} FROM (
            SELECT {selected} FROM {table} WHERE {condition}{time_column} < ?
            ORDER BY {time_column} DESC LIMIT {PRIOR_SAMPLES})
        UNION ALL SELECT {selected} FROM {table} WHERE {condition}{time_column} >= ? AND {time_column} <= ?
        UNION ALL SELECT {selected} FROM (
            SELECT {selected} FROM {table} WHERE {condition}{time_column} > ? ORDER BY {time_column} LIMIT 1)
        ORDER BY {time_column}
        """,
        (*params, start, *params, start, end, *params, end),
    ).fetchall()


def prune_raw(conn: sqlite3.Connection, now: int) -> None:
    """Drop the raw answers older than ``RAW_RETENTION_DAYS``."""
    cutoff = now - RAW_RETENTION_DAYS * 86400
    conn.execute("UPDATE polls SET raw = NULL WHERE ts < ? AND raw IS NOT NULL", (cutoff,))
    conn.commit()

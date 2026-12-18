"""SQLite storage for PVS readings.

Every poll is stored three ways:

* ``polls``: one row per attempt, with the raw responses (compressed) so data can
  be re-derived if a firmware update changes field meanings. Raw bodies are
  pruned after ``RAW_RETENTION_DAYS``; parsed rows are kept forever.
* ``site``: whole-system power and the PVS's lifetime energy counters.
* ``panel_readings`` / ``meter_readings``: per-device rows, deduplicated by
  ``(serial, measurement time)`` because devices only refresh every 5 minutes.

``utility_hours`` holds PG&E's own hourly meter data (the optional "Check against
PG&E", see ``pge_sync``), one row per local clock hour. PG&E revises recent hours,
so a pulled hour replaces the stored one (``upsert_utility_hours``).

Home usage below ``NEGATIVE_HOME_KW`` (kW) is impossible: a home cannot use less than
nothing, so a reading under it means a current sensor reads backwards (seen while the car
charger runs). Readings just under zero are rounding and meter noise, hence the margin. The
logger, the Home screen, the live feed and the Troubleshoot window all use this one value.

All times are unix seconds (UTC).
"""

from __future__ import annotations

import json
import sqlite3
import time
import zlib
from collections.abc import Iterable, Mapping
from pathlib import Path

from .energy import PRIOR_SAMPLES
from .pvs import livedata_time, meter_role, parse_msmt, to_float

RAW_RETENTION_DAYS = 30
LIVEDATA_MAX_AGE = 20 * 60
NEGATIVE_HOME_KW = -0.1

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


def connect(path: Path) -> sqlite3.Connection:
    """Open (and create if needed) the database. Safe to use from one thread per connection."""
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


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str | None) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


def add_event(conn: sqlite3.Connection, ts: int, kind: str, detail: str = "") -> None:
    conn.execute("INSERT INTO events (ts, kind, detail) VALUES (?, ?, ?)", (ts, kind, detail))


def poll_status(conn: sqlite3.Connection) -> dict | None:
    """The newest poll (``ts``, ``ok``, ``error``) and when the newest good one was (None: no polls yet)."""
    newest = conn.execute("SELECT ts, ok, error FROM polls ORDER BY ts DESC LIMIT 1").fetchone()
    if newest is None:
        return None
    good = conn.execute("SELECT MAX(ts) FROM polls WHERE ok").fetchone()[0]
    return {"ts": newest[0], "ok": bool(newest[1]), "error": newest[2], "last_good": good}


def site_values(livedata: dict[str, str], meters: list[dict[str, str]], poll_ts: int) -> dict | None:
    """Build the whole-system row, preferring PVS livedata and falling back to the meters.

    Livedata is used when its timestamp is recent; otherwise production comes from
    the production meter and grid flow from the consumption meter, with home usage
    computed as production + net grid flow.
    """

    def live(name):
        return to_float(livedata.get(f"/sys/livedata/{name}"))

    pvs_time = livedata_time(livedata.get("/sys/livedata/time"))
    if pvs_time and abs(poll_ts - pvs_time) <= LIVEDATA_MAX_AGE and live("pv_en") is not None:
        return {
            "source": "livedata",
            "pvs_time": int(pvs_time),
            "pv_p": live("pv_p"),
            "net_p": live("net_p"),
            "site_load_p": live("site_load_p"),
            "ess_p": live("ess_p"),
            "soc": live("soc"),
            "pv_en": live("pv_en"),
            "net_en": live("net_en"),
            "site_load_en": live("site_load_en"),
            "ess_en": live("ess_en"),
        }
    roles = {meter_role(m): m for m in meters}
    production = roles.get("production")
    if not production:
        return None
    consumption = roles.get("consumption")
    pv_p = to_float(production.get("p3phsumKw"))
    pv_en = to_float(production.get("netLtea3phsumKwh"))
    net_p = to_float(consumption.get("p3phsumKw")) if consumption else None
    net_en = to_float(consumption.get("netLtea3phsumKwh")) if consumption else None
    return {
        "source": "meters",
        "pvs_time": parse_msmt(production.get("msmtEps")),
        "pv_p": pv_p,
        "net_p": net_p,
        "site_load_p": pv_p + net_p if pv_p is not None and net_p is not None else None,
        "ess_p": None,
        "soc": None,
        "pv_en": pv_en,
        "net_en": net_en,
        "site_load_en": pv_en + net_en if pv_en is not None and net_en is not None else None,
        "ess_en": None,
    }


def record_poll(
    conn: sqlite3.Connection,
    ts: int,
    host: str | None,
    readings: dict | None,
    error: str | None = None,
) -> dict:
    """Store one poll (successful or not). Returns counts of new rows for logging."""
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
    counts = {"site": 0, "panels": 0, "meters": 0}
    if error:
        conn.commit()
        return counts

    meters = readings.get("meters") or []
    counts["site"] = _insert_site(conn, ts, site_values(readings.get("livedata") or {}, meters, ts))
    counts["meters"] = _insert_meters(conn, meters)
    counts["panels"] = _insert_panels(conn, readings.get("inverters") or [])
    conn.commit()
    return counts


def _insert_site(conn: sqlite3.Connection, ts: int, site: dict | None) -> int:
    """Store the whole-site reading for ``ts``, if there is one. Returns the rows written."""
    if not site:
        return 0
    conn.execute(
        "INSERT OR REPLACE INTO site (ts, source, pvs_time, pv_p, net_p, site_load_p, ess_p, soc,"
        " pv_en, net_en, site_load_en, ess_en) VALUES (:ts, :source, :pvs_time, :pv_p, :net_p,"
        " :site_load_p, :ess_p, :soc, :pv_en, :net_en, :site_load_en, :ess_en)",
        {"ts": ts, **site},
    )
    return 1


def _insert_meters(conn: sqlite3.Connection, meters: list[dict[str, str]]) -> int:
    """Store each meter's new readings. Returns how many readings were new."""
    added = 0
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
        added += cursor.rowcount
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

    opower quietly leaves out the cost (or the import/export split) when one of PG&E's
    endpoints fails, so a pull can bring an hour back without them; that must not erase what
    an earlier pull stored. The stored value is kept only while the hour's net is unchanged:
    once PG&E revises the net, the old values no longer fit it.
    """
    return (
        f"{column} = CASE WHEN excluded.{column} IS NULL AND excluded.net_kwh IS utility_hours.net_kwh"
        f" THEN utility_hours.{column} ELSE excluded.{column} END"
    )


def upsert_utility_hours(conn: sqlite3.Connection, hours: Iterable[Mapping], fetched: int) -> int:
    """Store PG&E hours (mappings with ``UTILITY_HOUR_FIELDS``), replacing any stored for the same start.

    ``net_kwh`` is import minus export (negative = sent out); ``imported_kwh``, ``exported_kwh``
    and ``cost`` are None when PG&E does not publish them. A pull that lacks one of those three
    for an hour whose net is unchanged keeps the stored value (``_kept_if_missing``). Returns the
    rows written.
    """
    rows = [{**{name: hour.get(name) for name in UTILITY_HOUR_FIELDS}, "fetched": fetched} for hour in hours]
    kept = ", ".join(_kept_if_missing(column) for column in ("imported_kwh", "exported_kwh", "cost"))
    conn.executemany(
        "INSERT INTO utility_hours (start, end, net_kwh, imported_kwh, exported_kwh, cost, fetched)"
        " VALUES (:start, :end, :net_kwh, :imported_kwh, :exported_kwh, :cost, :fetched)"
        f" ON CONFLICT (start) DO UPDATE SET end = excluded.end, net_kwh = excluded.net_kwh, {kept},"
        " fetched = excluded.fetched",
        rows,
    )
    conn.commit()
    return len(rows)


def home_below_zero(conn: sqlite3.Connection, since: int) -> dict | None:
    """Stored home usage readings below ``NEGATIVE_HOME_KW`` from ``since`` on, or None when there are none.

    Returns ``count``, the ``lowest`` reading (kW) and ``last_ts``, the newest such reading's
    time. The values are reported as stored, never corrected: they show a sensor fault.
    ``site.ts`` is the table's primary key, so the time range is an index lookup.
    """
    row = conn.execute(
        "SELECT COUNT(*), MIN(site_load_p), MAX(ts) FROM site WHERE ts >= ? AND site_load_p < ?",
        (since, NEGATIVE_HOME_KW),
    ).fetchone()
    if not row[0]:
        return None
    return {"count": row[0], "lowest": row[1], "last_ts": row[2]}


def home_below_zero_started(conn: sqlite3.Connection, ts: int) -> float | None:
    """The home usage stored for ``ts`` when it is below zero and the site row before it was not.

    That is the start of an episode of backwards readings. It looks at the stored rows, not
    at memory, so a logger restarted in the middle of an episode does not report it again.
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

    The ``PRIOR_SAMPLES`` rows before the window give the counter bad-read filter
    a real previous value for the first sample inside it, and the one row after
    lets the last interval be split across the window's end. ``where`` (with its
    ``params``) narrows every part. ``table``, the column names and ``where`` are
    pasted into the SQL, so they must be internal constants, never user input.
    """
    selected = ", ".join((time_column, *columns))
    condition = f"{where} AND " if where else ""
    rows = conn.execute(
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
    return [tuple(row) for row in rows]


def prune_raw(conn: sqlite3.Connection, now: int | None = None) -> int:
    """Drop raw response bodies older than the retention window. Returns rows pruned."""
    cutoff = int(now if now is not None else time.time()) - RAW_RETENTION_DAYS * 86400
    cursor = conn.execute("UPDATE polls SET raw = NULL WHERE ts < ? AND raw IS NOT NULL", (cutoff,))
    conn.commit()
    return cursor.rowcount


def raw_readings(row: sqlite3.Row) -> dict | None:
    """Decode the raw readings stored with a poll row."""
    return json.loads(zlib.decompress(row["raw"])) if row["raw"] else None

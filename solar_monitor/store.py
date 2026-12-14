"""SQLite storage for PVS readings.

Every poll is stored three ways:

* ``polls``: one row per attempt, with the raw responses (compressed) so data can
  be re-derived if a firmware update changes field meanings. Raw bodies are
  pruned after ``RAW_RETENTION_DAYS``; parsed rows are kept forever.
* ``site``: whole-system power and the PVS's lifetime energy counters.
* ``panel_readings`` / ``meter_readings``: per-device rows, deduplicated by
  ``(serial, measurement time)`` because devices only refresh every 5 minutes.

All times are unix seconds (UTC).
"""

from __future__ import annotations

import json
import sqlite3
import time
import zlib
from pathlib import Path

from .energy import PRIOR_SAMPLES
from .pvs import livedata_time, meter_role, parse_msmt, to_float

RAW_RETENTION_DAYS = 30
LIVEDATA_MAX_AGE = 20 * 60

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
"""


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


def site_values(livedata: dict[str, str], meters: list[dict[str, str]], poll_ts: int) -> dict | None:
    """Build the whole-system row, preferring PVS livedata and falling back to the meters.

    Livedata is used when its timestamp is recent, unless it lacks the grid counter
    that the consumption meter has (some PVS firmware reports only solar there).
    Otherwise production comes from the production meter and grid flow from the
    consumption meter, with home usage computed as production + net grid flow.
    """

    def live(name):
        return to_float(livedata.get(f"/sys/livedata/{name}"))

    from_meters = _meter_site_values(meters)
    pvs_time = livedata_time(livedata.get("/sys/livedata/time"))
    fresh = pvs_time and abs(poll_ts - pvs_time) <= LIVEDATA_MAX_AGE and live("pv_en") is not None
    grid_only_on_meter = live("net_en") is None and from_meters and from_meters["net_en"] is not None
    if fresh and not grid_only_on_meter:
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
    return from_meters


def _meter_site_values(meters: list[dict[str, str]]) -> dict | None:
    """The whole-system row from the production and consumption meters, or None without production."""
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

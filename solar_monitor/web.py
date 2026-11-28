"""The parents' dashboard: a small read-only web server for the home network.

Routes:

* ``/`` and ``/static/*``: the single-page dashboard (``solar_monitor/static``).
* ``/api/now``: Home screen data.
* ``/api/history?range=day|week|month|year|lifetime&date=YYYY-MM-DD``: History charts.
* ``/api/panels``: Panels screen.
* ``/api/panels/<serial>``: one panel's 7-day history and today's power curve.

Each request opens its own SQLite connection, so the server can run beside the logger.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import sqlite3
import time
from collections.abc import Callable
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit
from zoneinfo import ZoneInfo

from . import api, billing, store

log = logging.getLogger("solar_monitor.web")
STATIC_DIR = Path(__file__).resolve().parent / "static"
EARLIEST_DATE = date(2000, 1, 1)
CONTENT_TYPES = {".js": "text/javascript"}


def parse_history_query(query: dict[str, list[str]], today: date) -> tuple[str, date]:
    """The ``range`` (default ``day``) and anchor ``date`` (default and maximum: today) of a History request.

    Raises ``ValueError`` with a message for the client when either is invalid.
    """
    range_kind = (query.get("range") or ["day"])[0]
    try:
        anchor = date.fromisoformat((query.get("date") or [today.isoformat()])[0])
    except ValueError:
        raise ValueError("date must be YYYY-MM-DD") from None
    if range_kind not in api.RANGES:
        raise ValueError(f"range must be one of {', '.join(api.RANGES)}")
    if anchor < EARLIEST_DATE:
        raise ValueError(f"date must be on or after {EARLIEST_DATE.isoformat()}")
    return range_kind, min(anchor, today)


class DashboardServer(ThreadingHTTPServer):
    """HTTP server holding the database path, time zone and clock for handlers."""

    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        db_path: Path,
        tz: ZoneInfo,
        site_name: str = "",
        clock: Callable[[], float] = time.time,
        household: billing.Household | None = None,
    ):
        super().__init__(address, DashboardHandler)
        self.db_path = db_path
        self.tz = tz
        self.site_name = site_name
        self.clock = clock
        self.household = household


class DashboardHandler(BaseHTTPRequestHandler):
    server: DashboardServer
    server_version = "SolarMonitor"

    def log_message(self, format, *args):
        log.debug("%s - %s", self.address_string(), format % args)

    def do_GET(self):
        url = urlsplit(self.path)
        path = unquote(url.path)
        try:
            if path == "/" or path == "/index.html":
                self._static("index.html")
            elif path.startswith("/static/"):
                self._static(path[len("/static/") :])
            elif path.startswith("/api/"):
                self._api(path, parse_qs(url.query))
            else:
                self._json(404, {"error": "not found"})
        except Exception:
            log.exception("error handling %s", self.path)
            self._json(500, {"error": "internal error"})

    def _api(self, path: str, query: dict[str, list[str]]):
        now_ts = int(self.server.clock())
        tz = self.server.tz
        conn = self._open_readonly()
        try:
            if path == "/api/now":
                self._json(200, api.now(conn, tz, now_ts, self.server.site_name, self.server.household))
            elif path == "/api/history":
                today = datetime.fromtimestamp(now_ts, tz).date()
                try:
                    range_kind, anchor = parse_history_query(query, today)
                except ValueError as error:
                    self._json(400, {"error": str(error)})
                    return
                self._json(200, api.history(conn, range_kind, anchor, tz, today, self.server.household))
            elif path == "/api/panels":
                self._json(200, api.panels(conn, tz, now_ts))
            elif path.startswith("/api/panels/"):
                detail = api.panel_detail(conn, path[len("/api/panels/") :], tz, now_ts)
                self._json(200 if detail else 404, detail or {"error": "unknown panel"})
            else:
                self._json(404, {"error": "not found"})
        finally:
            conn.close()

    def _open_readonly(self) -> sqlite3.Connection:
        """A new read-only connection for this request, so the dashboard can never change the data."""
        conn = sqlite3.connect(
            f"{Path(self.server.db_path).resolve().as_uri()}?mode=ro", uri=True, timeout=10
        )
        conn.row_factory = sqlite3.Row
        return conn

    def _static(self, name: str):
        try:
            target = (STATIC_DIR / name).resolve()
        except (OSError, ValueError):
            self._json(404, {"error": "not found"})
            return
        if STATIC_DIR not in target.parents or not target.is_file():
            self._json(404, {"error": "not found"})
            return
        body = target.read_bytes()
        content_type = (
            CONTENT_TYPES.get(target.suffix)
            or mimetypes.guess_type(target.name)[0]
            or "application/octet-stream"
        )
        if content_type.startswith("text/") or content_type.endswith("javascript"):
            content_type += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def make_server(
    db_path: Path,
    tz: ZoneInfo,
    host: str = "0.0.0.0",
    port: int = 8080,
    site_name: str = "",
    clock: Callable[[], float] = time.time,
    household: billing.Household | None = None,
) -> DashboardServer:
    """Create the dashboard server (call ``serve_forever()`` to run it)."""
    store.connect(db_path).close()
    return DashboardServer((host, port), db_path, tz, site_name, clock, household)

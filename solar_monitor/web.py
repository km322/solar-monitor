"""The parents' dashboard: a small read-only web server for the home network.

Routes:

* ``/`` and ``/static/*``: the single-page dashboard (``solar_monitor/static``).
* ``/api/now``: Home screen data.
* ``/api/history?range=day|week|month|year|lifetime&date=YYYY-MM-DD``: History charts.
* ``/api/panels``: Panels screen.
* ``/api/panels/<serial>``: one panel's 7-day history and today's power curve.

Each request opens its own SQLite connection, so the server can run beside the logger.
API answers are computed one at a time; static files are served alongside them.
Only requests addressed to an IP address, ``localhost`` or a ``.local`` name are answered,
so a web page that rebinds its own name to this computer cannot read the dashboard.
Every response carries ``X-Dashboard-Version``, a hash of the static files, so an open page
can reload itself after an upgrade.
"""

from __future__ import annotations

import hashlib
import html
import ipaddress
import json
import logging
import mimetypes
import sqlite3
import threading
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
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; "
        "form-action 'none'; object-src 'none'; frame-ancestors 'none'"
    ),
}
API_LOCK = threading.Lock()


def static_version(directory: Path = STATIC_DIR) -> str:
    """A short hash of every file under ``directory``, which changes whenever the dashboard is upgraded."""
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*")):
        if path.is_file() and not path.name.startswith("."):
            digest.update(path.relative_to(directory).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:12]


def allowed_host(host: str | None) -> bool:
    """Whether a request's ``Host`` header names this computer on the home network.

    Allowed: an IP address, ``localhost`` or a ``.local`` name, with or without a port. A missing
    header is allowed too, because browsers always send one.
    """
    if host is None:
        return True
    try:
        name = (urlsplit(f"//{host}").hostname or "").rstrip(".")
    except ValueError:
        return False
    if name == "localhost" or name.endswith(".local"):
        return True
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def misdirected_page(home_url: str) -> bytes:
    """The page shown when the dashboard is opened by a name it does not answer to.

    It links to ``home_url`` (the address by the Mac's ``.local`` name) when that is known.
    """
    link = html.escape(home_url)
    where = f'<a href="{link}/">{link}</a> instead, or the IP address' if link else "the address"
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Use the dashboard's address</title></head>"
        '<body style="font: 1.25rem/1.5 system-ui, sans-serif; max-width: 34em; margin: 2em auto; '
        'padding: 0 1em">'
        "<h1>Use the dashboard's address</h1>"
        f"<p>The solar dashboard does not open with this address. Open {where} "
        "shown in logs/solar.log on the Mac that runs it.</p>"
        "</body></html>"
    ).encode()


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
    """HTTP server holding the database path, time zone, clock and static-file version for handlers."""

    daemon_threads = True
    request_queue_size = 128

    def __init__(
        self,
        address: tuple[str, int],
        db_path: Path,
        tz: ZoneInfo,
        site_name: str = "",
        clock: Callable[[], float] = time.time,
        household: billing.Household | None = None,
        home_url: str = "",
    ):
        super().__init__(address, DashboardHandler)
        self.db_path = db_path
        self.tz = tz
        self.site_name = site_name
        self.clock = clock
        self.household = household
        self.home_url = home_url
        self.static_version = static_version()

    def handle_error(self, request, client_address):
        """Log what a handler let through (in practice only dropped connections) at debug level.

        The default prints a traceback to stderr, which goes to a log file nothing rotates.
        """
        log.debug("connection from %s failed", client_address[0], exc_info=True)


class DashboardHandler(BaseHTTPRequestHandler):
    server: DashboardServer
    server_version = "SolarMonitor"
    timeout = 30

    def version_string(self):
        """The Server header: the app name only, without the Python version."""
        return self.server_version

    def log_message(self, format, *args):
        log.debug("%s - %s", self.address_string(), format % args)

    def end_headers(self):
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.send_header("X-Dashboard-Version", self.server.static_version)
        super().end_headers()

    def do_GET(self):
        url = urlsplit(self.path)
        path = unquote(url.path)
        try:
            if not allowed_host(self.headers.get("Host")):
                self._misdirected(path)
            elif path == "/" or path == "/index.html":
                self._static("index.html")
            elif path.startswith("/static/"):
                self._static(path[len("/static/") :])
            elif path.startswith("/api/"):
                self._api(path, parse_qs(url.query))
            else:
                self._json(404, {"error": "not found"})
        except (ConnectionError, TimeoutError):
            log.debug("client left during %s", self.path)
        except Exception:
            log.exception("error handling %s", self.path)
            self._json(500, {"error": "internal error"})

    do_HEAD = do_GET

    def _api(self, path: str, query: dict[str, list[str]]):
        with API_LOCK:
            status, payload = self._api_answer(path, query)
        self._json(status, payload)

    def _api_answer(self, path: str, query: dict[str, list[str]]) -> tuple[int, object]:
        """The status and JSON payload for an ``/api/`` request."""
        now_ts = int(self.server.clock())
        tz = self.server.tz
        conn = self._open_readonly()
        try:
            if path == "/api/now":
                return 200, api.now(conn, tz, now_ts, self.server.site_name, self.server.household)
            if path == "/api/history":
                today = datetime.fromtimestamp(now_ts, tz).date()
                try:
                    range_kind, anchor = parse_history_query(query, today)
                except ValueError as error:
                    return 400, {"error": str(error)}
                return 200, api.history(conn, range_kind, anchor, tz, today, self.server.household)
            if path == "/api/panels":
                return 200, api.panels(conn, tz, now_ts)
            if path.startswith("/api/panels/"):
                detail = api.panel_detail(conn, path[len("/api/panels/") :], tz, now_ts)
                return (200, detail) if detail else (404, {"error": "unknown panel"})
            return 404, {"error": "not found"}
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
        self._send(200, content_type, "no-cache", body)

    def _misdirected(self, path: str):
        """Refuse a request sent to another name: JSON for the API, else a page saying where to go."""
        if path.startswith("/api/"):
            self._json(421, {"error": "misdirected request"})
        else:
            self._send(421, "text/html; charset=utf-8", "no-store", misdirected_page(self.server.home_url))

    def _json(self, status: int, payload):
        self._send(status, "application/json", "no-store", json.dumps(payload).encode())

    def _send(self, status: int, content_type: str, cache_control: str, body: bytes):
        """Send a complete response; a ``HEAD`` request gets the same headers without the body."""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


def make_server(
    db_path: Path,
    tz: ZoneInfo,
    host: str = "0.0.0.0",
    port: int = 8080,
    site_name: str = "",
    clock: Callable[[], float] = time.time,
    household: billing.Household | None = None,
    home_url: str = "",
) -> DashboardServer:
    """Create the dashboard server (call ``serve_forever()`` to run it).

    ``home_url`` is the address a request sent to another name is pointed to.
    """
    store.connect(db_path).close()
    return DashboardServer((host, port), db_path, tz, site_name, clock, household, home_url)

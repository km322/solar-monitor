"""The parents' dashboard: a small web server for the home network.

It only reads, with one exception: ``POST /api/roof`` keeps the drawing of where the panels are on the
roof, in a file of its own. Nothing here can change the PVS, the readings or a setting.

Routes:

* ``/`` and ``/static/*``: the single-page dashboard (``solar_monitor/static``).
* ``/api/now``: Home screen data. With the "Check against PG&E" window on, it also sums up that
  check's warnings for Home (``pge_check``, see ``api.pge_view.pge_check``).
* ``/api/live``: the PVS's live solar, home and grid power, read every few seconds for an open
  Home screen (``live.LiveFeed``, which ``run.py`` hands the server while the logger runs; ``404``
  without one). It reaches the network, so it is not held behind the other API answers.
* ``/api/history?range=day|week|month|year|lifetime&date=YYYY-MM-DD``: History charts.
* ``/api/panels``: Panels screen.
* ``/api/panels/<serial>``: one panel's 7-day history and today's power curve.
* ``/api/timelapse?date=YYYY-MM-DD``: every panel's power and energy through one day, to replay it.
* ``/api/roof``: the roof drawing of the Panels screen, ``{"layout": <object or null>}``; a ``POST``
  of the same JSON replaces it, and null removes it (``roof``).
* ``/api/session``: whether the Troubleshoot window can run a check,
  whether the "Check against PG&E" window is on, whether ``/api/live`` is available, and the
  app's version (shown at the bottom of the page).
* ``/login`` (``GET`` the form, ``POST`` to sign in) and ``POST /logout``: see ``auth``.
* ``POST /api/check``: run the connection test. The server is given the one function this
  runs (``run.py`` passes the connection test); the request cannot add to or change it.
* ``/api/pge``: PG&E's hourly meter data checked against the PVS's (``api.pge_view``).
* ``POST /api/pge/sync``: pull from PG&E now (or wait for the pull already running).
* ``POST /api/pge/mfa``: one PG&E sign-in step, the form field ``option`` (where PG&E sends the
  code) or ``code`` (the code). The three PG&E routes answer ``404`` unless ``PGE_USERNAME`` and
  ``PGE_PASSWORD`` are set (or in the demo); see ``pge_sync``.

When ``DASHBOARD_USERNAME`` and ``DASHBOARD_PASSWORD`` are set, everything except the sign-in page,
its stylesheet and the app icons needs a session cookie: pages redirect to ``/login`` and ``/api/``
answers ``401``. ``POST`` is accepted only on the ``POST`` paths above (``POST_PATHS``); one a
browser sends from another website is refused (``same_origin``). Every other write method or path
gets ``501``.

Each request opens its own SQLite connection, so the server can run beside the logger.
API answers are computed one at a time; static files, live readings, the connection test and
PG&E pulls run alongside them.
Only requests addressed to an IP address, ``localhost`` or a ``.local`` name are answered,
so a web page that rebinds its own name to this computer cannot read the dashboard.
Every response carries ``X-Dashboard-Version``, a hash of the app's version and the static files,
so an open page reloads itself after an upgrade, even one that only changes the version number.
"""

from __future__ import annotations

import hashlib
import html
import ipaddress
import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit
from zoneinfo import ZoneInfo

from . import __version__, api, auth, billing, roof, store, system
from .energy import local_date
from .pge_sync import Conflict, PgeSync

log = logging.getLogger("solar_monitor.web")
STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}
EARLIEST_DATE = date(2000, 1, 1)
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; "
        "form-action 'self'; object-src 'none'; frame-ancestors 'none'"
    ),
}
API_LOCK = threading.Lock()
PUBLIC_STATIC = frozenset({"style.css", "icon.svg", "apple-touch-icon.png"})
POST_PATHS = frozenset({"/login", "/logout", "/api/check", "/api/pge/sync", "/api/pge/mfa", "/api/roof"})
MAX_FORM_BYTES = 4096


def static_files(directory: Path = STATIC_DIR) -> dict[str, Path]:
    """Every file under ``directory`` that is served, by its name in the address (``js/home.js``)."""
    return {
        path.relative_to(directory).as_posix(): path
        for path in directory.rglob("*")
        if path.is_file() and not path.name.startswith(".")
    }


def static_version(directory: Path = STATIC_DIR, version: str = __version__) -> str:
    """A short hash of the app's ``version`` and every file under ``directory``.

    It changes whenever the dashboard is upgraded, including when only the version number changes.
    """
    digest = hashlib.sha256(version.encode() + b"\0")
    for name, path in sorted(static_files(directory).items()):
        digest.update(name.encode() + b"\0")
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

    It links to ``home_url`` (the address by this computer's ``.local`` name) when that is known.
    """
    link = html.escape(home_url)
    where = f'Open <a href="{link}/">{link}</a> instead, or use' if link else "Use"
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Use the dashboard's address</title></head>"
        '<body style="font: 1.25rem/1.5 system-ui, sans-serif; max-width: 34em; margin: 2em auto; '
        'padding: 0 1em">'
        "<h1>Use the dashboard's address</h1>"
        f"<p>The solar dashboard does not open with this address. {where} "
        "the IP address of the computer that runs it.</p>"
        "</body></html>"
    ).encode()


def same_origin(origin: str | None, host: str | None, fetch_site: str | None) -> bool:
    """Whether a ``POST`` came from the dashboard's own pages rather than from another website.

    Browsers send ``Sec-Fetch-Site`` (which a page cannot fake) and ``Origin``. ``Sec-Fetch-Site``
    must be ``same-origin``, and ``Origin`` must name the address the request went to; it may be
    ``null`` when ``Sec-Fetch-Site`` vouches for the page, since some referrer policies blank it.
    A request with neither header (not from a browser) is accepted.
    """
    if fetch_site is not None and fetch_site not in ("same-origin", "none"):
        return False
    if origin is None or (origin == "null" and fetch_site == "same-origin"):
        return True
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(host) and parts.netloc.lower() == host.lower()


class SharedRun:
    """Runs ``task`` for whoever asks, one run at a time: a request made during a run gets that run's result.

    So however many pages press Troubleshoot at once, the PVS sees one connection test at a time.
    """

    def __init__(self, task: Callable[[], dict]):
        self.task = task
        self._lock = threading.Lock()
        self._current: Future | None = None

    def run(self) -> dict:
        with self._lock:
            future, owner = self._current, False
            if future is None:
                future, owner = Future(), True
                self._current = future
        if owner:
            try:
                future.set_result(self.task())
            except Exception as exc:
                future.set_exception(exc)
            finally:
                with self._lock:
                    self._current = None
        return future.result()


def parse_date(query: dict[str, list[str]], today: date) -> date:
    """The ``date`` (default and maximum: today) of a request.

    Raises ``ValueError`` with a message for the client when it is invalid.
    """
    try:
        day = date.fromisoformat((query.get("date") or [today.isoformat()])[0])
    except ValueError:
        raise ValueError("date must be YYYY-MM-DD") from None
    if day < EARLIEST_DATE:
        raise ValueError(f"date must be on or after {EARLIEST_DATE.isoformat()}")
    return min(day, today)


def parse_history_query(query: dict[str, list[str]], today: date) -> tuple[str, date]:
    """The ``range`` (default ``day``) and anchor ``date`` (see ``parse_date``) of a History request.

    Raises ``ValueError`` with a message for the client when either is invalid.
    """
    anchor = parse_date(query, today)
    range_kind = (query.get("range") or ["day"])[0]
    if range_kind not in api.RANGES:
        raise ValueError(f"range must be one of {', '.join(api.RANGES)}")
    return range_kind, anchor


class DashboardServer(ThreadingHTTPServer):
    """HTTP server holding what handlers need: database, time zone, clock, static version, sign-in and check.

    ``sessions`` is None when sign-in is off; ``check`` is None when no connection test is available;
    ``pge`` is None when the PG&E check is off; ``live`` (anything with a ``read()`` that returns a
    JSON-able dict, in practice ``live.LiveFeed``) is None when there are no live readings.
    """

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
        sessions: auth.Sessions | None = None,
        check: Callable[[], dict] | None = None,
        pge: PgeSync | None = None,
        live=None,
    ):
        super().__init__(address, DashboardHandler)
        self.db_path = db_path
        self.roof_file = roof.file_for(db_path)
        self.tz = tz
        self.site_name = site_name
        self.clock = clock
        self.household = household
        self.home_url = home_url
        self.sessions = sessions
        self.throttle = auth.Throttle(clock)
        self.check = SharedRun(check) if check else None
        self.pge = pge
        self.live = live
        self.static_version = static_version()

    def server_bind(self):
        """Take the port, or fail when another program has it."""
        self.allow_reuse_address = not system.exclusive_port(self.socket)
        super().server_bind()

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

    def parse_request(self) -> bool:
        """Also split the address. As in the base class, False means a bad request was answered."""
        if not super().parse_request():
            return False
        try:
            self.url = urlsplit(self.path)
        except ValueError:
            self.send_error(400, "Bad request address")
            return False
        return True

    def do_GET(self):
        path = unquote(self.url.path)
        try:
            if not allowed_host(self.headers.get("Host")):
                self._misdirected(path)
            elif path == "/login":
                self._signin_form()
            elif not (self._signed_in() or self._public(path)):
                self._signin_required(path)
            elif path == "/" or path == "/index.html":
                self._static("index.html")
            elif path.startswith("/static/"):
                self._static(path[len("/static/") :])
            elif path == "/api/live":
                self._live()
            elif path == "/api/roof":
                self._roof()
            elif path.startswith("/api/"):
                self._api(path, parse_qs(self.url.query))
            else:
                self._json(404, {"error": "not found"})
        except (ConnectionError, TimeoutError):
            log.debug("client left during %s", self.path)
        except Exception:
            log.exception("error handling %s", self.path)
            self._json(500, {"error": "internal error"})

    do_HEAD = do_GET

    def do_POST(self):
        path = unquote(self.url.path)
        try:
            if path not in POST_PATHS:
                self.send_error(501, "Unsupported method ('POST')")
            elif not allowed_host(self.headers.get("Host")):
                self._misdirected(path)
            elif not same_origin(
                self.headers.get("Origin"), self.headers.get("Host"), self.headers.get("Sec-Fetch-Site")
            ):
                origin = self.headers.get("Origin")
                log.debug("refused a POST to %s from another website (Origin %.80r)", path, origin)
                self._json(403, {"error": "refused: the request came from another website"})
            elif path == "/login":
                self._signin()
            elif path == "/logout":
                self._redirect("/login" if self.server.sessions else "/", auth.CLEAR_COOKIE)
            elif not self._signed_in():
                self._signin_required(path)
            elif path == "/api/roof":
                self._save_roof()
            else:
                self._api_post(path)
        except (ConnectionError, TimeoutError):
            log.debug("client left during %s", self.path)
        except Exception:
            log.exception("error handling %s", self.path)
            self._json(500, {"error": "internal error"})

    def _signed_in(self) -> bool:
        """Whether sign-in is off or the request carries a valid session cookie.

        An HTTP/0.9 request has no header object, only an empty dict without ``get_all``, so it
        carries no cookie.
        """
        sessions = self.server.sessions
        if sessions is None:
            return True
        get_all = getattr(self.headers, "get_all", None)
        return sessions.signed_in("; ".join(get_all("Cookie") or []) if get_all else None)

    @staticmethod
    def _public(path: str) -> bool:
        """The files the sign-in page needs (and the app icons), which carry no household data."""
        return path.startswith("/static/") and path[len("/static/") :] in PUBLIC_STATIC

    def _signin_required(self, path: str):
        if path.startswith("/api/"):
            self._json(401, {"error": "sign in required"})
        else:
            self._redirect("/login")

    def _signin_form(self, status: int = 200, error: str = "", username: str = "", remember: bool = False):
        """The sign-in page, or the dashboard when sign-in is off or this browser is already signed in."""
        if self.server.sessions is None or (not error and self._signed_in()):
            self._redirect("/")
            return
        page = auth.signin_page(error, username, remember)
        self._send(status, "text/html; charset=utf-8", "no-store", page)

    def _signin(self):
        """Check a sign-in attempt; if it is right, set the session cookie and open the dashboard."""
        sessions = self.server.sessions
        form = self._read_form()
        if form is None:
            return
        if sessions is None:
            self._redirect("/")
            return
        username = (form.get("username") or [""])[0]
        password = (form.get("password") or [""])[0]
        remember = (form.get("remember") or [""])[0] == "1"
        address = self.client_address[0]
        throttle = self.server.throttle
        wait = throttle.wait_seconds(address)
        if wait:
            self._signin_form(429, auth.wait_message(wait), username, remember)
        elif sessions.credentials_match(username, password):
            throttle.succeeded(address)
            log.info("dashboard sign-in from %s", address)
            self._redirect("/", sessions.cookie(remember))
        else:
            throttle.failed(address)
            log.warning("wrong dashboard username or password from %s", address)
            wait = throttle.wait_seconds(address)
            error = "Wrong username or password."
            if wait:
                error = f"{error} {auth.wait_message(wait)}"
            self._signin_form(429 if wait else 200, error, username, remember)

    def _read_body(self, max_bytes: int) -> bytes | None:
        """The request's body; None after answering one that has no valid length or is too long."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= max_bytes:
            self._json(413, {"error": "request body too large"})
            return None
        return self.rfile.read(length)

    def _read_form(self) -> dict[str, list[str]] | None:
        """The request's form fields; None after answering a body that can't be read as such."""
        body = self._read_body(MAX_FORM_BYTES)
        if body is None:
            return None
        try:
            return parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True, max_num_fields=20)
        except ValueError:
            self._json(400, {"error": "too many form fields"})
            return None

    def _api_post(self, path: str):
        """The dashboard's own actions, once the request passed the address, origin and sign-in checks."""
        form = self._read_form()
        if form is None:
            return
        if path == "/api/check":
            self._check()
        elif self.server.pge is None:
            self._json(404, {"error": "not found"})
        elif path == "/api/pge/sync":
            self._pge_sync()
        else:
            self._pge_mfa(form)

    def _check(self):
        """Run the one connection test the server was given (no input from the request reaches it)."""
        if self.server.check is None:
            self._json(404, {"error": "not found"})
            return
        log.info("connection test requested from the dashboard by %s", self.client_address[0])
        self._json(200, self.server.check.run())

    def _pge_sync(self):
        """Pull from PG&E now (sharing a pull already running), then answer with the fresh report."""
        log.info("PG&E pull requested from the dashboard by %s", self.client_address[0])
        self.server.pge.sync()
        self._api("/api/pge", {})

    def _pge_mfa(self, form: dict[str, list[str]]):
        """One sign-in step: ``option`` (where PG&E sends the code) or ``code``, never both."""
        options, codes = form.get("option", []), form.get("code", [])
        if len(options) + len(codes) != 1:
            self._json(400, {"error": "send either option or code"})
            return
        step = "where to send the code" if options else "the code"
        log.info("PG&E sign-in step (%s) from the dashboard by %s", step, self.client_address[0])
        try:
            if options:
                self.server.pge.choose(options[0])
            else:
                self.server.pge.submit_code(codes[0])
        except ValueError as error:
            self._json(400, {"error": str(error)})
            return
        except Conflict as error:
            self._json(409, {"error": str(error)})
            return
        self._api("/api/pge", {})

    def _live(self):
        """The live reading, outside ``API_LOCK``: it may wait a few seconds for the PVS."""
        if self.server.live is None:
            self._json(404, {"error": "not found"})
        else:
            self._json(200, self.server.live.read())

    def _roof(self):
        with API_LOCK:
            body = roof.load(self.server.roof_file)
        self._send(200, "application/json", "no-store", body)

    def _save_roof(self):
        """Keep the roof layout that was sent. A web form can't send this content type, only the page can."""
        body = self._read_body(roof.MAX_BYTES)
        if body is None:
            return
        if self.headers.get_content_type() != "application/json":
            self._json(415, {"error": "the content type must be application/json"})
            return
        try:
            with API_LOCK:
                saved = roof.save(self.server.roof_file, body)
        except ValueError as error:
            self._json(400, {"error": str(error)})
            return
        log.info("roof layout changed from the dashboard by %s", self.client_address[0])
        self._send(200, "application/json", "no-store", saved)

    def _redirect(self, location: str, cookie: str | None = None):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def _api(self, path: str, query: dict[str, list[str]]):
        with API_LOCK:
            status, payload = self._api_answer(path, query)
        self._json(status, payload)

    def _api_answer(self, path: str, query: dict[str, list[str]]) -> tuple[int, object]:
        """The status and JSON payload for an ``/api/`` request."""
        if path == "/api/session":
            return 200, {
                "check": self.server.check is not None,
                "pge": self.server.pge is not None,
                "live": self.server.live is not None,
                "version": __version__,
            }
        if path == "/api/pge" and self.server.pge is None:
            return 404, {"error": "not found"}
        now_ts = int(self.server.clock())
        tz = self.server.tz
        today = local_date(now_ts, tz)
        conn = self._open_readonly()
        try:
            if path == "/api/now":
                pge = self.server.pge
                return 200, api.now(
                    conn,
                    tz,
                    now_ts,
                    self.server.site_name,
                    self.server.household,
                    pge.status if pge is not None else None,
                )
            if path == "/api/history":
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
            if path == "/api/timelapse":
                try:
                    day = parse_date(query, today)
                except ValueError as error:
                    return 400, {"error": str(error)}
                return 200, api.timelapse(conn, day, tz, now_ts)
            if path == "/api/pge":
                status = self.server.pge.status()
                return 200, api.pge_report(conn, tz, now_ts, status, self.server.household)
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
        """A dashboard file. With sign-in on, the page is marked ``signin-on`` so Sign out shows at once.

        The name asked for is only looked up, never made into a path: on Windows just looking for a
        file such as ``//example.com/x`` would send this user's sign-in to that computer.
        """
        target = static_files().get(name)
        if target is None:
            self._json(404, {"error": "not found"})
            return
        body = target.read_bytes()
        if name == "index.html" and self.server.sessions is not None:
            body = body.replace(b"<body>", b'<body class="signin-on">', 1)
        self._send(200, STATIC_TYPES.get(target.suffix, "application/octet-stream"), "no-cache", body)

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
    login: tuple[str, str] | None = None,
    check: Callable[[], dict] | None = None,
    pge: PgeSync | None = None,
    live=None,
) -> DashboardServer:
    """Create the dashboard server (call ``serve_forever()`` to run it).

    ``home_url`` is the address a request sent to another name is pointed to. ``login`` is the
    ``(username, password)`` that turns sign-in on; its cookie key is kept next to the database.
    ``check`` is the connection test ``POST /api/check`` runs, taking no arguments. ``pge`` turns
    on the "Check against PG&E" routes. ``live`` is the live feed ``GET /api/live`` reads (an
    object with ``read()``, so this module never loads the PVS client itself).
    """
    store.connect(db_path).close()
    sessions = None
    if login:
        secret = auth.load_secret(Path(db_path).resolve().parent / auth.SECRET_FILE)
        sessions = auth.Sessions(login, secret, clock)
    return DashboardServer(
        (host, port), db_path, tz, site_name, clock, household, home_url, sessions, check, pge, live
    )

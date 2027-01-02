"""The dashboard: a small web server for the home network.

It only reads the database. It writes two things itself: the roof drawing (``POST /api/roof``) and, in
``.env``, the settings that are no secrets (``POST /api/settings``).

* ``/`` and ``/static/*``: the page and its files.
* ``/api/now``, ``/api/history?range=day|week|month|year|lifetime&date=YYYY-MM-DD``, ``/api/panels``,
  ``/api/panels/<serial>`` and ``/api/timelapse?date=YYYY-MM-DD``: the answers of ``api``.
* ``/api/live``: the PVS's power right now, or ``404`` without a live feed.
* ``/api/roof``: the roof drawing, ``{"layout": <object or null>}``; a ``POST`` of the same JSON replaces it.
* ``/api/settings``: the settings that the page may show. A ``POST`` of a JSON object with the changed ones
  saves them and restarts the app; ``400`` names the ones that can't be right. ``404`` where there are none.
* ``POST /api/settings/bill``: the settings in a PG&E bill, sent as a PDF. Nothing is saved, and ``400`` says
  why the bill can't be used.
* ``POST /api/settings/test-email``: send a test email now.
* ``/api/session``: which optional features are on, and the app's version.
* ``/api/update``, ``POST /api/update/check`` and ``POST /api/update/install``: the update button. The form
  field ``version`` says yes to the release the check found. ``404`` where the button can't work.
* ``/login`` and ``POST /logout``: signing in and out.
* ``POST /api/check``: run the connection test.
* ``/api/pge``, ``POST /api/pge/sync`` and ``POST /api/pge/mfa``: the check against PG&E, a pull now (with
  the form field ``full``, of every hour PG&E has), and one PG&E sign-in step (the form field ``option``
  or ``code``). ``404`` while the check is off.

With sign-in on, everything but ``/login`` and ``PUBLIC_FILES`` needs a session cookie: pages redirect to
``/login`` and ``/api/`` answers ``401``. A ``POST`` from another website is refused (``same_origin``), and
one to any other path gets ``501``.

Each request opens its own SQLite connection, so the server can run beside the logger. ``/api/`` answers
are worked out one at a time; files, live readings, the connection test and PG&E pulls don't wait for them.
Every response has ``X-Dashboard-Version``, so that an open page reloads itself after an upgrade.

The page names its files with that version in the address (``/static/<version>/app.js``), so a browser
keeps them until the next upgrade. Files and long answers are sent compressed.
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import html
import ipaddress
import json
import logging
import re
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

from . import __version__, api, auth, billing, pdf, roof, store, system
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
PUBLIC_FILES = frozenset({"/static/style.css", "/static/icon.svg", "/static/apple-touch-icon.png"})
"""What the sign-in page loads. None of it says anything about the household."""
POST_PATHS = frozenset(
    {
        "/login",
        "/logout",
        "/api/check",
        "/api/pge/sync",
        "/api/pge/mfa",
        "/api/roof",
        "/api/settings",
        "/api/settings/bill",
        "/api/settings/test-email",
        "/api/update/check",
        "/api/update/install",
    }
)
MAX_FORM_BYTES = 4096
MAX_DROPPED_BYTES = 30_000_000
VERSIONED = re.compile(r"([0-9a-f]{12})/(.+)")
COMPRESS_BYTES = 1000
FOR_GOOD = "max-age=31536000, immutable"
NOT_FOUND = (404, {"error": "not found"})
MAX_CONNECTIONS = 100


def static_files(directory: Path = STATIC_DIR) -> dict[str, Path]:
    """Every file under ``directory`` that is served, by its name in the address (``js/home.js``)."""
    return {
        path.relative_to(directory).as_posix(): path
        for path in directory.rglob("*")
        if path.is_file() and not path.name.startswith(".")
    }


def static_version(directory: Path = STATIC_DIR, version: str = __version__) -> str:
    """A short hash of the app's ``version`` and every served file: any upgrade changes it."""
    digest = hashlib.sha256(version.encode() + b"\0")
    for name, path in sorted(static_files(directory).items()):
        digest.update(name.encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:12]


def page_files(version: str, signed_in: bool) -> dict[str, bytes]:
    """What is sent for every file.

    The page gets addresses with ``version``, and names all its modules at the start, so that the browser
    doesn't find them one after another. ``signed_in`` makes it show Sign out from the start.
    """
    files = {name: path.read_bytes() for name, path in static_files().items()}
    preload = '  <link rel="modulepreload" href="/static/{}">\n'
    modules = "".join(preload.format(name) for name in sorted(files) if name.endswith(".js"))
    page = files["index.html"].decode().replace("</head>", f"{modules}</head>", 1)
    if signed_in:
        page = page.replace("<body>", '<body class="signin-on">', 1)
    files["index.html"] = page.replace('"/static/', f'"/static/{version}/').encode()
    return files


def allowed_host(host: str | None) -> bool:
    """Whether a ``Host`` header is an IP address, ``localhost`` or a ``.local`` name.

    A website can point its own name at this computer, and could then read the dashboard as if it were
    its own. A missing header is allowed, because browsers always send one.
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
    """The page shown for a name the dashboard does not answer to, with a link to ``home_url`` if known."""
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

    A page can fake neither header. Some referrer policies make ``Origin`` ``null``, which is accepted
    when ``Sec-Fetch-Site`` vouches for the page. A request with neither header is accepted: it is not from
    a browser.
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
    """Runs ``task`` once at a time: whoever asks during a run gets that run's result."""

    def __init__(self, task: Callable[[], dict]):
        self.task = task
        self._lock = threading.Lock()
        self._current: Future | None = None

    def run(self) -> dict:
        with self._lock:
            future = self._current
            owner = future is None
            if owner:
                future = self._current = Future()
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
    """The ``date`` asked for, by default and at most today. ``ValueError`` has a message for the client."""
    try:
        day = date.fromisoformat((query.get("date") or [today.isoformat()])[0])
    except ValueError:
        raise ValueError("date must be YYYY-MM-DD") from None
    if day < EARLIEST_DATE:
        raise ValueError(f"date must be on or after {EARLIEST_DATE.isoformat()}")
    return min(day, today)


def parse_history_query(query: dict[str, list[str]], today: date) -> tuple[str, date]:
    """The ``range`` (by default ``day``) and ``date`` of a History request, checked like ``parse_date``."""
    anchor = parse_date(query, today)
    range_kind = (query.get("range") or ["day"])[0]
    if range_kind not in api.RANGES:
        raise ValueError(f"range must be one of {', '.join(api.RANGES)}")
    return range_kind, anchor


class DashboardServer(ThreadingHTTPServer):
    """What every request needs, made by ``make_server``. An optional feature that is off is None."""

    daemon_threads = True
    request_queue_size = 128

    def __init__(
        self,
        address: tuple[str, int],
        db_path: Path,
        tz: ZoneInfo,
        site_name: str,
        clock: Callable[[], float],
        household: billing.Household | None,
        home_url: str,
        sessions: auth.Sessions | None,
        check: Callable[[], dict] | None,
        pge: PgeSync | None,
        live,
        update,
        settings,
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
        self.update = update
        self.settings = settings
        self.free_connections = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self.static_version = static_version()
        self.files = page_files(self.static_version, signed_in=sessions is not None)
        self.packed = {name: gzip.compress(body) for name, body in self.files.items()}

    def process_request(self, request, client_address):
        """Serve ``MAX_CONNECTIONS`` at once and close the rest: each takes a thread and a file."""
        if self.free_connections.acquire(blocking=False):
            super().process_request(request, client_address)
        else:
            self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        """Serve one connection, then free its place."""
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.free_connections.release()

    def server_bind(self):
        """Take the port, or fail when another program has it."""
        self.allow_reuse_address = not system.exclusive_port(self.socket)
        super().server_bind()

    def handle_error(self, request, client_address):
        """Log a dropped connection at debug level; the default prints to stderr, which nothing rotates."""
        log.debug("connection from %s failed", client_address[0], exc_info=True)


class DashboardHandler(BaseHTTPRequestHandler):
    """Answers one request, once its address, its origin and its sign-in are checked."""

    server: DashboardServer
    server_version = "SolarMonitor"
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 30

    def version_string(self):
        """The ``Server`` header, without the Python version the default adds."""
        return self.server_version

    def log_message(self, format, *args):
        log.debug("%s - %s", self.address_string(), format % args)

    def end_headers(self):
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.send_header("X-Dashboard-Version", self.server.static_version)
        if self.close_connection:
            self.send_header("Connection", "close")
        super().end_headers()

    def parse_request(self) -> bool:
        """Also split the address. As in the base class, False means a bad request was answered.

        A connection is only kept after a ``GET`` without a body: the others may leave it unread.
        """
        if not super().parse_request():
            return False
        if self.command != "GET" or "Content-Length" in self.headers or "Transfer-Encoding" in self.headers:
            self.close_connection = True
        try:
            self.url = urlsplit(self.path)
        except ValueError:
            self.send_error(400, "Bad request address")
            return False
        return True

    def do_GET(self):
        self._answer(self._get)

    do_HEAD = do_GET

    def do_POST(self):
        self._answer(self._post)

    def _answer(self, route: Callable[[str], None]):
        """Run ``route`` with the request's path. An error in it is logged and answered with a 500.

        It also ends the connection, as part of another answer may be sent already.
        """
        try:
            route(unquote(self.url.path))
        except (ConnectionError, TimeoutError):
            self.close_connection = True
            log.debug("client left during %s", self.path)
        except Exception:
            self.close_connection = True
            log.exception("error handling %s", self.path)
            self._json(500, {"error": "internal error"})

    def _get(self, path: str):
        if not allowed_host(self.headers.get("Host")):
            self._misdirected(path)
        elif path == "/login":
            self._signin_form()
        elif not (self._signed_in() or path.replace(f"/{self.server.static_version}/", "/") in PUBLIC_FILES):
            self._signin_required(path)
        elif path in ("/", "/index.html"):
            self._static("index.html")
        elif path.startswith("/static/"):
            self._static(path.removeprefix("/static/"))
        elif path == "/api/live":
            self._live()
        elif path == "/api/roof":
            self._roof()
        elif path == "/api/update":
            self._update(path)
        elif path == "/api/settings":
            self._settings()
        elif path.startswith("/api/"):
            self._api(path, parse_qs(self.url.query))
        else:
            self._json(*NOT_FOUND)

    def _post(self, path: str):
        host, origin = self.headers.get("Host"), self.headers.get("Origin")
        if path not in POST_PATHS:
            self.send_error(501, "Unsupported method ('POST')")
        elif not allowed_host(host):
            self._misdirected(path)
        elif not same_origin(origin, host, self.headers.get("Sec-Fetch-Site")):
            log.debug("refused a POST to %s from another website (Origin %.80r)", path, origin)
            self._json(403, {"error": "refused: the request came from another website"})
        elif path == "/login":
            self._signin()
        elif path == "/logout":
            self._redirect("/login" if self.server.sessions else "/", auth.CLEAR_COOKIE)
        elif not self._signed_in():
            self._signin_required(path)
            self._drop_body()
        elif path == "/api/roof":
            self._save_roof()
        elif path == "/api/settings":
            self._save_settings()
        elif path == "/api/settings/bill":
            self._read_bill()
        else:
            self._api_post(path)

    def _signed_in(self) -> bool:
        """Whether sign-in is off or the request has a valid session cookie.

        The headers of an HTTP/0.9 request are a plain empty dict, without ``get_all``.
        """
        sessions = self.server.sessions
        if sessions is None:
            return True
        get_all = getattr(self.headers, "get_all", None)
        return sessions.signed_in("; ".join(get_all("Cookie") or []) if get_all else None)

    def _signin_required(self, path: str):
        if path.startswith("/api/"):
            self._json(401, {"error": "sign in required"})
        else:
            self._redirect("/login")

    def _signin_form(self, status: int = 200, error: str = "", username: str = "", remember: bool = False):
        """The sign-in page, or the dashboard for a browser that doesn't need it."""
        if self.server.sessions is None or (not error and self._signed_in()):
            self._redirect("/")
            return
        page = auth.signin_page(error, username, remember)
        self._send(status, "text/html; charset=utf-8", "no-store", page)

    def _signin(self):
        """Check a username and password; the right ones get the session cookie and the dashboard."""
        sessions = self.server.sessions
        form = self._read_form()
        if form is None:
            return
        if sessions is None:
            self._redirect("/")
            return
        username = form.get("username", [""])[0]
        password = form.get("password", [""])[0]
        remember = form.get("remember", [""])[0] == "1"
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

    def _body_length(self) -> int:
        """The length that the request gives for its body, or -1 for one that is not a number."""
        try:
            return int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return -1

    def _read_body(self, max_bytes: int) -> bytes | None:
        """The request's body; None after refusing one without a valid length or that is too long."""
        length = self._body_length()
        if not 0 <= length <= max_bytes:
            self._json(413, {"error": "that file is too large"})
            self._drop_body()
            return None
        return self.rfile.read(length)

    def _drop_body(self):
        """Read the body of a request that is already refused: some browsers lose the answer otherwise."""
        left = min(self._body_length(), MAX_DROPPED_BYTES)
        while left > 0 and (chunk := self.rfile.read1(min(left, 65536))):
            left -= len(chunk)

    def _read_form(self) -> dict[str, list[str]] | None:
        """The request's form fields; None after refusing a body that has too many or is too long."""
        body = self._read_body(MAX_FORM_BYTES)
        if body is None:
            return None
        try:
            return parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True, max_num_fields=20)
        except ValueError:
            self._json(400, {"error": "too many form fields"})
            return None

    def _read_typed(self, content_type: str, max_bytes: int) -> bytes | None:
        """A body of ``content_type``, one that no form on a website can send; None after refusing another."""
        body = self._read_body(max_bytes)
        if body is not None and self.headers.get_content_type() != content_type:
            self._json(415, {"error": f"the content type must be {content_type}"})
            return None
        return body

    def _api_post(self, path: str):
        """Run the connection test, a test email, a step of an update or one of the check against PG&E."""
        form = self._read_form()
        if form is None:
            return
        if path == "/api/check":
            self._check()
        elif path.startswith("/api/update/"):
            self._update(path, form)
        elif path == "/api/settings/test-email":
            self._test_email()
        elif self.server.pge is None:
            self._json(*NOT_FOUND)
        elif path == "/api/pge/sync":
            self._pge_sync(form)
        else:
            self._pge_mfa(form)

    def _check(self):
        """Run the connection test the server was given. Nothing in the request reaches it."""
        if self.server.check is None:
            self._json(*NOT_FOUND)
            return
        log.info("connection test requested from the dashboard by %s", self.client_address[0])
        self._json(200, self.server.check.run())

    def _update(self, path: str, form: dict[str, list[str]] | None = None):
        """How the update stands, after looking for a new version or saying yes to the one that was found."""
        update = self.server.update
        if update is None:
            self._json(*NOT_FOUND)
        elif path == "/api/update":
            self._json(200, update.status())
        elif path == "/api/update/check":
            self._json(200, update.check())
        else:
            log.info("update requested from the dashboard by %s", self.client_address[0])
            try:
                self._json(200, update.install(form.get("version", [""])[0]))
            except ValueError as error:
                self._json(409, {"error": str(error)})

    def _pge_sync(self, form: dict[str, list[str]]):
        """Pull from PG&E, or wait for the pull already running, and answer with the new report."""
        full = "full" in form
        log.info(
            "PG&E %s requested from the dashboard by %s",
            "full pull" if full else "pull",
            self.client_address[0],
        )
        self.server.pge.sync(full=full)
        self._api("/api/pge", {})

    def _pge_mfa(self, form: dict[str, list[str]]):
        """One PG&E sign-in step: ``option`` (where to send the code) or ``code``, never both."""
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
        """The live reading. It may wait seconds for the PVS, so it does not hold ``API_LOCK``."""
        if self.server.live is None:
            self._json(*NOT_FOUND)
        else:
            self._json(200, self.server.live.read())

    def _roof(self):
        with API_LOCK:
            body = roof.load(self.server.roof_file)
        self._send(200, "application/json", "no-store", body)

    def _save_roof(self):
        """Keep the roof layout that was sent."""
        body = self._read_typed("application/json", roof.MAX_BYTES)
        if body is None:
            return
        try:
            with API_LOCK:
                saved = roof.save(self.server.roof_file, body)
        except ValueError as error:
            self._json(400, {"error": str(error)})
            return
        log.info("roof layout changed from the dashboard by %s", self.client_address[0])
        self._send(200, "application/json", "no-store", saved)

    def _settings(self):
        if self.server.settings is None:
            self._json(*NOT_FOUND)
        else:
            self._json(200, self.server.settings.read())

    def _save_settings(self):
        """Save the settings that were sent, then restart the app, also for a browser that left meanwhile."""
        settings = self.server.settings
        if settings is None:
            self._json(*NOT_FOUND)
            return
        body = self._read_typed("application/json", MAX_FORM_BYTES)
        if body is None:
            return
        try:
            with API_LOCK:
                settings.save(body)
        except ValueError as error:
            self._json(400, {"error": str(error), "problems": error.problems})
            return
        log.info("settings saved from the dashboard by %s; restarting", self.client_address[0])
        try:
            self._json(200, {})
        finally:
            settings.restart()

    def _read_bill(self):
        """What the bill that was sent says. Nothing of it is saved or logged."""
        if self.server.settings is None:
            self._json(*NOT_FOUND)
            return
        body = self._read_typed("application/pdf", pdf.MAX_BYTES)
        if body is None:
            return
        log.info("bill read for the dashboard by %s", self.client_address[0])
        try:
            self._json(200, {"values": self.server.settings.from_bill(body)})
        except ValueError as error:
            self._json(400, {"error": str(error)})

    def _test_email(self):
        if self.server.settings is None:
            self._json(*NOT_FOUND)
            return
        log.info("test email requested from the dashboard by %s", self.client_address[0])
        self._json(200, self.server.settings.test_email())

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
        server = self.server
        if path == "/api/session":
            return 200, {
                "check": server.check is not None,
                "pge": server.pge is not None,
                "live": server.live is not None,
                "update": server.update is not None,
                "settings": server.settings is not None,
                "version": __version__,
            }
        if path == "/api/pge" and server.pge is None:
            return NOT_FOUND
        now_ts = int(server.clock())
        tz = server.tz
        today = local_date(now_ts, tz)
        with contextlib.closing(self._open_readonly()) as conn:
            if path == "/api/now":
                read_pge_status = server.pge.status if server.pge is not None else None
                return 200, api.now(conn, tz, now_ts, server.site_name, server.household, read_pge_status)
            if path == "/api/history":
                try:
                    range_kind, anchor = parse_history_query(query, today)
                except ValueError as error:
                    return 400, {"error": str(error)}
                return 200, api.history(conn, range_kind, anchor, tz, today, server.household)
            if path == "/api/panels":
                return 200, api.panels(conn, tz, now_ts, roof.numbers(server.roof_file))
            if path.startswith("/api/panels/"):
                detail = api.panel_detail(conn, path.removeprefix("/api/panels/"), tz, now_ts)
                return (200, detail) if detail else (404, {"error": "unknown panel"})
            if path == "/api/timelapse":
                try:
                    day = parse_date(query, today)
                except ValueError as error:
                    return 400, {"error": str(error)}
                return 200, api.timelapse(conn, day, tz, now_ts, roof.numbers(server.roof_file))
            if path == "/api/pge":
                return 200, api.pge_report(conn, tz, now_ts, server.pge.status(), server.household)
            return NOT_FOUND

    def _open_readonly(self) -> sqlite3.Connection:
        """A new read-only connection, so that no request can change the data."""
        conn = store.connect_readonly(self.server.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _static(self, name: str):
        """A file of the page as it was at the start. A page from before an upgrade gets the new file.

        The name asked for is only looked up, never made into a path: on Windows just looking for a
        file such as ``//example.com/x`` would send this user's sign-in to that computer.
        """
        version, name = match.groups() if (match := VERSIONED.fullmatch(name)) else (None, name)
        body = self.server.files.get(name)
        if body is None:
            self._json(*NOT_FOUND)
            return
        kind = STATIC_TYPES.get(Path(name).suffix, "application/octet-stream")
        keep = version == self.server.static_version
        self._send(200, kind, FOR_GOOD if keep else "no-cache", body, self.server.packed[name])

    def _misdirected(self, path: str):
        """Refuse a request sent to a name that is not allowed, and say which address to open."""
        if path.startswith("/api/"):
            self._json(421, {"error": "misdirected request"})
        else:
            self._send(421, "text/html; charset=utf-8", "no-store", misdirected_page(self.server.home_url))

    def _json(self, status: int, payload):
        self._send(status, "application/json", "no-store", json.dumps(payload).encode())

    def _send(
        self, status: int, content_type: str, cache_control: str, body: bytes, packed: bytes | None = None
    ):
        """Send a whole response, without the body for ``HEAD``. ``packed``: the compressed body, if known."""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if len(body) > COMPRESS_BYTES:
            self.send_header("Vary", "Accept-Encoding")
            if "gzip" in self.headers.get("Accept-Encoding", ""):
                body = packed or gzip.compress(body, 5)
                self.send_header("Content-Encoding", "gzip")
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
    update=None,
    settings=None,
) -> DashboardServer:
    """The dashboard server, which ``serve_forever()`` runs.

    ``home_url`` is the address shown to a request for a name that is not allowed. ``login`` is the
    ``(username, password)`` that turns sign-in on. ``check`` is the connection test and ``live`` an object
    whose ``read()`` gives the live reading; both are handed in so that this module can't reach the PVS.
    ``update`` is the ``update.Updater`` and ``settings`` the ``settings_page.SettingsPage``, handed in so
    that it can't reach the internet either.
    """
    store.connect(db_path).close()
    sessions = None
    if login:
        secret = auth.load_secret(db_path.resolve().parent / auth.SECRET_FILE)
        sessions = auth.Sessions(login, secret, clock)
    return DashboardServer(
        (host, port),
        db_path,
        tz,
        site_name,
        clock,
        household,
        home_url,
        sessions,
        check,
        pge,
        live,
        update,
        settings,
    )

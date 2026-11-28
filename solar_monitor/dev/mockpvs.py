"""A practice PVS: a local HTTPS server that imitates the PVS varserver API.

It serves the real PVS6 capture in ``tests/fixtures`` and reproduces the
behaviors the client must handle: Basic-auth login with a session cookie,
session expiry, no-login identity reads, raw (not percent-encoded) queries,
``400 0x0040`` for empty matches, and inverters going dark or stale at night.

Run standalone with ``python3 -m solar_monitor.dev.mockpvs`` and point
``solar_monitor.check`` at the printed address.
"""

from __future__ import annotations

import argparse
import base64
import json
import secrets
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ..config import PROJECT_ROOT

FIXTURES = PROJECT_ROOT / "tests" / "fixtures"

PUBLIC_VARS = frozenset(
    {
        "/network/report/send",
        "/sys/info/serialnum",
        "/sys/info/model",
        "/sys/info/hwrev",
        "/sys/info/fwrev",
        "/sys/info/boardtype",
        "/sys/info/sw_rev",
        "/sys/info/ssid",
        "/sys/info/lmac",
        "/sys/info/active_interface",
    }
)


def _error(status: int, description: str, code: str | None = None) -> dict:
    body = {"status": status, "description": description}
    if code:
        body["errorcode"] = code
    return body


class MockPVSState:
    """Mutable state of the practice PVS, shared by request handlers.

    ``requests`` logs the ``(method, path)`` of every HTTP request received and
    ``connections`` counts accepted TLS connections, so tests can prove that
    nothing reached the PVS. ``clock`` (unix seconds) stamps the readings, so
    tests can make them follow a fake clock.

    At ``night`` solar power is zero and the inverters disappear, unless
    ``inverters_frozen_at`` is set: inverters then keep reporting that time (and
    at night their last, tiny power), as real PVS6 firmware does after sunset or
    when it loses contact with them.
    """

    def __init__(self, variables: dict[str, str]):
        self._initial_variables = dict(variables)
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        """Return to the starting state: initial variables, no sessions, normal replies, empty logs."""
        with self.lock:
            self.variables = dict(self._initial_variables)
            self.session_ttl = 300.0
            self.sessions: dict[str, float] = {}
            self.clock: Callable[[], float] = time.time
            self.night = False
            self.inverters_frozen_at: int | None = None
            self.login_attempts = 0
            self.unauth_mode = "401"
            self.vars_status: int | str | None = None
            self.vars_queue: list[int | str] = []
            self.requests: deque[tuple[str, str]] = deque(maxlen=1000)
            self.connections = 0

    @property
    def serial(self) -> str:
        return self.variables["/sys/info/serialnum"]

    @property
    def password(self) -> str:
        return self.serial[-5:]

    def visible(self) -> dict[str, str]:
        """Variables currently readable.

        The sample data is stamped with the ``clock`` time (livedata) and its latest
        5-minute boundary (devices), like a live PVS.
        """
        visible = dict(self.variables)
        now = int(self.clock())
        for name in visible:
            if name.endswith("/msmtEps"):
                frozen = self.inverters_frozen_at is not None and name.startswith("/sys/devices/inverter/")
                visible[name] = _boundary(self.inverters_frozen_at if frozen else now)
        if "/sys/livedata/time" in visible:
            visible["/sys/livedata/time"] = str(now)
        if self.night:
            for name in [n for n in visible if n.startswith("/sys/devices/inverter/")]:
                if self.inverters_frozen_at is None:
                    del visible[name]
                elif name.endswith("/p3phsumKw"):
                    visible[name] = "0.000600"
            if "/sys/livedata/pv_p" in visible:
                visible["/sys/livedata/pv_p"] = "0.000000"
                visible["/sys/livedata/net_p"] = visible.get("/sys/livedata/site_load_p", "0.000000")
        return visible

    def next_forced_status(self) -> int | str | None:
        """A forced reply for the next ``/vars`` request: queued once-off, else persistent."""
        with self.lock:
            if self.vars_queue:
                return self.vars_queue.pop(0)
        return self.vars_status

    def expire_sessions(self) -> None:
        with self.lock:
            self.sessions.clear()

    def valid_session(self, session: str | None) -> bool:
        with self.lock:
            started = self.sessions.get(session or "")
            return started is not None and time.monotonic() - started <= self.session_ttl

    def new_session(self) -> str:
        session = secrets.token_hex(32)
        with self.lock:
            self.sessions[session] = time.monotonic()
        return session


def _boundary(ts: int) -> str:
    """The ``msmtEps`` of the 5-minute boundary at or before ``ts``."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts - ts % 300))


def load_fixture_variables() -> dict[str, str]:
    """Load the PVS6 fixture capture plus PV-only livedata into one variable map."""
    variables = json.loads((FIXTURES / "pvs6.json").read_text())
    variables.update(json.loads((FIXTURES / "livedata_pv_only.json").read_text()))
    return variables


class MockPVSHandler(BaseHTTPRequestHandler):
    """Request handler implementing ``/auth?login`` and ``/vars``."""

    server_version = "lighttpd"
    state: MockPVSState

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        self.state.requests.append(("GET", self.path))
        path, _, query = self.path.partition("?")
        if path == "/auth":
            self._auth(query)
        elif path == "/vars":
            self._vars(query)
        else:
            self._send(404, _error(404, "Not found"))

    def _auth(self, query: str):
        if query != "login":
            self._send(400, _error(400, "Bad request"))
            return
        self.state.login_attempts += 1
        scheme, _, token = (self.headers.get("Authorization") or "").partition(" ")
        try:
            user, _, password = base64.b64decode(token).decode().partition(":")
        except ValueError:
            user, password = "", ""
        if scheme.lower() != "basic" or user != "ssm_owner" or password != self.state.password:
            self._send(401, _error(401, "Unauthorized"))
            return
        session = self.state.new_session()
        self._send(200, {"session": session}, cookie=f"session={session}; Secure; HttpOnly")

    def _session_cookie(self) -> str | None:
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "session":
                return value
        return None

    def _vars(self, query: str):
        forced = self.state.next_forced_status()
        if forced == "empty":
            self._send(200, {})
            return
        if isinstance(forced, int):
            self._send(forced, _error(forced, "Forced error"))
            return
        if "%" in query:
            self._send(400, _error(400, "Bad request", "0x0100"))
            return
        params = {}
        for token in query.split("&"):
            key, _, value = token.partition("=")
            if key in ("name", "match", "fmt"):
                params[key] = value
        visible = self.state.visible()
        if "name" in params:
            names = [n for n in params["name"].split(",") if n]
            if any(n not in visible for n in names):
                self._send(400, _error(400, "Bad request", "0x0100"))
                return
        elif "match" in params:
            names = sorted(n for n in visible if params["match"] in n)
        else:
            self._send(400, _error(400, "Bad request", "0x0040"))
            return
        authed = self.state.valid_session(self._session_cookie())
        if not authed and self.state.unauth_mode == "filter":
            names = [n for n in names if n in PUBLIC_VARS]
        if not names:
            self._send(400, _error(400, "Bad request", "0x0040"))
            return
        if not authed and not set(names) <= PUBLIC_VARS:
            self._send(401, _error(401, "Unauthorized", "0x0012"))
            return
        values = {n: visible[n] for n in names}
        if params.get("fmt", "l")[:1].lower() == "o":
            self._send(200, values)
        else:
            self._send(
                200, {"values": [{"name": k, "value": v} for k, v in values.items()], "count": len(values)}
            )

    def _send(self, status: int, body, cookie: str | None = None):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(data)


class MockPVSServer(ThreadingHTTPServer):
    """The practice PVS's HTTPS server; counts each accepted connection in ``state``."""

    def __init__(self, address: tuple[str, int], handler: type[MockPVSHandler], state: MockPVSState):
        super().__init__(address, handler)
        self.state = state

    def verify_request(self, request, client_address) -> bool:
        self.state.connections += 1
        return True


class MockPVS:
    """A running practice PVS on ``127.0.0.1``. Use as a context manager."""

    def __init__(self, port: int = 0):
        self.state = MockPVSState(load_fixture_variables())
        handler = type("BoundHandler", (MockPVSHandler,), {"state": self.state})
        self._certdir = tempfile.TemporaryDirectory(prefix="mockpvs-")
        self.server = MockPVSServer(("127.0.0.1", port), handler, self.state)
        self.server.socket = _tls_context(Path(self._certdir.name)).wrap_socket(
            self.server.socket, server_side=True
        )
        self._thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self.server.server_address[1]}"

    def start(self) -> MockPVS:
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._thread.is_alive():
            self.server.shutdown()
        self.server.server_close()
        self._certdir.cleanup()

    def __enter__(self) -> MockPVS:
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()


def _tls_context(certdir: Path) -> ssl.SSLContext:
    """Create a self-signed certificate (like the real PVS) and a server TLS context."""
    openssl = shutil.which("openssl")
    if not openssl:
        raise RuntimeError("the practice PVS needs the `openssl` command to make a test certificate")
    cert, key = certdir / "cert.pem", certdir / "key.pem"
    subprocess.run(
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=pvs-practice",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return context


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a practice PVS for testing without the real one.")
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--night", action="store_true", help="simulate night (no panel data)")
    args = parser.parse_args(argv)
    mock = MockPVS(args.port)
    mock.state.night = args.night
    with mock:
        print(f"Practice PVS running at {mock.address}  (serial {mock.state.serial})")
        print(f"Try: python3 -m solar_monitor.check --host {mock.address} --serial {mock.state.serial}")
        print("Press Ctrl+C to stop.")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

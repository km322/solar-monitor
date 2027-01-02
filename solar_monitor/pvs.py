"""Read-only client for the SunPower PVS6's local "varserver" API (build 61840 and later).

SunStrong documents the API in pypvs ``doc/LocalAPI.md``; its quirks are in
``docs/research-brief.md`` sections 1.1-1.5:

* It uses HTTPS with a self-signed certificate, so certificates are not checked.
* ``GET /auth?login`` as ``ssm_owner``, with the last five characters of the PVS's serial as
  the password, starts a session that lasts about five minutes.
* Query strings are sent raw: the PVS rejects percent-encoded ``/`` and ``,``.
"""

from __future__ import annotations

import base64
import http.client
import io
import json
import math
import socket
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from http.cookies import CookieError, SimpleCookie
from urllib.parse import urlsplit

USERNAME = "ssm_owner"
PASSWORD_LENGTH = 5
DEFAULT_TIMEOUT = 15.0
REPLY_DEADLINE_FACTOR = 2
MAX_REPLY_BYTES = 4 * 1024 * 1024
CONNECT_TIMEOUT = 5.0
SESSION_REFRESH_SECONDS = 240
SESSION_TRUST_SECONDS = 30
RELOGIN_STATUSES = frozenset({401, 403, 500})
MIN_BUILD = {"PVS6": 61840}
FIRST_YEAR = 2000

PUBLIC_INFO_VARS = (
    "/sys/info/serialnum",
    "/sys/info/model",
    "/sys/info/sw_rev",
)
SESSION_CHECK_VAR = "/sys/info/uptime"
GATEWAY_VARS = (
    "/sys/info/uptime",
    "/sys/info/sw_rev",
    "/sys/info/sys_type",
    "/sys/info/cpu_usage",
    "/sys/info/ram_usage",
    "/sys/info/flash_usage",
)

READ_ONLY_PARAMS = frozenset({"name", "match", "fmt"})


class PVSError(Exception):
    """Any problem with reading the PVS."""


class PVSUnreachable(PVSError):
    """No complete answer: no route, refused, too slow or too large."""


class PVSAuthError(PVSError):
    """The PVS does not accept the login or the session."""


class PVSNoData(PVSError):
    """Nothing matches the query, which is normal for inverters at night."""


class PVSIdentityError(PVSError):
    """The device at the address does not report the configured serial."""


class PVSHTTPError(PVSError):
    """An unexpected HTTP status or an unreadable body."""

    def __init__(self, response: Response, message: str | None = None):
        super().__init__(message or f"PVS returned HTTP {response.status}: {response.body[:200]!r}")
        self.status = response.status


@dataclass
class Response:
    """A whole reply from the PVS."""

    status: int
    body: bytes
    set_cookies: list[str]

    def json(self):
        """The decoded body; ``ValueError`` if it is not JSON, or nested deeper than Python can read."""
        try:
            return json.loads(self.body.decode("utf-8", errors="replace"))
        except RecursionError:
            raise ValueError("nested too deep") from None


def password_from_serial(serial: str) -> str:
    """The login password: the last five characters of the PVS's serial."""
    cleaned = serial.strip().upper()
    if len(cleaned) < PASSWORD_LENGTH:
        raise ValueError("PVS serial must be at least 5 characters long")
    return cleaned[-PASSWORD_LENGTH:]


def serial_matches(reported: str | None, expected: str | None) -> bool:
    """Whether the device's serial is the configured one or ends with it; without one, any matches.

    A configured serial shorter than the password never matches, so a typo can't fit another device.
    """
    if not expected:
        return True
    expected = expected.strip().upper()
    return len(expected) >= PASSWORD_LENGTH and (reported or "").strip().upper().endswith(expected)


def mask_serial(serial: str) -> str:
    """A PVS serial with its last five characters hidden, since they are the password."""
    hidden = "*" * PASSWORD_LENGTH
    return serial[:-PASSWORD_LENGTH] + hidden if len(serial) > PASSWORD_LENGTH else hidden


def parse_build(sw_rev: str | None) -> int | None:
    """The firmware build in ``/sys/info/sw_rev``: 61845 for ``2025.09.04.61845``."""
    if not sw_rev:
        return None
    last = sw_rev.strip().split(".")[-1].strip()
    return int(last) if last.isdigit() else None


def build_supported(model: str | None, build: int | None) -> bool | None:
    """Whether the firmware has the local API; None if that is unknown."""
    minimum = MIN_BUILD.get((model or "").strip().upper()[:4])
    if minimum is None or build is None:
        return None
    return build >= minimum


def to_float(value) -> float | None:
    """A PVS value as a number; None if it is missing, ``nan`` or anything else that isn't one."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def parse_msmt(value: str | None) -> int | None:
    """An ``msmtEps`` time (``2026-11-12T09:45:00Z``) as unix seconds, or None if it is unreadable.

    Any ISO 8601 form is accepted, in case a firmware update changes it; without a zone it is UTC.
    A time before ``FIRST_YEAR`` is a device without a clock, and too early to show in every time zone.
    """
    try:
        moment = datetime.fromisoformat((value or "").strip())
    except ValueError:
        return None
    if moment.year < FIRST_YEAR:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return int(moment.timestamp())


def livedata_time(value) -> float | None:
    """``/sys/livedata/time`` as unix seconds; some firmware reports milliseconds."""
    stamp = to_float(value)
    if stamp and stamp > 1e12:
        stamp /= 1000
    return stamp


def normalize_vars(payload) -> dict[str, str]:
    """Turn a ``/vars`` reply into ``{name: value}``.

    With ``fmt=obj`` it has that shape already, but some firmware ignores ``fmt`` and sends
    ``{"values": [{"name", "value"}], "count": n}``. The error for anything else leaves the
    payload out: it can hold the serial, and errors are logged.
    """
    if not isinstance(payload, dict):
        raise ValueError(f"expected a JSON object, got {type(payload).__name__}")
    values = payload.get("values")
    if not isinstance(values, list):
        return {name: _as_text(value) for name, value in payload.items() if name.startswith("/")}
    return {
        str(item["name"]): _as_text(item.get("value"))
        for item in values
        if isinstance(item, dict) and "name" in item
    }


def group_devices(values: dict[str, str], kind: str) -> list[dict[str, str]]:
    """One dict per device from ``/sys/devices/<kind>/<index>/<field>`` variables, sorted by serial.

    The index is left out because it can change when the PVS restarts.
    """
    devices: dict[str, dict[str, str]] = {}
    for name, value in values.items():
        parts = name.split("/")
        if parts[:-2] == ["", "sys", "devices", kind]:
            devices.setdefault(parts[-2], {})[parts[-1]] = value
    return sorted(devices.values(), key=lambda device: device.get("sn", ""))


def meter_role(meter: dict[str, str]) -> str:
    """``production``, ``consumption`` or ``unknown``: its model or serial ends with ``p`` or ``c``."""
    for key in ("prodMdlNm", "sn"):
        text = meter.get(key, "").strip().lower()
        if text.endswith("p"):
            return "production"
        if text.endswith("c"):
            return "consumption"
    return "unknown"


def check_allowed_request(path: str) -> None:
    """The one gate that every request to the PVS passes, before a connection is opened.

    Only ``/auth?login`` (start a session) and ``/vars?`` with read-only parameters are allowed,
    never the PVS's ``set=`` writes or its setup and firmware endpoints.
    """
    if path == "/auth?login":
        return
    if path.startswith("/vars?"):
        check_read_only(path[len("/vars?") :])
        return
    raise ValueError(f"refusing PVS request {path.split('?')[0]!r}: only read requests are allowed")


def check_read_only(query: str) -> None:
    """Refuse a ``/vars`` query with any parameter but ``name``, ``match`` and ``fmt``."""
    for token in query.split("&"):
        key = token.partition("=")[0]
        if key not in READ_ONLY_PARAMS:
            raise ValueError(f"refusing non-read PVS query parameter {key!r}")


def tcp_open(host: str, port: int, timeout: float) -> bool:
    """Whether something accepts connections at ``host:port`` within ``timeout`` seconds."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class PVSClient:
    """Reads one PVS. Not safe to share between threads.

    ``host`` may include a port. Without ``serial`` only ``public_info`` works.
    """

    def __init__(
        self,
        host: str,
        serial: str | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        clock=time.monotonic,
    ):
        self.host, self.port = split_host(host)
        self.serial = serial.strip().upper() if serial else None
        self.timeout = timeout
        self._clock = clock
        self._session: str | None = None
        self._session_at = 0.0
        self._verified_at = -math.inf
        self._lenient_tls = False

    def tcp_reachable(self, timeout: float = CONNECT_TIMEOUT) -> bool:
        """Whether the PVS's HTTPS port accepts connections."""
        return tcp_open(self.host, self.port, timeout)

    def public_info(self) -> dict[str, str]:
        """The serial, model and firmware version, which the PVS tells without a login."""
        values = _read_names(PUBLIC_INFO_VARS, self._public_vars)
        return {name: value.strip() for name, value in values.items()}

    def _public_vars(self, names: str) -> dict[str, str]:
        response = self._request(f"/vars?name={names}&fmt=obj")
        if response.status == 400:
            raise PVSNoData("variable not available")
        if response.status != 200:
            raise PVSHTTPError(response)
        try:
            return normalize_vars(response.json())
        except ValueError as exc:
            raise PVSHTTPError(response, f"unreadable reply: {exc}") from exc

    def login(self) -> None:
        """Start a session, sending the password only to a device that reports the configured serial.

        The check is part of every login because another device can take over the address at any time.
        """
        self._session = None
        if not self.serial:
            raise PVSAuthError("a PVS serial number is required to log in")
        try:
            password = password_from_serial(self.serial)
        except ValueError as exc:
            raise PVSAuthError(str(exc)) from exc
        if not serial_matches(self.public_info().get("/sys/info/serialnum"), self.serial):
            raise PVSIdentityError(
                f"the device at {self.host} is not the configured PVS; not sending the password"
            )
        token = base64.b64encode(f"{USERNAME}:{password}".encode()).decode()
        response = self._request("/auth?login", headers={"Authorization": f"basic {token}"})
        if response.status == 401:
            raise PVSAuthError("the PVS rejected the login (check the serial number)")
        if response.status != 200:
            raise PVSHTTPError(response, f"login failed with HTTP {response.status}")
        session = _session_from(response)
        if not session:
            raise PVSHTTPError(response, "login reply had no session")
        self._session = session
        self._session_at = self._clock()
        self._verified_at = -math.inf

    def vars(self, query: str) -> dict[str, str]:
        """Run an authenticated ``/vars`` query and return ``{name: value}``.

        An expired session can look like a 401, 403 or 500, an unreadable 200 or, because the PVS
        hides what needs a login, an empty reply. Any of these is tried once more after a new
        login, except an empty reply in a session that is new or worked moments ago: then nothing
        matches. Raises PVSNoData if the PVS says so.
        """
        check_read_only(query)
        new_session = self._session is None or self._clock() - self._session_at > SESSION_REFRESH_SECONDS
        if new_session:
            self.login()
        response, values = self._attempt(query)
        trusted = new_session or self._clock() - self._verified_at <= SESSION_TRUST_SECONDS
        if values is None or not (values or trusted):
            self.login()
            response, values = self._attempt(query)
        if values is None:
            raise PVSHTTPError(response)
        if response.status == 400:
            raise PVSNoData("no matching variables")
        return values

    def _attempt(self, query: str) -> tuple[Response, dict[str, str] | None]:
        """Send one query. The values are None if the reply is one an expired session gets."""
        response = self._request(f"/vars?{query}", headers={"Cookie": f"session={self._session}"})
        if response.status == 400:
            return response, {}
        if response.status in RELOGIN_STATUSES:
            return response, None
        if response.status != 200:
            raise PVSHTTPError(response)
        try:
            values = normalize_vars(response.json())
        except ValueError:
            return response, None
        if values:
            self._verified_at = self._clock()
        return response, values

    def check_session(self) -> str:
        """Prove that the session works by reading the uptime, which needs a login, and return it."""
        try:
            uptime = self.vars(f"name={SESSION_CHECK_VAR}&fmt=obj").get(SESSION_CHECK_VAR, "")
        except PVSNoData:
            uptime = ""
        if not uptime.strip():
            raise PVSAuthError("logged in, but the PVS did not accept the session")
        return uptime

    def read_all(self) -> dict:
        """Everything one poll records."""
        return {
            "gateway": self.gateway(),
            "livedata": self.livedata(),
            "meters": self.meters(),
            "inverters": self.inverters(),
        }

    def livedata(self) -> dict[str, str]:
        """The whole system's power and lifetime counters; empty if the PVS has none, as after a restart."""
        try:
            return self.vars("match=/sys/livedata/&fmt=obj")
        except PVSNoData:
            return {}

    def gateway(self) -> dict[str, str]:
        """The PVS's own state: uptime, firmware, system type and load."""
        return _read_names(GATEWAY_VARS, lambda names: self.vars(f"name={names}&fmt=obj"))

    def meters(self) -> list[dict[str, str]]:
        """One dict per meter."""
        return self._devices("meter")

    def inverters(self) -> list[dict[str, str]]:
        """One dict per microinverter, so per panel; none at night."""
        return self._devices("inverter")

    def _devices(self, kind: str) -> list[dict[str, str]]:
        try:
            values = self.vars(f"match=/sys/devices/{kind}/&fmt=obj")
        except PVSNoData:
            return []
        return group_devices(values, kind)

    def _request(self, path: str, headers: dict[str, str] | None = None) -> Response:
        """Send a GET. If TLS fails, try again (and from then on) with settings that suit an old server."""
        while True:
            try:
                return self._send(path, headers or {})
            except ssl.SSLError as exc:
                if self._lenient_tls:
                    raise PVSUnreachable(f"secure connection to {self.host} failed: {exc}") from exc
                self._lenient_tls = True

    def _send(self, path: str, headers: dict[str, str]) -> Response:
        """Send one GET and read the whole reply.

        ``timeout`` limits each network step. The whole reply must also arrive within
        ``REPLY_DEADLINE_FACTOR`` times that and fit in ``MAX_REPLY_BYTES``, so a device that
        trickles or floods can't stall the logger.
        """
        check_allowed_request(path)
        deadline = time.monotonic() + REPLY_DEADLINE_FACTOR * self.timeout
        connection = http.client.HTTPSConnection(
            self.host, self.port, timeout=self.timeout, context=self._tls_context()
        )
        connection.response_class = lambda sock, **kwargs: http.client.HTTPResponse(
            _DeadlineSocket(sock, deadline), **kwargs
        )
        try:
            connection.request("GET", path, headers={"Accept-Encoding": "identity", **headers})
            with connection.getresponse() as reply:
                body = reply.read(MAX_REPLY_BYTES + 1)
        except ssl.SSLError:
            raise
        except (OSError, http.client.HTTPException) as exc:
            raise PVSUnreachable(f"could not talk to the PVS at {self.host}: {exc}") from exc
        finally:
            connection.close()
        if len(body) > MAX_REPLY_BYTES:
            raise PVSUnreachable(f"the reply from {self.host} is larger than {MAX_REPLY_BYTES} bytes")
        return Response(reply.status, body, reply.headers.get_all("Set-Cookie") or [])

    def _tls_context(self) -> ssl.SSLContext:
        """Encrypts without checking certificates.

        ``ssl.create_default_context`` would also load the computer's trusted ones, which is slow
        on every request and fails on Windows when one is damaged.
        """
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        if self._lenient_tls:
            context.set_ciphers("DEFAULT:@SECLEVEL=0")
        return context


class _DeadlineSocket(io.RawIOBase):
    """What an ``HTTPResponse`` reads instead of ``sock``: no read waits past ``deadline``.

    It reads through the socket's own unbuffered file, which keeps the socket open until the
    reply is read even if the connection is closed first.
    """

    def __init__(self, sock: socket.socket, deadline: float):
        super().__init__()
        self._sock = sock
        self._raw = sock.makefile("rb", buffering=0)
        self._deadline = deadline
        self._step = sock.gettimeout()

    def makefile(self, mode: str) -> io.BufferedReader:
        return io.BufferedReader(self)

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int | None:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("the reply took too long")
        self._sock.settimeout(min(self._step, remaining))
        return self._raw.readinto(buffer)

    def close(self) -> None:
        self._raw.close()
        super().close()


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value)


def _read_names(names: tuple[str, ...], read: Callable[[str], dict[str, str]]) -> dict[str, str]:
    """The values of ``names``, without the ones the PVS does not have.

    ``read`` takes names joined with commas. A missing one fails them all, so then each is read
    by itself.
    """
    try:
        return read(",".join(names))
    except PVSNoData:
        pass
    values = {}
    for name in names:
        try:
            values.update(read(name))
        except PVSNoData:
            continue
    return values


def split_host(host: str) -> tuple[str, int]:
    """``(host, port)`` from ``host``, ``host:port``, ``[v6]:port`` or a URL.

    Raises ValueError for an invalid port and for a host that can't be looked up: empty,
    ``192.168.1..50``, or with a comment left after it in ``.env``.
    """
    text = host.strip()
    if "://" in text:
        text = urlsplit(text).netloc
    text = text.split("/")[0]
    port = None
    if text.startswith("["):
        end = text.find("]")
        if end == -1:
            raise ValueError(f"invalid address {host!r}")
        name, rest = text[1:end], text[end + 1 :]
        if rest:
            if not rest.startswith(":"):
                raise ValueError(f"invalid address {host!r}")
            port = rest[1:]
    elif text.count(":") == 1:
        name, port = text.split(":")
    else:
        name = text
    if not name or any(char.isspace() or not char.isprintable() for char in name):
        raise ValueError(f"invalid address {host!r}")
    try:
        name.encode("idna")
    except UnicodeError:
        raise ValueError(f"invalid address {host!r}") from None
    if port is None:
        return name, 443
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError(f"invalid port in address {host!r}")
    return name, int(port)


def _session_from(response: Response) -> str | None:
    """The session ID in the login reply's cookie, else in its body if it can be sent in a header."""
    for header in response.set_cookies:
        cookie = SimpleCookie()
        try:
            cookie.load(header)
        except CookieError:
            continue
        if "session" in cookie and cookie["session"].value:
            return cookie["session"].value
    try:
        data = response.json()
    except ValueError:
        return None
    session = data.get("session") if isinstance(data, dict) else None
    session = str(session or "").strip()
    return session if session.isascii() and session.isprintable() and session.split() == [session] else None

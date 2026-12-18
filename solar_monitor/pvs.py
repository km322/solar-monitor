"""Client for the SunPower PVS6 local "varserver" API (build 61840 and later).

The API is documented by SunStrong in pypvs ``doc/LocalAPI.md``. Key rules this
client follows (see ``docs/research-brief.md`` sections 1.1-1.5):

* HTTPS with certificate checks disabled, because the PVS uses a self-signed cert.
* Login is ``GET /auth?login`` with HTTP Basic credentials ``ssm_owner`` and the
  last five characters of the PVS serial; the session cookie expires after
  roughly five minutes, so requests re-login once on 401/403/500. A caller that
  must know which device gets the password sets ``before_login``, which runs
  before every login, these automatic ones included.
* Query strings are sent raw: the PVS rejects percent-encoded ``/`` and ``,``.
* Only read endpoints are ever called.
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
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

USERNAME = "ssm_owner"
PASSWORD_LENGTH = 5
DEFAULT_TIMEOUT = 15.0
REPLY_DEADLINE_FACTOR = 2
MAX_REPLY_BYTES = 4 * 1024 * 1024
READ_CHUNK_BYTES = 64 * 1024
CONNECT_TIMEOUT = 5.0
SESSION_REFRESH_SECONDS = 240
SESSION_TRUST_SECONDS = 30
RELOGIN_STATUSES = frozenset({401, 403, 500})
MIN_BUILD = {"PVS6": 61840}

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

MSMT_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class PVSError(Exception):
    """Base class for PVS client errors."""


class PVSUnreachable(PVSError):
    """The PVS could not be contacted at all (no route, refused, or timed out)."""


class PVSAuthError(PVSError):
    """The PVS rejected the login credentials."""


class PVSNoData(PVSError):
    """The query was valid but matched no variables (normal for inverters at night)."""


class PVSIdentityError(PVSError):
    """The device at the configured address is not the configured PVS (serial mismatch)."""


class PVSHTTPError(PVSError):
    """The PVS answered with an unexpected HTTP status or an unreadable body."""

    def __init__(self, status: int, body: bytes, message: str | None = None):
        super().__init__(message or f"PVS returned HTTP {status}: {body[:200]!r}")
        self.status = status


@dataclass
class Response:
    """A raw HTTP response from the PVS."""

    status: int
    body: bytes
    set_cookies: list[str]

    def json(self):
        """Decode the body as JSON, raising ``ValueError`` if it is not valid JSON."""
        return json.loads(self.body.decode("utf-8", errors="replace"))


def password_from_serial(serial: str) -> str:
    """Return the varserver password: the last five characters of the PVS serial."""
    cleaned = serial.strip().upper()
    if len(cleaned) < PASSWORD_LENGTH:
        raise ValueError("PVS serial must be at least 5 characters long")
    return cleaned[-PASSWORD_LENGTH:]


def serial_matches(reported: str | None, expected: str | None) -> bool:
    """True if the PVS-reported serial equals the configured serial or ends with it.

    The configured value must be at least 5 characters (the login password), so a
    short typo can never match an unrelated device. No expected serial matches any.
    """
    if not expected:
        return True
    reported, expected = (reported or "").strip().upper(), expected.strip().upper()
    if len(expected) < PASSWORD_LENGTH or not reported:
        return False
    return reported == expected or (len(expected) < len(reported) and reported.endswith(expected))


def mask_serial(serial: str) -> str:
    """Hide the last five characters of a PVS serial, since they are the password."""
    hidden = "*" * PASSWORD_LENGTH
    return serial[:-PASSWORD_LENGTH] + hidden if len(serial) > PASSWORD_LENGTH else hidden


def parse_build(sw_rev: str | None) -> int | None:
    """Extract the firmware build number from ``/sys/info/sw_rev`` (61845 from ``2025.09.04.61845``)."""
    if not sw_rev:
        return None
    last = sw_rev.strip().split(".")[-1].strip()
    return int(last) if last.isdigit() else None


def build_supported(model: str | None, build: int | None) -> bool | None:
    """Return whether the firmware has the varserver API, or None if unknown."""
    if not model or build is None:
        return None
    key = model.strip().upper()[:4]
    minimum = MIN_BUILD.get(key)
    if minimum is None:
        return None
    return build >= minimum


def to_float(value) -> float | None:
    """Parse a PVS value string into a float; missing or ``nan`` values become None."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip()
        if text.lower() in ("", "nan", "null", "none"):
            return None
        try:
            number = float(text)
        except ValueError:
            return None
    return None if math.isnan(number) or math.isinf(number) else number


def parse_msmt(value: str | None) -> int | None:
    """Parse a PVS ``msmtEps`` timestamp (``2026-11-12T09:45:00Z``) to unix seconds.

    Other ISO 8601 forms (fractional seconds, a UTC offset) are accepted too, in
    case a firmware update changes the format; a time without a zone is UTC.
    """
    if not value:
        return None
    text = value.strip()
    try:
        moment = datetime.strptime(text, MSMT_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
    return int(moment.timestamp())


def livedata_time(value) -> float | None:
    """Parse ``/sys/livedata/time`` to unix seconds; some firmware reports milliseconds."""
    stamp = to_float(value)
    if stamp and stamp > 1e12:
        stamp /= 1000
    return stamp


def normalize_vars(payload) -> dict[str, str]:
    """Turn either ``/vars`` response shape into a flat ``{name: value}`` dict.

    The PVS returns ``{"values": [{"name", "value"}], "count": n}`` by default and
    ``{name: value}`` with ``fmt=obj``; some firmware ignores ``fmt``, so accept both.
    """
    if isinstance(payload, dict) and isinstance(payload.get("values"), list):
        result = {}
        for item in payload["values"]:
            if isinstance(item, dict) and "name" in item:
                result[str(item["name"])] = _as_text(item.get("value"))
        return result
    if isinstance(payload, dict):
        return {str(k): _as_text(v) for k, v in payload.items() if str(k).startswith("/")}
    raise ValueError(f"unrecognized /vars response: {str(payload)[:200]}")


def group_devices(values: dict[str, str], kind: str) -> list[dict[str, str]]:
    """Group flat ``/sys/devices/<kind>/<index>/<field>`` variables into one dict per device.

    The index is not stable across reboots, so callers should key devices by ``sn``.
    Devices are returned sorted by serial number.
    """
    devices: dict[str, dict[str, str]] = {}
    prefix = f"/sys/devices/{kind}/"
    for name, value in values.items():
        if not name.startswith(prefix):
            continue
        parts = name.split("/")
        if len(parts) != 6:
            continue
        devices.setdefault(parts[4], {})[parts[5]] = value
    return sorted(devices.values(), key=lambda d: d.get("sn", ""))


def meter_role(meter: dict[str, str]) -> str:
    """Classify a meter as ``production``, ``consumption`` or ``unknown`` by its suffix."""
    for key in ("prodMdlNm", "sn"):
        text = meter.get(key, "").strip().lower()
        if text.endswith("p"):
            return "production"
        if text.endswith("c"):
            return "consumption"
    return "unknown"


def check_allowed_request(path: str) -> None:
    """The single gate every request to the PVS passes through (always HTTP GET).

    Only two requests are allowed: ``/auth?login`` (start a read session) and
    ``/vars?...`` with read-only parameters. Anything else, such as the PVS's
    ``set=`` writes, dl_cgi commissioning or firmware endpoints, is refused before
    a connection is opened.
    """
    if path == "/auth?login":
        return
    if path.startswith("/vars?"):
        check_read_only(path[len("/vars?") :])
        return
    raise ValueError(f"refusing PVS request {path.split('?')[0]!r}: only read requests are allowed")


def check_read_only(query: str) -> None:
    """Refuse any ``/vars`` query that is not a plain read.

    Only ``name=``, ``match=`` and ``fmt=`` are allowed, so this client can never
    send ``set=`` (writes a PVS setting) or any other parameter, even by mistake.
    """
    for token in query.split("&"):
        key = token.partition("=")[0]
        if key not in READ_ONLY_PARAMS:
            raise ValueError(f"refusing non-read PVS query parameter {key!r}")


def tcp_open(host: str, port: int, timeout: float) -> bool:
    """Return True if a TCP connection to ``host:port`` succeeds within ``timeout`` seconds."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class PVSClient:
    """Minimal read-only client for one PVS.

    ``host`` may include a port (``"192.168.1.50"`` or ``"127.0.0.1:8443"``).
    ``serial`` is only needed for authenticated reads.

    ``before_login``, if set, is called with the client right before every login sends
    the password, including the re-login an authenticated read does by itself when the
    session looks expired. It can raise (for example ``PVSIdentityError``) to stop that
    login, so a check of who is at the address can't be skipped by a later re-login.
    """

    def __init__(
        self,
        host: str,
        serial: str | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        clock=time.monotonic,
        before_login: Callable[[PVSClient], None] | None = None,
    ):
        self.host, self.port = _split_host(host)
        self.serial = serial.strip().upper() if serial else None
        self.timeout = timeout
        self.before_login = before_login
        self._clock = clock
        self._session: str | None = None
        self._session_at = 0.0
        self._verified_at: float | None = None
        self._lenient_tls = False
        self.login_count = 0

    def tcp_reachable(self, timeout: float = CONNECT_TIMEOUT) -> bool:
        """Return True if a TCP connection to the HTTPS port succeeds."""
        return tcp_open(self.host, self.port, timeout)

    def public_info(self) -> dict[str, str]:
        """Read identity variables that the PVS serves without a login."""
        values = _read_names(PUBLIC_INFO_VARS, self._public_vars)
        return {k: v.strip() for k, v in values.items()}

    def _public_vars(self, names: str) -> dict[str, str]:
        query = f"name={names}&fmt=obj"
        check_read_only(query)
        response = self._request(f"/vars?{query}")
        if response.status == 400:
            raise PVSNoData("variable not available")
        if response.status != 200:
            raise PVSHTTPError(response.status, response.body)
        try:
            return normalize_vars(response.json())
        except ValueError as exc:
            raise PVSHTTPError(response.status, response.body, f"unreadable reply: {exc}") from exc

    def login(self) -> None:
        """Log in and store the session cookie. Raises PVSAuthError on bad credentials.

        ``before_login`` runs first; whatever it raises stops the login before the password is sent.
        """
        if not self.serial:
            raise PVSAuthError("a PVS serial number is required to log in")
        try:
            password = password_from_serial(self.serial)
        except ValueError as exc:
            raise PVSAuthError(str(exc)) from exc
        if self.before_login is not None:
            self.before_login(self)
        token = base64.b64encode(f"{USERNAME}:{password}".encode()).decode()
        self.login_count += 1
        response = self._request("/auth?login", headers={"Authorization": f"basic {token}"})
        if response.status == 401:
            self._session = None
            raise PVSAuthError("the PVS rejected the login (check the serial number)")
        if response.status != 200:
            raise PVSHTTPError(response.status, response.body, f"login failed with HTTP {response.status}")
        session = _session_from(response)
        if not session:
            raise PVSHTTPError(response.status, response.body, "login reply had no session")
        self._session = session
        self._session_at = self._clock()
        self._verified_at = None

    def ensure_session(self) -> bool:
        """Log in if there is no session or it is old enough that it may have expired.

        Returns True if this call logged in.
        """
        if self._session is None or self._clock() - self._session_at > SESSION_REFRESH_SECONDS:
            self.login()
            return True
        return False

    def vars(self, query: str) -> dict[str, str]:
        """Run an authenticated ``/vars`` query (raw query string) and return ``{name: value}``.

        Re-logs in and retries once if the session looks expired. A dead session may
        show up as 401/403/500, an unreadable 200, or (because the PVS hides
        login-only variables from anonymous requests) an empty match; empty results
        are retried with a fresh session unless the current one was just proven to
        work. Raises PVSNoData when the query genuinely matches nothing.
        """
        check_read_only(query)
        just_logged_in = self.ensure_session()
        kind, values, response = self._attempt(query)
        if kind == "ok":
            return values
        session_trusted = just_logged_in or self._recently_verified()
        if kind == "empty" and session_trusted:
            return self._empty_result(response)
        self.login()
        kind, values, response = self._attempt(query)
        if kind == "ok":
            return values
        if kind == "empty":
            return self._empty_result(response)
        raise PVSHTTPError(response.status, response.body)

    def _attempt(self, query: str) -> tuple[str, dict[str, str], Response]:
        """Send one query. Kind is ``ok`` (non-empty values), ``empty`` or ``relogin``."""
        response = self._request(f"/vars?{query}", headers={"Cookie": f"session={self._session}"})
        if response.status == 400:
            return "empty", {}, response
        if response.status in RELOGIN_STATUSES:
            return "relogin", {}, response
        if response.status != 200:
            raise PVSHTTPError(response.status, response.body)
        try:
            values = normalize_vars(response.json())
        except ValueError:
            return "relogin", {}, response
        if not values:
            return "empty", {}, response
        self._verified_at = self._clock()
        return "ok", values, response

    def _recently_verified(self) -> bool:
        return self._verified_at is not None and self._clock() - self._verified_at <= SESSION_TRUST_SECONDS

    @staticmethod
    def _empty_result(response: Response) -> dict[str, str]:
        """The answer to a query that matched nothing: PVSNoData for a 400, else no values."""
        if response.status == 400:
            raise PVSNoData(f"no matching variables (errorcode {_error_code(response.body)})")
        return {}

    def check_session(self) -> str:
        """Confirm authenticated reads work by reading a login-only variable (uptime).

        Raises PVSAuthError if the PVS accepted the login but not the session.
        """
        try:
            value = self.vars(f"name={SESSION_CHECK_VAR}&fmt=obj").get(SESSION_CHECK_VAR, "")
        except PVSNoData as exc:
            raise PVSAuthError("logged in, but the PVS did not accept the session") from exc
        if not value.strip():
            raise PVSAuthError("logged in, but the PVS did not accept the session")
        return value

    def read_all(self) -> dict:
        """Everything one poll records: ``gateway``, ``livedata``, ``meters`` and ``inverters``."""
        return {
            "gateway": self.gateway(),
            "livedata": self.livedata(),
            "meters": self.meters(),
            "inverters": self.inverters(),
        }

    def livedata(self) -> dict[str, str]:
        """Site-level live values: ``pv_p``, ``net_p``, ``site_load_p`` and lifetime counters.

        Returns an empty dict if the PVS has no live data (e.g. just after a reboot).
        """
        try:
            return self.vars("match=/sys/livedata/&fmt=obj")
        except PVSNoData:
            return {}

    def gateway(self) -> dict[str, str]:
        """Gateway health and identity values (uptime, firmware, system type, load)."""
        return _read_names(GATEWAY_VARS, lambda names: self.vars(f"name={names}&fmt=obj"))

    def meters(self) -> list[dict[str, str]]:
        """All meters (production ``p`` and consumption ``c``), one dict per meter."""
        return self._devices("meter")

    def inverters(self) -> list[dict[str, str]]:
        """All microinverters (one per panel). Empty at night when none are reporting."""
        return self._devices("inverter")

    def _devices(self, kind: str) -> list[dict[str, str]]:
        try:
            values = self.vars(f"match=/sys/devices/{kind}/&fmt=obj")
        except PVSNoData:
            return []
        return group_devices(values, kind)

    def _request(self, path: str, headers: dict[str, str] | None = None) -> Response:
        """Send a GET. If TLS fails, retry once with older-server-friendly TLS settings."""
        while True:
            try:
                return self._send(path, headers or {})
            except ssl.SSLError as exc:
                if self._lenient_tls:
                    raise PVSUnreachable(f"secure connection to {self.host} failed: {exc}") from exc
                self._lenient_tls = True

    def _send(self, path: str, headers: dict[str, str]) -> Response:
        """Send one GET and read the whole reply.

        ``timeout`` limits each network step; the whole reply (status line,
        headers and body) must also arrive within ``REPLY_DEADLINE_FACTOR`` times
        it and be at most ``MAX_REPLY_BYTES``, so a device that trickles or floods
        its reply cannot stall the logger.
        """
        check_allowed_request(path)
        deadline = time.monotonic() + REPLY_DEADLINE_FACTOR * self.timeout
        connection = None
        try:
            connection = http.client.HTTPSConnection(
                self.host, self.port, timeout=self.timeout, context=self._tls_context()
            )
            connection.response_class = lambda sock, **kwargs: http.client.HTTPResponse(
                _DeadlineSocket(sock, deadline), **kwargs
            )
            connection.request("GET", path, headers={"Accept-Encoding": "identity", **headers})
            raw = connection.getresponse()
            body = self._read_body(raw, deadline)
            cookies = raw.headers.get_all("Set-Cookie") or []
            return Response(raw.status, body, cookies)
        except ssl.SSLError:
            raise
        except (OSError, http.client.HTTPException) as exc:
            raise PVSUnreachable(f"could not talk to the PVS at {self.host}: {exc}") from exc
        finally:
            if connection is not None:
                connection.close()

    def _read_body(self, raw: http.client.HTTPResponse, deadline: float) -> bytes:
        """Read a reply body, raising PVSUnreachable if it is too large or too slow."""
        body = bytearray()
        while chunk := raw.read1(READ_CHUNK_BYTES):
            body += chunk
            if len(body) > MAX_REPLY_BYTES:
                raise PVSUnreachable(f"the reply from {self.host} is larger than {MAX_REPLY_BYTES} bytes")
            if time.monotonic() > deadline:
                raise PVSUnreachable(f"the reply from {self.host} took too long")
        return bytes(body)

    def _tls_context(self) -> ssl.SSLContext:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        if self._lenient_tls:
            context.set_ciphers("DEFAULT:@SECLEVEL=0")
        return context


class _DeadlineSocket:
    """A connected socket whose reply reads each wait no later than ``deadline``."""

    def __init__(self, sock: socket.socket, deadline: float):
        self._sock = sock
        self._deadline = deadline

    def makefile(self, mode: str) -> io.BufferedReader:
        return io.BufferedReader(_DeadlineReader(self._sock, self._deadline))


class _DeadlineReader(io.RawIOBase):
    """Raw reads from ``sock`` with the socket timeout cut to the time left before ``deadline``.

    It reads through the socket's own unbuffered file, which keeps the socket
    open until the reply is read even if the connection is closed first.
    """

    def __init__(self, sock: socket.socket, deadline: float):
        super().__init__()
        self._sock = sock
        self._raw = sock.makefile("rb", buffering=0)
        self._deadline = deadline
        self._step = sock.gettimeout()

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int | None:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("the reply took too long")
        self._sock.settimeout(remaining if self._step is None else min(self._step, remaining))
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


def _error_code(body: bytes) -> str | None:
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    return data.get("errorcode") if isinstance(data, dict) else None


def _read_names(names: tuple[str, ...], read: Callable[[str], dict[str, str]]) -> dict[str, str]:
    """Read ``names`` in one query; if that matches nothing, read them one at a time.

    ``read`` takes a comma-separated list of variable names. Names the PVS does not
    have are skipped, so one missing variable does not hide the others.
    """
    try:
        return read(",".join(names))
    except PVSNoData:
        values = {}
        for name in names:
            try:
                values.update(read(name))
            except PVSNoData:
                continue
        return values


def _split_host(host: str) -> tuple[str, int]:
    """Parse ``host``, ``host:port``, ``[v6]:port`` or a URL into ``(host, port)``.

    Raises ValueError for an empty host, a host containing whitespace or control
    characters (such as a comment left after the address in ``.env``), or an
    invalid port.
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
    if port is None:
        return name, 443
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError(f"invalid port in address {host!r}")
    return name, int(port)


def _session_from(response: Response) -> str | None:
    for header in response.set_cookies:
        cookie = SimpleCookie()
        try:
            cookie.load(header)
        except Exception:
            continue
        if "session" in cookie and cookie["session"].value:
            return cookie["session"].value
    try:
        data = response.json()
    except ValueError:
        return None
    session = data.get("session") if isinstance(data, dict) else None
    return str(session).strip() if session else None

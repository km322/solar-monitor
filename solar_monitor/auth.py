"""Dashboard sign-in: the username and password from ``.env``, session cookies, and a brake on guessing.

A session cookie is ``<expiry>.<signature>``, where the signature is an HMAC of the expiry keyed by
a random secret kept in the data folder together with the username and password. So a cookie
cannot be forged or extended, a restart keeps everyone signed in, and changing the username or
password signs everyone out. Nothing about sessions is stored on the server, so signing out
removes the cookie from that browser only.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import math
import os
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path

COOKIE_NAME = "solar_session"
SECRET_FILE = "dashboard.key"
SECRET_BYTES = 32
REMEMBER_SECONDS = 7 * 86400
SESSION_SECONDS = 12 * 3600
MAX_FAILURES = 5
LOCKOUT_SECONDS = 15 * 60
MAX_TRACKED_ADDRESSES = 1000
CLEAR_COOKIE = f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"

BRAND_MARK = (
    '<svg class="brand-mark" viewBox="0 0 40 40" aria-hidden="true" focusable="false">'
    '<circle class="bm-sun" cx="27" cy="12" r="6"/>'
    '<path class="bm-rays" d="M27 2.5v2M27 19.5v2M17.5 12h2M34.5 12h2M20.3 5.3l1.4 1.4M32.3 17.3l1.4 1.4'
    'M20.3 18.7l1.4-1.4M32.3 6.7l1.4-1.4"/>'
    '<path class="bm-roof" d="M4 23.5 15 14l11 9.5"/>'
    '<path class="bm-house" d="M7 21.5V35h16V21.5"/>'
    '<path class="bm-door" d="M13 35v-6h4v6"/>'
    "</svg>"
)


class SecretError(Exception):
    """The key file that signs session cookies cannot be read or written."""


def load_secret(path: Path) -> bytes:
    """The random key that signs session cookies, made on first use in a file only this user can read.

    An unusable key file (for example an empty one) is replaced, which signs everyone out. A file
    that cannot be read or written raises ``SecretError`` naming it.
    """
    try:
        return _load_secret(path)
    except OSError as exc:
        raise SecretError(
            f"cannot use the dashboard sign-in key {path} ({exc.strerror or exc}); "
            "fix its permissions or delete it"
        ) from exc


def _load_secret(path: Path) -> bytes:
    try:
        secret = path.read_bytes()
    except FileNotFoundError:
        secret = b""
    if len(secret) >= SECRET_BYTES:
        return secret
    secret = secrets.token_bytes(SECRET_BYTES)
    write_private(path, secret)
    return secret


def write_private(path: Path, data: bytes) -> None:
    """Write a file whole or not at all, readable only by this user."""
    temp = path.with_name(f".{path.name}-{secrets.token_hex(4)}")
    try:
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as handle:
            handle.write(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def cookie_values(header: str | None, name: str) -> list[str]:
    """Every value of the cookie ``name`` in a ``Cookie`` header.

    Parsed by hand because ``http.cookies`` gives up on the whole header when another app on
    this computer set a cookie it cannot read.
    """
    values = []
    for part in (header or "").split(";"):
        key, sep, value = part.partition("=")
        if sep and key.strip() == name:
            values.append(value.strip())
    return values


def _digest(text: str) -> bytes:
    return hashlib.sha256(text.encode()).digest()


class Sessions:
    """Checks the username and password, and issues and checks signed session cookies.

    The username is compared without regard to case or surrounding spaces; the password exactly.
    """

    def __init__(self, login: tuple[str, str], secret: bytes, clock: Callable[[], float] = time.time):
        username, password = login
        self._username = _digest(username.strip().casefold())
        self._password = _digest(password)
        login_text = f"{len(username)}:{username}:{password}".encode()
        self._key = hmac.new(secret, login_text, hashlib.sha256).digest()
        self.clock = clock

    def credentials_match(self, username: str, password: str) -> bool:
        """Whether both match, taking the same time whichever of them is wrong."""
        username_ok = hmac.compare_digest(_digest(username.strip().casefold()), self._username)
        password_ok = hmac.compare_digest(_digest(password), self._password)
        return username_ok and password_ok

    def cookie(self, remember: bool) -> str:
        """The ``Set-Cookie`` value for a new session.

        With ``remember`` it lasts 7 days, even after the browser closes. Without, the browser drops
        it when it closes, and it stops working after 12 hours in any case.
        """
        lifetime = REMEMBER_SECONDS if remember else SESSION_SECONDS
        expires = int(self.clock()) + lifetime
        cookie = f"{COOKIE_NAME}={expires}.{self._sign(expires)}; Path=/; HttpOnly; SameSite=Lax"
        return f"{cookie}; Max-Age={lifetime}" if remember else cookie

    def signed_in(self, cookie_header: str | None) -> bool:
        """Whether the ``Cookie`` header holds a session cookie this server issued that has not expired."""
        return any(self._valid(value) for value in cookie_values(cookie_header, COOKIE_NAME))

    def _valid(self, token: str) -> bool:
        expires_text, _, signature = token.partition(".")
        if not (expires_text.isascii() and expires_text.isdigit() and len(expires_text) <= 12):
            return False
        expires = int(expires_text)
        if not hmac.compare_digest(signature.encode(), self._sign(expires).encode()):
            return False
        return self.clock() < expires

    def _sign(self, expires: int) -> str:
        digest = hmac.new(self._key, str(expires).encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class Throttle:
    """Refuses sign-in from an address for 15 minutes after 5 wrong tries in a row.

    A wrong try more than 15 minutes after the one before starts the count again.
    """

    def __init__(self, clock: Callable[[], float] = time.time):
        self.clock = clock
        self._lock = threading.Lock()
        self._failures: dict[str, tuple[int, float]] = {}

    def wait_seconds(self, address: str) -> int:
        """How long ``address`` must wait before its next try (0: it may try now)."""
        with self._lock:
            count, last = self._failures.get(address, (0, 0.0))
            remaining = last + LOCKOUT_SECONDS - self.clock()
            if count < MAX_FAILURES or remaining <= 0:
                return 0
            return math.ceil(remaining)

    def failed(self, address: str) -> None:
        now = self.clock()
        with self._lock:
            count, last = self._failures.get(address, (0, 0.0))
            if now - last > LOCKOUT_SECONDS:
                count = 0
            self._failures[address] = (count + 1, now)
            if len(self._failures) > MAX_TRACKED_ADDRESSES:
                self._failures = {
                    key: value for key, value in self._failures.items() if now - value[1] <= LOCKOUT_SECONDS
                }

    def succeeded(self, address: str) -> None:
        with self._lock:
            self._failures.pop(address, None)


def wait_message(seconds: int) -> str:
    """What a locked-out visitor is told, e.g. ``Too many wrong tries. Try again in 15 minutes.``"""
    minutes = max(1, math.ceil(seconds / 60))
    return f"Too many wrong tries. Try again in {minutes} minute{'' if minutes == 1 else 's'}."


def signin_page(error: str = "", username: str = "", remember: bool = False) -> bytes:
    """The sign-in page: a plain form (no script), styled by the dashboard's stylesheet.

    It names no household details, since anyone on the Wi-Fi can open it.
    """
    message = f'<p class="signin-error" role="alert">{html.escape(error)}</p>' if error else ""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'
        '<meta name="color-scheme" content="light dark">'
        '<meta name="apple-mobile-web-app-capable" content="yes">'
        '<meta name="apple-mobile-web-app-title" content="Solar">'
        "<title>Sign in - Solar</title>"
        '<link rel="icon" href="/static/icon.svg" type="image/svg+xml">'
        '<link rel="apple-touch-icon" sizes="180x180" href="/static/apple-touch-icon.png">'
        '<link rel="stylesheet" href="/static/style.css">'
        '</head><body class="signin-body"><main class="signin">'
        '<form class="card signin-card" method="post" action="/login">'
        f'<div class="signin-brand">{BRAND_MARK}<h1>Solar dashboard</h1></div>'
        '<p class="signin-intro">Sign in to see the solar system.</p>'
        f"{message}"
        '<label class="signin-label" for="username">Username</label>'
        '<input class="signin-input" id="username" name="username" type="text" autocomplete="username" '
        'autocapitalize="none" autocorrect="off" spellcheck="false" required'
        f'{"" if username else " autofocus"} value="{html.escape(username)}">'
        '<label class="signin-label" for="password">Password</label>'
        '<input class="signin-input" id="password" name="password" type="password" '
        f'autocomplete="current-password" required{" autofocus" if username else ""}>'
        '<label class="signin-remember">'
        f'<input type="checkbox" name="remember" value="1"{" checked" if remember else ""}>'
        "<span>Stay signed in for a week</span></label>"
        '<button class="btn signin-button" type="submit">Sign in</button>'
        "</form></main></body></html>"
    ).encode()

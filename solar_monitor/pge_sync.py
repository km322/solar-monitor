"""Pull PG&E's hourly meter data for the "Check against PG&E": when asked, and once a day.

One ``PgeSync`` serves the dashboard's request threads and the daily thread. The PG&E
client is asynchronous (aiohttp), so all of its work runs on one dedicated thread with its
own event loop, and callers wait for it for at most ``OPERATION_TIMEOUT`` seconds. Only one
PG&E operation runs at a time; a pull asked for while one runs waits for it and shares it.

Signing in can need a one-time code (PG&E asks again about every 6 months). The sign-in
then waits, with its client kept open, for the person to choose where PG&E sends the code
(state ``choose``) and to type it in (state ``code``), for up to ``CODE_WAIT_SECONDS``. The
daily pull never asks for a code, because that would send texts or emails nobody expects:
it stops and sets ``needs_code`` instead. Once PG&E has rejected the username or password
``AUTH_PAUSE_AFTER`` times in a row it also stops pulling by itself (``auth_failed``), so it
cannot get the pge.com account locked; one rejection alone may be a fault on PG&E's side.
The pause ends when a pull from the dashboard works or the service restarts (after the
password in ``.env`` is fixed, as the message says).

What PG&E hands back for the code (its "login data") is saved next to the database in a
file only this user can read (``<database name>.pge-login.json``, so the demo and the
real database never share one), and the next sign-in skips the code. The password and
the code are never logged or saved.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import store
from .api.pge_view import grid_reading_span
from .energy import local_date, midnight
from .pge import LoginRejected, NeedsCode, PgeUnavailable

log = logging.getLogger("solar_monitor.pge")

STATUS_KEY = "pge_status"
LOGIN_SUFFIX = ".pge-login.json"
OPERATION_TIMEOUT = 180
CLOSE_TIMEOUT = 10
CODE_WAIT_SECONDS = 10 * 60
WINDOW_DAYS = 45
DAILY_FROM_HOUR = 6
DAILY_GAP_SECONDS = 20 * 3600
CODE_PATTERN = re.compile(r"[0-9]{4,10}")
AUTH_PAUSE_AFTER = 2
STATUS_FIELDS = ("last_sync", "last_attempt", "last_error", "account")

AUTH_FAILED = (
    "PG&E did not accept the username or password. Check PGE_USERNAME and PGE_PASSWORD in .env, "
    "then restart the service."
)
WRONG_CODE = "That code didn't work. Check it and try again, or press Pull from PG&E now to get a new one."
CODE_TIMED_OUT = "The code request timed out. Press Pull from PG&E now to try again."
UNEXPECTED = "Something went wrong while talking to PG&E. Try again later; logs/solar.log has the details."
BUSY = "PG&E is busy with another request. Wait for it to finish, then try again."
NOT_WAITING = {
    "idle": "PG&E is not waiting for a sign-in code. Press Pull from PG&E now to start again.",
    "choose": "First choose where PG&E should send the code.",
    "code": "PG&E has already sent the code. Enter it, or press Pull from PG&E now to start again.",
}


class Conflict(Exception):
    """A sign-in step that does not fit what PG&E is waiting for right now (the dashboard answers 409)."""


class PgeSync:
    """PG&E pulls and their sign-in steps, safe to call from any thread.

    ``make_client`` makes a new client (``pge.OpowerClient`` or ``pge.DemoClient``) for each
    sign-in. ``auto`` turns on the daily pull (``due``); ``problem`` (opower missing) turns
    every pull off and is shown in the status. ``clock`` is wall time (timestamps and the
    code's 10 minutes); the overall timeout uses the monotonic clock.
    """

    def __init__(
        self,
        db_path: Path,
        tz: ZoneInfo,
        make_client: Callable[[], Any],
        clock: Callable[[], float] = time.time,
        window_days: int = WINDOW_DAYS,
        auto: bool = False,
        problem: str | None = None,
        timeout: float = OPERATION_TIMEOUT,
    ):
        self.db_path = Path(db_path)
        self.tz = tz
        self.make_client = make_client
        self.clock = clock
        self.window_days = window_days
        self.auto = auto
        self.problem = problem
        self.timeout = timeout
        self.login_file = self.db_path.with_name(self.db_path.stem + LOGIN_SUFFIX)
        self._lock = threading.Lock()
        self._loop_lock = threading.Lock()
        self._status_lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._current: Future | None = None
        self._state = "idle"
        self._client = None
        self._options: dict[str, str] = {}
        self._waiting_since = 0.0
        self._resume_after_restart()

    # The dashboard's and the daily thread's entry points.

    def status(self) -> dict:
        """Where the pulls stand, for ``/api/pge``: never the password, the code or the login data."""
        self.expire()
        with self._lock:
            state = "running" if self._current is not None else self._state
            options = [{"id": key, "label": label} for key, label in self._options.items()]
        saved = self._saved()
        return {
            "state": state,
            "options": options if state == "choose" else [],
            "problem": self.problem,
            **{name: saved.get(name) for name in STATUS_FIELDS},
            "needs_code": bool(saved.get("needs_code")),
            "auth_failed": bool(saved.get("auth_failed")),
        }

    def sync(self, auto: bool = False) -> dict:
        """Sign in and pull, or wait for the pull already running. Returns the status afterwards.

        A pull asked for while a code is awaited starts the sign-in again (PG&E then sends a new
        code). The daily pull (``auto``) leaves a sign-in that waits for a code alone.
        """
        if self.problem is None:
            self._sync(auto)
        return self.status()

    def choose(self, option_id: str) -> dict:
        """Have PG&E send the code to one of the offered places (``ValueError`` for another one)."""
        self.expire()
        with self._lock:
            self._check_waiting_for("choose")
            if option_id not in self._options:
                raise ValueError("Choose one of the ways PG&E offered to send the code.")
            current = self._current = Future()
            client = self._client
        try:
            self._choose(client, option_id, time.monotonic() + self.timeout)
        finally:
            self._finish(current)
        return self.status()

    def submit_code(self, code: str) -> dict:
        """Give PG&E the code (4-10 digits, spaces ignored, else ``ValueError``); if right, pull."""
        digits = re.sub(r"\s", "", code)
        if not CODE_PATTERN.fullmatch(digits):
            raise ValueError("Enter the code PG&E sent: 4 to 10 digits.")
        self.expire()
        with self._lock:
            self._check_waiting_for("code")
            current = self._current = Future()
            client = self._client
        try:
            self._submit(client, digits, time.monotonic() + self.timeout)
        finally:
            self._finish(current)
        return self.status()

    def due(self, now: float | None = None) -> bool:
        """Whether the daily pull should run now: on, idle, nothing to fix, after 6 AM, none for 20 hours."""
        now = self.clock() if now is None else now
        self.expire()
        if not self.auto or self.problem:
            return False
        with self._lock:
            if self._current is not None or self._state != "idle":
                return False
        saved = self._saved()
        if saved.get("auth_failed") or saved.get("needs_code"):
            return False
        if datetime.fromtimestamp(now, self.tz).hour < DAILY_FROM_HOUR:
            return False
        last = saved.get("last_attempt")
        return last is None or now - last >= DAILY_GAP_SECONDS

    def expire(self) -> None:
        """Stop waiting for a code nobody entered within ``CODE_WAIT_SECONDS``."""
        with self._lock:
            if self._current is not None or self._state == "idle":
                return
            if self.clock() - self._waiting_since < CODE_WAIT_SECONDS:
                return
            client = self._take_pending()
        log.info("PG&E: no sign-in code was entered within %d minutes", CODE_WAIT_SECONDS // 60)
        self._close(client, wait=False)
        self._record(last_error=CODE_TIMED_OUT)

    def close(self) -> None:
        """Close a sign-in that waits for a code and stop the PG&E thread (at shutdown)."""
        with self._lock:
            client = self._take_pending() if self._current is None else None
        self._close(client)
        with self._loop_lock:
            loop, thread = self._loop, self._thread
            self._loop = self._thread = None
        if loop is None:
            return
        loop.call_soon_threadsafe(loop.stop)
        thread.join(CLOSE_TIMEOUT)
        if not thread.is_alive():
            loop.close()

    # One operation at a time.

    def _sync(self, auto: bool) -> None:
        self.expire()
        pending = None
        with self._lock:
            current, owner = self._current, False
            if current is None:
                if auto and self._state != "idle":
                    return
                current, owner = Future(), True
                self._current = current
                pending = self._take_pending()
        if not owner:
            current.result()
            return
        try:
            self._close(pending)
            self._pull(None, auto, self._load_login_data(), time.monotonic() + self.timeout)
        finally:
            self._finish(current)

    def _check_waiting_for(self, state: str) -> None:
        """Raise ``Conflict`` unless PG&E waits for ``state`` and nothing else runs (lock held)."""
        if self._current is not None:
            raise Conflict(BUSY)
        if self._state != state:
            raise Conflict(NOT_WAITING[self._state])

    def _take_pending(self):
        """Forget the sign-in that waits for a code and return its client (lock held)."""
        client, self._client = self._client, None
        self._state, self._options = "idle", {}
        return client

    def _wait_for_code(self, client, options: dict[str, str]) -> None:
        with self._lock:
            self._client, self._options = client, dict(options)
            self._state = "choose" if options else "code"
            self._waiting_since = self.clock()
        self._record(last_error=None, auth_failed=False, auth_rejections=0)
        log.info("PG&E wants a sign-in code; waiting for it on the dashboard")

    def _finish(self, current: Future) -> None:
        with self._lock:
            self._current = None
        current.set_result(None)

    def _pull(self, client, auto: bool, login_data: dict | None, deadline: float) -> None:
        """Sign in and store PG&E's hours; every outcome ends up in the saved status, nothing raises."""
        now = self.clock()
        waiting = False
        try:
            self._record(last_attempt=int(now))
            client = client or self.make_client()
            start, end = self._window(now)
            hours = self._run(lambda: _sign_in_and_fetch(client, login_data, start, end), deadline)
            self._store(hours, now)
            self._record(
                last_sync=int(now),
                last_error=None,
                needs_code=False,
                auth_failed=False,
                auth_rejections=0,
                account=client.account_label,
            )
        except NeedsCode as need:
            if auto:
                log.warning("PG&E: the daily pull needs a sign-in code; press Pull from PG&E now")
                self._record(needs_code=True, auth_failed=False, auth_rejections=0, last_error=None)
            else:
                waiting = True
                self._wait_for_code(client, need.options)
        except Exception as exc:
            self._failed(exc)
        finally:
            if not waiting:
                self._close(client)

    def _choose(self, client, option_id: str, deadline: float) -> None:
        try:
            self._run(lambda: client.choose(option_id), deadline)
        except Exception as exc:
            with self._lock:
                self._take_pending()
            self._close(client)
            self._failed(exc)
            return
        with self._lock:
            self._state, self._options, self._waiting_since = "code", {}, self.clock()
        self._record(last_error=None)
        log.info("PG&E: asked PG&E to send the sign-in code")

    def _submit(self, client, digits: str, deadline: float) -> None:
        try:
            login_data = self._run(lambda: client.submit_code(digits), deadline)
        except LoginRejected:
            log.warning("PG&E did not accept the sign-in code")
            self._record(last_error=WRONG_CODE)
            return
        except Exception as exc:
            with self._lock:
                self._take_pending()
            self._close(client)
            self._failed(exc)
            return
        with self._lock:
            self._take_pending()
        log.info("PG&E accepted the sign-in code")
        self._save_login_data(login_data)
        self._pull(client, False, login_data, deadline)

    def _failed(self, exc: Exception) -> None:
        """Save a failed step's plain-English message (and ``auth_failed``) and log it."""
        if isinstance(exc, LoginRejected):
            rejections = _count(self._saved().get("auth_rejections")) + 1
            paused = rejections >= AUTH_PAUSE_AFTER
            after = "daily pulls are paused" if paused else "the daily pull tries once more before it pauses"
            log.warning("PG&E did not accept the username or password (%s); %s", exc, after)
            self._record(auth_failed=paused, auth_rejections=rejections, last_error=AUTH_FAILED)
        elif isinstance(exc, PgeUnavailable):
            log.warning("PG&E pull failed: %s", exc)
            message = f"Could not reach PG&E ({exc}). Try again later." if exc.retryable else str(exc)
            self._record(last_error=message)
        else:
            log.error("PG&E pull failed", exc_info=exc)
            self._record(last_error=UNEXPECTED)

    def _resume_after_restart(self) -> None:
        """Lift a pause after rejected sign-ins: the message asks for a restart once .env is fixed."""
        try:
            saved = self._saved()
        except (OSError, sqlite3.Error) as exc:
            log.warning("PG&E: could not read the pull status (%s)", exc)
            return
        if saved.get("auth_failed") or saved.get("auth_rejections"):
            self._record(auth_failed=False, auth_rejections=0)
            if self.auto:
                log.info("PG&E: the daily pull will try the username and password in .env again")

    # The event loop thread.

    def _event_loop(self) -> asyncio.AbstractEventLoop:
        with self._loop_lock:
            if self._loop is None:
                loop = asyncio.new_event_loop()
                thread = threading.Thread(target=loop.run_forever, name="pge", daemon=True)
                thread.start()
                self._loop, self._thread = loop, thread
            return self._loop

    def _run(self, make: Callable[[], Coroutine], deadline: float):
        """Run a coroutine on the PG&E thread; give up (``PgeUnavailable``) at ``deadline``."""
        future = asyncio.run_coroutine_threadsafe(make(), self._event_loop())
        try:
            return future.result(max(deadline - time.monotonic(), 0.0))
        except TimeoutError:
            future.cancel()
            raise PgeUnavailable(f"no answer within {self.timeout:g} seconds") from None

    def _close(self, client, wait: bool = True) -> None:
        if client is None:
            return
        try:
            future = asyncio.run_coroutine_threadsafe(client.close(), self._event_loop())
            if wait:
                future.result(CLOSE_TIMEOUT)
        except Exception:
            log.debug("closing the PG&E connection failed", exc_info=True)

    # The database and the login data file.

    def _window(self, now: float) -> tuple[datetime, datetime]:
        """From ``window_days`` ago (or the day the PVS's grid readings start, if later) to now."""
        start = now - self.window_days * 86400
        conn = store.connect(self.db_path)
        try:
            first, _ = grid_reading_span(conn)
        finally:
            conn.close()
        if first is not None:
            start = max(start, midnight(local_date(first, self.tz), self.tz))
        return datetime.fromtimestamp(start, self.tz), datetime.fromtimestamp(now, self.tz)

    def _store(self, hours: list, now: float) -> None:
        conn = store.connect(self.db_path)
        try:
            store.upsert_utility_hours(conn, [dataclasses.asdict(hour) for hour in hours], int(now))
        finally:
            conn.close()
        if hours:
            first, last = (self._local(hour.start) for hour in (hours[0], hours[-1]))
            log.info("PG&E: stored %d hours (%s .. %s)", len(hours), first, last)
        else:
            log.info("PG&E: no hourly data published for these days yet")

    def _local(self, ts: int) -> str:
        return f"{datetime.fromtimestamp(ts, self.tz):%Y-%m-%d %H:%M}"

    def _saved(self) -> dict:
        conn = store.connect(self.db_path)
        try:
            text = store.get_meta(conn, STATUS_KEY)
        finally:
            conn.close()
        try:
            saved = json.loads(text) if text else {}
        except ValueError:
            saved = {}
        return saved if isinstance(saved, dict) else {}

    def _record(self, **changes) -> None:
        """Merge ``changes`` into the saved status (meta ``pge_status``)."""
        with self._status_lock:
            try:
                saved = {**self._saved(), **changes}
                conn = store.connect(self.db_path)
                try:
                    store.set_meta(conn, STATUS_KEY, json.dumps(saved))
                    conn.commit()
                finally:
                    conn.close()
            except (OSError, sqlite3.Error) as exc:
                log.warning("PG&E: could not save the pull status (%s)", exc)

    def _load_login_data(self) -> dict | None:
        """The saved login data, or None (PG&E then asks for a code) when missing or unreadable."""
        try:
            data = json.loads(self.login_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            log.warning("PG&E: ignoring the unreadable %s (%s)", self.login_file.name, type(exc).__name__)
            return None
        return data if isinstance(data, dict) else None

    def _save_login_data(self, data: dict) -> None:
        """Write the login data atomically, readable only by this user (it skips the code for months)."""
        temp = self.login_file.with_name(f".{self.login_file.name}-{secrets.token_hex(4)}")
        try:
            self.login_file.parent.mkdir(parents=True, exist_ok=True)
            with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
                json.dump(data, handle)
            os.replace(temp, self.login_file)
        except OSError as exc:
            log.warning(
                "PG&E: could not save the sign-in to %s (%s); PG&E will ask for a code next time",
                self.login_file.name,
                exc.strerror or exc,
            )
        finally:
            temp.unlink(missing_ok=True)


def _count(value) -> int:
    """A count saved in the status (0 for anything else, e.g. a hand-edited value)."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


async def _sign_in_and_fetch(client, login_data: dict | None, start: datetime, end: datetime) -> list:
    await client.login(login_data)
    return await client.hours(start, end)

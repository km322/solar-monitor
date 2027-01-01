"""Pull PG&E's hourly meter data for the "Check against PG&E": when asked, and once a day.

The PG&E client is asynchronous, so its work runs on one thread with its own event loop, and the callers'
threads wait for it. Only one operation runs at a time; a pull asked for meanwhile shares its result,
unless it is a full one and the other is not.

PG&E sometimes wants a one-time code. The sign-in then stays open while the person chooses where PG&E
sends it (state ``choose``) and types it in (state ``code``). What PG&E hands back for the code, the login
data, skips it for months. It is saved next to the database in a file only this user can read, and with
``protect`` also protected by ``vault``. The password and the code are never logged or saved.

The daily pull never asks for a code, which would send texts nobody expects: it stops and sets
``needs_code``. After ``AUTH_PAUSE_AFTER`` rejections of the password in a row it stops too
(``auth_failed``), so that the pge.com account doesn't get locked; a single one may be PG&E's fault. It
starts again when a pull from the dashboard works or the service restarts.

A full pull, only when asked for, brings every hour PG&E still has, also from before the PVS was logged.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Coroutine, Iterator
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import store, system, vault
from .api.pge_view import first_day_checked
from .auth import write_private
from .pge import LoginRejected, NeedsCode, PgeUnavailable

log = logging.getLogger("solar_monitor.pge")

STATUS_KEY = "pge_status"
LOGIN_SUFFIX = ".pge-login.json"
OPERATION_TIMEOUT = 180
CLOSE_TIMEOUT = 10
CODE_WAIT_SECONDS = 10 * 60
WINDOW_DAYS = 45
FULL_DAYS = 10 * 365
DAILY_FROM_HOUR = 6
DAILY_GAP_SECONDS = 20 * 3600
CODE_PATTERN = re.compile(r"[0-9]{4,10}")
AUTH_PAUSE_AFTER = 2
STATUS_FIELDS = ("last_sync", "last_attempt", "last_error", "last_full_sync")

AUTH_FAILED = (
    "PG&E did not accept the username or password. Check PGE_USERNAME and PGE_PASSWORD in .env, "
    "then restart the service."
)
WRONG_CODE = "That code didn't work. Check it, or get a new one."
CODE_TIMED_OUT = "The code request timed out. Pull again to get a new code."
UNEXPECTED = (
    f"Something went wrong while talking to PG&E. Try again later; {system.log_name()} has the details."
)
BUSY = "PG&E is busy with another request. Wait for it to finish, then try again."
NOT_WAITING = {
    "idle": "PG&E is not waiting for a sign-in code. Press Pull from PG&E now to start again.",
    "choose": "First choose where PG&E should send the code.",
    "code": "PG&E has already sent the code. Enter it, or get a new one.",
}


class Conflict(Exception):
    """A sign-in step that doesn't fit what PG&E is waiting for."""


class PgeSync:
    """PG&E pulls and their sign-in steps, safe to call from any thread.

    ``make_client`` makes a client for each sign-in. ``auto`` turns on the daily pull, and ``problem``
    (opower missing) turns every pull off. ``timeout`` is in seconds for a whole operation. ``protect``
    saves the login data protected by ``vault``.
    """

    def __init__(
        self,
        db_path: Path,
        tz: ZoneInfo,
        make_client: Callable[[], Any],
        clock: Callable[[], float] = time.time,
        auto: bool = False,
        problem: str | None = None,
        timeout: float = OPERATION_TIMEOUT,
        protect: bool = False,
    ):
        self.db_path = Path(db_path)
        self.tz = tz
        self.make_client = make_client
        self.clock = clock
        self.auto = auto
        self.problem = problem
        self.timeout = timeout
        self.protect = protect
        self.login_file = self.db_path.with_name(self.db_path.stem + LOGIN_SUFFIX)
        self._lock = threading.Lock()
        self._loop_lock = threading.Lock()
        self._status_lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._current: threading.Event | None = None
        self._state = "idle"
        self._client = None
        self._options: dict[str, str] = {}
        self._full = False
        self._waiting_since = 0.0
        self._resume_after_restart()

    def status(self) -> dict:
        """Where the pulls stand, without the password, the code or the login data."""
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

    def sync(self, auto: bool = False, full: bool = False) -> dict:
        """Sign in and pull, or wait for the pull already running. Returns the status afterwards.

        While PG&E waits for a code this starts the sign-in again, except for the daily pull (``auto``).
        ``full`` pulls every hour PG&E still has, also when a sign-in for it is started again.
        """
        if self.problem is None:
            self._sync(auto, full)
        return self.status()

    def choose(self, option_id: str) -> dict:
        """Have PG&E send the code to one of the offered places (``ValueError`` for another one)."""
        with self._step("choose") as client:
            if option_id not in self._options:
                raise ValueError("Choose one of the ways PG&E offered to send the code.")
            try:
                self._run(client.choose(option_id), time.monotonic() + self.timeout)
            except Exception as exc:
                self._give_up(client, exc)
            else:
                with self._lock:
                    self._state, self._options, self._waiting_since = "code", {}, self.clock()
                self._record(last_error=None)
                log.info("PG&E: asked PG&E to send the sign-in code")
        return self.status()

    def submit_code(self, code: str) -> dict:
        """Give PG&E the code (4-10 digits, spaces ignored, else ``ValueError``); if right, pull."""
        digits = re.sub(r"\s", "", code)
        if not CODE_PATTERN.fullmatch(digits):
            raise ValueError("Enter the code PG&E sent: 4 to 10 digits.")
        with self._step("code") as client:
            deadline = time.monotonic() + self.timeout
            try:
                login_data = self._run(client.submit_code(digits), deadline)
            except LoginRejected:
                log.warning("PG&E did not accept the sign-in code")
                self._record(last_error=WRONG_CODE)
            except Exception as exc:
                self._give_up(client, exc)
            else:
                with self._lock:
                    self._take_pending()
                log.info("PG&E accepted the sign-in code")
                self._save_login_data(login_data)
                self._record(needs_code=False, last_error=None)
                self._pull(client, False, login_data, deadline)
        return self.status()

    def due(self) -> bool:
        """Whether the daily pull should run now: nothing to fix first, past 6 AM, and none for 20 hours."""
        self.expire()
        if not self.auto or self.problem:
            return False
        with self._lock:
            if self._current is not None or self._state != "idle":
                return False
        saved = self._saved()
        if saved.get("auth_failed") or saved.get("needs_code"):
            return False
        now = self.clock()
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
        """Close a sign-in that waits for a code, and stop the PG&E thread."""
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

    def _sync(self, auto: bool, full: bool) -> None:
        self.expire()
        with self._lock:
            running, running_full = self._current, self._full
            if running is None:
                if auto and self._state != "idle":
                    return
                current = self._current = threading.Event()
                pending = self._take_pending()
                self._full = full or (pending is not None and self._full)
        if running is not None:
            running.wait()
            if full and not running_full and self._state == "idle":
                self._sync(auto, full)
            return
        try:
            self._close(pending)
            self._pull(None, auto, self._load_login_data(), time.monotonic() + self.timeout)
        finally:
            self._finish(current)

    @contextmanager
    def _step(self, state: str) -> Iterator[Any]:
        """The client that waits for this step, for one caller at a time; ``Conflict`` when none does."""
        self.expire()
        with self._lock:
            if self._current is not None:
                raise Conflict(BUSY)
            if self._state != state:
                raise Conflict(NOT_WAITING[self._state])
            current = self._current = threading.Event()
            client = self._client
        try:
            yield client
        finally:
            self._finish(current)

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

    def _finish(self, current: threading.Event) -> None:
        with self._lock:
            self._current = None
        current.set()

    def _give_up(self, client, exc: Exception) -> None:
        """End the sign-in after a step that failed."""
        with self._lock:
            self._take_pending()
        self._close(client)
        self._failed(exc)

    def _pull(self, client, auto: bool, login_data: dict | None, deadline: float) -> None:
        """Sign in and store PG&E's hours. Every outcome goes to the saved status; nothing raises."""
        now = self.clock()
        waiting = False
        try:
            self._record(last_attempt=int(now))
            client = client or self.make_client()
            start, end = self._window(now)
            hours = self._run(_sign_in_and_fetch(client, login_data, start, end), deadline)
            self._store(hours, now)
            if self._full:
                self._record(last_full_sync=int(now))
            self._record(
                last_sync=int(now),
                last_error=None,
                needs_code=False,
                auth_failed=False,
                auth_rejections=0,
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

    def _failed(self, exc: Exception) -> None:
        """Log a failure and save what the dashboard says about it."""
        if isinstance(exc, LoginRejected):
            rejections = self._saved().get("auth_rejections", 0) + 1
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
        """Lift a pause after rejected sign-ins: ``AUTH_FAILED`` asks for a restart once .env is fixed."""
        try:
            saved = self._saved()
        except (OSError, sqlite3.Error) as exc:
            log.warning("PG&E: could not read the pull status (%s)", exc)
            return
        if saved.get("auth_failed") or saved.get("auth_rejections"):
            self._record(auth_failed=False, auth_rejections=0)
            if self.auto:
                log.info("PG&E: the daily pull will try the username and password in .env again")

    def _event_loop(self) -> asyncio.AbstractEventLoop:
        with self._loop_lock:
            if self._loop is None:
                loop = asyncio.new_event_loop()
                thread = threading.Thread(target=loop.run_forever, name="pge", daemon=True)
                thread.start()
                self._loop, self._thread = loop, thread
            return self._loop

    def _run(self, work: Coroutine, deadline: float):
        """Run ``work`` on the PG&E thread and wait for it, until ``deadline`` on the monotonic clock."""
        future = asyncio.run_coroutine_threadsafe(work, self._event_loop())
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

    def _window(self, now: float) -> tuple[datetime, datetime]:
        """From ``WINDOW_DAYS`` ago, or the day the PVS's grid readings start if later, to now.

        A full pull asks for ``FULL_DAYS``, far more than the 3 years or so that PG&E keeps.
        """
        start = now - (FULL_DAYS if self._full else WINDOW_DAYS) * 86400
        if not self._full:
            with closing(store.connect(self.db_path)) as conn:
                start = first_day_checked(conn, self.tz, start)
        return datetime.fromtimestamp(start, self.tz), datetime.fromtimestamp(now, self.tz)

    def _store(self, hours: list, now: float) -> None:
        with closing(store.connect(self.db_path)) as conn:
            store.upsert_utility_hours(conn, [dataclasses.asdict(hour) for hour in hours], int(now))
        if hours:
            ends = (datetime.fromtimestamp(hour.start, self.tz) for hour in (hours[0], hours[-1]))
            first, last = (f"{moment:%Y-%m-%d %H:%M}" for moment in ends)
            log.info("PG&E: stored %d hours (%s .. %s)", len(hours), first, last)
        else:
            log.info("PG&E: no hourly data published for these days yet")

    def _saved(self) -> dict:
        with closing(store.connect(self.db_path)) as conn:
            text = store.get_meta(conn, STATUS_KEY)
        try:
            saved = json.loads(text) if text else {}
        except ValueError:
            saved = {}
        return saved if isinstance(saved, dict) else {}

    def _record(self, **changes) -> None:
        """Merge ``changes`` into the saved status."""
        with self._status_lock:
            try:
                saved = {**self._saved(), **changes}
                with closing(store.connect(self.db_path)) as conn:
                    store.set_meta(conn, STATUS_KEY, json.dumps(saved))
                    conn.commit()
            except (OSError, sqlite3.Error) as exc:
                log.warning("PG&E: could not save the pull status (%s)", exc)

    def _load_login_data(self) -> dict | None:
        """The saved login data, or None when missing or unreadable: PG&E then asks for a code.

        With ``protect``, login data from before that is saved again, protected.
        """
        try:
            text = self.login_file.read_text(encoding="utf-8")
            data = json.loads(vault.reveal(self.login_file.name, text))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            log.warning("PG&E: ignoring the unreadable %s (%s)", self.login_file.name, exc)
            return None
        if not isinstance(data, dict):
            return None
        if self.protect and not vault.is_protected(text):
            self._save_login_data(data)
        return data

    def _save_login_data(self, data: dict) -> None:
        """Keep the login data where only this user can read it."""
        text = json.dumps(data)
        try:
            if self.protect:
                text = vault.protect(self.login_file.name, text)
            write_private(self.login_file, text.encode())
        except OSError as exc:
            log.warning(
                "PG&E: could not save the sign-in to %s (%s); PG&E may ask for a code next time",
                self.login_file.name,
                exc.strerror or exc,
            )


async def _sign_in_and_fetch(client, login_data: dict | None, start: datetime, end: datetime) -> list:
    await client.login(login_data)
    return await client.hours(start, end)

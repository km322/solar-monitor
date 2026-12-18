"""Live Home numbers: the PVS's whole-system power, read every few seconds for open dashboards.

The logger stores a reading every 5 minutes, but the PVS refreshes its live data
(``/sys/livedata/*``: solar, grid and home power) about every 5 seconds. ``LiveFeed`` reads
just those values for ``GET /api/live``, so the Home screen's power numbers can move while
it is open. It is built to be gentle with the PVS:

* At most one request to the PVS is in flight, and an answer is reused for
  ``min_interval`` seconds, so any number of open pages cause at most one PVS request
  every few seconds.
* After a failure it answers ``{"ok": False}`` for ``retry_after`` seconds without asking
  the PVS, and failures are logged at debug level only (the logger reports real outages).
* It has its own ``PVSClient`` (clients are not safe to share between threads), rebuilt
  when the logger finds the PVS at a new address. The client reads the serial the device
  at that address reports (no login needed) right before every login, including the
  re-login it does by itself when a reply looks like an expired session, so the password
  only goes to a device that has just reported the configured serial, even if another
  device takes over the address while a session is open.

Nothing here is stored: the 5-minute readings stay the record. The values are passed on as
the PVS reports them, including home usage below zero (a sensor reading backwards), which
the page flags rather than hides.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from .api.home_view import power_now
from .pvs import PVSClient, PVSError, PVSIdentityError, livedata_time, serial_matches, to_float
from .store import NEGATIVE_HOME_KW

log = logging.getLogger("solar_monitor.live")

LIVE_MAX_AGE = 60
LIVE_TIMEOUT = 5.0
NOT_LIVE = {"ok": False}


class LiveFeed:
    """Reads the PVS's live power for ``/api/live``; safe to call from many threads at once.

    ``host_source`` returns the PVS address to use now (the running logger's ``host``, which
    follows the PVS when its address changes), or None while it is unknown. ``clock`` is a
    monotonic clock for the cache and back-off; ``wall_clock`` (unix seconds) judges how old
    the PVS's own reading time is.
    """

    def __init__(
        self,
        host_source: Callable[[], str | None],
        serial: str | None,
        clock: Callable[[], float] = time.monotonic,
        min_interval: float = 4.0,
        retry_after: float = 30.0,
        client_factory: Callable[..., PVSClient] = PVSClient,
        wall_clock: Callable[[], float] = time.time,
        max_age: float = LIVE_MAX_AGE,
    ):
        self.host_source = host_source
        self.serial = serial
        self.clock = clock
        self.min_interval = min_interval
        self.retry_after = retry_after
        self.client_factory = client_factory
        self.wall_clock = wall_clock
        self.max_age = max_age
        self._lock = threading.Lock()
        self._client: PVSClient | None = None
        self._client_host: str | None = None
        self._answer: dict = NOT_LIVE
        self._answer_until: float | None = None

    def read(self) -> dict:
        """The newest live reading, or ``{"ok": False}``. Never raises.

        A reading is ``{"ok": True, "ts", "solar_kw", "home_kw", "grid_kw", "grid_direction",
        "state", "message", "home_below_zero"}``: ``ts`` is the PVS's reading time and the
        rest are worded as on ``/api/now`` (``api.home_view.power_now``). Callers that arrive
        while another is asking the PVS wait for that answer instead of asking again.
        """
        with self._lock:
            now = self.clock()
            if self._answer_until is not None and now < self._answer_until:
                return dict(self._answer)
            try:
                answer, hold = self._fetch(), self.min_interval
            except Exception as exc:
                log.debug("live reading failed: %s", exc, exc_info=not isinstance(exc, PVSError))
                self._client = None
                answer, hold = NOT_LIVE, self.retry_after
            self._answer = answer
            self._answer_until = self.clock() + hold
            return dict(answer)

    def _fetch(self) -> dict:
        """Ask the PVS for its live data and turn it into an answer (``{"ok": False}`` if stale)."""
        livedata = self._connected_client().livedata()
        stamp = livedata_time(livedata.get("/sys/livedata/time"))
        if not stamp or abs(self.wall_clock() - stamp) > self.max_age:
            log.debug("live data is missing its time or is too old (%s)", stamp)
            return NOT_LIVE

        def value(name):
            return to_float(livedata.get(f"/sys/livedata/{name}"))

        load = value("site_load_p")
        return {
            "ok": True,
            "ts": int(stamp),
            **power_now(value("pv_p"), value("net_p"), load),
            "home_below_zero": load is not None and load < NEGATIVE_HOME_KW,
        }

    def _connected_client(self) -> PVSClient:
        """The client for the current address (a new one when the address changes).

        Its ``before_login`` is ``_check_identity``: the client logs in by itself (when a
        session is about to expire, and again after a reply that looks like an expired one),
        so the serial check has to run inside every login, not on a timer of its own.
        """
        host = self.host_source()
        if not host:
            raise PVSError("no PVS address known yet")
        if self._client is None or self._client_host != host:
            client = self.client_factory(host, self.serial, timeout=LIVE_TIMEOUT)
            client.before_login = self._check_identity
            self._client, self._client_host = client, host
        return self._client

    def _check_identity(self, client: PVSClient) -> None:
        """Refuse to log in unless the device at the address reports the configured serial now.

        The serial is read without a login, so a device that took over the address learns
        nothing; ``PVSIdentityError`` stops the login before the password is sent.
        """
        info = client.public_info()
        if not serial_matches(info.get("/sys/info/serialnum"), self.serial):
            raise PVSIdentityError(f"the device at {client.host} is not the configured PVS")

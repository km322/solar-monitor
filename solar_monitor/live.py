"""The live numbers on Home: the PVS's power, which it updates about every 5 seconds.

They are read only while a page asks for them, and never stored. To be gentle with the PVS,
one answer is shared by every open page for ``LIVE_HOLD_SECONDS``, and after a failure the PVS
is left alone for ``LIVE_RETRY_SECONDS``.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable

from .api.home_view import power_now
from .pvs import PVSClient, PVSError, PVSNoData, livedata_time, to_float
from .store import NEGATIVE_HOME_KW

log = logging.getLogger("solar_monitor.live")

LIVE_MAX_AGE = 60
LIVE_TIMEOUT = 5.0
LIVE_HOLD_SECONDS = 4.0
LIVE_RETRY_SECONDS = 30.0
NOT_LIVE = {"ok": False}


class LiveFeed:
    """Reads the PVS's live power; safe to call from many threads at once.

    ``host_source`` gives the PVS's address now, or None while it is unknown. ``clock`` times how
    long an answer is kept, and ``wall_clock`` (unix seconds) how old the PVS's reading is.
    """

    def __init__(
        self,
        host_source: Callable[[], str | None],
        serial: str | None,
        clock: Callable[[], float] = time.monotonic,
        client_factory: Callable[..., PVSClient] = PVSClient,
        wall_clock: Callable[[], float] = time.time,
    ):
        self.host_source = host_source
        self.serial = serial
        self.clock = clock
        self.client_factory = client_factory
        self.wall_clock = wall_clock
        self._lock = threading.Lock()
        self._client: PVSClient | None = None
        self._client_host: str | None = None
        self._answer: dict = NOT_LIVE
        self._answer_until = -math.inf

    def read(self) -> dict:
        """The newest live reading, or ``{"ok": False}``. Never raises.

        ``ts`` is the PVS's reading time. Callers that arrive while another is asking the PVS wait
        for that answer. Failures are logged at debug level only: the logger reports real outages.
        """
        with self._lock:
            if self.clock() >= self._answer_until:
                try:
                    self._answer, hold = self._fetch(), LIVE_HOLD_SECONDS
                except Exception as exc:
                    log.debug("live reading failed: %s", exc, exc_info=not isinstance(exc, PVSError))
                    self._client = None
                    self._answer, hold = NOT_LIVE, LIVE_RETRY_SECONDS
                self._answer_until = self.clock() + hold
            return dict(self._answer)

    def _fetch(self) -> dict:
        """Ask the PVS. Home usage below zero is a sensor's mistake: it is passed on, and flagged."""
        livedata = self._connected_client().livedata()
        if not livedata:
            raise PVSNoData("the PVS has no live data")
        stamp = livedata_time(livedata.get("/sys/livedata/time"))
        if not stamp or abs(self.wall_clock() - stamp) > LIVE_MAX_AGE:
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
        """The client for the PVS's current address."""
        host = self.host_source()
        if not host:
            raise PVSError("no PVS address known yet")
        if self._client is None or self._client_host != host:
            self._client = self.client_factory(host, self.serial, timeout=LIVE_TIMEOUT)
            self._client_host = host
        return self._client

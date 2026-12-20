"""The 24/7 logger: polls the PVS every few minutes and stores readings.

Behavior (see docs/research-brief.md section 5):

* Polls are aligned to 45 seconds after each 5-minute mark, because panels and
  meters refresh on 5-minute boundaries.
* Before sending the password to an address, the PVS's no-login identity must
  report the configured serial.
* On failure it retries after 1, 2, then 5 minutes. After 30 minutes of failures
  outside the PVS's nightly reboot window it looks for the PVS again, in case
  its address changed: first at any address the ARP cache lists for
  ``PVS_MAC``, then by scanning the network. Either way the device must report
  the configured serial before it is used.
* Events are recorded for troubleshooting: the start of a run of failed polls
  (unreachable, wrong device, login failure, PVS error, unrecognized data or a
  local error), reconnection, reboot, firmware change, address change,
  unreadable device times and the start of a run of home usage readings below
  zero (``home_below_zero``: a current sensor reading backwards).
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from . import discover, store
from .config import Settings
from .pvs import (
    PASSWORD_LENGTH,
    PVSAuthError,
    PVSClient,
    PVSError,
    PVSHTTPError,
    PVSIdentityError,
    PVSNoData,
    _split_host,
    parse_msmt,
    serial_matches,
    to_float,
)

log = logging.getLogger("solar_monitor.logger")

POLL_OFFSET_SECONDS = 45
RETRY_DELAYS = (60, 120, 300)
REDISCOVER_AFTER_SECONDS = 30 * 60
REDISCOVER_EVERY_SECONDS = 30 * 60
REBOOT_WINDOW_UTC = ((6, 45), (7, 30))
MIN_POLL_GAP_SECONDS = 60
PRUNE_EVERY_SECONDS = 86400


def next_poll_time(now: float, interval: int) -> float:
    """Next aligned poll time strictly after ``now``."""
    base = now - POLL_OFFSET_SECONDS
    return (int(base // interval) + 1) * interval + POLL_OFFSET_SECONDS


def in_reboot_window(ts: float) -> bool:
    """True during the PVS's scheduled nightly reboot (about 07:00 UTC, 8-10 min)."""
    moment = datetime.fromtimestamp(ts, UTC)
    minutes = moment.hour * 60 + moment.minute
    (h0, m0), (h1, m1) = REBOOT_WINDOW_UTC
    return h0 * 60 + m0 <= minutes <= h1 * 60 + m1


def _failure_kind(exc: Exception) -> str:
    """The event recorded when a run of failed polls starts.

    ``unrecognized_data`` means the PVS answered without live data or meter
    readings, ``pvs_error`` that it answered with an error (such as a stuck data
    service), and ``local_error`` a problem on this computer (such as a full disk).
    """
    if isinstance(exc, PVSIdentityError):
        return "wrong_device"
    if isinstance(exc, PVSAuthError):
        return "login_failed"
    if isinstance(exc, PVSNoData):
        return "unrecognized_data"
    if isinstance(exc, PVSHTTPError):
        return "pvs_error"
    if isinstance(exc, PVSError):
        return "unreachable"
    return "local_error"


class Logger:
    """Polls one PVS and records readings into SQLite.

    The database connection is opened lazily on the thread that polls, because
    SQLite connections cannot be shared across threads. A configured serial
    shorter than the 5-character password, an invalid configured address or an
    invalid ``PVS_MAC`` is refused with ``ValueError``.
    """

    def __init__(
        self,
        settings: Settings,
        db_path: Path,
        *,
        clock: Callable[[], float] = time.time,
        find_pvs: Callable = discover.find_pvs,
        client_factory: Callable[..., PVSClient] = PVSClient,
        arp_table: Callable[..., dict[str, str]] = discover.arp_table,
        probe: Callable = discover.probe,
    ):
        if settings.serial and len(settings.serial.strip()) < PASSWORD_LENGTH:
            raise ValueError("PVS_SERIAL must be the full PVS serial or at least its last 5 characters")
        try:
            self.mac = discover.normalize_mac(settings.mac) if settings.mac else None
        except ValueError as exc:
            raise ValueError(f"PVS_MAC: {exc}") from None
        if settings.host:
            _split_host(settings.host)
        self.settings = settings
        self.db_path = db_path
        self._conn: sqlite3.Connection | None = None
        self.clock = clock
        self.find_pvs = find_pvs
        self.client_factory = client_factory
        self.arp_table = arp_table
        self.probe = probe
        self.host: str | None = settings.host
        self.client: PVSClient | None = None
        self._client_address: str | None = None
        self.last_poll: float | None = None
        self.failures = 0
        self.failing_since: float | None = None
        self.device_times_unreadable = False
        self.last_rediscover = 0.0
        self.last_prune = 0.0
        self.stop_event = threading.Event()

    @property
    def conn(self) -> sqlite3.Connection:
        """The logger's database connection, opened on first use."""
        self.open()
        return self._conn

    def open(self) -> None:
        """Open the database on the calling thread and restore the last known PVS address.

        A rediscovered address is reused only while ``PVS_HOST`` still names the
        same host; editing the configured host always takes effect.
        """
        if self._conn is None:
            self._conn = store.connect(self.db_path)
            configured = self.settings.host or ""
            if store.get_meta(self._conn, "configured_host") == configured:
                self.host = store.get_meta(self._conn, "host") or self.settings.host
            else:
                store.set_meta(self._conn, "configured_host", configured)
                store.set_meta(self._conn, "host", self.settings.host)
                self._conn.commit()
                self.host = self.settings.host

    def poll_once(self) -> bool:
        """Run one poll. Returns True if readings were stored."""
        self.open()
        ts = int(self.clock())
        self.last_poll = ts
        try:
            readings = self._connected_client(ts).read_all()
        except PVSError as exc:
            self._on_failure(ts, exc)
            return False
        if not (readings["livedata"] or readings["meters"]):
            self._on_failure(ts, PVSNoData("the PVS returned no live data or meter readings"), readings)
            return False
        counts = store.record_poll(self.conn, ts, self.host, readings)
        self._record_gateway_changes(ts, readings["gateway"])
        self._remember_host()
        self._check_device_times(ts, readings)
        self._check_home_usage(ts)
        self.conn.commit()
        self._on_success(ts)
        log.info(
            "poll ok: %s new panel readings, %s new meter readings (%s)",
            counts["panels"],
            counts["meters"],
            self.host,
        )
        return True

    def _connected_client(self, ts: int) -> PVSClient:
        """Return a client for the PVS, verifying its identity before any login.

        The no-login serial is checked on every poll (each poll may log in again,
        since sessions last about 5 minutes), so the password is only ever sent
        to the configured PVS even if another device takes over its address.
        """
        if not self.host:
            if self._may_rediscover(ts):
                self._rediscover(ts, reason="no PVS address known")
            if not self.host:
                raise PVSError("no PVS found on this network")
        if self.client is None or self._client_address != self.host:
            self.client = self.client_factory(self.host, self.settings.serial)
            self._client_address = self.host
        info = self.client.public_info()
        if not serial_matches(info.get("/sys/info/serialnum"), self.settings.serial):
            self.client = None
            raise PVSIdentityError(
                f"the device at {self.host} is not the configured PVS; not sending the password"
            )
        return self.client

    def _may_rediscover(self, ts: int) -> bool:
        return self.last_rediscover == 0 or ts - self.last_rediscover >= REDISCOVER_EVERY_SECONDS

    def _on_success(self, ts: int) -> None:
        if self.failing_since is not None:
            minutes = (ts - self.failing_since) / 60
            store.add_event(self.conn, ts, "reconnected", f"after {minutes:.0f} min")
            self.conn.commit()
        self.failures = 0
        self.failing_since = None

    def _on_failure(self, ts: int, exc: Exception, readings: dict | None = None) -> None:
        """Record a failed poll, rolling back the writes not yet committed.

        ``store.record_poll`` commits a poll's readings itself, so a failure after it undoes only the
        later meta and event writes. ``readings`` the PVS did send are kept with it (raw replies,
        firmware and uptime), so the data can be re-processed and firmware changes are noticed.
        """
        if self._conn is not None:
            self._conn.rollback()
        self.failures += 1
        self.client = None
        store.record_poll(self.conn, ts, self.host, readings, error=f"{type(exc).__name__}: {exc}")
        if readings:
            self._record_gateway_changes(ts, readings["gateway"])
        if self.failing_since is None:
            self.failing_since = ts
            store.add_event(self.conn, ts, _failure_kind(exc), str(exc))
        self.conn.commit()
        log.warning("poll failed (%s in a row): %s", self.failures, exc)
        self._maybe_rediscover(ts, exc)

    def _maybe_rediscover(self, ts: int, exc: Exception) -> None:
        """Look for the PVS if it may have moved: another device answers, or 30 minutes of silence.

        Login failures never trigger a search (the address is right), and searches are
        rate-limited and skipped during the nightly reboot window.
        """
        if isinstance(exc, PVSAuthError) or not self.host or not self._may_rediscover(ts):
            return
        if isinstance(exc, PVSIdentityError):
            self._rediscover(ts, reason="another device is at the PVS address")
        elif ts - self.failing_since >= REDISCOVER_AFTER_SECONDS and not in_reboot_window(ts):
            self._rediscover(ts, reason="PVS unreachable for 30 minutes")

    def _rediscover(self, ts: int, reason: str) -> None:
        """Look for the PVS: at the address its MAC (``PVS_MAC``) now has, else by scanning."""
        self.last_rediscover = ts
        log.info("looking for the PVS (%s)", reason)
        found = self._find_by_mac() or self._scan()
        if found and found != self.host:
            store.add_event(self.conn, ts, "address_changed", f"{self.host} -> {found}")
            store.set_meta(self.conn, "host", found)
            self.conn.commit()
            log.info("PVS found at new address %s", found)
            self.host = found
            self.client = None

    def _find_by_mac(self) -> str | None:
        """A new address that ``PVS_MAC`` has in the (refreshed) ARP cache and that has the serial.

        The MAC only says where to look: the device must still pass the same no-login
        serial check as every poll, so a device copying the MAC learns nothing.
        """
        if not self.mac:
            return None
        current = _split_host(self.host)[0] if self.host else None
        addresses = sorted(a for a, mac in self.arp_table(refresh=True).items() if mac == self.mac)
        for address in addresses:
            if address != current:
                result = self.probe(address, self.settings.serial)
                if result and result[1]:
                    return address
                log.warning("PVS_MAC is at %s, but it did not answer as the configured PVS", address)
        if not addresses:
            log.warning("PVS_MAC is not on the network: the PVS has lost its Wi-Fi or network link")
        elif addresses == [current]:
            log.warning(
                "the PVS is on the network at %s but not answering; if this lasts, power-cycle it",
                current,
            )
        return None

    def _scan(self) -> str | None:
        """Scan the subnet for a PVS with the configured serial and return its address."""
        log.info("scanning the network for the PVS")
        try:
            results = self.find_pvs(self.settings.serial)
        except OSError as exc:
            log.warning("network scan failed: %s", exc)
            return None
        matches = [address for address, _, ok in results if ok]
        if matches:
            self._check_mac(matches[0])
            return matches[0]
        if results:
            log.warning(
                "network scan found a PVS at %s, but its serial does not match PVS_SERIAL; not using it",
                ", ".join(address for address, _, _ in results),
            )
        else:
            log.warning("network scan found no PVS: it is off the network or not answering")
        return None

    def _check_mac(self, address: str) -> None:
        """After a scan finds the PVS, say if ``PVS_MAC`` is missing or out of date."""
        mac = self.arp_table().get(_split_host(address)[0])
        if not mac or mac == self.mac:
            return
        if self.mac:
            log.warning(
                "the PVS at %s has MAC address %s, not PVS_MAC %s (did it switch between Wi-Fi and "
                "Ethernet?); update PVS_MAC in .env",
                address,
                mac,
                self.mac,
            )
        else:
            log.info("the PVS's MAC address is %s; set PVS_MAC in .env to find it faster", mac)

    def _record_gateway_changes(self, ts: int, gateway: dict[str, str]) -> None:
        """Record firmware changes and reboots (uptime going backwards) as events."""
        sw_rev = gateway.get("/sys/info/sw_rev")
        previous_rev = store.get_meta(self.conn, "sw_rev")
        if sw_rev and sw_rev != previous_rev:
            if previous_rev:
                store.add_event(self.conn, ts, "firmware_changed", f"{previous_rev} -> {sw_rev}")
            store.set_meta(self.conn, "sw_rev", sw_rev)
        uptime = to_float(gateway.get("/sys/info/uptime"))
        previous_uptime = to_float(store.get_meta(self.conn, "uptime"))
        if uptime is not None:
            if previous_uptime is not None and uptime < previous_uptime:
                store.add_event(self.conn, ts, "pvs_rebooted", f"uptime {uptime:.0f}s")
            store.set_meta(self.conn, "uptime", str(uptime))

    def _check_device_times(self, ts: int, readings: dict) -> None:
        """Warn when devices were returned but none had a readable ``msmtEps``.

        Their readings cannot be stored, which most likely means a firmware update
        changed the time format. An event is recorded once per run of such polls.
        """
        devices = readings["meters"] + readings["inverters"]
        unreadable = bool(devices) and all(parse_msmt(d.get("msmtEps")) is None for d in devices)
        if unreadable:
            example = devices[0].get("msmtEps")
            log.warning("no panel or meter reading has a readable time (for example %r)", example)
            if not self.device_times_unreadable:
                store.add_event(self.conn, ts, "unreadable_device_times", f"for example {example!r}")
        self.device_times_unreadable = unreadable

    def _check_home_usage(self, ts: int) -> None:
        """Warn once per episode when the stored home usage reads below zero.

        That is impossible, so a current sensor is reading backwards. The reading is stored
        as it came (it is shown and flagged, never corrected); only its first poll is logged
        and recorded as a ``home_below_zero`` event.
        """
        load = store.home_below_zero_started(self.conn, ts)
        if load is None:
            return
        log.warning(
            "home usage read below zero (%.2f kW); a current sensor is probably reading backwards", load
        )
        store.add_event(self.conn, ts, "home_below_zero", f"{load:.2f} kW")

    def _remember_host(self) -> None:
        """Store the address that worked, so a restart starts from it."""
        if self.host and store.get_meta(self.conn, "host") != self.host:
            store.set_meta(self.conn, "host", self.host)

    def next_delay(self, now: float) -> float:
        """Seconds until the next poll: aligned normally, sooner while retrying."""
        aligned = next_poll_time(now, self.settings.poll_seconds) - now
        if self.failures:
            retry = RETRY_DELAYS[min(self.failures, len(RETRY_DELAYS)) - 1]
            return min(retry, aligned) if retry < self.settings.poll_seconds else aligned
        return aligned

    def run(self) -> None:
        """Poll forever (until ``stop()``), pruning old raw data once a day.

        It polls right away at start, unless the next aligned slot is less than
        ``MIN_POLL_GAP_SECONDS`` away: then it waits for that slot, so a restart
        neither polls twice in a row nor skips the slot.
        """
        log.info(
            "logger started (PVS %s, every %ss)", self.host or "to be discovered", self.settings.poll_seconds
        )
        now = self.clock()
        if next_poll_time(now, self.settings.poll_seconds) - now >= MIN_POLL_GAP_SECONDS:
            self._safe_poll()
        try:
            while not self.stop_event.wait(self.next_delay(self.clock())):
                self._safe_poll()
                self._prune_if_due()
        finally:
            self.close()

    def _prune_if_due(self) -> None:
        """Drop old raw replies at most once every ``PRUNE_EVERY_SECONDS``; failures only log."""
        now = self.clock()
        if now - self.last_prune <= PRUNE_EVERY_SECONDS:
            return
        self.last_prune = now
        try:
            store.prune_raw(self.conn, int(now))
        except Exception:
            log.exception("could not prune old raw data; will try again tomorrow")

    def _safe_poll(self) -> None:
        """Poll, recording (not raising) unexpected errors so one bad poll cannot stop the logger."""
        try:
            self.poll_once()
        except Exception as exc:
            log.exception("unexpected error during poll; will retry")
            try:
                self._on_failure(int(self.clock()), exc)
            except Exception:
                log.exception("could not record the failed poll")
                self.failures += 1
                self.client = None

    def stop(self) -> None:
        self.stop_event.set()

    def close(self) -> None:
        """Close the database connection (call from the thread that polled)."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None

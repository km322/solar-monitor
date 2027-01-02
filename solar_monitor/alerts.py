"""Emails from a Gmail address to itself, about an outage and about a panel that stopped working.

An outage is ``OUTAGE_SECONDS`` without a reading. The PVS restarts every night, which is over long before
that. An outage that nobody could be told about while it lasted, because the computer or its internet
connection was off, gets its email afterwards.

A panel has stopped when it reported no power in the last ``STOPPED_HOURS`` hours of sun, the hours in which
at least half of the panels did. So nights, dark days and a computer that was off don't count.

Both are read from the database, not from the logger, so that a logger that hangs is noticed too. There is no
email to say that something works again.
"""

from __future__ import annotations

import json
import logging
import smtplib
import sqlite3
import ssl
import time
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from email.message import EmailMessage
from itertools import chain
from pathlib import Path
from zoneinfo import ZoneInfo

from . import roof, store, system
from .api.common import panel_numbers
from .api.panels_view import IDLE_KW

log = logging.getLogger("solar_monitor.alerts")

OUTAGE_SECONDS = 3600
CHECK_SECONDS = 600
SERVER = "smtp.gmail.com"
TIMEOUT_SECONDS = 30
TOLD_OUTAGES = "outage_emailed"
"""The ``meta`` key with the time up to which every outage has had its email."""
STOPPED_HOURS = 8
STOPPED_LOOKBACK_SECONDS = 7 * 86400
TOLD_PANELS = "stopped_panels_emailed"
"""The ``meta`` key with the serials of the stopped panels that have had their email."""


def send_email(login: tuple[str, str], subject: str, text: str) -> None:
    """Email the Gmail address in ``login`` from itself, or raise ``OSError`` or ``UnicodeError``."""
    message = EmailMessage()
    message["From"] = message["To"] = login[0]
    message["Subject"] = subject
    message.set_content(text)
    context = ssl.create_default_context()
    with smtplib.SMTP_SSL(
        SERVER, timeout=TIMEOUT_SECONDS, context=context, local_hostname="localhost"
    ) as server:
        server.login(*login)
        server.send_message(message)


def _why_not_sent(error: OSError | UnicodeError) -> str:
    """What to tell the person about a failed ``send_email``."""
    if isinstance(error, (smtplib.SMTPAuthenticationError, UnicodeError)):
        return (
            "Gmail refused the sign-in. Check the address, and that GMAIL_APP_PASSWORD in .env is an app "
            "password, not your normal one."
        )
    if isinstance(error, ssl.SSLCertVerificationError):
        return (
            "Python can't check Gmail's certificate on this computer. If it is a Mac, open the Python folder "
            "in Applications and run Install Certificates."
        )
    return f"Could not send it through Gmail. Check the internet connection. {system.log_name()} says more."


def _last_sun(panels: list[set[int]]) -> set[int]:
    """The last ``STOPPED_HOURS`` hours of sun, from the hours in which each panel made power, or none yet."""
    working = Counter(chain.from_iterable(panels))
    sunny = sorted(hour for hour, count in working.items() if count * 2 >= len(panels))
    return set(sunny[-STOPPED_HOURS:]) if len(sunny) >= STOPPED_HOURS else set()


class Alerts:
    """Emails about each outage and each stopped panel once, also when Solar Monitor restarts meanwhile."""

    def __init__(
        self,
        db_path: Path,
        login: tuple[str, str],
        tz: ZoneInfo,
        site_name: str,
        home_url: str = "",
        *,
        send: Callable[[tuple[str, str], str, str], None] = send_email,
        clock: Callable[[], float] = time.time,
    ):
        self.db_path = db_path
        self.login = login
        self.tz = tz
        self.site_name = site_name
        self.home_url = home_url
        self.send = send
        self.clock = clock
        self.told_outages: int | None = None
        self.told_panels: set[str] | None = None
        self.usable = int(clock())

    def test(self) -> str | None:
        """Send a test email now. Returns what went wrong, if anything."""
        try:
            self.send(self.login, f"{self.site_name}: test email", "Email alerts from Solar Monitor work.\n")
        except (OSError, UnicodeError) as error:
            log.warning("could not send the test email: %s", error)
            return _why_not_sent(error)
        return None

    def check(self) -> None:
        """Email about everything that has had no email yet. If that fails, the next check tries again."""
        now = int(self.clock())
        while outage := self._next_outage(now):
            if not self._sent(*self._outage_words(outage, now)):
                return
            self.told_outages = outage.end - 1
        while stopped := self._stopped_panels(now):
            if not self._sent(*self._panel_words(stopped)):
                return
            self.told_panels |= {sn for _, sn, _ in stopped}

    def _sent(self, subject: str, text: str) -> bool:
        try:
            self.send(self.login, f"{self.site_name}: {subject}", text)
        except (OSError, UnicodeError) as error:
            log.warning('could not send the email "%s"; will try again: %s', subject, error)
            return False
        log.info('sent the email "%s"', subject)
        return True

    def _next_outage(self, now: int) -> store.Outage | None:
        """The first outage that still needs an email. A database that can't be used is one too.

        It also saves ``told_outages``. An outage starts at least ``OUTAGE_SECONDS`` ago, so that is never
        later, even if the clock was ahead, and without an outage it is exactly then.
        """
        try:
            with closing(store.connect(self.db_path)) as conn, conn:
                told = self.told_outages
                if told is None:
                    told = store.get_meta(conn, TOLD_OUTAGES)
                latest = now - OUTAGE_SECONDS
                told = latest if told is None else min(int(told), latest)
                outage = store.next_outage(conn, told, now, OUTAGE_SECONDS)
                if outage is None:
                    told = latest
                store.set_meta(conn, TOLD_OUTAGES, str(told))
        except (OSError, sqlite3.Error) as error:
            log.warning("could not look for an outage: %s", error)
            if now - self.usable < OUTAGE_SECONDS or self.usable <= (self.told_outages or 0):
                return None
            return store.Outage(self.usable, now, f"the database can't be used ({error})")
        self.usable = now
        self.told_outages = told
        return outage

    def _stopped_panels(self, now: int) -> list[tuple[int, str, int | None]]:
        """The stopped panels that still need an email: the number, the serial and when it last made power.

        It also saves ``told_panels``. A panel stays in it until it has worked in each of the last hours of
        sun, so that one that comes and goes is not an email a day.
        """
        try:
            with closing(store.connect(self.db_path)) as conn, conn:
                told = self.told_panels
                if told is None:
                    told = set(json.loads(store.get_meta(conn, TOLD_PANELS) or "[]"))
                numbers = panel_numbers(conn, roof.numbers(roof.file_for(self.db_path)))
                hours = store.panel_hours(conn, now - STOPPED_LOOKBACK_SECONDS, IDLE_KW)
                sun = _last_sun([hours[sn] for sn in numbers])
                if not sun:
                    return []
                told = {sn for sn in told if sun - hours[sn]}
                store.set_meta(conn, TOLD_PANELS, json.dumps(sorted(told)))
                known = conn.execute("SELECT sn FROM panels WHERE first_seen <= ?", (min(sun) * 3600,))
                stopped = [
                    (numbers[sn], sn, store.last_power(conn, sn, IDLE_KW))
                    for (sn,) in known
                    if sn in numbers and sn not in told and sun.isdisjoint(hours[sn])
                ]
        except (OSError, sqlite3.Error) as error:
            log.warning("could not look for a stopped panel: %s", error)
            return []
        self.told_panels = told
        return sorted(stopped)

    def _panel_words(self, stopped: list[tuple[int, str, int | None]]) -> tuple[str, str]:
        """The subject and the text of the email about the ``stopped`` panels."""
        subject = ", ".join(f"panel {number}" for number, _, _ in stopped) + " stopped working"
        paragraphs = [
            f"Panel {number} (serial number {sn}) has reported no power "
            + (f"since {self._moment(last)}, " if last else "so far, ")
            + "while most other panels did."
            for number, sn, last in stopped
        ]
        if self.home_url:
            paragraphs.append(f"To see more, open {self.home_url} and press Panels.")
        return subject, "\n\n".join(paragraphs) + "\n"

    def _outage_words(self, outage: store.Outage, now: int) -> tuple[str, str]:
        """The subject and the text of the email about ``outage``, which goes on if it ends ``now``."""
        since = self._moment(outage.start)
        if outage.end == now:
            subject = f"no readings since {since}"
            text = f"Solar Monitor has had no reading from your solar system since {since}."
            silent = f"It could not record anything since then. {system.log_name()} says more."
        else:
            subject = f"no readings for {(outage.end - outage.start) / 3600:.0f} h"
            text = (
                f"Solar Monitor had no reading from your solar system from {since} "
                f"to {self._moment(outage.end)}."
            )
            silent = (
                "It recorded nothing for a long part of that: this computer was off or asleep, or Solar "
                "Monitor did not run or could not save."
            )
        paragraphs = [text, f"The last try failed: {outage.error}" if outage.error else silent]
        if self.home_url:
            paragraphs.append(f"To test the connection, open {self.home_url} and press Troubleshoot.")
        return subject, "\n\n".join(paragraphs) + "\n"

    def _moment(self, ts: int) -> str:
        when = datetime.fromtimestamp(ts, self.tz)
        return f"{when:%A, %B} {when.day} at {when.hour % 12 or 12}:{when:%M %p}"

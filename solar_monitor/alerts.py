"""Emails about outages, from a Gmail address to itself: one for each ``OUTAGE_SECONDS`` without a reading.

The PVS restarts every night, which is over long before that. An outage that nobody could be told about
while it lasted, because the computer or its internet connection was off, gets its email afterwards. There
is none to say that the readings are back.

Outages are read from the database, not from the logger, so that a logger that hangs is noticed too.
"""

from __future__ import annotations

import logging
import smtplib
import sqlite3
import ssl
import time
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

from . import store, system

log = logging.getLogger("solar_monitor.alerts")

OUTAGE_SECONDS = 3600
CHECK_SECONDS = 600
SERVER = "smtp.gmail.com"
TIMEOUT_SECONDS = 30
TOLD = "outage_emailed"
"""The ``meta`` key with the start of the newest outage that has had its email."""


def send_email(login: tuple[str, str], subject: str, text: str) -> None:
    """Send an email from the Gmail address in ``login`` to itself. ``OSError`` when that fails."""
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


def _why_not_sent(error: OSError) -> str:
    """What to tell the person about a failed ``send_email``."""
    if isinstance(error, smtplib.SMTPAuthenticationError):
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


class OutageAlerts:
    """Emails about each outage once, also when Solar Monitor restarts during it."""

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
        self.told: int | None = None
        self.readable = int(clock())

    def test(self) -> str | None:
        """Send a test email now. Returns what went wrong, if anything."""
        try:
            self.send(self.login, f"{self.site_name}: test email", "Email alerts from Solar Monitor work.\n")
        except OSError as error:
            log.warning("could not send the test email: %s", error)
            return _why_not_sent(error)
        return None

    def check(self) -> None:
        """Email about an outage that has had no email yet. If that fails, the next check tries again."""
        now = int(self.clock())
        outage = self._next_outage(now)
        if outage is None:
            return
        try:
            self.send(self.login, *self._words(outage, now))
        except OSError as error:
            log.warning("could not send the email about an outage; will try again: %s", error)
            return
        log.info("sent an email about the outage since %s", self._moment(outage.start))
        self._remember(outage.start)

    def _next_outage(self, now: int) -> store.Outage | None:
        """The first outage that still needs an email. A database that can't be read is one too.

        Without one, the last reading is less than ``OUTAGE_SECONDS`` old, so the next search starts there.
        """
        try:
            with closing(store.connect(self.db_path)) as conn:
                told = self.told if self.told is not None else store.get_meta(conn, TOLD)
                if told is None:
                    self._remember(now - OUTAGE_SECONDS)
                    return None
                outage = store.next_outage(conn, int(told), now, OUTAGE_SECONDS)
        except sqlite3.Error as error:
            log.warning("could not look for an outage: %s", error)
            if now - self.readable < OUTAGE_SECONDS or self.readable <= (self.told or 0):
                return None
            return store.Outage(self.readable, now, f"the database can't be used ({error})")
        self.readable = now
        if outage is None:
            self.told = max(int(told), now - 2 * OUTAGE_SECONDS)
        return outage

    def _remember(self, start: int) -> None:
        """Never email again about an outage up to ``start``, even if the database can't keep that."""
        self.told = start
        try:
            with closing(store.connect(self.db_path)) as conn, conn:
                store.set_meta(conn, TOLD, str(start))
        except sqlite3.Error as error:
            log.warning("could not note that an email was sent: %s", error)

    def _words(self, outage: store.Outage, now: int) -> tuple[str, str]:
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
            silent = "It recorded nothing then: this computer was off or asleep, or the app did not run."
        paragraphs = [text, f"The last try failed: {outage.error}" if outage.error else silent]
        if self.home_url:
            paragraphs.append(f"To test the connection, open {self.home_url} and press Troubleshoot.")
        return f"{self.site_name}: {subject}", "\n\n".join(paragraphs) + "\n"

    def _moment(self, ts: int) -> str:
        when = datetime.fromtimestamp(ts, self.tz)
        return f"{when:%A, %B} {when.day} at {when.hour % 12 or 12}:{when:%M %p}"

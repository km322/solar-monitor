"""The Settings screen: what anyone in the home may see and change in ``.env``.

A request can only read and change the ``EDITABLE`` variables. The page learns no more about the ``SECRET``
ones than whether they are set, and only someone at the computer can change them. The PVS's serial number is
one of them, because it ends with the PVS's password.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path

from .alerts import Alerts
from .auth import write_private
from .bill import read_bill
from .config import (
    BILLING_FIELDS,
    SEED_FIELDS,
    SEED_REQUIRED,
    SETTINGS_ERRORS,
    SIGN_INS,
    email_address,
    parse_env_file,
    update_env_file,
)
from .discover import normalize_mac
from .pvs import split_host

log = logging.getLogger("solar_monitor.settings_page")

EDITABLE: dict[str, Callable[[str], object]] = {
    "PVS_HOST": split_host,
    "PVS_MAC": normalize_mac,
    "SOLAR_SITE_NAME": str,
    "GMAIL_ADDRESS": email_address,
    **{variable: convert for variable, (_, convert) in {**BILLING_FIELDS, **SEED_FIELDS}.items()},
}
"""Each variable with what raises a ValueError for a value that can't be right."""
SECRET = ("PVS_SERIAL", "PGE_ACCOUNT", *SIGN_INS)
MAX_LENGTH = 100
TEST_PAUSE_SECONDS = 60


class Refused(ValueError):
    """Why nothing was saved, with what is wrong with each variable in ``problems``."""

    def __init__(self, reason: str, problems: dict[str, str] | None = None):
        super().__init__(reason)
        self.problems = problems or {}


def _same(variable: str, current: str, value: str) -> bool:
    """Whether ``current`` is another spelling of ``value``, a valid one."""
    try:
        return EDITABLE[variable](current) == EDITABLE[variable](value)
    except ValueError:
        return False


class SettingsPage:
    """Reads and changes ``.env``. ``stop_app`` stops the app, which then starts again if ``restarting``.

    ``busy`` says whether an update is not done yet, which a restart would disturb. ``check_start`` raises one
    of ``SETTINGS_ERRORS`` if the app could not start with ``.env`` as it is.
    """

    def __init__(
        self,
        path: Path,
        editable: bool,
        alerts: Alerts | None,
        busy: Callable[[], bool],
        check_start: Callable[[], None],
    ):
        self.path = path
        self.editable = editable
        self.alerts = alerts
        self.busy = busy
        self.check_start = check_start
        self.next_test = 0.0
        self.started = time.time()
        self.stop_app: Callable[[], None] = lambda: None
        self.restarting = False

    def read(self) -> dict:
        """What the page shows. ``started`` tells it when the app has restarted."""
        values = {**parse_env_file(self.path), **os.environ}
        return {
            "editable": self.editable,
            "started": self.started,
            "alerts": self.alerts is not None,
            "values": {variable: values.get(variable, "") for variable in EDITABLE},
            "secrets": {variable: bool(values.get(variable)) for variable in SECRET},
        }

    def from_bill(self, body: bytes) -> dict[str, str]:
        """The settings in the PG&E bill ``body``, a PDF, for the page to fill in. Nothing is saved or kept.

        A value that ``.env`` has in another spelling keeps that one, so that it doesn't count as a change.
        """
        self._require_editable()
        try:
            found = read_bill(body)
        except ValueError as error:
            raise Refused(str(error)) from None
        current = self.read()["values"]
        return {
            variable: current[variable] if _same(variable, current[variable], value) else value
            for variable, value in found.items()
        }

    def save(self, body: bytes) -> None:
        """Change the variables in the JSON object ``body``, all of them or none. ``Refused`` says why not."""
        self._require_editable()
        if self.busy():
            raise Refused("An update is not quite done. Save again in a few minutes.")
        try:
            changes = json.loads(body)
        except (ValueError, RecursionError):
            changes = None
        if not isinstance(changes, dict) or not changes.keys() <= EDITABLE.keys():
            raise Refused("These settings can't be changed here.")
        if not all(isinstance(value, str) for value in changes.values()):
            raise Refused("Every setting has to be text.")
        changes = {variable: " ".join(value.split()) for variable, value in changes.items()}
        if problems := self._problems(changes):
            raise Refused("Nothing was saved yet. Look at the marked fields.", problems)
        self._write(changes)

    def _require_editable(self) -> None:
        if not self.editable:
            raise Refused("These settings can't be changed here.")

    def _write(self, changes: dict[str, str]) -> None:
        """Change ``.env``, or leave it as it was if the app could not start with it.

        That also finds a mistake somebody made in the file by hand, while the app still runs.
        """
        before = self.path.read_bytes() if self.path.exists() else b""
        written = False
        try:
            if changes:
                update_env_file(self.path, changes)
                written = True
            self.check_start()
        except SETTINGS_ERRORS as error:
            if written:
                write_private(self.path.resolve(), before)
            raise Refused(f"Nothing was saved: {error}.") from None
        log.info("changed in .env from the dashboard: %s", ", ".join(changes) or "nothing")

    def _problems(self, changes: dict[str, str]) -> dict[str, str]:
        """What is wrong with the new values, by variable. An empty value is always fine by itself."""
        problems = {}
        for variable, value in changes.items():
            try:
                if variable in os.environ:
                    raise ValueError("an environment variable sets this, so .env can't change it")
                if len(value) > MAX_LENGTH:
                    raise ValueError(f"expected at most {MAX_LENGTH} characters")
                if value:
                    EDITABLE[variable](value)
            except ValueError as error:
                message = str(error)
                problems[variable] = message[:1].upper() + message[1:]
        if changes.keys() & SEED_FIELDS.keys():
            values = {**parse_env_file(self.path), **changes}
            if any(values.get(variable) for variable in SEED_FIELDS):
                needed = "Needed with the other year-to-date numbers"
                problems.update({v: needed for v in SEED_REQUIRED if not values.get(v) and v not in problems})
        return problems

    def test_email(self) -> dict:
        """Send a test email, at most one a minute. ``problem`` says what went wrong."""
        if self.alerts is None:
            return {"problem": "Email alerts are off."}
        now = time.monotonic()
        if now < self.next_test:
            return {"problem": "Wait a minute before the next test email."}
        self.next_test = now + TEST_PAUSE_SECONDS
        return {"problem": self.alerts.test()}

    def restart(self) -> None:
        """Start the app again with the new settings."""
        self.restarting = True
        self.stop_app()

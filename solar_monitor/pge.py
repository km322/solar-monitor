"""Sign in to PG&E and download its hourly meter data, for the optional "Check against PG&E".

PG&E's meter is the one on the bill, so its hourly readings are what the PVS's own grid
readings are checked against (``api.pge_view``). PG&E has no public API for this; the
``opower`` package (the one Home Assistant uses) signs in the way pge.com does and reads
the hourly data PG&E shows on its website.

``opower`` and ``aiohttp`` are third-party packages, so they are imported only inside
``OpowerClient``: without them the app runs as before and the check reports how to
install them (``opower_problem``). PG&E asks for a one-time code by email or text on the
first sign-in (then about every 6 months); a client never chooses where PG&E sends it,
``pge_sync`` asks the person.

Clients raise only this module's exceptions:

* ``NeedsCode``: PG&E wants a one-time sign-in code; ``options`` says where it can send it.
* ``LoginRejected``: a wrong username or password, or a wrong or expired code.
* ``PgeUnavailable``: network trouble, PG&E site errors or replies that cannot be read
  (worth trying again later), or, with ``retryable`` False, a setup problem to fix first,
  such as a Python that can't check website certificates (``CERTIFICATE_HINT``).

Their messages end up in the log and in the dashboard, so they never carry more of an
address than its host name (PG&E's sign-in redirect has a session token in its query
string) nor a page body. For the same reason ``opower``'s own log lines, which name full
account numbers and can include PG&E's raw replies, are limited to errors.

``DemoClient`` stands in for PG&E in ``--demo`` mode, with no network at all: it makes up
PG&E's hours from the demo database, including an afternoon of EV charging that the PVS
counted as going out, which is what a backwards current sensor looks like.
"""

from __future__ import annotations

import logging
import random
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import billing
from .api.pge_view import pvs_hours
from .energy import local_date

log = logging.getLogger("solar_monitor.pge")

UTILITY = "pge"
PGE_TIMEZONE = ZoneInfo("America/Los_Angeles")
REQUEST_TIMEOUT_SECONDS = 60
HOUR_SECONDS = 3600
REASON_LENGTH = 120
REJECTION_PREFIXES = ("Login failed:", "Invalid MFA code:")
URL_PATTERN = re.compile(r"""https?://([^/\s'"?#)]+)[^\s'")]*""")
INSTALL_HINT = (
    "The PG&E check needs the opower package, which is not installed. On the Mac that runs the "
    "dashboard, run python3 -m pip install opower in Terminal, then restart the service."
)
CERTIFICATE_HINT = (
    "Python on this Mac can't check PG&E's security certificate, so it won't connect. In Finder, open "
    "Applications, then the Python folder (for example Python 3.14), and double-click Install "
    "Certificates.command (once). Then restart the service."
)
SSL_CERTIFICATE_ERROR = ("ssl", "SSLCertVerificationError")

DEMO_OPTIONS = {"Email": "d***@example.com", "Phone": "(***) ***-0123"}
DEMO_CODE = "123456"
DEMO_ACCOUNT = "account ending 4321"
DEMO_LAG_SECONDS = 36 * 3600
DEMO_NOISE = 0.03
DEMO_CHARGER_KWH = 7.0
DEMO_CHARGER_HOURS = 3
DEMO_AFTERNOON = range(12, 18)


class NeedsCode(Exception):
    """PG&E wants a one-time sign-in code. ``options`` maps an option id to where the code goes (masked).

    ``options`` is empty when PG&E has already sent the code without offering a choice.
    """

    def __init__(self, options: dict[str, str]):
        super().__init__("PG&E wants a sign-in code")
        self.options = options


class LoginRejected(Exception):
    """PG&E refused the username and password, or the sign-in code."""


class PgeUnavailable(Exception):
    """PG&E could not be used this time. ``retryable`` is False for a setup problem to fix first."""

    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class UtilityHour:
    """One local clock hour of PG&E's meter data (kWh; ``net_kwh`` = import - export, negative = sent out).

    ``imported_kwh``, ``exported_kwh`` and ``cost`` (PG&E's own price for the hour) are None
    when PG&E does not publish them.
    """

    start: int
    end: int
    net_kwh: float | None
    imported_kwh: float | None = None
    exported_kwh: float | None = None
    cost: float | None = None


def opower_problem() -> str | None:
    """What stops the real PG&E check from working (``opower`` missing or broken), or None.

    Any error while importing counts, not only ``ImportError``: a dependency of opower can
    fail to load in other ways.
    """
    try:
        import aiohttp  # noqa: F401
        import opower  # noqa: F401
    except Exception:
        return INSTALL_HINT
    return None


def mask_account(account_id: str) -> str:
    """How an account number is shown: only its last 4 characters."""
    return f"account ending {account_id[-4:]}"


def _account_key(text: str) -> str:
    """An account number as letters and digits only, so ``1234-5678 9`` matches ``123456789``."""
    return re.sub(r"[^0-9a-z]", "", text.lower())


def pick_account(accounts: list, wanted: str | None):
    """The electric account to check: the one ``PGE_ACCOUNT`` names (all of it or its last digits).

    Without ``PGE_ACCOUNT`` it is the only one, or the first one with a warning when the login
    has several. Raises ``PgeUnavailable`` (not retryable) when none fits.
    """
    if not accounts:
        raise PgeUnavailable("PG&E shows no electric account for this pge.com login.", retryable=False)
    labels = ", ".join(mask_account(account.utility_account_id) for account in accounts)
    key = _account_key(wanted or "")
    if key:
        exact = [a for a in accounts if _account_key(a.utility_account_id) == key]
        found = exact or [a for a in accounts if _account_key(a.utility_account_id).endswith(key)]
        if len(found) == 1:
            return found[0]
        problem = "no electric account matches" if not found else "more than one electric account matches"
        raise PgeUnavailable(
            f"On PG&E, {problem} PGE_ACCOUNT in .env (this login has {labels}). "
            "Fix PGE_ACCOUNT, then restart the service.",
            retryable=False,
        )
    if len(accounts) > 1:
        log.warning(
            "PG&E: this login has %d electric accounts (%s); checking %s. "
            "Set PGE_ACCOUNT in .env to check another one.",
            len(accounts),
            labels,
            mask_account(accounts[0].utility_account_id),
        )
    return accounts[0]


def _total(values: Iterable[float | None]) -> float | None:
    """The sum, or None when any part is unknown (a partial sum would look like a real one)."""
    values = list(values)
    if any(value is None for value in values):
        return None
    return sum(values)


def _aware(moment: datetime) -> datetime:
    """A read's time with its zone; opower gives zone-aware times, a bare one is PG&E's local time."""
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=PGE_TIMEZONE)


def aggregate_reads(reads: Iterable[Any]) -> list[UtilityHour]:
    """opower ``CostRead``s added up into clock hours, oldest first.

    Each read goes to the hour its start falls in, in the read's own local time, so
    15-minute reads or odd intervals still add up to hours. An hour whose reads cover less
    than the whole hour is left out: PG&E is still publishing it, and the next pull fills it.
    """
    groups: dict[int, list[Any]] = {}
    for read in reads:
        start = _aware(read.start_time)
        hour = int(start.replace(minute=0, second=0, microsecond=0).timestamp())
        groups.setdefault(hour, []).append(read)
    hours = []
    for start, group in sorted(groups.items()):
        covered = sum((_aware(r.end_time) - _aware(r.start_time)).total_seconds() for r in group)
        if covered < HOUR_SECONDS:
            log.debug("PG&E: skipping the hour at %s, only %d s of it are published", start, covered)
            continue
        hours.append(
            UtilityHour(
                start=start,
                end=start + HOUR_SECONDS,
                net_kwh=_total(r.consumption for r in group),
                imported_kwh=_total(r.imported for r in group),
                exported_kwh=_total(r.exported for r in group),
                cost=_total(r.provided_cost for r in group),
            )
        )
    return hours


def _chain(error: BaseException | str) -> Iterator[BaseException]:
    """``error`` and the errors behind it: their causes and the errors they wrap.

    opower wraps aiohttp's errors in its own (``CannotConnect(err) from err``), and aiohttp
    wraps the ``ssl`` module's the same way, so the error that says what went wrong can be a
    few levels down.
    """
    pending, seen = [error], set()
    while pending:
        item = pending.pop()
        if not isinstance(item, BaseException) or id(item) in seen:
            continue
        seen.add(id(item))
        yield item
        pending.extend([item.__cause__, *item.args])


def _http_answer(error: BaseException | str, http_error: type | None) -> BaseException | None:
    """The ``http_error`` (aiohttp's error answer) behind ``error``: opower wraps it in its own errors."""
    if http_error is None:
        return None
    return next((item for item in _chain(error) if isinstance(item, http_error)), None)


def _certificate_failure(error: BaseException, certificate_error: type) -> bool:
    """Whether ``error`` comes from this Python failing to verify a website's certificate.

    aiohttp raises ``certificate_error`` (its ``ClientConnectorCertificateError``) for that.
    The ``ssl`` module's own error counts too, in case aiohttp ever wraps it differently; it
    is recognized by name because the dashboard's code may not import network modules such
    as ``ssl`` (``tests/test_web.py`` checks).
    """
    return any(
        isinstance(item, certificate_error)
        or any((kind.__module__, kind.__name__) == SSL_CERTIFICATE_ERROR for kind in type(item).__mro__)
        for item in _chain(error)
    )


def _reason(error: BaseException | str, http_error: type | None = None) -> str:
    """A short, one-line reason for an error message: no page body, no address beyond its host name.

    An error answer from a web server (``http_error``, wherever opower wrapped it) becomes
    "<host> answered with error <status>"; its own text would repeat the whole address.
    One without an error status, such as a page where JSON was expected, becomes
    "an unexpected reply from <host>". Any other error gives its first line, with addresses
    cut to their host names: an opower ``ApiException`` has its message there and the
    address and PG&E's reply on the lines after it.
    """
    answer = _http_answer(error, http_error)
    if answer is not None:
        url = getattr(getattr(answer, "request_info", None), "real_url", None)
        host = getattr(url, "host", None) or "PG&E's website"
        status = getattr(answer, "status", None)
        if isinstance(status, int) and status >= 400:
            text = f"{host} answered with error {status}"
        else:
            text = f"an unexpected reply from {host}"
    else:
        text = str(error).strip().splitlines()[0] if str(error).strip() else ""
        text = URL_PATTERN.sub(r"\1", text)
    if not text and isinstance(error, BaseException):
        text = "no answer in time" if isinstance(error, TimeoutError) else type(error).__name__
    return text if len(text) <= REASON_LENGTH else text[: REASON_LENGTH - 3] + "..."


def _turned_down(error: BaseException, http_error: type) -> bool:
    """Whether opower's ``InvalidAuth`` is PG&E's own answer to the password or the code.

    When PG&E turns either down, opower's message starts with one of ``REJECTION_PREFIXES``.
    opower also raises ``InvalidAuth`` when pge.com fails after taking the password: an
    HTTP 401 or 403 while loading a page, or a token missing from a page. That is PG&E's
    trouble, worth trying again, and no reason to say the password is wrong.
    """
    return str(error).startswith(REJECTION_PREFIXES) and _http_answer(error, http_error) is None


def _option_labels(options: dict | None) -> dict[str, str]:
    """PG&E's places to send a code, as shown on the buttons: labels without stray spaces.

    PG&E's labels can come with spaces around them (`` (***)***-0721``). The ids go back to
    PG&E as they came; a label that is only spaces shows its id ("Phone") instead.
    """
    return {str(key): str(label).strip() or str(key) for key, label in (options or {}).items()}


def _modules():
    """``(aiohttp, opower, ApiException)``, or ``PgeUnavailable`` naming the install command."""
    try:
        import aiohttp
        import opower
        from opower.exceptions import ApiException
    except Exception as exc:
        raise PgeUnavailable(INSTALL_HINT, retryable=False) from exc
    return aiohttp, opower, ApiException


class OpowerClient:
    """One sign-in to pge.com through ``opower``. It owns one aiohttp session: ``close`` it when done.

    The password is kept only in this object and handed to ``opower``; it is never logged
    (``repr`` leaves it out).
    """

    def __init__(self, username: str, password: str, account: str | None = None):
        self._username = username
        self._password = password
        self._wanted = account
        self._session = None
        self._opower = None
        self._handler = None
        self._account = None
        self.account_label: str | None = None
        logging.getLogger("opower").setLevel(logging.ERROR)

    def __repr__(self) -> str:
        return f"OpowerClient(account_label={self.account_label!r})"

    def _get_session(self):
        aiohttp, opower, _ = _modules()
        if self._session is None:
            self._session = aiohttp.ClientSession(
                cookie_jar=opower.create_cookie_jar(),
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS),
            )
        return self._session

    async def _guarded(self, call: Callable[[], Awaitable]):
        """Await ``call()``, turning opower's and aiohttp's errors into this module's exceptions.

        A certificate that can't be checked is a setup problem on this Mac, not PG&E being
        down, so it is not retryable and says how to fix it, whatever opower wrapped it in.
        A python.org Python for macOS has no list of certificate authorities to trust until
        its "Install Certificates.command" is run; until then every secure connection fails.
        """
        aiohttp, opower, api_exception = _modules()
        http_error = aiohttp.ClientResponseError
        try:
            return await call()
        except Exception as exc:
            if _certificate_failure(exc, aiohttp.ClientConnectorCertificateError):
                raise PgeUnavailable(CERTIFICATE_HINT, retryable=False) from exc
            if isinstance(exc, opower.InvalidAuth):
                if _turned_down(exc, http_error):
                    raise LoginRejected(_reason(exc)) from exc
                raise PgeUnavailable(_reason(exc, http_error)) from exc
            if isinstance(exc, (api_exception, opower.CannotConnect, aiohttp.ClientError, TimeoutError)):
                raise PgeUnavailable(_reason(exc, http_error)) from exc
            if isinstance(exc, (KeyError, TypeError, ValueError)):
                raise PgeUnavailable(f"an unexpected reply from PG&E ({type(exc).__name__})") from exc
            raise

    async def login(self, login_data: dict | None) -> None:
        """Sign in; ``login_data`` from an earlier ``submit_code`` skips the one-time code."""
        _, opower, _ = _modules()
        session = self._get_session()
        self._handler = self._opower = self._account = None
        client = opower.Opower(session, UTILITY, self._username, self._password, None, login_data)
        try:
            await self._guarded(client.async_login)
        except opower.MfaChallenge as challenge:
            self._handler = challenge.handler
            options = await self._guarded(self._handler.async_get_mfa_options)
            raise NeedsCode(_option_labels(options)) from None
        self._opower = client

    async def choose(self, option_id: str) -> None:
        """Ask PG&E to send the code to one of the ``NeedsCode`` options."""
        if self._handler is None:
            raise PgeUnavailable("PG&E is not waiting for a sign-in code", retryable=False)
        handler = self._handler
        await self._guarded(lambda: handler.async_select_mfa_option(option_id))

    async def submit_code(self, code: str) -> dict:
        """Give PG&E the code. Returns the login data to save; then ``login`` again with it."""
        if self._handler is None:
            raise PgeUnavailable("PG&E is not waiting for a sign-in code", retryable=False)
        handler = self._handler
        login_data = await self._guarded(lambda: handler.async_submit_mfa_code(code))
        self._handler = None
        return dict(login_data or {})

    async def _electric_account(self):
        _, opower, _ = _modules()
        if self._account is None:
            accounts = await self._guarded(self._opower.async_get_accounts)
            electric = [account for account in accounts if account.meter_type == opower.MeterType.ELEC]
            self._account = pick_account(electric, self._wanted)
            self.account_label = mask_account(self._account.utility_account_id)
        return self._account

    async def hours(self, start: datetime, end: datetime) -> list[UtilityHour]:
        """The electric account's hourly meter data from ``start``'s day to ``end``'s day."""
        _, opower, _ = _modules()
        if self._opower is None:
            raise PgeUnavailable("not signed in to PG&E", retryable=False)
        account = await self._electric_account()
        coarse = {opower.ReadResolution.DAY: "daily", opower.ReadResolution.BILLING: "monthly"}
        if account.read_resolution in coarse:
            raise PgeUnavailable(
                f"PG&E has only {coarse[account.read_resolution]} readings for {self.account_label}, "
                "not hourly ones, so there is nothing to check each hour against.",
                retryable=False,
            )
        client = self._opower
        reads = await self._guarded(
            lambda: client.async_get_cost_reads(account, opower.AggregateType.HOUR, start, end)
        )
        return aggregate_reads(reads)

    async def close(self) -> None:
        session, self._session = self._session, None
        self._handler = self._opower = None
        if session is not None:
            await session.close()


def _exporting_run(starts: list[int], hours: dict[int, dict]) -> list[int]:
    """The first 2 or 3 hours in a row (of ``starts``) that each sent out at least 1 kWh, or []."""
    run: list[int] = []
    for start in starts:
        exporting = hours[start]["net"] <= -1.0
        if exporting and run and start == run[-1] + HOUR_SECONDS:
            run.append(start)
        elif len(run) >= 2:
            break
        else:
            run = [start] if exporting else []
        if len(run) == DEMO_CHARGER_HOURS:
            break
    return run if len(run) >= 2 else []


class DemoClient:
    """A pretend PG&E for ``--demo``: a one-time code (``DEMO_CODE``) and hours made from the demo database.

    PG&E's hours follow the PVS's own with a little noise and lag ``DEMO_LAG_SECONDS``
    behind, like the real data, priced like the demo's own money estimates (E-TOU-C, NEM 2.0).
    On the newest afternoon that exported, an EV charger adds ``DEMO_CHARGER_KWH`` an hour that
    PG&E sees coming in while the PVS does not, so those hours show up as "reversed".
    """

    def __init__(self, db_path: Path, tz: ZoneInfo, clock: Callable[[], float] = time.time):
        self.db_path = Path(db_path)
        self.tz = tz
        self.clock = clock
        self.account_label: str | None = None
        self._waiting = False

    async def login(self, login_data: dict | None) -> None:
        if not (login_data or {}).get("demo"):
            self._waiting = True
            raise NeedsCode(dict(DEMO_OPTIONS))
        self._waiting = False

    async def choose(self, option_id: str) -> None:
        if not self._waiting or option_id not in DEMO_OPTIONS:
            raise PgeUnavailable("the practice PG&E is not waiting for that choice", retryable=False)

    async def submit_code(self, code: str) -> dict:
        if not self._waiting:
            raise PgeUnavailable("the practice PG&E is not waiting for a code", retryable=False)
        if code != DEMO_CODE:
            raise LoginRejected("That code didn't work. In the demo, the code is 123456.")
        self._waiting = False
        return {"demo": True}

    async def hours(self, start: datetime, end: datetime) -> list[UtilityHour]:
        first, last = start.timestamp(), min(end.timestamp(), self.clock() - DEMO_LAG_SECONDS)
        if last <= first:
            return []
        conn = sqlite3.connect(f"{self.db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
        try:
            pvs = pvs_hours(conn, self.tz, local_date(first, self.tz), local_date(last, self.tz))
        finally:
            conn.close()
        hours = {s: hour for s, hour in pvs.items() if s >= first and s + HOUR_SECONDS <= last}
        charger = self._charger_hours(hours)
        tariff = billing.Tariff(billing.Household())
        self.account_label = DEMO_ACCOUNT
        return [self._pge_hour(s, hour, s in charger, tariff) for s, hour in sorted(hours.items())]

    def _charger_hours(self, hours: dict[int, dict]) -> set[int]:
        """2 or 3 hours in a row on the newest afternoon that sent power out (else its 2-5 PM)."""
        afternoons: dict[object, list[int]] = {}
        for start, hour in sorted(hours.items()):
            local = datetime.fromtimestamp(start, self.tz)
            if local.hour in DEMO_AFTERNOON and not hour["estimated"]:
                afternoons.setdefault(local.date(), []).append(start)
        for day in sorted(afternoons, reverse=True):
            run = _exporting_run(afternoons[day], hours)
            if run:
                return set(run)
        return set(afternoons[max(afternoons)][2:5]) if afternoons else set()

    def _pge_hour(self, start: int, hour: dict, charging: bool, tariff: billing.Tariff) -> UtilityHour:
        noise = random.Random(start)
        imported = hour["imported"] * (1 + noise.uniform(-DEMO_NOISE, DEMO_NOISE))
        exported = hour["exported"] * (1 + noise.uniform(-DEMO_NOISE, DEMO_NOISE))
        if charging:
            net = imported - exported + DEMO_CHARGER_KWH
            imported, exported = max(net, 0.0), max(-net, 0.0)
        net = imported - exported
        moment = datetime.fromtimestamp(start, self.tz)
        rate = tariff.rate(moment)
        if rate is None:
            cost = None
        else:
            cost = round(net * rate if net >= 0 else net * (rate - tariff.nbc(moment.date())), 2)
        return UtilityHour(
            start=start,
            end=start + HOUR_SECONDS,
            net_kwh=round(net, 3),
            imported_kwh=round(imported, 3),
            exported_kwh=round(exported, 3),
            cost=cost,
        )

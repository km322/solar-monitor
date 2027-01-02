"""Sign in to pge.com and download PG&E's hourly meter data, for the optional "Check against PG&E".

PG&E has no public API for this. The third-party ``opower`` package, which Home Assistant also uses,
signs in the way pge.com does. It is imported only when needed, so the app runs without it.

``OpowerClient`` and ``DemoClient``, a pretend PG&E for ``--demo``, raise only ``NeedsCode``,
``LoginRejected`` and ``PgeUnavailable``. Those messages reach the log and the dashboard, so they never
have a page body, nor more of an address than its host: PG&E's sign-in redirect has a session token in it.
"""

from __future__ import annotations

import logging
import random
import re
import time
from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import billing, store, system
from .api.pge_view import pvs_hours
from .energy import local_date

log = logging.getLogger("solar_monitor.pge")

UTILITY = "pge"
REQUEST_TIMEOUT_SECONDS = 60
HOUR_SECONDS = 3600
REASON_LENGTH = 120
REJECTION = re.compile(r"Invalid MFA code:|Login failed: (?!\[|Unknown error$)")
ACCOUNT_PATTERN = re.compile(r"\d{6,}")
ADDRESS_PATTERN = re.compile(r"""\b\w+://([^/\s'"?#)]+)[^\s'")]*|[?#]\w+=[^\s'")]*""")
INSTALL_HINT = (
    f"The PG&E check needs the opower package, which is not installed. {system.install_hint('opower')}"
)
CERTIFICATE_HINT = (
    f"Python on this {'Mac' if system.MACOS else 'computer'} can't check PG&E's security certificate, so "
    f"it won't connect. {system.certificate_hint('www.pge.com')}"
)
SSL_CERTIFICATE_ERROR = ("ssl", "SSLCertVerificationError")

DEMO_OPTIONS = {"Email": "d***@example.com", "Phone": "(***) ***-0123"}
DEMO_CODE = "123456"
DEMO_LAG_SECONDS = 36 * 3600
DEMO_NOISE = 0.03
DEMO_CHARGER_KWH = 7.0
DEMO_CHARGER_HOURS = 3
DEMO_AFTERNOON = range(12, 18)


class NeedsCode(Exception):
    """PG&E wants a one-time sign-in code. ``options`` maps an id to where the code can go, masked.

    It is empty when PG&E has already sent the code without offering a choice.
    """

    def __init__(self, options: dict[str, str]):
        super().__init__("PG&E wants a sign-in code")
        self.options = options


class LoginRejected(Exception):
    """PG&E refused the username and password, or the sign-in code."""


class PgeUnavailable(Exception):
    """PG&E can't be used now. ``retryable`` is False for a setup problem that has to be fixed first."""

    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class UtilityHour:
    """One clock hour of PG&E's meter data, with None for what PG&E doesn't publish.

    ``net_kwh`` is import minus export, and ``cost`` PG&E's own price for the hour ($).
    """

    start: int
    end: int
    net_kwh: float | None
    imported_kwh: float | None = None
    exported_kwh: float | None = None
    cost: float | None = None


def opower_problem() -> str | None:
    """What keeps the real PG&E check from working (``opower`` missing or broken), or None."""
    try:
        _modules()
    except PgeUnavailable as problem:
        return str(problem)
    return None


def mask_account(account_id: str) -> str:
    """An account number as it may be shown: only its last 4 characters."""
    return f"account ending {account_id[-4:]}"


def _account_key(text: str) -> str:
    """An account number without its spaces and dashes, so ``1234-5678 9`` matches ``123456789``."""
    return re.sub(r"[^0-9a-z]", "", text.lower())


def pick_account(accounts: list, wanted: str | None):
    """The electric account that ``wanted`` (``PGE_ACCOUNT``) names in full or by its last digits.

    Without ``wanted`` it is the first one, with a warning when there are more.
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
    """The sum, or None when any part is unknown: part of a sum would look like a real one."""
    values = list(values)
    return None if None in values else sum(values)


def aggregate_reads(reads: Iterable[Any]) -> list[UtilityHour]:
    """opower's ``CostRead``s (an hour or 15 minutes each) added up into clock hours, oldest first.

    An hour whose reads don't cover all of it is left out: PG&E is still publishing it, and the next pull
    brings it.
    """
    groups: dict[int, list[Any]] = {}
    for read in reads:
        hour = int(read.start_time.timestamp()) // HOUR_SECONDS * HOUR_SECONDS
        groups.setdefault(hour, []).append(read)
    hours = []
    for start, group in sorted(groups.items()):
        covered = sum(read.end_time.timestamp() - read.start_time.timestamp() for read in group)
        if covered < HOUR_SECONDS:
            log.debug("PG&E: skipping the hour at %s, only %d s of it are published", start, covered)
            continue
        hours.append(
            UtilityHour(
                start=start,
                end=start + HOUR_SECONDS,
                net_kwh=_total(read.consumption for read in group),
                imported_kwh=_total(read.imported for read in group),
                exported_kwh=_total(read.exported for read in group),
                cost=_total(read.provided_cost for read in group),
            )
        )
    return hours


def _chain(error: BaseException) -> Iterator[BaseException]:
    """``error`` and every error behind it.

    opower wraps aiohttp's errors in its own, and aiohttp the ``ssl`` module's, as a cause or an argument.
    """
    pending, seen = [error], set()
    while pending:
        item = pending.pop()
        if isinstance(item, BaseException) and id(item) not in seen:
            seen.add(id(item))
            yield item
            pending.extend([item.__cause__, *item.args])


def _http_answer(error: BaseException, http_error: type) -> BaseException | None:
    """The web server's error answer (``http_error``) behind ``error``, or None."""
    return next((item for item in _chain(error) if isinstance(item, http_error)), None)


def _certificate_failure(error: BaseException) -> bool:
    """Whether this Python failed to verify a website's certificate.

    The error is known by its name, because the dashboard's code may not import network modules such as
    ``ssl``, which a test checks.
    """
    return any(
        (kind.__module__, kind.__name__) == SSL_CERTIFICATE_ERROR
        for item in _chain(error)
        for kind in type(item).__mro__
    )


def _reason(error: BaseException, http_error: type) -> str:
    """A short reason for ``error`` that is safe to log and show.

    Only the first line, with addresses cut to their host, or without their query when they have none: opower
    puts the address and PG&E's reply on the lines after it. Account numbers are masked. An ``http_error`` is
    told by its host and status, as its own text has the address, and a time-out in plain words, as opower
    wraps it in an error without any.
    """
    answer = _http_answer(error, http_error)
    if answer is not None:
        host = answer.request_info.real_url.host
        if answer.status >= 400:
            text = f"{host} answered with error {answer.status}"
        else:
            text = f"an unexpected reply from {host}"
    elif any(isinstance(item, TimeoutError) for item in _chain(error)):
        text = "no answer in time"
    else:
        first_line = (str(error).strip().splitlines() or [""])[0]
        text = ADDRESS_PATTERN.sub(r"\1", first_line) or type(error).__name__
        text = ACCOUNT_PATTERN.sub(lambda found: mask_account(found[0]), text)
    return text if len(text) <= REASON_LENGTH else text[: REASON_LENGTH - 3] + "..."


def _turned_down(error: BaseException) -> bool:
    """Whether opower's ``InvalidAuth`` is PG&E's own answer to the password or the code.

    opower also raises it when pge.com fails after taking the password, and with the same first words when
    PG&E could not run the sign-in: then PG&E's list of errors or "Unknown error" follows them. Those are
    worth trying again, and no reason to say that the password is wrong.
    """
    return REJECTION.match(str(error)) is not None


def _option_labels(options: dict | None) -> dict[str, str]:
    """PG&E's places to send a code, without the stray spaces it puts around some labels.

    A blank label shows its id ("Phone") instead.
    """
    return {str(key): str(label).strip() or str(key) for key, label in (options or {}).items()}


def _modules():
    """``(aiohttp, opower, ApiException)``, or ``PgeUnavailable`` with the install command.

    Every error counts, not only ``ImportError``: a dependency of opower can fail to load in other ways.
    """
    try:
        import aiohttp
        import opower
        from opower.exceptions import ApiException
    except Exception as exc:
        raise PgeUnavailable(INSTALL_HINT, retryable=False) from exc
    return aiohttp, opower, ApiException


async def _guarded(answer: Awaitable):
    """Await one of opower's answers, turning its and aiohttp's errors into this module's exceptions.

    They are raised ``from None``: a traceback would print the original error, with the session token in it.
    """
    aiohttp, opower, api_exception = _modules()
    http_error = aiohttp.ClientResponseError
    try:
        return await answer
    except Exception as exc:
        if _certificate_failure(exc):
            raise PgeUnavailable(CERTIFICATE_HINT, retryable=False) from None
        if isinstance(exc, opower.InvalidAuth) and _turned_down(exc):
            raise LoginRejected(_reason(exc, http_error)) from None
        errors = (opower.InvalidAuth, opower.CannotConnect, api_exception, aiohttp.ClientError, TimeoutError)
        if isinstance(exc, errors):
            raise PgeUnavailable(_reason(exc, http_error)) from None
        if isinstance(exc, (AttributeError, LookupError, TypeError, ValueError)):
            raise PgeUnavailable(f"an unexpected reply from PG&E ({type(exc).__name__})") from None
        raise


class OpowerClient:
    """One sign-in to pge.com through ``opower``, with a web session to ``close``.

    The password is only handed to ``opower``: never logged, and not in the ``repr``. opower's own log
    lines are limited to errors, because the others name account numbers and can have PG&E's raw replies.
    """

    def __init__(self, username: str, password: str, account: str | None = None):
        self._username = username
        self._password = password
        self._wanted = account
        self._session = None
        self._opower = None
        self._handler = None
        logging.getLogger("opower").setLevel(logging.ERROR)

    async def login(self, login_data: dict | None) -> None:
        """Sign in; ``login_data`` from an earlier ``submit_code`` skips the one-time code."""
        aiohttp, opower, _ = _modules()
        if self._session is None:
            self._session = aiohttp.ClientSession(
                cookie_jar=opower.create_cookie_jar(),
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS),
            )
        client = opower.Opower(self._session, UTILITY, self._username, self._password, None, login_data)
        try:
            await _guarded(client.async_login())
        except opower.MfaChallenge as challenge:
            self._handler = challenge.handler
            options = await _guarded(self._handler.async_get_mfa_options())
            raise NeedsCode(_option_labels(options)) from None
        self._opower = client

    async def choose(self, option_id: str) -> None:
        """Ask PG&E to send the code to one of the ``NeedsCode`` options."""
        await _guarded(self._handler.async_select_mfa_option(option_id))

    async def submit_code(self, code: str) -> dict:
        """Give PG&E the code. Returns the login data to save; then ``login`` again with it."""
        return dict(await _guarded(self._handler.async_submit_mfa_code(code)) or {})

    async def hours(self, start: datetime, end: datetime) -> list[UtilityHour]:
        """The electric account's hourly meter data from ``start``'s day to ``end``'s day."""
        _, opower, _ = _modules()
        accounts = await _guarded(self._opower.async_get_accounts())
        electric = [account for account in accounts if account.meter_type == opower.MeterType.ELEC]
        account = pick_account(electric, self._wanted)
        coarse = {opower.ReadResolution.DAY: "daily", opower.ReadResolution.BILLING: "monthly"}
        if account.read_resolution in coarse:
            raise PgeUnavailable(
                f"PG&E has only {coarse[account.read_resolution]} readings for "
                f"{mask_account(account.utility_account_id)}, not hourly ones, "
                "so there is nothing to check each hour against.",
                retryable=False,
            )
        reads = self._opower.async_get_cost_reads(account, opower.AggregateType.HOUR, start, end)
        return aggregate_reads(await _guarded(reads))

    async def close(self) -> None:
        session, self._session = self._session, None
        if session is not None:
            await session.close()


def _exporting_run(starts: list[int], hours: dict[int, dict]) -> list[int]:
    """The first 2 or 3 hours in a row that each sent out at least 1 kWh, or []."""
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
    """A pretend PG&E for ``--demo``, whose hours follow the demo database's with a little noise.

    They lag ``DEMO_LAG_SECONDS`` behind, like the real ones. On the newest afternoon that exported, an EV
    charger takes ``DEMO_CHARGER_KWH`` an hour that the PVS doesn't see, as with a backwards sensor.
    """

    def __init__(self, db_path: Path, tz: ZoneInfo, clock: Callable[[], float] = time.time):
        self.db_path = Path(db_path)
        self.tz = tz
        self.clock = clock

    async def login(self, login_data: dict | None) -> None:
        if not (login_data or {}).get("demo"):
            raise NeedsCode(dict(DEMO_OPTIONS))

    async def choose(self, option_id: str) -> None:
        """Nothing is sent: the code is always ``DEMO_CODE``."""

    async def submit_code(self, code: str) -> dict:
        if code != DEMO_CODE:
            raise LoginRejected("That code didn't work. In the demo, the code is 123456.")
        return {"demo": True}

    async def hours(self, start: datetime, end: datetime) -> list[UtilityHour]:
        first, last = start.timestamp(), min(end.timestamp(), self.clock() - DEMO_LAG_SECONDS)
        if last <= first:
            return []
        conn = store.connect_readonly(self.db_path)
        try:
            pvs = pvs_hours(conn, self.tz, local_date(first, self.tz), local_date(last, self.tz))
        finally:
            conn.close()
        hours = {s: hour for s, hour in pvs.items() if s >= first and s + HOUR_SECONDS <= last}
        charger = self._charger_hours(hours)
        tariff = billing.Tariff(billing.Household())
        return [self._pge_hour(s, hour, s in charger, tariff) for s, hour in sorted(hours.items())]

    def _charger_hours(self, hours: dict[int, dict]) -> set[int]:
        """2 or 3 hours in a row on the newest afternoon that sent power out, else 2-5 PM of the newest."""
        afternoons: dict[date, list[int]] = {}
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
        cost = round(net * rate if net >= 0 else net * (rate - tariff.nbc(moment.date())), 2)
        return UtilityHour(
            start=start,
            end=start + HOUR_SECONDS,
            net_kwh=round(net, 3),
            imported_kwh=round(imported, 3),
            exported_kwh=round(exported, 3),
            cost=cost,
        )

"""Settings: private values from the environment or ``.env``, everything else from ``config.toml``.

Whatever could identify the household (the PVS, the site name, the sign-ins and the bill) comes only from
the environment, which wins, or from ``.env``, which git ignores. ``.env.example`` explains each variable.
The sign-ins in ``.env`` can be protected by ``vault``.
``config.toml`` is committed to git, so private values in it are ignored with a warning.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import system, vault
from .auth import write_private

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "config.toml"
PRIVATE_TOML_KEYS = {"pvs": ("host", "serial", "mac"), "site": ("name", "data_dir")}
ENV_LINE = re.compile(r"\s*(?:export\s+)?(?P<key>[^\s#=][^=]*?)\s*=\s*(?P<text>.*)")
TARIFF_DIR = Path(__file__).resolve().parent / "tariffs"
SIGN_INS = (
    "DASHBOARD_USERNAME",
    "DASHBOARD_PASSWORD",
    "GMAIL_APP_PASSWORD",
    "PGE_USERNAME",
    "PGE_PASSWORD",
)
"""The variables that ``passwords`` protects."""
SETTINGS_ERRORS = (AttributeError, OSError, TypeError, ValueError, ZoneInfoNotFoundError)
MIN_POLL_SECONDS = 300
MAX_POLL_SECONDS = 600


def _flag(text: str) -> bool:
    lowered = text.lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"expected true or false, got {text!r}")


def _number(text: str) -> float:
    """A number below a billion as printed on the bill: ``$``, ``,``, ``%`` and spaces are ignored."""
    value = float(re.sub(r"[$,%\s]", "", text))
    if not abs(value) < 1e9:
        raise ValueError(f"expected a number, got {text!r}")
    return value


def _date(text: str, layouts: tuple[str, ...], example: str) -> date:
    """The date in ``text``, written in one of the ``strptime`` ``layouts``."""
    for layout in layouts:
        try:
            return datetime.strptime(text, layout).date()
        except ValueError:
            pass
    raise ValueError(f"expected a {example}, got {text!r}")


def _month(text: str) -> str:
    """A month as ``YYYY-MM``, also accepting the bill's ``MM/YYYY``."""
    return _date(text, ("%Y-%m", "%m/%Y"), "month like 2027-01").strftime("%Y-%m")


def _day(text: str) -> date:
    """A date as ``YYYY-MM-DD``, also accepting the bill's ``MM/DD/YYYY``."""
    return _date(text, ("%Y-%m-%d", "%m/%d/%Y"), "date like 2026-09-15")


def _one_of(choices: str, meaning: str) -> Callable[[str], str]:
    """A converter for a one-letter code from ``choices``, in either case."""

    def convert(text: str) -> str:
        code = text.upper()
        if len(code) != 1 or code not in choices:
            raise ValueError(f"expected {meaning}, got {text!r}")
        return code

    return convert


def _income_tier(text: str) -> int:
    tier = int(text)
    if tier not in (1, 2, 3):
        raise ValueError(f"expected 1, 2 or 3, got {text!r}")
    return tier


def _rate_files(kind: str) -> set[str]:
    """Names of the bundled utilities, or of the schedules or programs they have rates for."""
    if kind == "utility":
        return {path.name for path in TARIFF_DIR.iterdir() if path.is_dir()}
    names = set()
    for path in TARIFF_DIR.glob("*/*.toml"):
        with path.open("rb") as handle:
            if kind in tomllib.load(handle):
                names.add(path.stem)
    return names


def email_address(text: str) -> str:
    if not re.fullmatch(r"[\w.%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+", text, re.ASCII | re.IGNORECASE):
        raise ValueError(f"expected an email address like me@gmail.com, got {text!r}")
    return text


def plan_code(text: str) -> str:
    """A bill code as lowercase letters and digits, so that ``E-TOU-C`` and ``ETOUC`` are the same.

    ``NEM 2.0`` and ``NEM2S``, NEM2's sub-schedule for systems of up to 30 kW, are both ``nem2``.
    """
    code = re.sub(r"[^a-z0-9]", "", re.sub(r"\.0\b", "", text.lower()))
    return "nem2" if code == "nem2s" else code


def provider_name(text: str) -> str:
    """``bundled`` when PG&E supplies the generation, else the name of the aggregator (CCA) that does."""
    return "bundled" if plan_code(text) in ("bundled", "pge") else " ".join(text.split())


def _rates(kind: str) -> Callable[[str], str]:
    """A converter from a code on the bill to the name of its bundled rates."""

    def convert(text: str) -> str:
        known = sorted(_rate_files(kind))
        for name in known:
            if plan_code(name) == plan_code(text):
                return name
        raise ValueError(f"no rates for {kind} {text!r} (known: {', '.join(known)})")

    return convert


BILLING_FIELDS: dict[str, tuple[str, Callable[[str], object]]] = {
    "BILLING_UTILITY": ("utility", _rates("utility")),
    "BILLING_SCHEDULE": ("schedule", _rates("schedule")),
    "BILLING_PROGRAM": ("program", _rates("program")),
    "BILLING_PROVIDER": ("provider", provider_name),
    "BILLING_TRUE_UP_MONTH": ("true_up_month", _month),
    "BILLING_BASELINE_TERRITORY": ("baseline_territory", _one_of("PQRSTVWXYZ", "a territory letter P-Z")),
    "BILLING_HEAT_SOURCE": ("heat_source", _one_of("BH", "B (basic) or H (all-electric)")),
    "BILLING_INCOME_TIER": ("income_tier", _income_tier),
    "BILLING_MEDICAL_BASELINE": ("medical_baseline", _flag),
    "BILLING_UTILITY_USERS_TAX_PCT": ("utility_users_tax_pct", _number),
}
RATE_FIELDS = ("BILLING_UTILITY", "BILLING_SCHEDULE", "BILLING_PROGRAM")
SEED_FIELDS: dict[str, tuple[str, Callable[[str], object]]] = {
    "BILLING_SEED_PERIOD_END": ("period_end", _day),
    "BILLING_SEED_YTD_NEM_BEFORE_TAXES": ("ytd_nem_before_taxes", _number),
    "BILLING_SEED_YTD_NBC": ("ytd_nbc", _number),
    "BILLING_SEED_YTD_MDC": ("ytd_mdc", _number),
    "BILLING_SEED_YTD_NET_KWH": ("ytd_net_kwh", _number),
}
SEED_REQUIRED = ("BILLING_SEED_PERIOD_END", "BILLING_SEED_YTD_NEM_BEFORE_TAXES")

log = logging.getLogger("solar_monitor.config")


@dataclass
class Settings:
    """All settings. ``timezone`` (an IANA name) and ``hostname`` are None for this computer's own.

    The sign-ins are left out of the ``repr``, so that they never end up in a log. ``pge_protected`` says
    whether pge.com's is protected in ``.env``, so that the login data PG&E hands back has to be too.
    """

    host: str | None = None
    serial: str | None = None
    mac: str | None = None
    timezone: str | None = None
    hostname: str | None = None
    data_dir: Path = PROJECT_ROOT / "data"
    web_host: str = "0.0.0.0"
    web_port: int = 8080
    poll_seconds: int = 300
    site_name: str = "Our Solar"
    billing: dict | None = None
    dashboard_login: tuple[str, str] | None = field(default=None, repr=False)
    pge_login: tuple[str, str] | None = field(default=None, repr=False)
    pge_account: str | None = None
    pge_protected: bool = False
    gmail_login: tuple[str, str] | None = field(default=None, repr=False)


def parse_env_file(path: Path) -> dict[str, str]:
    """The ``KEY=value`` lines of a ``.env`` file, with optional quotes and ``export``.

    A ``#`` starts a comment at the start of a value or after a space, but not inside quotes.
    """
    if not path.exists():
        return {}
    lines = map(ENV_LINE.fullmatch, path.read_text(encoding="utf-8-sig").splitlines())
    return {line["key"]: _split_comment(line["text"])[0] for line in lines if line}


def _split_comment(text: str) -> tuple[str, str]:
    """What follows the ``=`` in ``.env``, as the value without its quotes and the rest of the line."""
    if quoted := re.match(r"""(["'])(.*?)\1(?=\s|$)""", text):
        return quoted[2], text[quoted.end() :].strip()
    value = re.split(r"(?:^|\s)(?=#)", text, maxsplit=1)[0]
    return value.strip(), text[len(value) :].strip()


def update_env_file(path: Path, changes: dict[str, str]) -> None:
    """Set the variables in ``changes``, leaving every other line and all comments as they are.

    ValueError, with nothing changed, for a value that would not be read back the same.
    """
    path = path.resolve()
    lines = path.read_bytes().decode("utf-8-sig").splitlines(keepends=True) if path.exists() else []
    if lines and not lines[-1].endswith(("\r", "\n")):
        lines[-1] += "\n"
    missing = dict(changes)
    for number, raw in enumerate(lines):
        line = ENV_LINE.fullmatch(raw.splitlines()[0])
        if line and line["key"] in changes:
            missing.pop(line["key"], None)
            comment = _split_comment(line["text"])[1]
            value = _quoted(changes[line["key"]], comment)
            lines[number] = raw[: line.start("text")] + value + raw[line.end("text") :]
    lines += [f"{key}={_quoted(value)}\n" for key, value in missing.items()]
    write_private(path, "".join(lines).encode())


def _quoted(value: str, comment: str = "") -> str:
    """``value`` as it is written after the ``=``, in quotes only if it needs them, before ``comment``."""
    for quote in ("", "'", '"'):
        text = f"{quote}{value}{quote} {comment}".strip()
        if len(text.splitlines()) <= 1 and _split_comment(text) == (value, comment):
            return text
    raise ValueError(f"{value!r} has a mix of quotes and # that .env can't hold")


def load_settings(path: Path = DEFAULT_CONFIG, reveal: bool = True) -> Settings:
    """The settings from the environment, ``config.toml`` at ``path`` and the ``.env`` next to it.

    Without ``reveal``, protected sign-ins stay as they are, for a caller that doesn't use them.
    """
    env = {**parse_env_file(path.parent / ".env"), **os.environ}
    pge_protected = vault.is_protected(env.get("PGE_PASSWORD", ""))
    if reveal:
        env.update(_sign_ins(env))

    data: dict = {}
    if path.exists():
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    if data.get("billing"):
        log.warning(
            "ignoring [billing] in %s: bill details are private and belong in .env as BILLING_*",
            path.name,
        )
    for section, keys in PRIVATE_TOML_KEYS.items():
        for key in keys:
            if data.get(section, {}).get(key):
                log.warning(
                    "ignoring [%s] %s in %s: private values belong in .env (see .env.example)",
                    section,
                    key,
                    path.name,
                )
    pvs = data.get("pvs", {})
    site = data.get("site", {})
    web = data.get("dashboard", {})
    data_dir = env.get("SOLAR_DATA_DIR") or ""
    defaults = Settings()
    return Settings(
        host=env.get("PVS_HOST") or None,
        serial=env.get("PVS_SERIAL") or None,
        mac=env.get("PVS_MAC") or None,
        timezone=site.get("timezone") or None,
        hostname=(env.get("SOLAR_HOSTNAME") or "").strip() or None,
        data_dir=Path(data_dir).expanduser() if data_dir else defaults.data_dir,
        web_host=web.get("host") or defaults.web_host,
        web_port=int(web.get("port") or defaults.web_port),
        poll_seconds=_poll_seconds(int(pvs.get("poll_seconds") or defaults.poll_seconds)),
        site_name=env.get("SOLAR_SITE_NAME") or defaults.site_name,
        billing=billing_from_env(env),
        dashboard_login=_login_from_env(
            env, "DASHBOARD_USERNAME", "DASHBOARD_PASSWORD", "dashboard sign-in is"
        ),
        pge_login=_login_from_env(env, "PGE_USERNAME", "PGE_PASSWORD", "the PG&E check is"),
        pge_account=(env.get("PGE_ACCOUNT") or "").strip() or None,
        pge_protected=pge_protected,
        gmail_login=_gmail_login(env),
    )


def _sign_ins(env: dict[str, str]) -> dict[str, str]:
    """The ``SIGN_INS`` in plain text. One that this computer can't read counts as empty, with a warning.

    The dashboard's gets a random value instead: an empty one would open the dashboard to everyone.
    """
    values = {}
    for name in SIGN_INS:
        try:
            values[name] = vault.reveal(name, env.get(name, ""))
        except vault.VaultError as exc:
            log.warning("this computer can't read %s in .env (%s); see docs/passwords.md", name, exc)
            values[name] = secrets.token_hex() if name.startswith("DASHBOARD_") else ""
    return values


def _login_from_env(env: dict[str, str], name: str, secret: str, feature: str) -> tuple[str, str] | None:
    """``(username, password)`` from the variables ``name`` and ``secret``, or None unless both are set.

    With only one set, a warning names the other, so a sign-in that stays off doesn't go unnoticed.
    """
    username = env.get(name) or ""
    password = env.get(secret) or ""
    if username and password:
        return username, password
    if username or password:
        missing = secret if username else name
        log.warning("%s off: %s in .env is empty; set both to turn it on", feature, missing)
    return None


def _gmail_login(env: dict[str, str]) -> tuple[str, str] | None:
    """The Gmail address and app password for the alerts. Google shows that password with spaces in it."""
    login = _login_from_env(env, "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "email alerts are")
    if login is None:
        return None
    try:
        return email_address(login[0].strip()), "".join(login[1].split())
    except ValueError:
        log.warning("email alerts are off: GMAIL_ADDRESS in .env is not an email address")
        return None


def _poll_seconds(seconds: int) -> int:
    """``seconds`` kept within 300-600, with a warning if it was not.

    The PVS has new panel and meter values only every 300 s, and ``energy.GAP_SECONDS`` counts slow polls
    as outages.
    """
    bounded = min(max(seconds, MIN_POLL_SECONDS), MAX_POLL_SECONDS)
    if bounded != seconds:
        log.warning(
            "[pvs] poll_seconds = %s is outside %s-%s; using %s",
            seconds,
            MIN_POLL_SECONDS,
            MAX_POLL_SECONDS,
            bounded,
        )
    return bounded


def billing_from_env(env: dict[str, str]) -> dict | None:
    """The plan details for ``billing.Household.from_config``, or None when money estimates are off.

    A value that can't be read is skipped with a warning, so a typo never stops the logger. Money is off
    when that value is one of ``RATE_FIELDS``, and ``seed`` is empty without all of ``SEED_REQUIRED``.
    """
    invalid = set()

    def parse(fields: dict[str, tuple[str, Callable[[str], object]]]) -> dict:
        values = {}
        for variable, (key, convert) in fields.items():
            text = (env.get(variable) or "").strip()
            if not text:
                continue
            try:
                values[key] = convert(text)
            except ValueError as exc:
                invalid.add(variable)
                log.warning("ignoring %s in .env: %s", variable, exc)
        return values

    plan = parse(BILLING_FIELDS)
    seed = parse(SEED_FIELDS)
    if not plan and not seed:
        return None
    bad_rates = [variable for variable in RATE_FIELDS if variable in invalid]
    if bad_rates:
        log.warning("money estimates are off until %s in .env is fixed", " and ".join(bad_rates))
        return None
    missing = [variable for variable in SEED_REQUIRED if SEED_FIELDS[variable][0] not in seed]
    if seed and missing:
        log.warning("ignoring BILLING_SEED_* in .env: %s is missing or not valid", " and ".join(missing))
        seed = {}
    return {**plan, "seed": seed}


def resolve_timezone(name: str | None) -> ZoneInfo:
    """The time zone ``name``, else this computer's, else UTC with a warning.

    An unknown ``name`` raises one of ``SETTINGS_ERRORS``. Without a time zone database every name is
    unknown, so check ``system.time_zone_problem`` first.
    """
    if name:
        return ZoneInfo(name)
    for candidate in system.time_zone_names():
        try:
            return ZoneInfo(candidate)
        except (OSError, ValueError, KeyError):
            continue
    log.warning(
        "this computer's time zone is unknown or UTC, so days and prices follow UTC; "
        "set [site] timezone in config.toml"
    )
    return ZoneInfo("UTC")

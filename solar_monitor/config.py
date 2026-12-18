"""Settings: private values from ``.env``, everything else from ``config.toml``.

Anything that could identify the household (the PVS serial, address and MAC
address, the site name, and every detail copied from the electric bill) comes
only from, in priority order:

1. real environment variables,
2. the project's ``.env`` file (git-ignored; see ``.env.example``).

=================================  ==============================================
Variable                           Meaning
=================================  ==============================================
``PVS_SERIAL``                     Full PVS serial or its last 5 characters.
``PVS_HOST``                       PVS address on the home network (empty = scan).
``PVS_MAC``                        PVS MAC address, to find it fast if its address changes.
``SOLAR_SITE_NAME``                Name shown on the dashboard.
``SOLAR_DATA_DIR``                 Where the database lives (default ``data/``).
``DASHBOARD_USERNAME``             Dashboard sign-in username (sign-in is on when both are set).
``DASHBOARD_PASSWORD``             Dashboard sign-in password.
``PGE_USERNAME``                   pge.com sign-in username (the PG&E check is on when both are set).
``PGE_PASSWORD``                   pge.com sign-in password.
``PGE_ACCOUNT``                    Electric account number or its last digits (only for several accounts).
``BILLING_*``                      Plan details from the bill (``BILLING_FIELDS``).
``BILLING_SEED_*``                 Year-to-date NEM numbers (``SEED_FIELDS``).
=================================  ==============================================

Money estimates are on when any ``BILLING_`` variable is set, unless the utility,
schedule or program does not match the bundled rates. The dashboard asks for a
username and password only when both ``DASHBOARD_`` variables are set. The
"Check against PG&E" button and the daily PG&E pull exist only when both
``PGE_USERNAME`` and ``PGE_PASSWORD`` are set.

``config.toml`` (optional, tracked) holds only settings that say nothing about
the household: ``[site] timezone``, ``[dashboard] host``/``port`` and
``[pvs] poll_seconds``.
"""

from __future__ import annotations

import logging
import math
import os
import re
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "config.toml"
PRIVATE_TOML_KEYS = {"pvs": ("host", "serial", "mac"), "site": ("name", "data_dir")}
TARIFF_DIR = Path(__file__).resolve().parent / "tariffs"
LOCALTIME = Path("/etc/localtime")
MIN_POLL_SECONDS = 300
MAX_POLL_SECONDS = 600
PLAN_CODE_ALIASES = {"nem2s": "nem2"}
BUNDLED_PROVIDERS = ("bundled", "pge")


def _flag(text: str) -> bool:
    lowered = text.strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"expected true or false, got {text!r}")


def _number(text: str) -> float:
    """A finite number as printed on the bill: ``$``, ``,``, ``%`` and spaces are ignored."""
    value = float(re.sub(r"[$,%\s]", "", text))
    if not math.isfinite(value):
        raise ValueError(f"expected a number, got {text!r}")
    return value


def _month(text: str) -> str:
    """A month as ``YYYY-MM``, also accepting the bill's ``MM/YYYY``."""
    for layout in ("%Y-%m", "%m/%Y"):
        try:
            return datetime.strptime(text, layout).strftime("%Y-%m")
        except ValueError:
            pass
    raise ValueError(f"expected a month like 2027-01, got {text!r}")


def _day(text: str) -> date:
    """A date as ``YYYY-MM-DD``, also accepting the bill's ``MM/DD/YYYY``."""
    for layout in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, layout).date()
        except ValueError:
            pass
    raise ValueError(f"expected a date like 2026-09-15, got {text!r}")


def _one_of(choices: str, meaning: str) -> Callable[[str], str]:
    """A converter for a one-letter code from ``choices`` (any case)."""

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


def plan_code(text: str) -> str:
    """A bill code as lowercase letters and digits, so names compare as printed on the bill.

    ``E-TOU-C`` becomes ``etouc`` and ``NEM 2.0`` ``nem2``; ``NEM2S`` (NEM2's
    sub-schedule for systems of 30 kW or less) is also ``nem2``.
    """
    code = re.sub(r"[^a-z0-9]", "", re.sub(r"\.0\b", "", text.lower()))
    return PLAN_CODE_ALIASES.get(code, code)


def match_plan(text: str, names: Iterable[str]) -> str | None:
    """The name in ``names`` (tariff folders or files) that a bill code refers to, or None."""
    return next((name for name in sorted(names) if plan_code(name) == plan_code(text)), None)


def provider_name(text: str) -> str:
    """``bundled`` when PG&E supplies the generation (``PG&E``, ``pge`` or ``bundled``).

    Any other value is the name of a Community Choice Aggregator (CCA), kept as written.
    """
    return "bundled" if plan_code(text) in BUNDLED_PROVIDERS else " ".join(text.split())


def _rates(kind: str) -> Callable[[str], str]:
    """A converter that matches a bill code such as ``ETOUC`` or ``NEM 2.0`` to the bundled rates."""

    def convert(text: str) -> str:
        known = _rate_files(kind)
        name = match_plan(text, known)
        if name is None:
            raise ValueError(f"no rates for {kind} {text!r} (known: {', '.join(sorted(known))})")
        return name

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
    """All runtime settings. ``timezone`` is an IANA name; None means this computer's."""

    host: str | None = None
    serial: str | None = None
    mac: str | None = None
    timezone: str | None = None
    data_dir: Path = PROJECT_ROOT / "data"
    web_host: str = "0.0.0.0"
    web_port: int = 8080
    poll_seconds: int = 300
    site_name: str = "Our Solar"
    billing: dict | None = None
    dashboard_login: tuple[str, str] | None = None
    pge_login: tuple[str, str] | None = field(default=None, repr=False)
    pge_account: str | None = None


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a ``.env`` file: ``KEY=value`` lines, ``#`` comments, optional quotes and ``export``.

    An unquoted value ends at a ``#`` that starts it or follows a space or tab,
    so ``KEY=   # note`` is empty. A quoted value keeps any ``#`` inside the quotes.
    """
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = re.sub(r"^export\s+", "", key.strip())
        value = value.strip()
        quoted = re.match(r"""(["'])(.*?)\1(\s|$)""", value)
        if quoted:
            value = quoted.group(2)
        else:
            value = re.split(r"(?:^|\s)#", value, maxsplit=1)[0].strip()
        if key:
            values[key] = value
    return values


def load_settings(path: Path = DEFAULT_CONFIG, env_path: Path | None = None) -> Settings:
    """Build settings from the environment, ``.env`` (next to ``path``) and ``config.toml``."""
    env_file = env_path if env_path is not None else path.parent / ".env"
    env = {**parse_env_file(env_file), **os.environ}

    data: dict = {}
    if path.exists():
        with path.open("rb") as handle:
            data = tomllib.load(handle)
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
        data_dir=Path(data_dir).expanduser() if data_dir else defaults.data_dir,
        web_host=web.get("host") or defaults.web_host,
        web_port=int(web.get("port") or defaults.web_port),
        poll_seconds=_poll_seconds(int(pvs.get("poll_seconds") or defaults.poll_seconds)),
        site_name=env.get("SOLAR_SITE_NAME") or defaults.site_name,
        billing=billing_from_env(env),
        dashboard_login=dashboard_login_from_env(env),
        pge_login=pge_login_from_env(env),
        pge_account=(env.get("PGE_ACCOUNT") or "").strip() or None,
    )


def dashboard_login_from_env(env: dict[str, str]) -> tuple[str, str] | None:
    """The dashboard's ``(username, password)``, or None (no sign-in) unless both are set.

    Only one of them set leaves the dashboard open, with a warning naming the missing one.
    """
    username = env.get("DASHBOARD_USERNAME") or ""
    password = env.get("DASHBOARD_PASSWORD") or ""
    if username and password:
        return username, password
    if username or password:
        missing = "DASHBOARD_PASSWORD" if username else "DASHBOARD_USERNAME"
        log.warning("dashboard sign-in is off: %s in .env is empty; set both to turn it on", missing)
    return None


def pge_login_from_env(env: dict[str, str]) -> tuple[str, str] | None:
    """The pge.com ``(username, password)``, or None (the PG&E check is off) unless both are set.

    Only one of them set leaves the check off, with a warning naming the missing one. The
    values are never logged: ``Settings`` leaves them out of its ``repr``.
    """
    username = env.get("PGE_USERNAME") or ""
    password = env.get("PGE_PASSWORD") or ""
    if username and password:
        return username, password
    if username or password:
        missing = "PGE_PASSWORD" if username else "PGE_USERNAME"
        log.warning("the PG&E check is off: %s in .env is empty; set both to turn it on", missing)
    return None


def _poll_seconds(seconds: int) -> int:
    """Keep ``[pvs] poll_seconds`` within 300-600 s.

    ``energy.GAP_SECONDS`` treats a longer interval as an outage, so much
    slower polls would mark every reading as estimated. Faster polls gain
    nothing, because the PVS refreshes panel and meter values only every 300 s.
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
    """The plan details from ``BILLING_*`` (plus ``seed`` from ``BILLING_SEED_*``), or None if unset.

    The result is what ``billing.Household.from_config`` reads.

    A value that cannot be parsed is skipped with a warning, so one typo turns off
    only that detail instead of stopping the logger. Without valid rates (utility,
    schedule, program) money is off, and a seed without its period end and NEM
    balance is dropped, so the dashboard reports it as missing.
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
    """Return the configured time zone, else this computer's, else UTC.

    An unknown configured name raises ``ZoneInfoNotFoundError`` (or ``ValueError``
    for a malformed one) instead of silently falling back.
    """
    if name:
        return ZoneInfo(name)
    try:
        link = LOCALTIME.resolve()
        return ZoneInfo(str(link).split("zoneinfo/", 1)[1])
    except (IndexError, OSError, ValueError, KeyError):
        log.warning("could not detect the time zone; set [site] timezone in config.toml")
        return ZoneInfo("UTC")

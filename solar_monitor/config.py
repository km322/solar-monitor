"""Settings: private values from ``.env``, everything else from ``config.toml``.

Anything that could identify the household (the PVS serial and address, the
site name, and every detail copied from the electric bill) comes only from, in
priority order:

1. real environment variables,
2. the project's ``.env`` file (git-ignored; see ``.env.example``).

=================================  ==============================================
Variable                           Meaning
=================================  ==============================================
``PVS_SERIAL``                     Full PVS serial or its last 5 characters.
``PVS_HOST``                       PVS address on the home network (empty = scan).
``SOLAR_SITE_NAME``                Name shown on the dashboard.
``SOLAR_DATA_DIR``                 Where the database lives (default ``data/``).
``BILLING_*``                      Plan details from the bill (``BILLING_FIELDS``).
``BILLING_SEED_*``                 Year-to-date NEM numbers (``SEED_FIELDS``).
=================================  ==============================================

Money estimates are on when any ``BILLING_`` variable is set.

``config.toml`` (optional, tracked) holds only settings that say nothing about
the household: ``[site] timezone``, ``[dashboard] host``/``port`` and
``[pvs] poll_seconds``.
"""

from __future__ import annotations

import logging
import os
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "config.toml"
PRIVATE_TOML_KEYS = {"pvs": ("host", "serial"), "site": ("name", "data_dir")}
LEGACY_LOCAL_CONFIG = "config.local.toml"
LOCALTIME = Path("/etc/localtime")
MIN_POLL_SECONDS = 300
MAX_POLL_SECONDS = 600


def _flag(text: str) -> bool:
    lowered = text.strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"expected true or false, got {text!r}")


BILLING_FIELDS: dict[str, tuple[str, Callable[[str], object]]] = {
    "BILLING_UTILITY": ("utility", str),
    "BILLING_SCHEDULE": ("schedule", str),
    "BILLING_PROGRAM": ("program", str),
    "BILLING_PROVIDER": ("provider", str),
    "BILLING_TRUE_UP_MONTH": ("true_up_month", str),
    "BILLING_BASELINE_TERRITORY": ("baseline_territory", str),
    "BILLING_HEAT_SOURCE": ("heat_source", str),
    "BILLING_INCOME_TIER": ("income_tier", int),
    "BILLING_MEDICAL_BASELINE": ("medical_baseline", _flag),
    "BILLING_UTILITY_USERS_TAX_PCT": ("utility_users_tax_pct", float),
}
SEED_FIELDS: dict[str, tuple[str, Callable[[str], object]]] = {
    "BILLING_SEED_PERIOD_END": ("period_end", date.fromisoformat),
    "BILLING_SEED_YTD_NEM_BEFORE_TAXES": ("ytd_nem_before_taxes", float),
    "BILLING_SEED_YTD_NBC": ("ytd_nbc", float),
    "BILLING_SEED_YTD_MDC": ("ytd_mdc", float),
    "BILLING_SEED_YTD_NET_KWH": ("ytd_net_kwh", float),
}

log = logging.getLogger("solar_monitor.config")


@dataclass
class Settings:
    """All runtime settings. ``timezone`` is an IANA name; None means this computer's."""

    host: str | None = None
    serial: str | None = None
    timezone: str | None = None
    data_dir: Path = PROJECT_ROOT / "data"
    web_host: str = "0.0.0.0"
    web_port: int = 8080
    poll_seconds: int = 300
    site_name: str = "Our Solar"
    billing: dict | None = None


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a ``.env`` file: ``KEY=value`` lines, ``#`` comments, optional quotes and ``export``."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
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
    if path.with_name(LEGACY_LOCAL_CONFIG).exists():
        log.warning(
            "%s is no longer read: move its [billing.seed] values to BILLING_SEED_* in .env",
            LEGACY_LOCAL_CONFIG,
        )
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
        timezone=site.get("timezone") or None,
        data_dir=Path(data_dir).expanduser() if data_dir else defaults.data_dir,
        web_host=web.get("host") or defaults.web_host,
        web_port=int(web.get("port") or defaults.web_port),
        poll_seconds=_poll_seconds(int(pvs.get("poll_seconds") or defaults.poll_seconds)),
        site_name=env.get("SOLAR_SITE_NAME") or defaults.site_name,
        billing=billing_from_env(env),
    )


def _poll_seconds(seconds: int) -> int:
    """Keep ``[pvs] poll_seconds`` within the pace the dashboard's thresholds assume.

    The panels' 24-hour "stopped producing" window is counted in 300 s polls
    (``api.panels_view.ASSUMED_POLL_SECONDS``), so faster polls would raise red
    alarms too early. ``energy.GAP_SECONDS`` treats a longer interval as an
    outage, so much slower polls would mark every reading as estimated.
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
    only that detail instead of stopping the logger.
    """

    def parse(fields: dict[str, tuple[str, Callable[[str], object]]]) -> dict:
        values = {}
        for variable, (key, convert) in fields.items():
            text = (env.get(variable) or "").strip()
            if not text:
                continue
            try:
                values[key] = convert(text)
            except ValueError as exc:
                log.warning("ignoring %s in .env: %s", variable, exc)
        return values

    plan = parse(BILLING_FIELDS)
    seed = parse(SEED_FIELDS)
    if not plan and not seed:
        return None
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

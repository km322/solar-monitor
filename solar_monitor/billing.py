"""Estimate PG&E NEM 2.0 money: savings, solar credit and the true-up balance.

The rules and their sources are in docs/pge-billing-spec.md:

* Import and export are netted per clock hour. A net import costs the hour's rate; a net export
  earns that rate minus the non-bypassable charge (NBC), which solar credit can't pay.
* The baseline credit is worked out per calendar month, so it counts only in whole-month totals and
  the true-up, never in a day or a week, and the days always add up. Charging it on a month of net
  export is not verified against a bill.
* Charges and credits add up all year and settle at the true-up: at least the year's NBCs are due,
  leftover credit is erased, and a surplus of kWh earns Net Surplus Compensation (NSC).

Energy comes from the PVS's own meters, so every figure is an estimate that PG&E's bill overrides.
"""

from __future__ import annotations

import logging
import sqlite3
import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import TARIFF_DIR
from .energy import (
    SITE_MAX_KW,
    Bucket,
    add_months,
    counter_deltas,
    distribute,
    local_date,
    long_date,
    midnight,
    span_buckets,
)
from .outage_fill import add_pieces, fill_outages
from .store import window_samples

log = logging.getLogger("solar_monitor.billing")

STANDARD_INCOME_TIER = 3
MONEY_HEADROOM = 1.1
PERIOD_LABELS = {"peak": "Peak", "off_peak": "Off-peak"}
BUCKET_DOLLAR_KEYS = ("savings", "net_cost", "without_solar", "bought", "solar_credit")
BUCKET_MONEY_KEYS = (*BUCKET_DOLLAR_KEYS, "money_estimated", "money_filled")
FILLED_MONEY_KEYS = ("without_solar", "net_cost")
HISTORY_TOTAL_KEYS = (*BUCKET_DOLLAR_KEYS, "baseline_credit", "fixed", "total_cost")
METER_SERIES = (
    ("solar", "production", "net_kwh"),
    ("imported", "consumption", "pos_kwh"),
    ("exported", "consumption", "neg_kwh"),
)
METER_PIECE_VALUES = {"solar": "solar", "imported": "imported", "exported": "exported"}


def _load(path: Path) -> dict:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _in_effect(entries: list[dict], day: date) -> dict | None:
    """The newest of ``entries`` (sorted by ``start``) that had started by ``day``."""
    return next((entry for entry in reversed(entries) if entry["start"] <= day), None)


@dataclass
class Household:
    """The plan details from the PG&E bill: ``BILLING_*`` in ``.env``."""

    utility: str = "pge"
    schedule: str = "e-tou-c"
    program: str = "nem2"
    provider: str = "bundled"
    true_up_month: str | None = None
    baseline_territory: str | None = None
    heat_source: str | None = None
    income_tier: int = STANDARD_INCOME_TIER
    medical_baseline: bool = False
    utility_users_tax_pct: float = 0.0
    seed: dict = field(default_factory=dict)

    @classmethod
    def from_config(cls, data: dict) -> Household:
        """The household from ``config.billing_from_env``, with its caveats logged once."""
        household = cls(**data)
        for caveat in household.caveats:
            log.warning("money estimates: %s", caveat)
        return household

    @property
    def caveats(self) -> list[str]:
        """What limits the estimates for this household, as shown on the money card."""
        notes = []
        if self.provider != "bundled":
            notes.append("These estimates assume PG&E supplies your power, so your real bill can differ.")
        if self.income_tier != STANDARD_INCOME_TIER or self.medical_baseline:
            notes.append(
                "These estimates use standard prices, without your CARE, FERA or Medical Baseline discount."
            )
        settings = {"baseline territory": self.baseline_territory, "heat source": self.heat_source}
        if defaults := [name for name, value in settings.items() if not value]:
            notes.append(f"Some settings use defaults ({', '.join(defaults)}).")
        return notes


class Tariff:
    """The rates for a household's schedule and NEM program, from the TOML files in ``tariffs/``."""

    def __init__(self, household: Household, directory: Path = TARIFF_DIR):
        folder = directory / household.utility
        self.household = household
        self.common = _load(folder / "common.toml")
        self.program = _load(folder / f"{household.program}.toml")
        self.schedule = _load(folder / f"{household.schedule}.toml")
        self.epochs = sorted(
            (e for e in self.schedule["epochs"] if e.get("status") == "verified"), key=lambda e: e["start"]
        )
        self.nbcs = sorted(
            (e for e in self.common["nbc"] if e.get("status") != "provisional"), key=lambda e: e["start"]
        )
        self.summer_start, self.summer_end = self.schedule["schedule"]["summer"]
        self.peak_start, self.peak_end = self.schedule["schedule"]["peak_hours"]
        self.label = self.schedule["schedule"].get("label", household.schedule.upper())

    @property
    def review_by(self) -> date:
        """When to check the rates again. A late NSC rate doesn't count: it is shown as estimated."""
        return min(self.common["review_by"], self.schedule["review_by"])

    @property
    def rates_as_of(self) -> date:
        return self.epochs[-1]["start"]

    def epoch(self, day: date) -> dict | None:
        return _in_effect(self.epochs, day)

    def nbc(self, day: date) -> float:
        """Non-bypassable charge ($/kWh); Medical Baseline leaves out the Wildfire Fund part."""
        entry = _in_effect(self.nbcs, day)
        key = "total_medical_baseline" if self.household.medical_baseline else "total_non_care"
        return entry[key] if entry else 0.0

    def season(self, day: date) -> str:
        return "summer" if self.summer_start <= day.strftime("%m-%d") <= self.summer_end else "winter"

    def period(self, hour: int) -> str:
        """``peak`` or ``off_peak`` for a local hour, the same on weekends and holidays."""
        return "peak" if self.peak_start <= hour < self.peak_end else "off_peak"

    def rate(self, moment: datetime) -> float | None:
        """The price ($/kWh) at a local time, or None before the first known rates."""
        epoch = self.epoch(moment.date())
        if epoch is None:
            return None
        return epoch["rates"][f"{self.season(moment.date())}_{self.period(moment.hour)}"]

    def baseline_daily_kwh(self, day: date) -> float:
        """Baseline allowance (kWh) for one day.

        A territory's row is [summer basic, winter basic, summer all-electric, winter all-electric].
        """
        table = self.schedule.get("baseline_quantities", {})
        row = table.get((self.household.baseline_territory or "X").upper())
        if not row:
            return 0.0
        heat = 2 if (self.household.heat_source or "B").upper() == "H" else 0
        return row[heat + (0 if self.season(day) == "summer" else 1)]

    def fixed_per_day(self, day: date) -> float:
        """Base Services Charge ($) for one day, with city tax. Solar credit can't reduce it."""
        epoch = self.epoch(day)
        if epoch is None:
            return 0.0
        charge = epoch.get("base_services_per_day", {}).get(f"tier{self.household.income_tier}", 0.0)
        return charge * (1 + self.household.utility_users_tax_pct / 100)

    def nsc_rate(self, month: str | None) -> tuple[float | None, bool]:
        """The NSC rate ($/kWh) for a true-up month, or the latest posted one, and whether it is that one."""
        rates = self.program.get("nsc", {}).get("rates", [])
        if not rates:
            return None, True
        for entry in rates:
            if entry["true_up_month"] == month:
                return entry["rate"], False
        return rates[-1]["rate"], True


@dataclass
class Hour:
    """One local clock hour of energy (kWh) and money ($), before monthly and annual effects (spec 2.7).

    ``baseline`` is the hour's share of its month's baseline credit; the hour's money leaves it out.
    ``filled`` means that PG&E's hourly data gave the hour its share of a logger outage.
    """

    start: int
    rate: float
    nbc: float
    solar: float
    imported: float
    exported: float
    estimated: bool
    baseline: float = 0.0
    filled: bool = False

    @property
    def net(self) -> float:
        return self.imported - self.exported

    @property
    def net_import(self) -> float:
        return max(self.net, 0.0)

    @property
    def net_export(self) -> float:
        return max(-self.net, 0.0)

    @property
    def home(self) -> float:
        return self.solar + self.imported - self.exported

    @property
    def without_solar(self) -> float:
        """What the home's use would have cost with no panels."""
        return self.home * self.rate

    @property
    def net_cost(self) -> float:
        """Energy cost with solar: bought minus export credit."""
        return self.bought - self.solar_credit

    @property
    def savings(self) -> float:
        return self.without_solar - self.net_cost

    @property
    def solar_credit(self) -> float:
        return self.net_export * (self.rate - self.nbc)

    @property
    def bought(self) -> float:
        return self.net_import * self.rate


def has_grid_meter(conn: sqlite3.Connection) -> bool:
    """Whether the consumption meter reports gross import and export, which money needs."""
    row = conn.execute(
        "SELECT 1 FROM meter_readings WHERE role = 'consumption' AND pos_kwh IS NOT NULL LIMIT 1"
    ).fetchone()
    return row is not None


def hours(
    conn: sqlite3.Connection, tariff: Tariff, tz: ZoneInfo, first_day: date, last_day: date
) -> list[Hour]:
    """The priced clock hours that have data between two local dates (inclusive).

    A logger outage is shared over its hours by PG&E's hourly data (``outage_fill``), or evenly by time
    and marked estimated while PG&E has none for it.
    """
    buckets = span_buckets("day", first_day, last_day, tz)
    if not buckets:
        return []
    start, end = buckets[0].start, buckets[-1].end
    deltas = {}
    for series, role, column in METER_SERIES:
        samples = window_samples(conn, "meter_readings", "msmt", (column,), start, end, "role = ?", (role,))
        deltas[series] = counter_deltas(samples, True, SITE_MAX_KW)
    filled = fill_outages(conn, *deltas.values())
    for series, _, _ in METER_SERIES:
        distribute([d for d in deltas[series] if d[:2] not in filled], buckets, series, spread_gaps=True)
    add_pieces(filled, buckets, METER_PIECE_VALUES, spread_gaps=True)
    result: list[Hour] = []
    for bucket in buckets:
        if "imported" not in bucket.values and "exported" not in bucket.values:
            continue
        moment = datetime.fromtimestamp(bucket.start, tz)
        rate = tariff.rate(moment)
        if rate is None:
            continue
        result.append(
            Hour(
                start=bucket.start,
                rate=rate,
                nbc=tariff.nbc(moment.date()),
                solar=bucket.values.get("solar", 0.0),
                imported=bucket.values.get("imported", 0.0),
                exported=bucket.values.get("exported", 0.0),
                estimated=bucket.estimated,
                filled=bool(bucket.filled),
            )
        )
    apply_baseline(tariff, tz, result)
    return result


def baseline_periods(
    tariff: Tariff, tz: ZoneInfo, items: list[Hour]
) -> list[tuple[list[Hour], float, float]]:
    """The hours of each month, split where rates or season change, with their allowance and credit.

    The allowance (kWh) counts only days that have data; the credit is in $/kWh.
    """
    groups: dict[tuple, list[Hour]] = {}
    for hour in items:
        day = local_date(hour.start, tz)
        epoch = tariff.epoch(day)
        groups.setdefault((day.year, day.month, epoch["start"], tariff.season(day)), []).append(hour)
    periods = []
    for group in groups.values():
        days = {local_date(h.start, tz) for h in group}
        allowance = sum(tariff.baseline_daily_kwh(day) for day in days)
        credit = tariff.epoch(next(iter(days))).get("baseline_credit", 0.0)
        periods.append((group, allowance, credit))
    return periods


def counterfactual_baseline(tariff: Tariff, tz: ZoneInfo, items: list[Hour]) -> float:
    """The baseline credit ($) the same home would get with no solar (spec 2.6)."""
    return sum(
        credit * min(sum(h.home for h in group), allowance)
        for group, allowance, credit in baseline_periods(tariff, tz, items)
    )


def apply_baseline(tariff: Tariff, tz: ZoneInfo, items: list[Hour]) -> None:
    """Set each hour's share of the baseline credit (``Hour.baseline``), in proportion to its net use.

    Net use earns the credit up to the allowance, and net export is charged it up to the allowance.
    """
    for group, allowance, credit in baseline_periods(tariff, tz, items):
        total = sum(h.net for h in group)
        if abs(total) < 1e-9:
            continue
        share = credit * max(-allowance, min(total, allowance)) / total
        for hour in group:
            hour.baseline = share * hour.net


def cents(dollars: float) -> float:
    """An amount rounded to whole cents, and never -0.0, which the page would print as "-$0.00"."""
    return round(dollars, 2) + 0.0


def _dollars(items: list[Hour], keys: tuple[str, ...]) -> dict[str, float]:
    """The hours' totals for these ``Hour`` properties, in dollars and cents."""
    return {key: cents(sum(getattr(hour, key) for hour in items)) for key in keys}


def fixed_charge(tariff: Tariff, tz: ZoneInfo, items: list[Hour]) -> float:
    """Base Services Charge for every local day that has priced hours."""
    days = {local_date(h.start, tz) for h in items}
    return cents(sum(tariff.fixed_per_day(day) for day in days))


def price_now(tariff: Tariff, tz: ZoneInfo, now_ts: int) -> dict:
    """The current price period, its rate, and when it ends."""
    moment = datetime.fromtimestamp(now_ts, tz)
    period = tariff.period(moment.hour)
    change_hour = tariff.peak_end if period == "peak" else tariff.peak_start
    until = moment.replace(hour=change_hour, minute=0, second=0, microsecond=0)
    if moment.hour >= tariff.peak_end:
        until += timedelta(days=1)
    return {"period": period, "rate": tariff.rate(moment), "until": int(until.timestamp())}


def periods_today(tariff: Tariff) -> list[dict]:
    """Today's price periods in order, as ``HH:MM`` local times."""
    start, end = f"{tariff.peak_start:02d}:00", f"{tariff.peak_end:02d}:00"
    spans = (("00:00", start, "off_peak"), (start, end, "peak"), (end, "24:00", "off_peak"))
    return [
        {"start": first, "end": last, "period": period, "label": PERIOD_LABELS[period]}
        for first, last, period in spans
    ]


def true_up(conn: sqlite3.Connection, tariff: Tariff, tz: ZoneInfo, now_ts: int) -> dict | None:
    """Where the solar year stands if the true-up were today (spec 2.9).

    None without the true-up month and a bill to start from: a balance of only the logged days would
    look definitive. A bill from before the last true-up no longer counts. The NSC pays the fees in
    ``estimated_due`` first, and ``nsc_paid_out`` is what is left of it. ``partial`` means that days
    between ``logger_from`` (the day after the bill) and ``since`` (the first logged hour) are missing.
    """
    household = tariff.household
    if not household.true_up_month or not household.seed:
        return None
    end_month = date.fromisoformat(f"{household.true_up_month}-01")
    today = local_date(now_ts, tz)
    while add_months(end_month, 1) <= today:
        end_month = add_months(end_month, 12)
    period_start = add_months(end_month, -11)
    seed = household.seed
    logger_from = seed["period_end"] + timedelta(days=1)
    if logger_from <= period_start:
        seed, logger_from = {}, period_start
    priced = hours(conn, tariff, tz, logger_from, today)

    tax_rate = household.utility_users_tax_pct / 100
    surcharge = tariff.common["state_surcharge"]["rate_per_kwh"]
    ytd_nem = seed.get("ytd_nem_before_taxes", 0.0) + sum(h.net_cost - h.baseline for h in priced)
    ytd_nbc = seed.get("ytd_nbc", 0.0) + sum(h.net_import * h.nbc for h in priced)
    ytd_mdc = seed.get("ytd_mdc", 0.0)
    ytd_kwh = seed.get("ytd_net_kwh", 0.0) + sum(h.net for h in priced)
    floor = max(ytd_nbc, ytd_mdc)
    due_pretax = max(ytd_nem, floor) - ytd_mdc
    due_taxed = due_pretax * (1 + tax_rate) + surcharge * sum(h.net_import for h in priced)
    nsc_rate, nsc_estimated = tariff.nsc_rate(f"{end_month:%Y-%m}")
    nsc = max(0.0, -ytd_kwh) * nsc_rate if nsc_rate and household.provider == "bundled" else 0.0
    return {
        "month": f"{end_month:%B %Y}",
        "logger_from": midnight(logger_from, tz),
        "since": priced[0].start if priced else None,
        "balance": cents(ytd_nem),
        "estimated_due": cents(max(0.0, due_taxed - nsc)),
        "credit_may_expire": cents(max(0.0, floor - ytd_nem)),
        "nsc_paid_out": cents(max(0.0, nsc - due_taxed)),
        "surplus_rate_estimated": nsc_estimated,
        "partial": not priced or priced[0].start > midnight(logger_from, tz) + 86400,
    }


def money(conn: sqlite3.Connection, household: Household, tz: ZoneInfo, now_ts: int) -> dict | None:
    """Everything Home's money card shows, or None without a grid meter.

    Today's amounts are None (unknown, not $0) while today has no readings.
    """
    if not has_grid_meter(conn):
        return None
    tariff = Tariff(household)
    today = local_date(now_ts, tz)
    today_hours = [h for h in hours(conn, tariff, tz, today, today) if h.start <= now_ts]
    totals = _dollars(today_hours, BUCKET_DOLLAR_KEYS) if today_hours else {}
    since = long_date(tariff.rates_as_of)
    caveats = household.caveats
    if today > tariff.review_by:
        caveats.insert(0, "Prices may be out of date; PG&E usually changes them in January.")
    return {
        "saved_today": totals.get("savings"),
        "earned_today": totals.get("solar_credit"),
        "bought_today": totals.get("bought"),
        "net_cost_today": totals.get("net_cost"),
        "fixed_today": cents(tariff.fixed_per_day(today)),
        "price_now": price_now(tariff, tz, now_ts),
        "periods_today": periods_today(tariff),
        "true_up": true_up(conn, tariff, tz, now_ts),
        "note": f"Estimate using {tariff.label} (NEM 2.0) rates in effect since {since}.",
        "caveats": caveats,
    }


def bucket_money(
    conn: sqlite3.Connection, household: Household, tz: ZoneInfo, buckets: list[Bucket]
) -> tuple[list[dict | None], dict] | None:
    """Dollars for each history bucket, and their totals, or None without a grid meter.

    A bucket has ``BUCKET_MONEY_KEYS``, or is None without priced hours: ``money_estimated`` marks a logger
    outage shared out evenly, and ``money_filled`` is the part of its dollars that PG&E's hourly data
    shared out. The totals (``HISTORY_TOTAL_KEYS``) add up the unrounded hours, so they can differ from the
    buckets by a few cents, and are None (unknown, not $0) without priced hours.

    Only whole calendar months get the baseline correction (spec 2.7): ``baseline_credit``, taken off
    ``total_cost``, and ``without_solar`` less the credit a home with no solar would get. Otherwise
    ``baseline_credit`` is None.
    """
    if not buckets or not has_grid_meter(conn):
        return None
    tariff = Tariff(household)
    first = local_date(buckets[0].start, tz)
    last = local_date(buckets[-1].end - 1, tz)
    priced = hours(conn, tariff, tz, first, last)
    per_bucket: list[dict | None] = []
    for bucket in buckets:
        inside = [h for h in priced if bucket.start <= h.start < bucket.end]
        if not inside:
            per_bucket.append(None)
            continue
        filled = [h for h in inside if h.filled]
        per_bucket.append(
            {
                **_dollars(inside, BUCKET_DOLLAR_KEYS),
                "money_estimated": any(h.estimated for h in inside),
                "money_filled": _dollars(filled, FILLED_MONEY_KEYS) if filled else None,
            }
        )
    if not priced:
        return per_bucket, dict.fromkeys(HISTORY_TOTAL_KEYS)
    totals = {**_dollars(priced, BUCKET_DOLLAR_KEYS), "baseline_credit": None}
    if first.day == 1 and (last + timedelta(days=1)).day == 1:
        without_solar = sum(h.without_solar for h in priced) - counterfactual_baseline(tariff, tz, priced)
        with_solar = sum(h.net_cost - h.baseline for h in priced)
        totals["without_solar"] = cents(without_solar)
        totals["savings"] = cents(without_solar - with_solar)
        totals["baseline_credit"] = cents(sum(h.baseline for h in priced))
    totals["fixed"] = fixed_charge(tariff, tz, priced)
    totals["total_cost"] = cents(totals["net_cost"] - (totals["baseline_credit"] or 0.0) + totals["fixed"])
    return per_bucket, {key: totals[key] for key in HISTORY_TOTAL_KEYS}


def money_scale(per_bucket: list[dict | None]) -> dict | None:
    """The dollar axis that fits every bucket's bars, with ``MONEY_HEADROOM``, or None without dollars."""
    priced = [b for b in per_bucket if b]
    if not priced:
        return None
    top = max(max(b["without_solar"], b["net_cost"], 0.0) for b in priced)
    bottom = min(min(b["net_cost"], 0.0) for b in priced)
    return {"max_usd": cents(top * MONEY_HEADROOM), "min_usd": cents(bottom * MONEY_HEADROOM)}

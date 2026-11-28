"""Estimate PG&E NEM 2.0 money: savings, solar credit, and the running true-up balance.

Implements the bundled NEM2 rules researched in docs/pge-billing-spec.md (sections 1.3 and 2):

* Energy is netted per clock hour: ``N = import - export``. Hourly net imports cost
  the hour's time-of-use rate; hourly net exports are credited at that rate minus the
  non-bypassable charge (NBC), which solar credits cannot cancel.
* Savings per hour (before monthly and annual effects) is
  ``solar_kWh * rate - nbc * net_export_kWh``: what solar took off a bill on the same
  plan with no solar.
* Charges and credits accrue all year and settle at the annual true-up:
  ``due = max(year-to-date net charges, year-to-date NBCs)``; leftover credit is
  erased and a net annual surplus earns Net Surplus Compensation (NSC).
* The E-TOU-C baseline credit is applied per calendar month to net usage up to the
  allowance (default "clamp_symmetric" treatment in net-export months, unverified).

Energy comes from the meters' cumulative counters (gross import/export from the
consumption meter, production from the production meter), so every figure is an
estimate that PG&E's own meter and bill override.
"""

from __future__ import annotations

import sqlite3
import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .energy import (
    SITE_MAX_KW,
    Bucket,
    add_months,
    counter_deltas,
    distribute,
    local_date,
    midnight,
    span_buckets,
)
from .store import window_samples

TARIFF_DIR = Path(__file__).resolve().parent / "tariffs"
PERIOD_LABELS = {"peak": "Peak", "off_peak": "Off-peak"}
BUCKET_MONEY_KEYS = ("savings", "net_cost", "without_solar", "bought", "solar_credit")
HISTORY_TOTAL_KEYS = (*BUCKET_MONEY_KEYS, "baseline_credit", "fixed", "total_cost")
METER_SERIES = (
    ("solar", "production", "net_kwh"),
    ("imported", "consumption", "pos_kwh"),
    ("exported", "consumption", "neg_kwh"),
)


def _load(path: Path) -> dict:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _month_start(month: str) -> date:
    year, number = (int(part) for part in month.split("-"))
    return date(year, number, 1)


@dataclass
class Household:
    """Billing facts from the PG&E bill (``BILLING_*`` in ``.env``, parsed by ``config.billing_from_env``)."""

    utility: str = "pge"
    schedule: str = "e-tou-c"
    program: str = "nem2"
    provider: str = "bundled"
    true_up_month: str | None = None
    baseline_territory: str | None = None
    heat_source: str | None = None
    income_tier: int = 3
    medical_baseline: bool = False
    utility_users_tax_pct: float = 0.0
    seed: dict = field(default_factory=dict)

    @classmethod
    def from_config(cls, data: dict | None) -> Household:
        data = dict(data or {})
        seed = data.pop("seed", {}) or {}
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__ and v not in ("", None)}
        household = cls(**known, seed=seed)
        household.schedule = household.schedule.lower()
        household.program = household.program.lower()
        return household

    @property
    def defaults_used(self) -> list[str]:
        missing = []
        if not self.baseline_territory:
            missing.append("baseline territory")
        if not self.heat_source:
            missing.append("heat source")
        if not self.seed:
            missing.append("year-to-date NEM balance")
        return missing


class Tariff:
    """Rates for one utility schedule and NEM program, loaded from TOML files."""

    def __init__(self, household: Household, directory: Path = TARIFF_DIR):
        folder = directory / household.utility
        self.household = household
        self.common = _load(folder / "common.toml")
        self.program = _load(folder / f"{household.program}.toml")
        self.schedule = _load(folder / f"{household.schedule}.toml")
        self.epochs = sorted(
            (e for e in self.schedule["epochs"] if e.get("status") == "verified"), key=lambda e: e["start"]
        )
        self.nbcs = sorted(self.common["nbc"], key=lambda e: e["start"])
        summer = self.schedule["schedule"]["summer"]
        self.summer = (summer[0], summer[1])
        self.peak_start, self.peak_end = self.schedule["schedule"]["peak_hours"]
        self.label = self.schedule["schedule"].get("label", household.schedule.upper())

    @property
    def review_by(self) -> date:
        return min(self.common["review_by"], self.schedule["review_by"])

    @property
    def rates_as_of(self) -> date:
        return self.epochs[-1]["start"]

    def epoch(self, day: date) -> dict | None:
        current = None
        for epoch in self.epochs:
            if epoch["start"] <= day:
                current = epoch
        return current

    def nbc(self, day: date) -> float:
        value = 0.0
        key = "total_medical_baseline" if self.household.medical_baseline else "total_non_care"
        for entry in self.nbcs:
            if entry["start"] <= day:
                value = entry[key]
        return value

    def season(self, day: date) -> str:
        return "summer" if self.summer[0] <= day.strftime("%m-%d") <= self.summer[1] else "winter"

    def period(self, hour: int) -> str:
        return "peak" if self.peak_start <= hour < self.peak_end else "off_peak"

    def rate(self, moment: datetime) -> float | None:
        epoch = self.epoch(moment.date())
        if epoch is None:
            return None
        return epoch["rates"][f"{self.season(moment.date())}_{self.period(moment.hour)}"]

    def baseline_daily_kwh(self, day: date) -> float:
        table = self.schedule.get("baseline_quantities", {})
        row = table.get((self.household.baseline_territory or "X").upper())
        if not row:
            return 0.0
        heat = 2 if (self.household.heat_source or "B").upper() == "H" else 0
        return row[heat + (0 if self.season(day) == "summer" else 1)]

    def fixed_per_day(self, day: date) -> float:
        """Base Services Charge for one day (income tier from the bill), including city tax.

        PG&E bills it every month whatever the usage; solar credits cannot reduce it.
        """
        epoch = self.epoch(day)
        if epoch is None:
            return 0.0
        charge = epoch.get("base_services_per_day", {}).get(f"tier{self.household.income_tier}", 0.0)
        return charge * (1 + self.household.utility_users_tax_pct / 100)

    def max_rate(self, day: date) -> float | None:
        """Highest energy price on any hour under the rates in effect on ``day``."""
        epoch = self.epoch(day)
        return max(epoch["rates"].values()) if epoch else None

    def nsc_rate(self, month: str | None) -> tuple[float | None, bool]:
        """NSC rate for a true-up month, or the latest posted rate (flagged as estimated)."""
        rates = self.program.get("nsc", {}).get("rates", [])
        if not rates:
            return None, True
        for entry in rates:
            if entry["true_up_month"] == month:
                return entry["rate"], False
        return rates[-1]["rate"], True


@dataclass
class Hour:
    """One local clock hour of energy and money.

    ``baseline`` and ``baseline_without_solar`` are this hour's share of the
    baseline credit ($, positive = credit) on the actual net usage and on the
    home's usage as if there were no panels (see ``apply_baseline``).
    """

    start: int
    period: str
    rate: float
    nbc: float
    solar: float
    imported: float
    exported: float
    estimated: bool
    baseline: float = 0.0
    baseline_without_solar: float = 0.0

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
        """What the home's usage would have cost with no panels."""
        return self.home * self.rate - self.baseline_without_solar

    @property
    def net_cost(self) -> float:
        """Energy cost with solar: bought minus export credit, after the baseline credit."""
        return self.nem_charge - self.baseline

    @property
    def savings(self) -> float:
        return self.without_solar - self.net_cost

    @property
    def solar_credit(self) -> float:
        return self.net_export * (self.rate - self.nbc)

    @property
    def bought(self) -> float:
        return self.net_import * self.rate

    @property
    def nem_charge(self) -> float:
        return self.net_import * self.rate - self.net_export * (self.rate - self.nbc)


def has_grid_meter(conn: sqlite3.Connection) -> bool:
    """Money needs gross import/export, which only the consumption (net) meter provides."""
    row = conn.execute(
        "SELECT 1 FROM meter_readings WHERE role = 'consumption' AND pos_kwh IS NOT NULL LIMIT 1"
    ).fetchone()
    return row is not None


def hours(
    conn: sqlite3.Connection, tariff: Tariff, tz: ZoneInfo, first_day: date, last_day: date
) -> list[Hour]:
    """Priced local clock hours with data between two local dates (inclusive)."""
    buckets = span_buckets("day", first_day, last_day, tz)
    if not buckets:
        return []
    start, end = buckets[0].start, buckets[-1].end
    for series, role, column in METER_SERIES:
        samples = window_samples(conn, "meter_readings", "msmt", (column,), start, end, "role = ?", (role,))
        distribute(counter_deltas(samples, True, SITE_MAX_KW), buckets, series)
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
                period=tariff.period(moment.hour),
                rate=rate,
                nbc=tariff.nbc(moment.date()),
                solar=max(bucket.values.get("solar", 0.0), 0.0),
                imported=bucket.values.get("imported", 0.0),
                exported=bucket.values.get("exported", 0.0),
                estimated=bucket.estimated,
            )
        )
    apply_baseline(tariff, tz, result)
    return result


def apply_baseline(tariff: Tariff, tz: ZoneInfo, items: list[Hour]) -> None:
    """Share the baseline credit out over the hours, with and without solar.

    PG&E credits ``baseline_credit`` $/kWh on net usage up to the baseline
    allowance of each billing sub-period (month, rate epoch and season),
    symmetrically: net exports inside the allowance are charged that amount.
    The allowance counts the days that have data. Each hour gets the credit in
    proportion to its share of the sub-period's usage, so hour shares add up to
    the sub-period credit exactly.
    """
    groups: dict[tuple, list[Hour]] = {}
    for hour in items:
        day = local_date(hour.start, tz)
        epoch = tariff.epoch(day)
        groups.setdefault((day.year, day.month, epoch["start"], tariff.season(day)), []).append(hour)
    for group in groups.values():
        days = {local_date(h.start, tz) for h in group}
        allowance = sum(tariff.baseline_daily_kwh(day) for day in days)
        credit = tariff.epoch(next(iter(days))).get("baseline_credit", 0.0)
        for attr, field_name in (("net", "baseline"), ("home", "baseline_without_solar")):
            total = sum(getattr(h, attr) for h in group)
            if abs(total) < 1e-9:
                continue
            share = credit * max(-allowance, min(total, allowance)) / total
            for hour in group:
                setattr(hour, field_name, share * getattr(hour, attr))


def summarize(items: list[Hour]) -> dict:
    """Dollar totals for a set of hours (energy only; the fixed charge is separate)."""
    return {
        "savings": round(sum(h.savings for h in items), 2),
        "solar_credit": round(sum(h.solar_credit for h in items), 2),
        "bought": round(sum(h.bought for h in items), 2),
        "baseline_credit": round(sum(h.baseline for h in items), 2),
        "net_cost": round(sum(h.net_cost for h in items), 2),
        "without_solar": round(sum(h.without_solar for h in items), 2),
        "estimated": any(h.estimated for h in items),
    }


def fixed_charge(tariff: Tariff, tz: ZoneInfo, items: list[Hour]) -> float:
    """Base Services Charge for every local day that has priced hours."""
    days = {local_date(h.start, tz) for h in items}
    return round(sum(tariff.fixed_per_day(day) for day in days), 2)


def price_now(tariff: Tariff, tz: ZoneInfo, now_ts: int) -> dict:
    """The current price period, its rate, and when it ends."""
    moment = datetime.fromtimestamp(now_ts, tz)
    period = tariff.period(moment.hour)
    if period == "peak":
        until = moment.replace(hour=tariff.peak_end, minute=0, second=0, microsecond=0)
    elif moment.hour < tariff.peak_start:
        until = moment.replace(hour=tariff.peak_start, minute=0, second=0, microsecond=0)
    else:
        tomorrow = moment.date() + timedelta(days=1)
        until = datetime(tomorrow.year, tomorrow.month, tomorrow.day, tariff.peak_start, tzinfo=tz)
    return {
        "period": period,
        "label": f"{PERIOD_LABELS[period]} price",
        "rate": tariff.rate(moment),
        "until": int(until.timestamp()),
    }


def periods_today(tariff: Tariff) -> list[dict]:
    """Today's price periods in order, as ``HH:MM`` local times."""
    start, end = f"{tariff.peak_start:02d}:00", f"{tariff.peak_end:02d}:00"
    spans = (("00:00", start, "off_peak"), (start, end, "peak"), (end, "24:00", "off_peak"))
    return [
        {"start": first, "end": last, "period": period, "label": PERIOD_LABELS[period]}
        for first, last, period in spans
    ]


def true_up(conn: sqlite3.Connection, tariff: Tariff, tz: ZoneInfo, now_ts: int) -> dict | None:
    """The NEM2 position "if the true-up were today" for the current Relevant Period."""
    household = tariff.household
    if not household.true_up_month:
        return None
    end_month = _month_start(household.true_up_month)
    today = local_date(now_ts, tz)
    while add_months(end_month, 1) <= today:
        end_month = add_months(end_month, 12)
    period_start = add_months(end_month, -11)
    seed = household.seed or {}
    seed_end = seed.get("period_end")
    logger_from = max(period_start, seed_end + timedelta(days=1)) if seed_end else period_start
    priced = hours(conn, tariff, tz, logger_from, today)

    tax_rate = household.utility_users_tax_pct / 100
    surcharge = tariff.common["state_surcharge"]["rate_per_kwh"]
    logged_nem = sum(h.net_cost for h in priced)
    ytd_nem = seed.get("ytd_nem_before_taxes", 0.0) + logged_nem
    ytd_nbc = seed.get("ytd_nbc", 0.0) + sum(h.net_import * h.nbc for h in priced)
    ytd_mdc = seed.get("ytd_mdc", 0.0)
    ytd_kwh = seed.get("ytd_net_kwh", 0.0) + sum(h.net for h in priced)
    floor = max(ytd_nbc, ytd_mdc)
    due_pretax = max(ytd_nem, floor) - ytd_mdc
    forfeited = max(0.0, floor - ytd_nem)
    due_taxed = due_pretax * (1 + tax_rate) + surcharge * sum(h.net_import for h in priced)
    month_label = end_month.strftime("%Y-%m")
    nsc_rate, nsc_estimated = tariff.nsc_rate(month_label)
    nsc = max(0.0, -ytd_kwh) * nsc_rate if nsc_rate and household.provider == "bundled" else 0.0
    missing = not priced or priced[0].start > midnight(logger_from, tz) + 86400
    return {
        "month": end_month.strftime("%B %Y"),
        "period_start": period_start.isoformat(),
        "since": priced[0].start if priced else None,
        "balance": round(ytd_nem, 2),
        "due_before_surplus": round(due_taxed, 2),
        "estimated_due": round(max(0.0, due_taxed - nsc), 2),
        "net_after_surplus": round(due_taxed - nsc, 2),
        "credit_may_expire": round(forfeited, 2),
        "surplus_payment": round(nsc, 2),
        "surplus_rate_estimated": nsc_estimated,
        "partial": missing,
        "missing_from": logger_from.isoformat() if missing else None,
    }


def money(conn: sqlite3.Connection, household: Household, tz: ZoneInfo, now_ts: int) -> dict | None:
    """Everything the dashboard's money section needs, or None if it cannot be estimated."""
    if not has_grid_meter(conn):
        return None
    tariff = Tariff(household)
    today = local_date(now_ts, tz)
    today_hours = [h for h in hours(conn, tariff, tz, today, today) if h.start <= now_ts]
    totals = summarize(today_hours)
    fixed_today = tariff.fixed_per_day(today)
    stale = today > tariff.review_by
    notes = [
        f"Estimate using {tariff.label} (NEM 2.0) rates in effect since {tariff.rates_as_of:%B %-d, %Y}."
    ]
    if stale:
        notes.append("Our PG&E rate table may be out of date; rates usually change every January.")
    return {
        "currency": "USD",
        "saved_today": totals["savings"],
        "earned_today": totals["solar_credit"],
        "bought_today": totals["bought"],
        "baseline_credit_today": totals["baseline_credit"],
        "net_cost_today": totals["net_cost"],
        "without_solar_today": totals["without_solar"],
        "fixed_today": round(fixed_today, 2),
        "estimated": totals["estimated"],
        "price_now": price_now(tariff, tz, now_ts),
        "periods_today": periods_today(tariff),
        "true_up": true_up(conn, tariff, tz, now_ts),
        "rates_as_of": tariff.rates_as_of.isoformat(),
        "rates_stale": stale,
        "defaults_used": household.defaults_used,
        "note": " ".join(notes),
    }


def bucket_money(
    conn: sqlite3.Connection, household: Household, tz: ZoneInfo, buckets: list[Bucket]
) -> tuple[list[dict | None], dict] | None:
    """Dollars for each history bucket plus totals, or None without a grid meter.

    Each bucket gets ``savings``, ``net_cost``, ``without_solar``, ``bought`` and
    ``solar_credit`` (energy only), or None when it has no priced hours. Totals
    (``HISTORY_TOTAL_KEYS``, in that order) add ``baseline_credit``, ``fixed``
    (the Base Services Charge for days with data) and ``total_cost`` (energy plus
    fixed charge). With no priced hours at all every total is None (unknown, not $0).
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
        totals = summarize(inside)
        per_bucket.append({key: totals[key] for key in BUCKET_MONEY_KEYS})
    if not priced:
        return per_bucket, dict.fromkeys(HISTORY_TOTAL_KEYS)
    totals = summarize(priced)
    totals["fixed"] = fixed_charge(tariff, tz, priced)
    totals["total_cost"] = round(totals["net_cost"] + totals["fixed"], 2)
    return per_bucket, {key: totals[key] for key in HISTORY_TOTAL_KEYS}


def money_scale(household: Household, max_kwh: float | None, min_net_kwh: float | None, today: date):
    """Fixed dollar axis for history charts, derived from the fixed energy axis.

    No bucket can cost more than its usage at the highest price, so the top is
    ``max_kwh`` times the top rate. The bottom (net credit) reaches down to the
    largest net export ever logged at that rate, and at least half the top, so
    a sunny day never runs off the chart and days stay comparable.
    """
    if not max_kwh:
        return None
    top_rate = Tariff(household).max_rate(today)
    if top_rate is None:
        return None
    top = max_kwh * top_rate
    bottom = -max(top / 2, -(min_net_kwh or 0.0) * top_rate)
    return {"max_usd": round(top, 2), "min_usd": round(bottom, 2)}

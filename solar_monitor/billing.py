"""Estimate PG&E NEM 2.0 money: savings, solar credit, and the running true-up balance.

Implements the bundled NEM2 rules researched in docs/pge-billing-spec.md (sections 1.3 and 2):

* Energy is netted per clock hour: ``N = import - export``. Hourly net imports cost
  the hour's time-of-use rate; hourly net exports are credited at that rate minus the
  non-bypassable charge (NBC), which solar credits cannot cancel.
* Savings per hour (before monthly and annual effects) is
  ``solar_kWh * rate - nbc * net_export_kWh``: what solar took off a bill on the same
  plan with no solar. Daily figures stop there (spec 2.7's display rule), so days,
  weeks and months always add up.
* Charges and credits accrue all year and settle at the annual true-up:
  ``due = max(year-to-date net charges, year-to-date NBCs)``; leftover credit is
  erased and a net annual surplus earns Net Surplus Compensation (NSC).
* The E-TOU-C baseline credit is applied per calendar month to net usage up to the
  allowance (default "clamp_symmetric" treatment in net-export months, unverified).
  It appears only in whole-month totals and in the true-up balance; whole-month
  "Without solar" and "Saved" totals also take off the credit the same home would
  get with no solar (spec 2.7's ``dbase_m``).

Energy comes from the meters' cumulative counters (gross import/export from the
consumption meter, production from the production meter), so every figure is an
estimate that PG&E's own meter and bill override. A logger outage is shared over its
hours by PG&E's hourly data once PG&E has published them (``outage_fill``), and evenly
by time until then.
"""

from __future__ import annotations

import logging
import sqlite3
import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import match_plan, provider_name
from .energy import (
    GAP_SECONDS,
    SITE_MAX_KW,
    Bucket,
    add_months,
    counter_deltas,
    distribute,
    local_date,
    midnight,
    span_buckets,
)
from .outage_fill import Piece, add_pieces, edge_deltas, fill_outage
from .store import window_samples

log = logging.getLogger("solar_monitor.billing")

TARIFF_DIR = Path(__file__).resolve().parent / "tariffs"
STANDARD_INCOME_TIER = 3
MONEY_HEADROOM = 1.1
PERIOD_LABELS = {"peak": "Peak", "off_peak": "Off-peak"}
BUCKET_DOLLAR_KEYS = ("savings", "net_cost", "without_solar", "bought", "solar_credit")
BUCKET_MONEY_KEYS = (*BUCKET_DOLLAR_KEYS, "money_estimated", "money_filled")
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
    def from_config(cls, data: dict | None, directory: Path = TARIFF_DIR) -> Household | None:
        """The household, or None (money off) when no rate table matches its plan.

        Each problem is logged once, here at startup, naming the ``BILLING_*``
        value to fix; an unreadable true-up month only hides the true-up.
        """
        data = dict(data or {})
        seed = data.pop("seed", {}) or {}
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__ and v not in ("", None)}
        household = cls(**known, seed=seed)
        household.provider = provider_name(household.provider)
        utilities = [p.name for p in directory.iterdir() if (p / "common.toml").is_file()]
        if not household._match("BILLING_UTILITY", "utility", directory, utilities):
            return None
        folder = directory / household.utility
        plans = [p.stem for p in folder.glob("*.toml") if p.stem != "common"]
        for variable, name in (("BILLING_SCHEDULE", "schedule"), ("BILLING_PROGRAM", "program")):
            if not household._match(variable, name, folder, plans):
                return None
        if household.true_up_month:
            try:
                _month_start(household.true_up_month)
            except ValueError:
                log.warning("ignoring BILLING_TRUE_UP_MONTH = %r: expected YYYY-MM", household.true_up_month)
                household.true_up_month = None
        for caveat in household.caveats:
            log.warning("money estimates: %s", caveat)
        return household

    def _match(self, variable: str, name: str, folder: Path, names: list[str]) -> bool:
        """Spell ``name`` as its rate table does (``config.match_plan``), or log why money is off."""
        value = getattr(self, name)
        match = match_plan(value, names)
        if match is None:
            log.warning(
                "%s = %r has no rate table in %s (known: %s); money estimates are off",
                variable,
                value,
                folder,
                ", ".join(sorted(names)) or "none",
            )
            return False
        setattr(self, name, match)
        return True

    @property
    def defaults_used(self) -> list[str]:
        missing = []
        if not self.baseline_territory:
            missing.append("baseline territory")
        if not self.heat_source:
            missing.append("heat source")
        return missing

    @property
    def caveats(self) -> list[str]:
        """Plain-language limits of the estimates for this household, shown on the money card."""
        notes = []
        if self.provider != "bundled":
            notes.append("These estimates assume PG&E supplies your power, so your real bill can differ.")
        if self.income_tier != STANDARD_INCOME_TIER or self.medical_baseline:
            notes.append(
                "These estimates use standard prices, without your CARE, FERA or Medical Baseline discount."
            )
        if self.defaults_used:
            notes.append(f"Some settings use defaults ({', '.join(self.defaults_used)}).")
        return notes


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
        self.nbcs = sorted(
            (e for e in self.common["nbc"] if e.get("status") != "provisional"), key=lambda e: e["start"]
        )
        summer = self.schedule["schedule"]["summer"]
        self.summer = (summer[0], summer[1])
        self.peak_start, self.peak_end = self.schedule["schedule"]["peak_hours"]
        self.label = self.schedule["schedule"].get("label", household.schedule.upper())

    @property
    def review_by(self) -> date:
        """When to check the rates again (spec 7.4): the earlier of the common and schedule files.

        The program file is left out: a missing NSC month is flagged as an estimated rate.
        """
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
        """Non-bypassable charge ($/kWh) on ``day``, from the latest ``[[nbc]]`` entry in common.toml.

        ``total_medical_baseline`` there is derived: ``total_non_care`` minus the Wildfire Fund Charge,
        which Medical Baseline customers do not pay.
        """
        value = 0.0
        key = "total_medical_baseline" if self.household.medical_baseline else "total_non_care"
        for entry in self.nbcs:
            if entry["start"] <= day:
                value = entry[key]
        return value

    def season(self, day: date) -> str:
        return "summer" if self.summer[0] <= day.strftime("%m-%d") <= self.summer[1] else "winter"

    def period(self, hour: int) -> str:
        """``peak`` or ``off_peak`` for a local hour; peak applies every day, weekends and holidays too."""
        return "peak" if self.peak_start <= hour < self.peak_end else "off_peak"

    def rate(self, moment: datetime) -> float | None:
        epoch = self.epoch(moment.date())
        if epoch is None:
            return None
        return epoch["rates"][f"{self.season(moment.date())}_{self.period(moment.hour)}"]

    def baseline_daily_kwh(self, day: date) -> float:
        """Baseline allowance (kWh) for one day.

        Each territory row in the schedule's ``baseline_quantities`` is [summer basic, winter basic,
        summer all-electric, winter all-electric].
        """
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
    """One local clock hour of energy and money (spec 2.7: before monthly and annual effects).

    ``baseline`` is this hour's share of its month's baseline credit ($, positive =
    credit; see ``apply_baseline``). It is kept apart from the hour's money and
    counts only in whole-month totals and the true-up. ``filled`` is the share of the
    hour (0 to 1, by time) whose energy came from filling a logger outage with PG&E's
    hourly data (``outage_fill``).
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
    filled: float = 0.0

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
    """Money needs gross import/export, which only the consumption (net) meter provides."""
    row = conn.execute(
        "SELECT 1 FROM meter_readings WHERE role = 'consumption' AND pos_kwh IS NOT NULL LIMIT 1"
    ).fetchone()
    return row is not None


def hours(
    conn: sqlite3.Connection, tariff: Tariff, tz: ZoneInfo, first_day: date, last_day: date
) -> list[Hour]:
    """Priced local clock hours with data between two local dates (inclusive).

    A logger outage that PG&E's hourly data covers is shared over its whole clock hours by that
    data (``_fill_outages``); the hours it covers only partly, and any other outage, are spread
    evenly by time and estimated.
    """
    buckets = span_buckets("day", first_day, last_day, tz)
    if not buckets:
        return []
    start, end = buckets[0].start, buckets[-1].end
    deltas = {}
    for series, role, column in METER_SERIES:
        samples = window_samples(conn, "meter_readings", "msmt", (column,), start, end, "role = ?", (role,))
        deltas[series] = counter_deltas(samples, True, SITE_MAX_KW)
    filled = _fill_outages(conn, deltas)
    for series, _, _ in METER_SERIES:
        distribute([d for d in deltas[series] if d[:2] not in filled], buckets, series, spread_gaps=True)
    filled_seconds = [0] * len(buckets)
    for pieces in filled.values():
        add_pieces([p for p in pieces if p.whole], buckets, METER_PIECE_VALUES, filled_seconds)
        for series, name in METER_PIECE_VALUES.items():
            distribute(edge_deltas(pieces, name), buckets, series, gap_seconds=0, spread_gaps=True)
    result: list[Hour] = []
    for bucket, seconds in zip(buckets, filled_seconds, strict=True):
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
                filled=min(seconds / (bucket.end - bucket.start), 1.0),
            )
        )
    apply_baseline(tariff, tz, result)
    return result


def _fill_outages(
    conn: sqlite3.Connection, deltas: dict[str, list[tuple[int, int, float]]]
) -> dict[tuple[int, int], list[Piece]]:
    """The outages (intervals over ``GAP_SECONDS`` in all three meter series) that PG&E's hours can fill.

    Both meters report at the same moments, so an outage is the same interval in every series.
    """
    solar, imported, exported = (
        {(t0, t1): kwh for t0, t1, kwh in deltas[series] if t1 - t0 > GAP_SECONDS}
        for series in ("solar", "imported", "exported")
    )
    filled = {}
    for key, kwh in solar.items():
        if key in imported and key in exported:
            pieces = fill_outage(conn, key[0], key[1], kwh, imported=imported[key], exported=exported[key])
            if pieces is not None:
                filled[key] = pieces
    return filled


def baseline_periods(
    tariff: Tariff, tz: ZoneInfo, items: list[Hour]
) -> list[tuple[list[Hour], float, float]]:
    """The hours of each baseline sub-period (month, rate epoch and season) with its allowance and credit.

    The allowance (kWh) counts the days that have data; the credit is $/kWh.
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
    """The baseline credit the same home would get with no solar, ``c * min(L, A)`` per sub-period.

    Spec 2.6: ``L`` is the sub-period's home use and ``A`` its allowance.
    """
    return sum(
        credit * min(sum(h.home for h in group), allowance)
        for group, allowance, credit in baseline_periods(tariff, tz, items)
    )


def apply_baseline(tariff: Tariff, tz: ZoneInfo, items: list[Hour]) -> None:
    """Share the baseline credit out over the hours (``Hour.baseline``).

    PG&E credits ``baseline_credit`` $/kWh on net usage up to the baseline
    allowance of each billing sub-period (``baseline_periods``), symmetrically:
    net exports inside the allowance are charged that amount. Each hour gets the credit in
    proportion to its share of the sub-period's net usage, so hour shares add up
    to the sub-period credit exactly.
    """
    for group, allowance, credit in baseline_periods(tariff, tz, items):
        total = sum(h.net for h in group)
        if abs(total) < 1e-9:
            continue
        share = credit * max(-allowance, min(total, allowance)) / total
        for hour in group:
            hour.baseline = share * hour.net


def summarize(items: list[Hour]) -> dict:
    """Dollar totals for a set of hours (energy only; the fixed charge is separate)."""
    return {
        "savings": round(sum(h.savings for h in items), 2),
        "solar_credit": round(sum(h.solar_credit for h in items), 2),
        "bought": round(sum(h.bought for h in items), 2),
        "baseline_credit": round(sum(h.baseline for h in items), 2),
        "net_cost": round(sum(h.net_cost for h in items), 2),
        "without_solar": round(sum(h.without_solar for h in items), 2),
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
    """The NEM2 position "if the true-up were today" for the current Relevant Period.

    None without the true-up month or a seed from the bill (spec 2.12: a balance of
    logged days only would look definitive). A seed from an earlier Relevant
    Period is ignored once the true-up has passed.

    ``surplus_payment`` is the whole NSC, which first pays the fees in
    ``estimated_due``; ``nsc_paid_out`` is what is left of it for PG&E to pay out
    (spec 2.9). ``partial`` means the days from ``logger_from`` (the day after the
    seed's statement, as a timestamp) to ``since`` (the first logged hour) are missing.
    """
    household = tariff.household
    if not household.true_up_month or not household.seed:
        return None
    end_month = _month_start(household.true_up_month)
    today = local_date(now_ts, tz)
    while add_months(end_month, 1) <= today:
        end_month = add_months(end_month, 12)
    period_start = add_months(end_month, -11)
    seed = household.seed
    seed_end = seed.get("period_end")
    if seed_end and seed_end < period_start:
        seed, seed_end = {}, None
    logger_from = max(period_start, seed_end + timedelta(days=1)) if seed_end else period_start
    priced = hours(conn, tariff, tz, logger_from, today)

    tax_rate = household.utility_users_tax_pct / 100
    surcharge = tariff.common["state_surcharge"]["rate_per_kwh"]
    logged_nem = sum(h.net_cost - h.baseline for h in priced)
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
        "logger_from": midnight(logger_from, tz),
        "since": priced[0].start if priced else None,
        "balance": round(ytd_nem, 2),
        "estimated_due": round(max(0.0, due_taxed - nsc), 2),
        "credit_may_expire": round(forfeited, 2),
        "surplus_payment": round(nsc, 2),
        "nsc_paid_out": round(max(0.0, nsc - due_taxed), 2),
        "surplus_rate_estimated": nsc_estimated,
        "partial": missing,
    }


def money(conn: sqlite3.Connection, household: Household, tz: ZoneInfo, now_ts: int) -> dict | None:
    """Everything the dashboard's money section needs, or None if it cannot be estimated.

    Today's amounts are None (unknown, not $0) while today has no readings.
    ``caveats`` are short limits of the estimates that the card shows in plain view.
    """
    if not has_grid_meter(conn):
        return None
    tariff = Tariff(household)
    today = local_date(now_ts, tz)
    today_hours = [h for h in hours(conn, tariff, tz, today, today) if h.start <= now_ts]
    totals = summarize(today_hours) if today_hours else {}
    note = f"Estimate using {tariff.label} (NEM 2.0) rates in effect since {tariff.rates_as_of:%B %-d, %Y}."
    caveats = list(household.caveats)
    if today > tariff.review_by:
        caveats.insert(0, "Prices may be out of date; PG&E usually changes them in January.")
    return {
        "currency": "USD",
        "saved_today": totals.get("savings"),
        "earned_today": totals.get("solar_credit"),
        "bought_today": totals.get("bought"),
        "net_cost_today": totals.get("net_cost"),
        "fixed_today": round(tariff.fixed_per_day(today), 2),
        "price_now": price_now(tariff, tz, now_ts),
        "periods_today": periods_today(tariff),
        "true_up": true_up(conn, tariff, tz, now_ts),
        "note": note,
        "caveats": caveats,
    }


def bucket_money(
    conn: sqlite3.Connection, household: Household, tz: ZoneInfo, buckets: list[Bucket]
) -> tuple[list[dict | None], dict] | None:
    """Dollars for each history bucket plus totals, or None without a grid meter.

    Each bucket gets ``BUCKET_DOLLAR_KEYS`` (energy only, before the baseline
    credit), ``money_estimated`` (some of its hours share out energy from a
    logger outage evenly) and ``money_filled`` (the part of each of those dollars
    that comes from hours filled with PG&E's hourly data, or None without one), or
    None when it has no priced hours. Totals
    (``HISTORY_TOTAL_KEYS``, in that order) are those dollars summed over the
    unrounded hours, so they can differ by a few cents from the sum of the
    rounded buckets. When the buckets cover whole calendar months, spec 2.7's
    baseline correction is added: ``baseline_credit`` is the actual credit (else
    None), ``without_solar`` drops the credit the home would get with no solar,
    and ``savings`` is ``without_solar`` minus ``net_cost`` after
    ``baseline_credit``. ``fixed`` is the Base Services Charge for days with data
    and ``total_cost`` is energy after the baseline credit plus the fixed charge.
    With no priced hours at all every total is None (unknown, not $0).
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
        per_bucket.append(
            {
                **{key: totals[key] for key in BUCKET_DOLLAR_KEYS},
                "money_estimated": any(h.estimated for h in inside),
                "money_filled": _filled_money(inside),
            }
        )
    if not priced:
        return per_bucket, dict.fromkeys(HISTORY_TOTAL_KEYS)
    totals = summarize(priced)
    if first.day == 1 and (last + timedelta(days=1)).day == 1:
        without_solar = sum(h.without_solar for h in priced) - counterfactual_baseline(tariff, tz, priced)
        with_solar = sum(h.net_cost - h.baseline for h in priced)
        totals["without_solar"] = round(without_solar, 2)
        totals["savings"] = round(without_solar - with_solar, 2)
    else:
        totals["baseline_credit"] = None
    totals["fixed"] = fixed_charge(tariff, tz, priced)
    totals["total_cost"] = round(totals["net_cost"] - (totals["baseline_credit"] or 0.0) + totals["fixed"], 2)
    return per_bucket, {key: totals[key] for key in HISTORY_TOTAL_KEYS}


def _filled_money(items: list[Hour]) -> dict | None:
    """The dollars (``BUCKET_DOLLAR_KEYS``) of the filled share of these hours, or None without one."""
    filled = [h for h in items if h.filled > 0]
    if not filled:
        return None
    return {key: round(sum(getattr(h, key) * h.filled for h in filled), 2) for key in BUCKET_DOLLAR_KEYS}


def money_scale(per_bucket: list[dict | None]) -> dict | None:
    """Dollar axis for a history chart, fitted to this period's buckets with ``MONEY_HEADROOM`` to spare.

    The top is the dearest bucket without solar; the bottom is the biggest credit
    (a negative cost), or zero. None when no bucket has dollars.
    """
    priced = [b for b in per_bucket if b]
    if not priced:
        return None
    top = max(max(b["without_solar"], b["net_cost"], 0.0) for b in priced)
    bottom = min(min(b["net_cost"], 0.0) for b in priced)
    return {"max_usd": round(top * MONEY_HEADROOM, 2), "min_usd": round(bottom * MONEY_HEADROOM, 2)}

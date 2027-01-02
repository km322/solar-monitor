"""The ``BILLING_*`` settings that a PG&E bill prints, read from the PDF that pge.com gives.

Only what the bill says in one clear way counts. The labels are those of a NEM 2.0 bill of October 2026.
"""

from __future__ import annotations

import contextlib
import re

from .billing import Household, Tariff
from .config import BILLING_FIELDS, SEED_FIELDS
from .pdf import page_texts

AMOUNT = r"\$?[\d,]+\.\d\d"
PATTERNS = {
    "BILLING_UTILITY": r"www\.(pge)\.com/MyEnergy",
    "BILLING_SCHEDULE": r"Rate Schedule: (Time-of-Use \([^()]+\)|\S+)",
    "BILLING_PROGRAM": r"Enrolled Programs\b.{1,300}?Net Energy Metering \((NEM\w+)\)",
    "BILLING_PROVIDER": (
        r"(?:Details of|electricity directly from) ([^:/$]{2,40}?)"
        r"(?: Electric Generation Charges|, a portion of your electric charges)"
    ),
    "BILLING_TRUE_UP_MONTH": r"True-Up statement \((\d\d/\d{4})\)",
    "BILLING_BASELINE_TERRITORY": r"Baseline Territory ([A-Z]) Heat Source",
    "BILLING_HEAT_SOURCE": r"Heat Source ([A-Z]) - ",
    "BILLING_INCOME_TIER": r"Base Services Charge \d+ days? @ \$(\d\.\d+)",
    "BILLING_MEDICAL_BASELINE": r"Enrolled Programs:(?:\D|NEM\d){1,300}?(Medical)",
    "BILLING_UTILITY_USERS_TAX_PCT": r"Utility Users.{0,2} Tax \(([\d.]+)%\)",
    "BILLING_SEED_PERIOD_END": r"(\d\d/\d\d/\d{4})(?: -?\$?[\d,.]+)++ TOTAL(?: -?[\d,]+){3} -?\$",
    "BILLING_SEED_YTD_NEM_BEFORE_TAXES": rf"YTD NEM Charges Before Taxes (-?{AMOUNT})",
    "BILLING_SEED_YTD_NBC": rf"YTD State Mandated Non-Bypassable Charges ({AMOUNT})",
    "BILLING_SEED_YTD_MDC": rf"Total Electric Minimum Delivery Charges -?({AMOUNT})",
    "BILLING_SEED_YTD_NET_KWH": r"TOTAL(?: -?[\d,]+){2} (-?[\d,]+) -?\$",
}
WORDINGS = {"Time-of-Use (Peak Pricing 4 - 9 p.m. Every Day)": "E-TOU-C", "Medical": "true"}
"""The setting for what the bill prints in other words."""


def read_bill(data: bytes) -> dict[str, str]:
    """The settings that the bill prints, by variable. ValueError says why the whole bill can't be used."""
    try:
        pages = page_texts(data)
    except ValueError:
        pages = []
    text = " ".join(page for page in pages if "Details of Gas Charges" not in page)
    if not re.search(PATTERNS["BILLING_UTILITY"], text):
        raise ValueError("This is not a PG&E bill as pge.com gives it. A scan or a printout can't be read.")
    if not re.search(r"Enrolled Programs\b.{1,300}?Net Energy Metering", text):
        raise ValueError("This bill is not for Net Energy Metering, the only program with estimates.")
    found = _settings(text)
    schedules = re.findall(PATTERNS["BILLING_SCHEDULE"], text)
    if schedules and "BILLING_SCHEDULE" not in found:
        raise ValueError(f"This bill has the rate schedule {schedules[0]}, which has no estimates yet.")
    if "BILLING_SEED_YTD_NBC" in found and "Total Electric Minimum Delivery Charges" not in text:
        found["BILLING_SEED_YTD_MDC"] = "0"
    if not SEED_FIELDS.keys() <= found.keys():
        found = {variable: value for variable, value in found.items() if variable not in SEED_FIELDS}
    return found


def _settings(text: str) -> dict[str, str]:
    """Each setting that ``text`` has exactly one valid value for."""
    wordings = WORDINGS | _income_tiers()
    found = {}
    for variable, (_, convert) in {**BILLING_FIELDS, **SEED_FIELDS}.items():
        values = {}
        for printed in dict.fromkeys(re.findall(PATTERNS[variable], text)):
            value = re.sub(r"[$,]", "", wordings.get(printed, printed))
            with contextlib.suppress(ValueError):
                values[convert(value)] = value
        if len(values) == 1:
            found[variable] = values.popitem()[1]
    return found


def _income_tiers() -> dict[str, str]:
    """The income tier for each Base Services Charge per day, as the bill prints it."""
    return {
        f"{price:.5f}": tier.removeprefix("tier")
        for epoch in Tariff(Household()).epochs
        for tier, price in epoch["base_services_per_day"].items()
        if price
    }

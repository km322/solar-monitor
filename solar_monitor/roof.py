"""The roof drawing of the Panels screen, which the page can change.

The page sends ``{"layout": <object or null>}``. It is checked here and kept word for word next to the
database. A layout can also have ``numbers``: the serials in the order of their panels' numbers. The ESP32's
``roof.cpp`` has the same rules, and ``contract_test.py`` compares the two.
"""

from __future__ import annotations

import json
import logging
import re
from decimal import Decimal
from pathlib import Path

from .auth import write_private

log = logging.getLogger("solar_monitor.roof")

MAX_BYTES = 8192
MAX_SECTIONS = 12
MAX_CELLS = 64
MAX_NAME = 40
SERIAL = re.compile(r"[A-Za-z0-9-]{1,32}")
SECTION_MEMBERS = {"name", "faces", "tilt", "panels", "x", "y", "cells"}
CELL_MEMBERS = {"sn", "row", "col"}
LONG_EXPONENT = re.compile(r"[eE][+-]?\d{10}")
HALF_STEPS = frozenset(step / 2 for step in range(2 * 63 + 1))
NO_LAYOUT = b'{"layout": null}'


def file_for(db_path: Path) -> Path:
    """``roof.json``, or ``demo.roof.json`` for ``demo.db``, so that a demo never replaces the real one."""
    return db_path.with_name("roof.json" if db_path.stem == "solar" else f"{db_path.stem}.roof.json")


def load(path: Path) -> bytes:
    """The answer to ``GET /api/roof``. A damaged file counts as no layout."""
    try:
        body = path.read_bytes()
        check(body)
    except FileNotFoundError:
        return NO_LAYOUT
    except (OSError, ValueError) as exc:
        log.warning("ignoring the unusable roof layout %s (%s)", path, exc)
        return NO_LAYOUT
    return body


def numbers(path: Path) -> list[str]:
    """The serials in the order of the panel numbers that somebody chose, none when nobody did."""
    layout = json.loads(load(path))["layout"] or {}
    return layout.get("numbers", [])


def save(path: Path, body: bytes) -> bytes:
    """Keep the layout in ``body``, or remove the file for null. Returns what ``load`` does from now on."""
    if not check(body):
        path.unlink(missing_ok=True)
        return NO_LAYOUT
    write_private(path, body)
    return body


def check(body: bytes) -> bool:
    """Whether ``body`` has a layout rather than null; ``ValueError`` when it is not valid.

    Numbers are compared exactly as they are written, not as the nearest float.
    """
    try:
        content = json.loads(body.decode(), parse_float=_decimal, object_pairs_hook=_members)
        valid = _has(content, {"layout"}) and (content["layout"] is None or _is_layout(content["layout"]))
    except (ValueError, ArithmeticError, RecursionError):
        valid = False
    if not valid:
        raise ValueError("that is not a valid roof layout")
    return content["layout"] is not None


def _decimal(text: str) -> Decimal:
    """The number exactly. An exponent can have 9 digits, as on the ESP32."""
    if LONG_EXPONENT.search(text):
        raise ValueError("an exponent is too long")
    return Decimal(text)


def _members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """A JSON object, refusing the repeated members ``json`` would drop."""
    members = dict(pairs)
    if len(members) != len(pairs):
        raise ValueError("a member is there twice")
    return members


def _has(value: object, members: set[str]) -> bool:
    return isinstance(value, dict) and value.keys() == members


def _is_layout(layout: object) -> bool:
    if not (_has(layout, {"sections"}) or _has(layout, {"sections", "numbers"})):
        return False
    sections = layout["sections"]
    if not (isinstance(sections, list) and len(sections) <= MAX_SECTIONS and all(map(_is_section, sections))):
        return False
    placed = [cell["sn"] for section in sections for cell in section["cells"]]
    return _are_serials(placed) and _are_serials(layout.get("numbers", []))


def _are_serials(value: object) -> bool:
    """Whether ``value`` is a list of serials that are all different, and not too many."""
    return (
        isinstance(value, list)
        and len(value) <= MAX_CELLS
        and all(isinstance(sn, str) and SERIAL.fullmatch(sn) for sn in value)
        and len(set(value)) == len(value)
    )


def _is_section(section: object) -> bool:
    return (
        _has(section, SECTION_MEMBERS)
        and isinstance(section["name"], str)
        and 1 <= len(section["name"]) <= MAX_NAME
        and _is_number(section["faces"], 0, 359)
        and _is_number(section["tilt"], 0, 60)
        and section["panels"] in ("portrait", "landscape")
        and _is_number(section["x"], -100, 100)
        and _is_number(section["y"], -100, 100)
        and isinstance(section["cells"], list)
        and all(map(_is_cell, section["cells"]))
    )


def _is_cell(cell: object) -> bool:
    return _has(cell, CELL_MEMBERS) and all(
        _is_number(cell[place], 0, 63) and cell[place] in HALF_STEPS for place in ("row", "col")
    )


def _is_number(value: object, lowest: int, highest: int) -> bool:
    return type(value) in (int, Decimal) and lowest <= value <= highest

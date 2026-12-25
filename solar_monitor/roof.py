"""The roof drawing of the Panels screen: where each panel is, the only thing the dashboard can change.

The page sends one JSON object, ``{"layout": <object or null>}``. It is checked here and then kept
word for word next to the database, in a file only this user can read. The ESP32's
``components/solar_core/src/roof.cpp`` has the same rules, and ``contract_test.py`` compares the two.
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
    path = Path(db_path)
    return path.with_name("roof.json" if path.stem == "solar" else f"{path.stem}.roof.json")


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


def save(path: Path, body: bytes) -> bytes:
    """Keep the layout in ``body``, or remove the file for null. Returns what ``load`` does from now on.

    Raises ``ValueError`` when the layout is not valid; nothing is changed then.
    """
    if not check(body):
        path.unlink(missing_ok=True)
        return NO_LAYOUT
    write_private(path, body)
    return body


def check(body: bytes) -> bool:
    """Whether ``body`` has a layout rather than null; ``ValueError`` when it is not valid.

    Fractions are compared exactly as they are written, not as the nearest float. An exponent can
    have 9 digits.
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
    if LONG_EXPONENT.search(text):
        raise ValueError("an exponent is too long")
    return Decimal(text)


def _members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    members = dict(pairs)
    if len(members) != len(pairs):
        raise ValueError("a member is there twice")
    return members


def _has(value: object, members: set[str]) -> bool:
    return isinstance(value, dict) and value.keys() == members


def _is_layout(layout: object) -> bool:
    if not (_has(layout, {"sections"}) and isinstance(layout["sections"], list)):
        return False
    sections = layout["sections"]
    if len(sections) > MAX_SECTIONS or not all(map(_is_section, sections)):
        return False
    serials = [cell["sn"] for section in sections for cell in section["cells"]]
    return len(serials) <= MAX_CELLS and len(set(serials)) == len(serials)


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
    return (
        _has(cell, CELL_MEMBERS)
        and isinstance(cell["sn"], str)
        and SERIAL.fullmatch(cell["sn"]) is not None
        and all(_is_number(cell[place], 0, 63) and cell[place] in HALF_STEPS for place in ("row", "col"))
    )


def _is_number(value: object, lowest: int, highest: int) -> bool:
    return type(value) in (int, Decimal) and lowest <= value <= highest

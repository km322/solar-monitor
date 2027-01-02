"""The text of a PDF, without a package: just the parts of the format that PG&E's bills use.

Every object is written out in the file, every stream is ASCII85 over Flate, and every font has a map from its
codes to characters. Another PDF, such as a scan, gives no text or a ``ValueError``.
"""

from __future__ import annotations

import base64
import re
import zlib

MAX_BYTES = 5_000_000
MAX_WORK = 4_000_000
"""Bytes that may be read from the objects of a file, packed and unpacked. A bill needs under 1 million."""
PIECE = 50_000
"""ASCII85 characters decoded at a time, a multiple of the 5 that make 4 bytes."""
OBJECT = re.compile(rb"(\d{1,9}) 0 obj\b")
PAGE = re.compile(rb"/Type\s*/Page\b")
CONTENTS = re.compile(rb"/Contents (\d{1,9}) 0 R")
RESOURCES = re.compile(rb"/Resources (\d{1,9}) 0 R")
FONTS = re.compile(rb"/Font\s*<<([^<>]*)>>")
FONT = re.compile(rb"/(\w{1,30}) (\d{1,9}) 0 R")
TO_UNICODE = re.compile(rb"/ToUnicode (\d{1,9}) 0 R")
CHARACTER = re.compile(rb"<([0-9A-Fa-f]{4})>\s*<([0-9A-Fa-f]{4})>")
DRAWING = re.compile(
    rb"/(?P<font>\w{1,30}) [\d.]{1,20} Tf"
    rb"|(?P<down>[-\d.]{1,20}) Td"
    rb"|\((?P<codes>(?:[^\\()]|\\.)*+)\)\s*Tj"
    rb"|(?P<end>\bET\b)"
    rb"|\\.",
    re.DOTALL,
)
"""The steps that draw text. The last choice skips an escape outside a string, so nothing is read twice.

The ``*+`` keeps no way back for each character, which would take gigabytes for a long string.
"""
ESCAPE = re.compile(rb"\\([0-7]{1,3}|.)", re.DOTALL)
ESCAPED = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}


class _Objects:
    """The numbered objects of a PDF, each with its entries and its packed stream."""

    def __init__(self, data: bytes):
        self.work_left = MAX_WORK
        self.parts: dict[int, tuple[bytes, bytes]] = {}
        for part in data.split(b"endobj"):
            if found := OBJECT.search(part):
                entries, _, stream = part[found.end() :].partition(b"stream")
                self.parts[int(found[1])] = entries, stream.partition(b"endstream")[0].strip()

    def entries(self, number: int) -> bytes:
        return self._read(self.parts[number][0])

    def stream(self, number: int) -> bytes:
        """The unpacked stream, decoded in pieces: ``a85decode`` takes up to 94 times its input in memory."""
        packed = self.parts[number][1].removeprefix(b"<~").translate(None, b" \t\n\r\v")
        if not packed.endswith(b"~>"):
            raise ValueError("this PDF has a stream without an end")
        packed = self._read(packed[:-2].replace(b"z", b"!!!!!"))
        unpacker = zlib.decompressobj()
        return b"".join(
            self._read(
                unpacker.decompress(base64.a85decode(packed[start : start + PIECE]), self.work_left + 1)
            )
            for start in range(0, len(packed), PIECE)
        )

    def _read(self, data: bytes) -> bytes:
        self.work_left -= len(data)
        if self.work_left < 0:
            raise ValueError("this PDF is too large")
        return data


def page_texts(data: bytes) -> list[str]:
    """The text of each page on one line, in the order it is drawn."""
    objects = _Objects(data)
    pages = [number for number, (entries, _) in objects.parts.items() if PAGE.search(entries)]
    try:
        return [_page_text(objects, objects.entries(page)) for page in pages]
    except (KeyError, zlib.error) as error:
        raise ValueError("this PDF has a part that can't be read") from error


def _page_text(objects: _Objects, page: bytes) -> str:
    contents, resources = CONTENTS.search(page), RESOURCES.search(page)
    if not (contents and resources):
        return ""
    fonts = {
        name: _characters(objects, objects.entries(int(number)))
        for listed in FONTS.findall(objects.entries(int(resources[1])))
        for name, number in FONT.findall(listed)
    }
    text: list[str] = []
    characters: dict[int, str] = {}
    for step in DRAWING.finditer(objects.stream(int(contents[1]))):
        if step["font"]:
            characters = fonts[step["font"]]
        elif step["codes"]:
            codes = ESCAPE.sub(_unescaped, step["codes"])
            pairs = zip(codes[::2], codes[1::2], strict=False)
            text += [characters.get(high << 8 | low, "") for high, low in pairs]
        elif step["end"] or (step["down"] and float(step["down"])):
            text.append(" ")
    return " ".join("".join(text).split())


def _characters(objects: _Objects, font: bytes) -> dict[int, str]:
    """The character of each code of a font."""
    found = TO_UNICODE.search(font)
    pairs = CHARACTER.findall(objects.stream(int(found[1]))) if found else []
    return {int(code, 16): chr(int(character, 16)) for code, character in pairs}


def _unescaped(match: re.Match[bytes]) -> bytes:
    code = match[1]
    return bytes([int(code, 8) & 0xFF]) if code.isdigit() else ESCAPED.get(code, code)

"""Compress the dashboard's files for the firmware. The build runs ``embed_dashboard.py <output folder>``.

``dashboard_files.bin`` gets every reply body, one after another, and ``dashboard_files.inc`` the C++ table
of where each one is. The page is there twice: as it is, and marked for sign-in.
"""

import gzip
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from solar_monitor import __version__, web

PAGE = "index.html"


def replies() -> list[tuple[str, str, bytes]]:
    """Name, Content-Type and body of every file."""
    files = web.static_files()
    page = files[PAGE].read_bytes()
    signed_in = page.replace(b"<body>", b'<body class="signin-on">', 1)
    if signed_in == page:
        raise SystemExit(f"{PAGE} has no plain <body> tag to mark")
    return [
        *((name, web.STATIC_TYPES[path.suffix], path.read_bytes()) for name, path in sorted(files.items())),
        (f"{PAGE} (signed in)", web.STATIC_TYPES[".html"], signed_in),
    ]


def main() -> None:
    blob, rows = bytearray(), []
    for name, kind, body in replies():
        packed = gzip.compress(body, 9, mtime=0)
        zipped = len(packed) < len(body)
        data = packed if zipped else body
        etag = hashlib.sha256(body).hexdigest()[:16]
        place = f"{len(blob)}, {len(data)}, {str(zipped).lower()}"
        rows.append(f'    {{"{name}", "{kind}", "{etag}", {place}}},\n')
        blob += data

    out_dir = Path(sys.argv[1])
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "dashboard_files.bin").write_bytes(blob)
    (out_dir / "dashboard_files.inc").write_text(
        f'constexpr char kAppVersion[] = "{__version__}";\n'
        f'constexpr char kStaticVersion[] = "{web.static_version()}";\n'
        "struct StaticFile {\n"
        "    std::string_view name;\n"
        "    const char* type;\n"
        "    const char* etag;\n"
        "    uint32_t offset;\n"
        "    uint32_t size;\n"
        "    bool gzip;\n"
        "};\n"
        "constexpr StaticFile kStaticFiles[] = {\n" + "".join(rows) + "};\n"
    )


if __name__ == "__main__":
    main()

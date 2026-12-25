"""Open the dashboard like several browsers at once, check every file, then report the board's memory.

``python3 esp32/tools/load_test.py 127.0.0.1:18080 --browsers 4 --loads 5`` against a board or the
emulator. Each browser asks over 6 connections at a time, as real ones do, for the page's files, which
must equal ``solar_monitor/static``, and for the answers its tabs show. The emulator's ``/probe`` tells
the lowest memory during the run.
"""

import argparse
import gzip
import http.client
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "solar_monitor" / "static"
API = (
    "/api/session",
    "/api/now",
    "/api/live",
    "/api/panels",
    "/api/timelapse",
    "/api/roof",
    *(f"/api/history?range={kind}" for kind in ("day", "week", "month", "year", "lifetime")),
)
CONNECTIONS = 6
TIMEOUT = 30
MAX_READING_AGE = 330


def get(board: str, path: str) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection(board, timeout=TIMEOUT)
    try:
        connection.request("GET", path, headers={"Accept-Encoding": "gzip", "Cookie": "x" * 300})
        reply = connection.getresponse()
        body = reply.read()
        return reply.status, gzip.decompress(body) if reply.getheader("Content-Encoding") == "gzip" else body
    finally:
        connection.close()


def check(board: str, path: str, expected: bytes | None) -> str | None:
    """What is wrong with the answer, if anything."""
    try:
        status, body = get(board, path)
    except (OSError, http.client.HTTPException) as error:
        return f"{path}: {error!r}"
    good = status == 200 and (body == expected if expected is not None else json.loads(body))
    return None if good else f"{path}: status {status}, {len(body)} bytes"


def browse(board: str, files: dict[str, bytes | None], loads: int) -> tuple[list[float], list[str]]:
    """Seconds of each page load, and all errors."""
    times, errors = [], []
    with ThreadPoolExecutor(CONNECTIONS) as connections:
        for _ in range(loads):
            started = time.monotonic()
            found = connections.map(lambda item: check(board, *item), files.items())
            errors += [error for error in found if error]
            times.append(time.monotonic() - started)
    return times, errors


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", help="its address, and port if it isn't 80")
    parser.add_argument("--browsers", type=int, default=4)
    parser.add_argument("--loads", type=int, default=5)
    args = parser.parse_args()
    files: dict[str, bytes | None] = {
        f"/static/{path.relative_to(STATIC).as_posix()}": path.read_bytes()
        for path in STATIC.rglob("*")
        if path.is_file() and not path.name.startswith(".")
    }
    files["/"] = files.pop("/static/index.html")
    files |= dict.fromkeys(API)

    has_probe = get(args.board, "/probe")[0] == 200
    with ThreadPoolExecutor(args.browsers) as browsers:
        runs = list(browsers.map(lambda _: browse(args.board, files, args.loads), range(args.browsers)))
    times = [seconds for loads, _ in runs for seconds in loads]
    errors = [error for _, found in runs for error in found]
    now = json.loads(get(args.board, "/api/now")[1])
    if now["last_update"] is None or now["now"] - now["last_update"] > MAX_READING_AGE:
        errors.append(f"the newest reading is from {now['last_update']}, now is {now['now']}")
    print(
        f"{len(times)} page loads of {len(files)} requests by {args.browsers} browsers: "
        f"median {statistics.median(times):.2f} s, slowest {max(times):.2f} s, {len(errors)} errors"
    )
    if has_probe:
        print(json.dumps(json.loads(get(args.board, "/probe")[1]), indent=2))
    for error in errors[:10]:
        print("  ", error)
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

"""Compare a running board's web server with the Python app's, over the network.

``python3 esp32/tools/web_test.py 127.0.0.1:18080`` against a board or the emulator, with
``--login <username> <password>`` if it has sign-in on. Every method goes to every address, so it also
starts connection tests. Run it on a board that has just started, and with the emulator on a Mac inside its
container, as Docker's port forwarding there hides unused connections. ``contract_test.py`` compares the
contents of the answers; this compares the statuses, headers and files as the firmware sends them.
"""

import argparse
import contextlib
import gzip
import socket
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from contract_test import (
    ADDRESSES,
    HOST_NAMES,
    INVALID_ROOFS,
    JSON,
    METHODS,
    ORIGINS,
    VALID_ROOFS,
    request,
    store,
    web,
)
from made_up_home import Home

SAME_HEADERS = (
    *("Server", "Cache-Control", "X-Dashboard-Version", "X-Content-Type-Options", "Referrer-Policy"),
    *("X-Frame-Options", "Content-Security-Policy"),
)
AT_ONCE = 4
BOARD_CONNECTIONS = 11
UNUSED_SECONDS = 20


class Servers:
    def __init__(self, board: str, python: str, login: list[str] | None):
        self.addresses = (python, board)
        self.cookies = ("", "")
        if login:
            form = urlencode({"username": login[0], "password": login[1]})
            answers = [request(address, "POST", "/login", form) for address in self.addresses]
            self.cookies = tuple(headers["Set-Cookie"].partition(";")[0] for _, headers, _ in answers)

    def ask(self, method: str, path: str, body: str = "", **headers: str) -> list[tuple[int, dict, bytes]]:
        return [
            request(address, method, path, body, **{"Cookie": cookie, **headers})
            for address, cookie in zip(self.addresses, self.cookies, strict=True)
        ]

    def problems(self, method: str, path: str, body: str = "", **headers: str) -> list[str]:
        """Where the two answers to one request differ."""
        what = f"{method} {path} {headers}"
        try:
            expected, got = self.ask(method, path, body, **headers)
        except OSError as error:
            return [f"{what}: {error!r}"]
        if expected[0] != got[0]:
            return [f"{what}: expected status {expected[0]}, got {got[0]}"]
        names = list(SAME_HEADERS)
        if expected[0] == 303:
            names.append("Location")
        elif expected[0] != 501:
            names.append("Content-Type")
        else:
            names.remove("Cache-Control")
        found = [
            f"{what}: expected {name} {expected[1].get(name)}, got {got[1].get(name)}"
            for name in names
            if expected[1].get(name) != got[1].get(name)
        ]
        if got[1].get("Connection") != "close":
            found.append(f"{what}: the connection stays open")
        if method == "HEAD" and got[2]:
            found.append(f"{what}: a body")
        return found


def file_problems(board: str, name: str, cookie: str) -> list[str]:
    """What is wrong with a file of the dashboard, with its compression or with asking for it again."""
    contents = web.static_files()[name].read_bytes()
    if name == "index.html" and cookie:
        contents = contents.replace(b"<body>", b'<body class="signin-on">', 1)
    status, headers, body = request(board, "GET", f"/static/{name}", Cookie=cookie)
    if headers.get("Content-Encoding") == "gzip":
        body = gzip.decompress(body)
    again = request(board, "GET", f"/static/{name}", Cookie=cookie, **{"If-None-Match": headers["ETag"]})
    found = [] if (status, body) == (200, contents) else [f"/static/{name}: status {status}, other contents"]
    return found if again[0] == 304 and not again[2] else [*found, f"/static/{name}: status {again[0]} again"]


def roof_problems(servers: Servers) -> tuple[int, list[str]]:
    """Save every layout of ``contract_test.py`` on both, then the one that the board had."""
    before = servers.ask("GET", "/api/roof")[1][2].decode()
    found = []
    bodies = (*VALID_ROOFS, *INVALID_ROOFS, before.ljust(8193), before)
    for body in bodies:
        what = repr(body[:200])
        found += [f"{problem} {what}" for problem in servers.problems("POST", "/api/roof", body, **JSON)]
        python, board = (answer[2] for answer in servers.ask("GET", "/api/roof"))
        if python != board:
            found.append(f"GET /api/roof after {what}: expected {python[:200]}, got {board[:200]}")
    return len(bodies), found


def slow_request_problems(board: str) -> list[str]:
    """A request whose headers never end must not hold up the others for long."""
    host, _, port = board.partition(":")
    with socket.create_connection((host, int(port or 80))) as slow, ThreadPoolExecutor(1) as pool:
        slow.sendall(b"GET / HTTP/1.1\r\nX: ")
        other = pool.submit(request, board, "GET", "/login")
        with contextlib.suppress(ConnectionError):
            while not other.done():
                slow.sendall(b"a")
                time.sleep(1)
        try:
            other.result()
        except OSError as error:
            return [f"GET /login during a slow request: {error!r}"]
    return []


def unused_connection_problems(board: str) -> list[str]:
    """Browsers that connect and never ask must not use up every connection, even before the first request."""
    host, _, port = board.partition(":")
    with contextlib.ExitStack() as unused:
        for _ in range(BOARD_CONNECTIONS):
            unused.enter_context(socket.create_connection((host, int(port or 80))))
        time.sleep(UNUSED_SECONDS)
        try:
            request(board, "GET", "/login")
        except OSError as error:
            return [f"GET /login after {BOARD_CONNECTIONS} unused connections: {error!r}"]
    return []


def store_one_panel(database: Path, zone: ZoneInfo) -> None:
    """The practice PVS's first panel, whose addresses are among those asked for."""
    home = Home(int(time.time()) - 86400, zone, panel_count=1)
    home.pass_to(home.now + 86400)
    with contextlib.closing(store.connect(database)) as connection:
        store.record_poll(connection, home.now, "127.0.0.1", home.reading().for_python())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", help="its address, and port if it isn't 80")
    parser.add_argument("--login", nargs=2, metavar=("USERNAME", "PASSWORD"))
    args = parser.parse_args()
    problems = unused_connection_problems(args.board)
    with tempfile.TemporaryDirectory() as folder, ThreadPoolExecutor(AT_ONCE) as pool:
        database, zone = Path(folder) / "solar.db", ZoneInfo("America/Los_Angeles")
        store_one_panel(database, zone)
        python = web.make_server(
            database,
            zone,
            "127.0.0.1",
            0,
            login=args.login,
            check=lambda: {},
            live=type("NoLive", (), {"read": lambda _: {"ok": False}})(),
        )
        threading.Thread(target=python.serve_forever, daemon=True).start()
        servers = Servers(args.board, f"127.0.0.1:{python.server_address[1]}", args.login)
        requests = [
            *((method, path, {}) for method in METHODS for path in ADDRESSES),
            *(("GET", path, {"Host": host}) for host in HOST_NAMES for path in ("/", "/api/now")),
            *(("POST", path, headers) for headers in ORIGINS for path in ("/logout", "/api/now")),
        ]
        found = pool.map(lambda asked: servers.problems(asked[0], asked[1], **asked[2]), requests)
        problems += [problem for some in found for problem in some]
        problems += servers.problems("POST", "/login", "username=" + "x" * 5000)
        roofs, found = roof_problems(servers)
        problems += found
        files = pool.map(lambda name: file_problems(args.board, name, servers.cookies[1]), web.static_files())
        problems += [problem for some in files for problem in some]
        problems += slow_request_problems(args.board)
        python.shutdown()
        python.server_close()
    for problem in problems:
        print("  ", problem)
    asked = f"{len(requests) + 1} requests, {roofs} roof layouts and {len(web.static_files())} files"
    print(f"{asked}, {len(problems)} problems")
    if problems:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

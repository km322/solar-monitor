"""Runs the board's C++ code on a computer and makes the HTTPS requests that it asks for.

The C++ side is ``tests/relay_internet.hpp``. A request is a line with tabs between ``fetch``, the time it
may take (ms), the address and the lengths of its headers and its body, or ``-`` for a GET. Headers and body
follow. The answer has the same form: outcome, status and two lengths.
"""

import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class Request:
    method: str
    url: str
    headers: dict[str, str]
    body: bytes = b""
    seconds: float = 60


@dataclass
class Reply:
    """``outcome`` is ``ok``, or ``unreachable``, ``tls``, ``slow`` or ``bad`` with the ``problem``."""

    status: int = 0
    body: bytes = b""
    headers: list[tuple[str, str]] = field(default_factory=list)
    outcome: str = "ok"
    problem: str = ""


Internet = Callable[[Request], Reply]


def next_line(process: subprocess.Popen, internet: Internet | None) -> str:
    """The next line that the program says, once the requests before it are made."""
    while line := process.stdout.readline():
        words = line.decode(errors="replace").rstrip("\n").split("\t")
        if words[0] != "fetch":
            return "\t".join(words)
        _, milliseconds, url, head_size, body_size = words
        head = process.stdout.read(int(head_size)).decode()
        body = b"" if body_size == "-" else process.stdout.read(int(body_size))
        headers = dict(line.split(": ", 1) for line in head.splitlines())
        method = "GET" if body_size == "-" else "POST"
        reply = internet(Request(method, url, headers, body, int(milliseconds) / 1000))
        head = "".join(f"{name}: {value}\r\n" for name, value in reply.headers).encode(
            "utf-8", "surrogateescape"
        )
        sizes = f"{reply.outcome}\t{reply.status}\t{len(head)}\t{len(reply.body)}\n"
        process.stdin.write(sizes.encode() + head + reply.body)
        process.stdin.flush()
    raise RuntimeError("the program ended")

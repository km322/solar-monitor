"""Tries the board's check against PG&E on this computer, with your own pge.com login.

    python3 esp/esp32/tools/pge_try.py

It builds the C++ code that the board runs, signs in to the real pge.com and reads your hours of the last 45
days, as the board does once a day. It needs a C++ compiler, and saves nothing. It ends with a report that
tells what happened without your login, addresses, account numbers or energy use, so that you can show it to
somebody who can help.
"""

import getpass
import http.client
import json
import re
import ssl
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit
from zoneinfo import ZoneInfo

import relay
from relay import Reply, Request

CORE = Path(__file__).parent.parent / "components/solar_core"
PROGRAM = CORE / "build/pge_host"
ZONE = ZoneInfo("America/Los_Angeles")
DAYS = 45
SHOWN_HOURS = 72
STEP_SECONDS = 45
MAX_SHAPE = 1500
OPEN_KEYS = {"code", "error", "exceptionType", "message", "retMessage", "returnResponse", "state"}
"""Their texts say what went wrong. Of all others, the report tells only the length."""
WARNING_WORDS = ("access denied", "captcha", "incapsula", "maintenance", "request rejected", "unavailable")


def ask_website(request: Request) -> Reply:
    """Makes one request as the board does, without following a redirect."""
    url = urlsplit(request.url)
    connection = http.client.HTTPSConnection(
        url.netloc, timeout=STEP_SECONDS, context=ssl.create_default_context()
    )
    try:
        path = request.url.partition(url.netloc)[2]
        connection.request(
            request.method, path, request.body or None, {"Connection": "close", **request.headers}
        )
        response = connection.getresponse()
        return Reply(response.status, response.read(), response.getheaders())
    except ssl.SSLError as error:
        return Reply(outcome="tls", problem=str(error))
    except TimeoutError as error:
        return Reply(outcome="slow", problem=str(error))
    except OSError as error:
        return Reply(outcome="unreachable", problem=str(error))
    except http.client.HTTPException as error:
        return Reply(outcome="bad", problem=repr(error))
    finally:
        connection.close()


class Report:
    """Passes requests on to ``internet`` and notes what came of them, without anything secret or personal."""

    def __init__(self, internet: relay.Internet, secrets: list[str]):
        self.internet = internet
        self.secrets = [secret for secret in secrets if secret]
        self.lines: list[str] = []
        self._replies: list[str] = []

    def ask(self, request: Request) -> Reply:
        started = time.monotonic()
        reply = self.internet(request)
        number = len(self._replies) + 1
        step = f"{number}. {request.method} {self.address(request.url)} {step_name(request)}".rstrip()
        seconds = time.monotonic() - started
        size = len(reply.body)
        self.lines.append(f"{step}: {reply.status or reply.outcome}, {size} bytes, {seconds:.1f} s")
        for name, value in reply.headers:
            if name.lower() == "location":
                self.lines.append(f"     leads to {self.address(urljoin(request.url, value))}")
        cookies = [value.partition("=")[0] for name, value in reply.headers if name.lower() == "set-cookie"]
        if cookies:
            self.lines.append(f"     cookies: {self.clean(', '.join(cookies))}")
        self._replies.append(f"Reply {number}: {self._describe(reply)}")
        return reply

    def explain(self, problem: str) -> None:
        """Adds why a step failed and what the last replies looked like."""
        self.lines += [f"Problem: {self.clean(problem)}", *self._replies[-3:]]

    def address(self, url: str) -> str:
        parts = urlsplit(url)
        return f"{parts.hostname}{self.clean(parts.path)}{'?...' if parts.query else ''}"

    def clean(self, text: str) -> str:
        """``text`` without the login, addresses, numbers and everything long enough to be a key."""
        for secret in self.secrets:
            text = re.sub(re.escape(secret), "***", text, flags=re.IGNORECASE)
        text = re.sub(r"(https?://[^/?\s\"']+)[^\s\"']*", r"\1/...", text)
        text = re.sub(r"[^\s\"'<>]+@[^\s\"'<>]+", "***", text)
        return re.sub(r"[\w+=%!.-]{41,}|(?i:[0-9a-f-]{36})|\d{4,}", "***", text)

    def _describe(self, reply: Reply) -> str:
        if reply.outcome != "ok":
            return self.clean(reply.problem)
        headers = ", ".join(sorted({name.lower() for name, _ in reply.headers}))
        server = next((value for name, value in reply.headers if name.lower() == "server"), "unnamed")
        text = reply.body.decode(errors="replace")
        try:
            content = self._shape(json.loads(text))[:MAX_SHAPE]
        except ValueError:
            title = re.search(r"<title[^>]*>([^<]{1,200})", text, re.IGNORECASE)
            words = [word for word in WARNING_WORDS if word in text.lower()]
            content = f"not JSON, title {self.clean(title[1].strip()) if title else 'none'}, words {words}"
        return f"server {self.clean(server)}, headers {self.clean(headers)}\n     {content}"

    def _shape(self, value: object, name: str = "") -> str:
        """The names and types in a JSON value, and the texts that say what went wrong."""
        if isinstance(value, dict):
            return (
                "{"
                + ", ".join(f"{self.clean(key)}: {self._shape(part, key)}" for key, part in value.items())
                + "}"
            )
        if isinstance(value, list):
            more = f", and {len(value) - 1} more" if len(value) > 1 else ""
            return f"[{self._shape(value[0], name)}{more}]" if value else "[]"
        if isinstance(value, str):
            return repr(self.clean(value)) if name in OPEN_KEYS else f"text of {len(value)}"
        return "number" if type(value) in (int, float) else json.dumps(value)


def step_name(request: Request) -> str:
    """What a request asks for where its address doesn't tell."""
    if request.url.endswith("/graphql"):
        return json.loads(request.body)["query"].split("(")[0].removeprefix("query ")
    if request.method == "POST":
        message = json.loads(parse_qs(request.body.decode())["message"][0])
        return message["actions"][0]["params"]["method"]
    return ""


def pull(report: Report, login: list[str], ask: Callable[[str], str], now: int = 0) -> dict[int, float]:
    """Signs in and reads the hours: the net kWh of each, by its start.

    ``login`` is the username, the password and the account number, and ``ask`` gets an answer from the person
    at the keyboard. ``now`` is 0 for this computer's clock.
    """
    with subprocess.Popen([PROGRAM], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:

        def command(*words: object) -> list[str]:
            process.stdin.write(("\t".join(map(str, words)) + "\n").encode())
            process.stdin.flush()
            return relay.next_line(process, report.ask).split("\t")

        def use_code(places: list[str]) -> list[str]:
            offered = [name for name, place in zip(("Email", "Phone"), places, strict=True) if place]
            choice = ""
            while offered and choice not in offered:
                choice = (
                    ask(f"Where should PG&E send the code? ({' or '.join(offered)}) ").strip().capitalize()
                )
            answer = command("choose", choice) if offered else ["ok"]
            question = "The code from PG&E: "
            while answer[0] == "ok":
                code = ""
                while not re.fullmatch("[0-9]{4,10}", code):
                    code = ask(question).replace(" ", "")
                answer = command("submit", code)
                if answer[0] != "rejected":
                    break
                report.lines.append("PG&E did not accept the code.")
                question = "That code didn't work. The code from PG&E: "
                answer = ["ok"]
            return answer

        command("login", now, *login, "", "")
        answer = command("pull", DAYS)
        if answer[0] == "code":
            report.lines.append("PG&E wants a code.")
            answer = use_code(answer[2:])
            if answer[0] == "ok":
                answer = command("pull", DAYS)
        if answer[0] != "ok":
            report.explain(answer[1] or "PG&E wants a code again")
            return {}
        words = command("hours")[:-1]
    hours = {int(start): int(kwh) / 1e6 for start, kwh in zip(words[::2], words[1::2], strict=True)}
    report.lines.append(
        f"It worked: {len(hours)} hours" + (f", the last at {local(max(hours))}." if hours else ".")
    )
    return hours


def local(ts: int) -> str:
    return f"{datetime.fromtimestamp(ts, ZONE):%a %Y-%m-%d %H:%M}"


def main() -> None:
    try:
        subprocess.run(["make", "-s", "-j4", "-C", CORE, PROGRAM.relative_to(CORE)], check=True)
    except (OSError, subprocess.CalledProcessError):
        sys.exit(
            "The program did not build. It needs make and a C++ compiler: on a Mac run "
            "xcode-select --install, on Linux sudo apt install build-essential."
        )
    login = [
        input("pge.com username: ").strip(),
        getpass.getpass("pge.com password: "),
        input("Account number, only if you have several (or press Enter): ").strip(),
    ]
    print("Signing in to PG&E. This can take 3 minutes.")
    report = Report(ask_website, login)
    hours = {}
    try:
        hours = pull(report, login, input)
    finally:
        print("\n----- You can share this part -----", *report.lines, "----- Until here -----", sep="\n")
    for start in sorted(hours)[-SHOWN_HOURS:]:
        print(f"{local(start)}  {hours[start]:+.3f} kWh")
    if hours:
        print("Above zero, you bought energy from PG&E in that hour. Below zero, you sold it.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nStopped.")

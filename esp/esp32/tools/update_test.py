"""Try the Update button in the emulator, with a pretend GitHub. It takes about 15 minutes.

``./build.sh update-test`` runs this in ESP-IDF's container. The firmware differs from a board's in GitHub's
address and in one more certificate authority, which is made anew each time. The newer versions are the same
program with another version number in it.

QEMU can keep an interrupt when the board restarts itself, where a chip drops it, and then no program starts
anymore. So a new emulator with the same flash takes over when the board says that it is about to restart.
"""

import hashlib
import http.client
import json
import os
import re
import signal
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode

PROJECT = Path(__file__).resolve().parents[1]
FOLDER = Path("/tmp/update-test")
COMPUTER = "10.0.2.2"
"""How the emulator reaches this computer."""
GITHUB_PORT, IMPOSTOR_PORT, PVS_PORT, BOARD_PORT = 18444, 18445, 18443, 8080
HOME = f"https://{COMPUTER}:{GITHUB_PORT}/someone/solar"
NETWORK = f"user,hostfwd=tcp::{BOARD_PORT}-:80"
NOBODY = "hubport,hubid=0"
"""A network without anyone else, so the board never gets an address."""
SETTINGS = {
    "wifi_name": "any",
    "serial": "ZT000000000000T0001",
    "pvs_address": f"{COMPUTER}:{PVS_PORT}",
    "zone": "America/Los_Angeles",
}
TABLE_AT, PROGRAM_AT = 0x8000, 0x10000
VERSION_AT = 0x30
HASH_BYTES = 32
LONGEST_START, LONGEST_PROOF = 180, 300

FAILED = "The update did not work, so nothing changed."
TEST_FAILED = "The new version failed its test, so nothing changed."
NEEDS_CABLE = "This version needs the USB cable."


def run(*command: object) -> str:
    words = [str(part) for part in command]
    return subprocess.run(words, check=True, stdout=subprocess.PIPE, text=True).stdout


def make_certificate(name: str, *options: object) -> None:
    files = ("-keyout", FOLDER / f"{name}.key", "-out", FOLDER / f"{name}.pem")
    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", f"/CN={name}", *files, *options)


def make_certificates() -> None:
    """One for GitHub from the authority that the firmware knows, and one that an impostor made itself."""
    address = ("-addext", f"subjectAltName=IP:{COMPUTER}")
    make_certificate("authority")
    signer = ("-CA", FOLDER / "authority.pem", "-CAkey", FOLDER / "authority.key")
    make_certificate("github", *address, *signer)
    make_certificate("impostor", *address)


def build_firmware(build: Path) -> bytes:
    """The file of a release."""
    settings = FOLDER / "sdkconfig"
    settings.write_text(
        f'CONFIG_SM_GITHUB="{HOME}"\n'
        "CONFIG_MBEDTLS_CUSTOM_CERTIFICATE_BUNDLE=y\n"
        f'CONFIG_MBEDTLS_CUSTOM_CERTIFICATE_BUNDLE_PATH="{FOLDER}/authority.pem"\n'
    )
    defaults = ";".join(map(str, (PROJECT / "sdkconfig.defaults", PROJECT / "sdkconfig.qemu", settings)))
    (build / "sdkconfig").unlink(missing_ok=True)
    options = ("-DIDF_TARGET=esp32", f"-DSDKCONFIG={build}/sdkconfig", f"-DSDKCONFIG_DEFAULTS={defaults}")
    run("idf.py", "-C", PROJECT, "-B", build, *options, "build")
    merged = FOLDER / "merged.bin"
    merge = ("-m", "esptool", "--chip=esp32", "merge-bin", f"--output={merged}", "@flash_args")
    subprocess.run([sys.executable, *merge], check=True, cwd=build, stdout=subprocess.DEVNULL)
    return merged.read_bytes()


def changed(file: bytes, at: int, new: bytes) -> bytes:
    """A release with other bytes at a place in its program, whose checksum and hash are right."""
    program = bytearray(file[PROGRAM_AT:-HASH_BYTES])
    for place, byte in enumerate(new, at):
        program[-1] ^= program[place] ^ byte
        program[place] = byte
    return file[:PROGRAM_AT] + program + hashlib.sha256(program).digest()


def with_version(file: bytes, version: str) -> bytes:
    return changed(file, VERSION_AT, version.encode().ljust(32, b"\0"))


def crashing(file: bytes, build: Path) -> bytes:
    """A release with an instruction that doesn't exist, behind the first one of app_main()."""
    symbols = run("xtensa-esp32-elf-nm", build / "solar_monitor.elf")
    address = int(re.search(r"^(\w+) T app_main$", symbols, re.MULTILINE)[1], 16) + 3
    at = PROGRAM_AT + 24
    while True:
        start, size = (int.from_bytes(file[at + i : at + i + 4], "little") for i in (0, 4))
        if start <= address < start + size:
            return changed(file, at + 8 + address - start - PROGRAM_AT, b"\0\0\0")
        at += 8 + size


def flipped(file: bytes, at: int) -> bytes:
    """The file with one wrong bit."""
    return file[:at] + bytes([file[at] ^ 1]) + file[at + 1 :]


class GitHub(ThreadingHTTPServer):
    """Has one release, whose file is on the server at ``file_port``."""

    version = ""
    file = b""
    file_port = GITHUB_PORT

    def __init__(self, port: int, certificate: str):
        super().__init__(("0.0.0.0", port), Page)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(FOLDER / f"{certificate}.pem", FOLDER / f"{certificate}.key")
        self.socket = context.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def handle_error(self, request: object, client_address: object) -> None:
        """A board that hangs up is no error here."""


class Page(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        github = self.server
        if self.path.endswith("/releases/latest"):
            self.answer(302, f"{HOME}/releases/tag/v{github.version}")
        elif self.path.endswith(f"/v{github.version}/solar-monitor-esp32.bin"):
            self.answer(302, f"https://{COMPUTER}:{github.file_port}/file?{'x' * 900}")
        else:
            self.answer(200, body=github.file if self.path.startswith("/file?") else b"<html>" * 50_000)

    def answer(self, status: int, location: str = "", body: bytes = b"") -> None:
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        pass


class Board:
    """The emulator, and what the dashboard asks the board."""

    def __init__(self, build: Path, file: bytes):
        flash = FOLDER / "flash.bin"
        flash.write_bytes(file.ljust(4 * 1024 * 1024, b"\xff"))
        options = ("-C", PROJECT, "-B", build, f"-DSDKCONFIG={build}/sdkconfig")
        self.command = ["idf.py", *map(str, options), "qemu", "--flash-file", str(flash), "--qemu-extra-args"]
        self.network = NETWORK
        """What the board is connected to from its next start on."""
        self.log = ""
        self.read = 0
        """How much of the log ``logs()`` has gone through."""
        self.start()

    def start(self) -> None:
        command = [*self.command, f"-nic {self.network},model=open_eth"]
        self.qemu = subprocess.Popen(command, stdout=subprocess.PIPE, start_new_session=True)
        threading.Thread(target=self.follow, args=(self.qemu,), daemon=True).start()

    def stop(self) -> None:
        os.killpg(self.qemu.pid, signal.SIGKILL)
        self.qemu.wait()

    def cut_power(self) -> None:
        self.stop()
        self.start()

    def follow(self, qemu: subprocess.Popen) -> None:
        for line in qemu.stdout:
            self.log += line.decode(errors="replace")
            if b"restarting" in line or b"Rebooting" in line:
                return self.cut_power()

    def logs(self, text: str) -> bool:
        """Whether the board says this, soon or since the last text that was found."""
        deadline = time.monotonic() + LONGEST_PROOF
        while (found := self.log.find(text, self.read)) < 0:
            if time.monotonic() > deadline:
                return False
            time.sleep(0.1)
        self.read = found + len(text)
        return True

    def ask(self, path: str, form: dict[str, str] | None = None) -> dict | None:
        """An answer of the dashboard; None while there is none."""
        connection = http.client.HTTPConnection("127.0.0.1", BOARD_PORT, timeout=30)
        try:
            connection.request("GET" if form is None else "POST", path, form and urlencode(form))
            reply = connection.getresponse()
            return json.loads(reply.read()) if reply.status == 200 else None
        except (OSError, http.client.HTTPException, ValueError):
            return None
        finally:
            connection.close()

    def answer(self, path: str, form: dict[str, str] | None = None) -> dict:
        deadline = time.monotonic() + LONGEST_START
        while (answer := self.ask(path, form)) is None:
            if time.monotonic() > deadline:
                raise SystemExit(f"{self.log}\nno answer to {path}")
            time.sleep(1)
        return answer

    def set_up(self) -> None:
        """Save the settings on the setup page, which is no JSON, and wait for the dashboard."""
        while self.ask("/api/session") is None:
            self.ask("/", SETTINGS)
            time.sleep(2)

    def update(self, version: str) -> None:
        """Press the button."""
        found = self.answer("/api/update/check", {})
        if found["latest"] != version or not found["available"]:
            raise SystemExit(f"expected to find {version}, got {found}")
        self.answer("/api/update/install", {"version": version})

    def after_update(self) -> dict:
        """What the page gets when nothing goes on anymore."""
        while (status := self.answer("/api/update"))["step"]:
            time.sleep(1)
        return status


def main() -> None:
    build = Path(sys.argv[1])
    build.mkdir(parents=True, exist_ok=True)
    FOLDER.mkdir()
    make_certificates()
    file = build_firmware(build)
    github = GitHub(GITHUB_PORT, "github")
    impostor = GitHub(IMPOSTOR_PORT, "impostor")
    practice = [sys.executable, str(PROJECT / "tools/practice_pvs.py"), "--port", str(PVS_PORT)]
    pvs = subprocess.Popen(practice, stdout=subprocess.DEVNULL)
    board = Board(build, file)
    board.set_up()
    version = board.answer("/api/session")["version"]
    problems = 0

    def report(what: str, wanted: object, got: object) -> None:
        nonlocal problems
        problems += wanted != got
        print(f"{what}: {'ok' if wanted == got else f'expected {wanted}, got {got}'}", flush=True)

    github.version = "90.0.0"
    newer = with_version(file, github.version)
    middle = len(newer) // 2
    impostor.file = newer
    for what, github.file, github.file_port, problem in (
        ("a flipped bit", flipped(newer, middle), GITHUB_PORT, TEST_FAILED),
        ("a short file", newer[:middle], GITHUB_PORT, TEST_FAILED),
        ("another version than its name says", file, GITHUB_PORT, FAILED),
        ("another partition table", flipped(newer, TABLE_AT + 8), GITHUB_PORT, NEEDS_CABLE),
        ("a wrong certificate", newer, IMPOSTOR_PORT, FAILED),
    ):
        board.update(github.version)
        status = board.after_update()
        wanted = (version, problem, problem == NEEDS_CABLE)
        report(what, wanted, (status["version"], status["problem"], status["by_hand"]))
    memory = board.answer("/probe")
    print(f"lowest free heap {memory['lowest_ever']}, stack left {memory['stack_left']['pvs']}")
    github.file_port = GITHUB_PORT

    def install(number: str, program: bytes) -> None:
        github.version, github.file = number, with_version(program, number)
        board.update(number)
        report(f"{number} is installed", True, board.logs("restarting with the new version"))

    def runs(what: str, number: str, tried: str, ok: bool) -> None:
        status = board.after_update()
        last = {"from": version, "to": tried, "ok": ok}
        report(what, (number, last), (status["version"], status["last"]))

    install("90.0.1", crashing(file, build))
    report("  it crashes", True, board.logs("IllegalInstruction"))
    runs("  the old version is back", version, "90.0.1", False)

    install("90.0.2", file)
    report("  it is on trial", True, board.logs("has to prove itself"))
    report("  the page waits for its proof", "restart", board.answer("/api/update")["step"])
    board.cut_power()
    runs("  no power before its proof: the old version is back", version, "90.0.2", False)

    board.network = NOBODY
    install("90.0.3", file)
    board.logs("has to prove itself")
    board.network = NETWORK
    report("  it never gets on the network", True, board.logs("the new version does not work"))
    runs("  the old version is back", version, "90.0.3", False)

    install("90.0.4", file)
    report("  it proves itself", True, board.logs("the new version works and stays"))
    board.cut_power()
    runs("  no power after that: it stays", "90.0.4", "90.0.4", True)

    board.stop()
    pvs.terminate()
    if problems:
        raise SystemExit(f"{board.log}\n{problems} problems")


if __name__ == "__main__":
    main()

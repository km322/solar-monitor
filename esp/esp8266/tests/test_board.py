"""Run the board's program in a MicroPython with the ESP8266's TLS and memory, against the practice PVS."""

import shutil
import socket
import struct
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from solar_monitor.dev.mockpvs import MockPVS

PROGRAM = Path(__file__).resolve().parents[1]
BOARD_MEMORY_KB = 38
SPARE_MEMORY_KB = 6
MICROPYTHON = (
    "qemu-arm",
    "/micropython/ports/unix/build-variant/micropython",
    "-X",
    f"heapsize={BOARD_MEMORY_KB - SPARE_MEMORY_KB}K",
)
PAUSE = "SECONDS_BETWEEN_READINGS = 60"


def get(path: str) -> bytes:
    with urllib.request.urlopen("http://127.0.0.1" + path, timeout=20) as answer:
        return answer.read()


def readings() -> list[tuple]:
    """What the page gets: the time, solar, home and grid of every reading."""
    return [reading for reading in struct.iter_unpack("<Ifff", get("/readings")) if reading[0]]


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.pvs = self.enterContext(MockPVS(443))

    def start_board(self, serial: str | None = None):
        """Start the program, with a second between readings instead of a minute."""
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for file in (PROGRAM / "index.html", *(PROGRAM / "tests" / "board").glob("*.py")):
            shutil.copy(file, folder)
        program = (PROGRAM / "main.py").read_text()
        self.assertIn(PAUSE, program)
        (folder / "main.py").write_text(program.replace(PAUSE, "SECONDS_BETWEEN_READINGS = 1"))
        (folder / "settings.py").write_text(
            "WIFI_NAME = 'Home'\nWIFI_PASSWORD = 'made-up'\nPVS_ADDRESS = '127.0.0.1'\n"
            f"PVS_SERIAL = {serial or self.pvs.state.serial!r}\n"
        )
        board = subprocess.Popen((*MICROPYTHON, "main.py"), cwd=folder)
        self.addCleanup(board.wait)
        self.addCleanup(board.kill)
        self.wait_until(self.answers)

    def answers(self) -> bool:
        with socket.socket() as browser:
            return browser.connect_ex(("127.0.0.1", 80)) == 0

    def wait_until(self, condition):
        end = time.monotonic() + 30
        while not condition():
            self.assertLess(time.monotonic(), end, "nothing happened for 30 seconds")
            time.sleep(0.1)

    def test_sends_the_page_and_the_readings(self):
        self.start_board()
        self.assertEqual(get("/"), (PROGRAM / "index.html").read_bytes())
        self.wait_until(readings)
        moment, *power = readings()[-1]
        self.assertAlmostEqual(moment, time.time(), delta=5)
        for value, expected in zip(power, (2.971486, 1.524126, -1.44736), strict=True):
            self.assertAlmostEqual(value, expected, places=5)
        with self.assertRaises(urllib.error.HTTPError) as error:
            get("/settings.py")
        error.exception.close()
        self.assertEqual(error.exception.code, 404)

    def test_keeps_every_five_minutes_of_the_last_day(self):
        day = 1_800_000_000 // 86400 * 86400
        self.pvs.state.clock = lambda: day
        self.start_board()
        self.wait_until(readings)
        for moment in (day + 300, day + 86100, day + 86400):
            self.pvs.state.clock = lambda moment=moment: moment * 1000
            self.wait_until(lambda moment=moment: moment in [reading[0] for reading in readings()])
        self.assertEqual([reading[0] for reading in readings()], [day + 86400, day + 300, day + 86100])

    def test_logs_in_again_after_every_fourth_reading_and_after_a_failure(self):
        self.start_board()
        self.wait_until(lambda: self.pvs.state.login_attempts == 3)
        paths = [path for _, path in self.pvs.state.requests]
        login = ["/vars?name=/sys/info/serialnum&fmt=obj", "/auth?login"]
        read = ["/vars?match=/sys/livedata/&fmt=obj"]
        self.assertEqual(paths[:12], 2 * (login + 4 * read))
        self.pvs.state.vars_status = 500
        self.wait_until(lambda: self.pvs.state.requests[-1][1] == login[0])
        self.pvs.state.vars_status = None
        self.pvs.state.clock = lambda: time.time() + 3600
        self.wait_until(lambda: max(readings())[0] > time.time() + 3000)

    def test_the_end_of_the_serial_number_is_enough(self):
        self.start_board(serial=self.pvs.state.serial[-5:].lower())
        self.wait_until(readings)

    def test_sends_no_password_to_another_device(self):
        self.start_board(serial="ZT000000000000T0002")
        self.wait_until(lambda: len(self.pvs.state.requests) >= 3)
        self.assertEqual(self.pvs.state.login_attempts, 0)
        self.assertEqual(readings(), [])

    def test_a_missing_value_is_not_a_number(self):
        del self.pvs.state.variables["/sys/livedata/site_load_p"]
        self.pvs.state.variables["/sys/livedata/net_p"] = "nan"
        self.start_board()
        self.wait_until(readings)
        _, solar, home, grid = readings()[-1]
        self.assertAlmostEqual(solar, 2.971486, places=5)
        self.assertNotEqual(home, home)
        self.assertNotEqual(grid, grid)

    def test_a_silent_browser_does_not_stop_the_others(self):
        self.start_board()
        with socket.create_connection(("127.0.0.1", 80)):
            self.assertIn(b"<title>", get("/"))
        self.wait_until(readings)


if __name__ == "__main__":
    unittest.main()

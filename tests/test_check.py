"""End-to-end tests of the connection-test command."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from solar_monitor import check, discover
from solar_monitor.dev.mockpvs import MockPVS
from tests.helpers import clean_environment, closed_port

OTHER_SERIAL = "Z9999"


def run_check(*argv: str) -> tuple[int, str]:
    """Run the command with no config file, no .env and no PVS or billing variables."""
    with tempfile.TemporaryDirectory() as tmp, clean_environment():
        config = str(Path(tmp) / "missing.toml")
        out = io.StringIO()
        with redirect_stdout(out):
            code = check.main([*argv, "--config", config, "--no-save"])
    return code, out.getvalue()


class CheckCommandTests(unittest.TestCase):
    def test_practice_run_passes_cleanly_and_shows_app_labels(self):
        code, output = run_check("--mock")
        self.assertEqual(code, 0, output)
        for text in (
            "SOLAR",
            "HOME USAGE",
            "GRID",
            "sending to the grid",
            "2 panels reporting",
            "Numbers add up",
        ):
            self.assertIn(text, output)
        self.assertNotIn("WARN", output)
        self.assertIn("connection test passed.", output)

    def test_practice_night_run_passes_with_a_warning(self):
        code, output = run_check("--mock-night")
        self.assertEqual(code, 0, output)
        self.assertIn("normal at night", output)

    def test_wrong_pvs_never_receives_the_password(self):
        with MockPVS() as pvs:
            code, output = run_check("--host", pvs.address, "--serial", OTHER_SERIAL)
            self.assertEqual(pvs.state.login_attempts, 0)
        self.assertEqual(code, 1)
        self.assertIn("Not sending the password", output)

    def test_too_short_serial_fails_before_contacting_anything(self):
        with MockPVS() as pvs:
            code, output = run_check("--host", pvs.address, "--serial", "0001")
            self.assertEqual(pvs.state.login_attempts, 0)
        self.assertEqual(code, 1)
        self.assertIn("at least its last 5 characters", output)

    def test_invalid_address_is_a_clear_failure(self):
        code, output = run_check("--host", "192.168.1.50:abc", "--serial", OTHER_SERIAL)
        self.assertEqual(code, 1)
        self.assertIn("invalid port", output)

    def test_unreachable_pvs_explains_the_guest_network(self):
        code, output = run_check("--host", f"127.0.0.1:{closed_port()}", "--serial", OTHER_SERIAL)
        self.assertEqual(code, 1)
        self.assertIn("GUEST network", output)

    def test_missing_live_data_is_a_failure_not_a_crash(self):
        with MockPVS() as pvs:
            for name in [n for n in pvs.state.variables if n.startswith("/sys/livedata/")]:
                del pvs.state.variables[name]
            code, output = run_check("--host", pvs.address, "--serial", pvs.state.serial)
        self.assertEqual(code, 1)
        self.assertIn("No live data returned", output)

    def test_http_403_on_identity_suggests_old_firmware(self):
        with MockPVS() as pvs:
            pvs.state.vars_status = 403
            code, output = run_check("--host", pvs.address, "--serial", pvs.state.serial)
        self.assertEqual(code, 1)
        self.assertIn("old firmware", output)

    def test_scan_with_mismatched_serial_explains_instead_of_blaming_network(self):
        found = [("192.168.1.77", {"/sys/info/serialnum": "ZT000000000000T0001"}, False)]
        with mock.patch.object(discover, "find_pvs", return_value=found):
            code, output = run_check("--serial", OTHER_SERIAL)
        self.assertEqual(code, 1)
        self.assertIn("does not match", output)
        self.assertNotIn("GUEST network", output)

    def test_a_real_pvs_host_in_the_environment_is_not_used(self):
        found = [("192.168.1.77", {"/sys/info/serialnum": "ZT000000000000T0001"}, False)]
        with (
            mock.patch.dict(os.environ, {"PVS_HOST": f"127.0.0.1:{closed_port()}"}),
            mock.patch.object(discover, "find_pvs", return_value=found) as find_pvs,
        ):
            code, output = run_check("--serial", OTHER_SERIAL)
        find_pvs.assert_called_once()
        self.assertEqual(code, 1)
        self.assertIn("does not match", output)

    def test_no_network_is_a_clear_failure_without_scanning(self):
        with (
            mock.patch.object(discover, "local_network", return_value=None),
            mock.patch.object(discover, "find_pvs") as find_pvs,
        ):
            code, output = run_check("--serial", OTHER_SERIAL)
        self.assertEqual(code, 1)
        self.assertIn("This computer is not on a network.", output)
        self.assertNotIn("None", output)
        find_pvs.assert_not_called()

    def test_steps_are_numbered_in_order(self):
        code, output = run_check("--mock")
        self.assertEqual(code, 0, output)
        numbers = [line.split("]")[0] for line in output.splitlines() if line.startswith("[")]
        self.assertEqual(numbers, [f"[{n}" for n in range(1, 8)])

    def test_old_firmware_names_the_minimum_builds(self):
        with MockPVS() as pvs:
            pvs.state.variables["/sys/info/sw_rev"] = "2024.01.01.60000"
            code, output = run_check("--host", pvs.address, "--serial", pvs.state.serial)
            self.assertEqual(pvs.state.login_attempts, 0)
        self.assertEqual(code, 1)
        self.assertIn("Firmware build 60000 is older than the local API needs", output)
        self.assertIn("PVS6 build 61840 / PVS5 build 5408", output)


class CaptureTests(unittest.TestCase):
    def test_saved_readings_mask_the_serial(self):
        readings = {"identity": {"/sys/info/serialnum": "ZT000000000000T0001", "/sys/info/model": "PVS6"}}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(check, "CAPTURES_DIR", Path(tmp)):
            path = check.save_readings(readings)
            saved = json.loads(path.read_text())
        self.assertEqual(saved["identity"]["/sys/info/serialnum"], "ZT000000000000*****")
        self.assertNotIn("T0001", path.name)
        self.assertEqual(readings["identity"]["/sys/info/serialnum"], "ZT000000000000T0001")


if __name__ == "__main__":
    unittest.main()

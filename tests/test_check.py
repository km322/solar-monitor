"""End-to-end tests of the connection-test command."""

import io
import ipaddress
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
PRACTICE_PASSWORD = "T0001"
HOME_NETWORK = ipaddress.IPv4Network("192.168.1.0/24")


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
            self.assertIn(text, output, output)
        self.assertNotIn("WARN", output, output)
        self.assertNotIn(PRACTICE_PASSWORD, output, output)
        self.assertIn("ZT000000000000*****", output, output)
        numbers = [line.split("]")[0] for line in output.splitlines() if line.startswith("[")]
        self.assertEqual(numbers, [f"[{n}" for n in range(1, 8)], output)
        self.assertIn("connection test passed.", output, output)

    def test_practice_night_run_warns_that_panel_data_is_hours_old(self):
        code, output = run_check("--mock-night")
        self.assertEqual(code, 0, output)
        self.assertIn("2 panels reporting", output, output)
        self.assertRegex(output, r"panel data is from 4\.\d hours ago")
        self.assertNotIn("382 W", output, output)
        self.assertIn("normal after sunset", output, output)

    def test_no_panels_at_night_is_a_warning(self):
        with MockPVS() as pvs:
            pvs.state.night = True
            code, output = run_check("--host", pvs.address, "--serial", pvs.state.serial)
        self.assertEqual(code, 0, output)
        self.assertIn("No panels reporting. This is normal at night", output, output)

    def test_missing_serial_fails_without_logging_in(self):
        with MockPVS() as pvs:
            code, output = run_check("--host", pvs.address)
            self.assertEqual(pvs.state.login_attempts, 0)
        self.assertEqual(code, 1, output)
        self.assertIn("Set PVS_SERIAL in .env", output, output)
        self.assertIn("problem(s) found", output, output)

    def test_wrong_pvs_never_receives_the_password(self):
        with MockPVS() as pvs:
            code, output = run_check("--host", pvs.address, "--serial", OTHER_SERIAL)
            self.assertEqual(pvs.state.login_attempts, 0)
        self.assertEqual(code, 1, output)
        self.assertIn("Not sending the password", output, output)
        self.assertNotIn(PRACTICE_PASSWORD, output, output)
        self.assertNotIn(OTHER_SERIAL, output, output)

    def test_too_short_serial_fails_before_contacting_anything(self):
        with MockPVS() as pvs:
            code, output = run_check("--host", pvs.address, "--serial", "0001")
            self.assertEqual(pvs.state.login_attempts, 0)
        self.assertEqual(code, 1, output)
        self.assertIn("at least its last 5 characters", output, output)

    def test_invalid_address_is_a_clear_failure(self):
        code, output = run_check("--host", "192.168.1.50:abc", "--serial", OTHER_SERIAL)
        self.assertEqual(code, 1, output)
        self.assertIn("invalid port", output, output)

    def test_address_with_a_trailing_comment_is_invalid_not_a_network_problem(self):
        code, output = run_check("--host", "192.168.1.50\t# the PVS", "--serial", OTHER_SERIAL)
        self.assertEqual(code, 1, output)
        self.assertIn("invalid address", output, output)
        self.assertNotIn("GUEST network", output, output)

    def test_unreachable_pvs_explains_the_guest_network(self):
        code, output = run_check("--host", f"127.0.0.1:{closed_port()}", "--serial", OTHER_SERIAL)
        self.assertEqual(code, 1, output)
        self.assertIn("GUEST network", output, output)

    def test_missing_live_data_is_a_failure_not_a_crash(self):
        with MockPVS() as pvs:
            for name in [n for n in pvs.state.variables if n.startswith("/sys/livedata/")]:
                del pvs.state.variables[name]
            code, output = run_check("--host", pvs.address, "--serial", pvs.state.serial)
        self.assertEqual(code, 1, output)
        self.assertIn("No live data returned", output, output)

    def test_http_403_on_identity_suggests_old_firmware(self):
        with MockPVS() as pvs:
            pvs.state.vars_status = 403
            code, output = run_check("--host", pvs.address, "--serial", pvs.state.serial)
        self.assertEqual(code, 1, output)
        self.assertIn("old firmware", output, output)

    def test_scan_with_mismatched_serial_explains_instead_of_blaming_network(self):
        found = [("192.168.1.77", {"/sys/info/serialnum": "ZT000000000000T0001"}, False)]
        with (
            mock.patch.object(discover, "local_network", return_value=HOME_NETWORK),
            mock.patch.object(discover, "find_pvs", return_value=found) as find_pvs,
        ):
            code, output = run_check("--serial", OTHER_SERIAL)
        find_pvs.assert_called_once_with(OTHER_SERIAL, HOME_NETWORK)
        self.assertEqual(code, 1, output)
        self.assertIn("does not match", output, output)
        self.assertIn("192.168.1.77 (serial ZT000000000000*****)", output, output)
        self.assertNotIn(PRACTICE_PASSWORD, output, output)
        self.assertNotIn(OTHER_SERIAL, output, output)
        self.assertNotIn("GUEST network", output, output)

    def test_no_network_is_a_clear_failure_without_scanning(self):
        with (
            mock.patch.object(discover, "local_network", return_value=None),
            mock.patch.object(discover, "find_pvs") as find_pvs,
        ):
            code, output = run_check("--serial", OTHER_SERIAL)
        self.assertEqual(code, 1, output)
        self.assertIn("This computer is not on a network.", output, output)
        self.assertNotIn("None", output, output)
        find_pvs.assert_not_called()

    def test_old_firmware_names_the_minimum_builds(self):
        with MockPVS() as pvs:
            pvs.state.variables["/sys/info/sw_rev"] = "2024.01.01.60000"
            code, output = run_check("--host", pvs.address, "--serial", pvs.state.serial)
            self.assertEqual(pvs.state.login_attempts, 0)
        self.assertEqual(code, 1, output)
        self.assertIn("Firmware build 60000 is older than the local API needs", output, output)
        self.assertIn("(PVS6 build 61840)", output, output)
        self.assertNotIn("PVS5", output, output)


class TestEnvironmentTests(unittest.TestCase):
    def test_clean_environment_hides_real_pvs_and_billing_settings_and_restores_them(self):
        real = {"PVS_HOST": "192.168.1.50", "PVS_SERIAL": "ZT000000000000T0001", "BILLING_PLAN": "x"}
        with mock.patch.dict(os.environ, real):
            with clean_environment():
                for name in real:
                    self.assertNotIn(name, os.environ)
            for name, value in real.items():
                self.assertEqual(os.environ.get(name), value)


class CaptureTests(unittest.TestCase):
    def test_saved_readings_hide_the_password_and_device_serials(self):
        readings = {
            "identity": {"/sys/info/serialnum": "ZT000000000000T0001", "/sys/info/model": "PVS6"},
            "inverters": [{"sn": "E00000000000001", "msmtEps": "x"}, {"sn": "E00000000000002"}],
            "meters": [
                {"sn": "PVS6M00000001p", "prodMdlNm": "PVS6M0400p"},
                {"sn": "PVS6M00000001c", "prodMdlNm": "PVS6M0400c"},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(check, "CAPTURES_DIR", Path(tmp)):
            path = check.save_readings(readings)
            text = path.read_text()
        saved = json.loads(text)
        self.assertEqual(saved["identity"]["/sys/info/serialnum"], "ZT000000000000*****")
        self.assertEqual([i["sn"] for i in saved["inverters"]], ["inverter-1", "inverter-2"])
        self.assertEqual([m["sn"] for m in saved["meters"]], ["meter-1p", "meter-2c"])
        self.assertEqual(saved["inverters"][0]["msmtEps"], "x")
        for serial in ("T0001", "E00000000000001", "E00000000000002", "PVS6M00000001"):
            self.assertNotIn(serial, text)
        self.assertNotIn("T0001", path.name)
        self.assertEqual(readings["identity"]["/sys/info/serialnum"], "ZT000000000000T0001")
        self.assertEqual(readings["inverters"][0]["sn"], "E00000000000001")


if __name__ == "__main__":
    unittest.main()

"""The connection test, as the command prints it and as the dashboard gets it."""

import io
import ipaddress
import json
import os
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from solar_monitor import check, discover, store, system
from solar_monitor.config import Settings
from solar_monitor.dev.mockpvs import MockPVS
from tests.helpers import clean_environment, closed_port

OTHER_SERIAL = "Z9999"
PRACTICE_PASSWORD = "T0001"
HOME_NETWORK = ipaddress.IPv4Network("192.168.1.0/24")
ZONES = ("America/Los_Angeles", "Asia/Tokyo")
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def digits_hidden(text: str) -> str:
    """``text`` with every number as 9, so that only the layout is compared."""
    return re.sub(r"\d+", "9", text)


def expected_output(name: str) -> str:
    """What the command printed when its layout was last changed on purpose."""
    return (FIXTURES / name).read_text(encoding="utf-8")


def shown_times(text: str, zone: str) -> list[datetime]:
    """Every date with a time in ``text``, read as a time in ``zone``."""
    found = re.findall(r"\d{4}-\d\d-\d\d \d\d:\d\d", text)
    return [datetime.strptime(item, "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo(zone)) for item in found]


def all_are_recent(times: list[datetime]) -> bool:
    """Whether the practice PVS's reading time and panel times are there and about now."""
    return len(times) >= 2 and all(abs(datetime.now(UTC) - shown) < timedelta(hours=1) for shown in times)


def run_check(*argv: str) -> tuple[int, str]:
    """Run the command without any settings but ``argv``."""
    with tempfile.TemporaryDirectory() as tmp, clean_environment():
        config = str(Path(tmp) / "missing.toml")
        out = io.StringIO()
        with redirect_stdout(out):
            code = check.main([*argv, "--config", config, "--no-save"])
    return code, out.getvalue()


class CheckCommandTests(unittest.TestCase):
    def test_practice_night_run_warns_that_panel_data_is_hours_old(self):
        code, output = run_check("--mock-night")
        self.assertEqual(code, 0, output)
        self.assertIn("2 panels reporting", output, output)
        self.assertRegex(output, r"panel data is from 4\.\d hours ago")
        self.assertNotIn("382 W", output, output)
        self.assertIn("normal after sunset", output, output)

    def test_a_mistake_in_the_settings_is_explained(self):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, clean_environment(), redirect_stdout(out):
            config = Path(tmp) / "config.toml"
            config.write_text("[dashboard\n")
            self.assertEqual(check.main(["--config", str(config)]), 1)
        self.assertIn("The settings are not valid", out.getvalue())

    def test_a_missing_time_zone_database_is_not_blamed_on_the_settings(self):
        out = io.StringIO()
        missing = mock.Mock(side_effect=ZoneInfoNotFoundError("No time zone found"))
        with (
            tempfile.TemporaryDirectory() as tmp,
            clean_environment(),
            redirect_stdout(out),
            mock.patch.object(check, "ZoneInfo", missing),
            mock.patch.object(system, "ZoneInfo", missing),
        ):
            config = Path(tmp) / "config.toml"
            config.write_text('[site]\ntimezone = "America/Los_Angeles"\n')
            self.assertEqual(check.main(["--mock", "--config", str(config)]), 1)
        self.assertIn("Python has no time zone database", out.getvalue())
        self.assertNotIn("settings", out.getvalue())

    def test_times_are_printed_in_the_time_zone_of_the_settings(self):
        for zone in ZONES:
            out = io.StringIO()
            with tempfile.TemporaryDirectory() as tmp, clean_environment(), redirect_stdout(out):
                config = Path(tmp) / "config.toml"
                config.write_text(f'[site]\ntimezone = "{zone}"\n')
                self.assertEqual(check.main(["--mock", "--no-save", "--config", str(config)]), 0)
            with self.subTest(zone):
                self.assertTrue(all_are_recent(shown_times(out.getvalue(), zone)))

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
        for host, problem in (("192.168.1.50:abc", "invalid port"), ("192.168.1..50", "invalid address")):
            with self.subTest(host=host):
                code, output = run_check("--host", host, "--serial", OTHER_SERIAL)
                self.assertEqual(code, 1, output)
                self.assertIn(problem, output, output)

    def test_address_with_a_trailing_comment_is_invalid_not_a_network_problem(self):
        code, output = run_check("--host", "192.168.1.50\t# the PVS", "--serial", OTHER_SERIAL)
        self.assertEqual(code, 1, output)
        self.assertIn("invalid address", output, output)
        self.assertNotIn("GUEST network", output, output)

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

    def test_a_scan_that_finds_the_pvs_tests_it_and_shows_its_mac_address(self):
        """MAC addresses are documentation values (RFC 7042)."""
        for configured, expected in (
            ("", "OK    MAC address 00:00:5e:00:53:01 (put it in PVS_MAC in .env)"),
            ("00-00-5E-00-53-01", "OK    MAC address 00:00:5e:00:53:01\n"),
            ("00:00:5e:00:53:02", "WARN  This PVS's MAC address is 00:00:5e:00:53:01, not PVS_MAC"),
        ):
            with (
                self.subTest(configured=configured),
                MockPVS() as pvs,
                mock.patch.object(discover, "local_network", return_value=HOME_NETWORK),
                mock.patch.object(discover, "find_pvs", return_value=[(pvs.address, {}, True)] * 2),
                mock.patch.object(discover, "arp_table", return_value={"127.0.0.1": "00:00:5e:00:53:01"}),
                mock.patch.object(check, "load_settings", return_value=Settings(mac=configured)),
            ):
                code, output = run_check("--serial", pvs.state.serial)
                self.assertEqual(code, 0, output)
                self.assertIn(f"Found a PVS at {pvs.address}", output, output)
                self.assertIn("More than one matching PVS", output, output)
                self.assertIn(expected, output, output)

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

    def test_a_container_on_dockers_network_says_what_to_do_instead_of_scanning(self):
        with (
            mock.patch.object(discover, "on_container_network", return_value=True),
            mock.patch.object(discover, "find_pvs") as find_pvs,
        ):
            code, output = run_check("--serial", OTHER_SERIAL)
            _, unreachable = run_check("--host", f"127.0.0.1:{closed_port()}", "--serial", OTHER_SERIAL)
        find_pvs.assert_not_called()
        self.assertEqual(code, 1, output)
        self.assertIn(discover.CONTAINER_HELP, output, output)
        self.assertNotIn("GUEST network", output, output)
        self.assertNotIn("This computer's address", unreachable, unreachable)

    def test_old_firmware_names_the_minimum_builds(self):
        with MockPVS() as pvs:
            pvs.state.variables["/sys/info/sw_rev"] = "2024.01.01.60000"
            code, output = run_check("--host", pvs.address, "--serial", pvs.state.serial)
            self.assertEqual(pvs.state.login_attempts, 0)
        self.assertEqual(code, 1, output)
        self.assertIn("Firmware build 60000 is older than the local API needs", output, output)
        self.assertIn("(PVS6 build 61840)", output, output)
        self.assertNotIn("PVS5", output, output)


class FakeLogger:
    host = "192.168.1.50"
    failures = 3


class DiagnoseTests(unittest.TestCase):
    """The same test, returned for the dashboard instead of printed."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "solar.db"
        self.enterContext(mock.patch.object(check, "CAPTURES_DIR", Path(tmp.name) / "captures"))
        self.captures = check.CAPTURES_DIR

    def diagnose(self, settings, logger=None, practice=False):
        out = io.StringIO()
        with redirect_stdout(out):
            result = check.diagnose(settings, self.db, logger, practice=practice, clock=lambda: 1_800_000_000)
        self.assertEqual(out.getvalue(), "", "diagnose must not print")
        self.assertFalse(self.captures.exists(), "diagnose must not save readings")
        json.dumps(result, allow_nan=False)
        return result

    def items(self, result, kind):
        return [item for step in result["steps"] for item in step["items"] if item["kind"] == kind]

    def test_practice_run_passes_with_every_step_the_command_prints(self):
        result = self.diagnose(Settings(), practice=True)
        self.assertEqual((result["failures"], result["warnings"]), (0, 0))
        self.assertTrue(result["finished"])
        self.assertTrue(result["practice"])
        self.assertEqual(result["ran_at"], 1_800_000_000)
        self.assertEqual(result["tips"], [])
        titles = [step["title"] for step in result["steps"]]
        self.assertEqual(
            titles,
            [
                "Finding the PVS",
                "Reaching it",
                "Identifying it (no password sent)",
                "Logging in",
                "Right now (whole system)",
                "Meters",
                "Panels",
            ],
        )
        labels = [item["label"] for item in self.items(result, "reading")]
        self.assertEqual(labels[:3], ["Solar", "Home usage", "Grid"])
        self.assertIn("Solar Production", labels)
        (panels,) = self.items(result, "panels")
        self.assertEqual(len(panels["rows"]), 2)
        self.assertAlmostEqual(panels["total_w"], sum(row["watts"] for row in panels["rows"]))
        self.assertTrue(all(isinstance(row["last_report"], int) for row in panels["rows"]))
        self.assertNotIn(PRACTICE_PASSWORD, json.dumps(result))

    def test_times_are_in_the_time_zone_of_the_settings(self):
        for zone in ZONES:
            with self.subTest(zone):
                result = self.diagnose(Settings(timezone=zone), practice=True)
                self.assertTrue(all_are_recent(shown_times(json.dumps(result), zone)))

    def test_the_configured_pvs_is_used_and_its_password_never_appears(self):
        with MockPVS() as pvs:
            settings = Settings(host=pvs.address, serial=f" {pvs.state.serial.lower()} ")
            result = self.diagnose(settings)
            self.assertEqual(pvs.state.login_attempts, 1)
        self.assertEqual(result["failures"], 0)
        self.assertFalse(result["practice"])
        self.assertNotIn(PRACTICE_PASSWORD, json.dumps(result))

    def test_an_unreachable_pvs_stops_the_test_with_what_to_try_and_tips(self):
        result = self.diagnose(Settings(host=f"127.0.0.1:{closed_port()}", serial=OTHER_SERIAL))
        self.assertEqual(result["failures"], 1)
        self.assertFalse(result["finished"])
        self.assertEqual(len(result["steps"]), 2)
        (fail,) = self.items(result, "fail")
        self.assertIn("No answer from", fail["text"])
        (help_item,) = self.items(result, "help")
        self.assertIn("GUEST network", help_item["text"])
        self.assertNotIn("\n", help_item["text"])
        self.assertEqual(result["tips"], list(check.SERVICE_TIPS))

    def test_night_panel_data_is_a_warning(self):
        with MockPVS() as pvs:
            pvs.state.night = True
            result = self.diagnose(Settings(host=pvs.address, serial=pvs.state.serial))
        self.assertEqual((result["failures"], result["warnings"]), (0, 1))
        self.assertIn("normal at night", self.items(result, "warn")[0]["text"])

    def test_the_logger_state_and_its_polls_are_included(self):
        conn = store.connect(self.db)
        conn.execute("INSERT INTO polls (ts, host, ok, error) VALUES (100, 'h', 1, NULL)")
        conn.execute(
            "INSERT INTO polls (ts, host, ok, error) VALUES (400, 'h', 0, 'PVSUnreachable: timed out')"
        )
        conn.commit()
        conn.close()
        result = self.diagnose(Settings(), FakeLogger(), practice=True)
        self.assertEqual(
            result["logger"],
            {
                "running": True,
                "address": "192.168.1.50",
                "failures_in_a_row": 3,
                "polls": {"ts": 400, "ok": False, "error": "PVSUnreachable: timed out", "last_good": 100},
                "home_below_zero": None,
            },
        )

    def test_home_usage_stored_below_zero_this_week_is_reported_with_the_reason(self):
        now = 1_800_000_000
        conn = store.connect(self.db)
        for ts, load in ((now - 8 * 86400, -9.0), (now - 3600, -6.86), (now - 3300, -7.5), (now - 300, -0.1)):
            conn.execute("INSERT INTO site (ts, source, site_load_p) VALUES (?, 'livedata', ?)", (ts, load))
        conn.commit()
        conn.close()
        status = self.diagnose(Settings(), practice=True)["logger"]["home_below_zero"]
        self.assertEqual(
            status,
            {
                "count": 2,
                "lowest_kw": -7.5,
                "last_ts": now - 3300,
                "days": 7,
                "explanation": check.HOME_BELOW_ZERO_EXPLANATION,
            },
        )
        self.assertIn("reads backwards", status["explanation"])

    def test_live_home_usage_below_zero_is_a_warning_with_the_reason(self):
        with MockPVS() as pvs:
            pvs.state.variables["/sys/livedata/pv_p"] = "0.0"
            pvs.state.variables["/sys/livedata/net_p"] = "-6.856726"
            pvs.state.variables["/sys/livedata/site_load_p"] = "-6.856726"
            result = self.diagnose(Settings(host=pvs.address, serial=pvs.state.serial))
        (step,) = [step for step in result["steps"] if step["title"] == "Right now (whole system)"]
        kinds = [(item["kind"], item.get("text") or item.get("value")) for item in step["items"]]
        self.assertIn(("reading", "-6.86 kW"), kinds)
        self.assertIn(("reading", "6.86 kW sending to the grid"), kinds)
        self.assertIn(("warn", "Home usage reads below zero (-6.86 kW)."), kinds)
        self.assertIn(("note", check.HOME_BELOW_ZERO_EXPLANATION), kinds)

    def test_a_setting_refused_before_the_first_step_is_still_shown(self):
        for settings, text in (
            (Settings(host="127.0.0.1:1", serial="AB12"), "at least its last 5 characters"),
            (Settings(host="127.0.0.1:1", serial=OTHER_SERIAL, mac="zz:zz"), "PVS_MAC in .env"),
        ):
            with self.subTest(text=text):
                result = self.diagnose(settings)
                self.assertEqual(result["failures"], 1)
                self.assertFalse(result["finished"])
                (step,) = result["steps"]
                self.assertEqual(step["title"], check.SETTINGS_STEP)
                self.assertIn(text, step["items"][0]["text"])

    def test_an_unexpected_error_is_reported_as_a_failure_not_raised(self):
        with (
            mock.patch.object(check, "_open_client", side_effect=RuntimeError("surprise")),
            self.assertLogs("solar_monitor.check", "ERROR"),
        ):
            result = self.diagnose(Settings(host="127.0.0.1:1", serial=OTHER_SERIAL), FakeLogger())
        self.assertEqual(result["failures"], 1)
        self.assertFalse(result["finished"])
        self.assertIn("unexpected error: surprise", self.items(result, "fail")[0]["text"])
        self.assertTrue(result["logger"]["running"])

    def test_without_a_logger_or_database_the_logger_is_reported_as_not_running(self):
        result = self.diagnose(Settings(), practice=True)
        self.assertEqual(
            result["logger"],
            {
                "running": False,
                "address": None,
                "failures_in_a_row": 0,
                "polls": None,
                "home_below_zero": None,
            },
        )


class OutputLayoutTests(unittest.TestCase):
    """The printed report, line for line, so that a change to it is made on purpose."""

    def test_a_practice_run_prints_exactly_this(self):
        code, output = run_check("--mock")
        self.assertEqual(code, 0, output)
        self.assertEqual(digits_hidden(output), expected_output("check_output_mock.txt"))
        self.assertNotIn(PRACTICE_PASSWORD, output, output)
        numbers = [line.split("]")[0] for line in output.splitlines() if line.startswith("[")]
        self.assertEqual(numbers, [f"[{n}" for n in range(1, 8)], output)

    def test_an_unreachable_pvs_prints_exactly_this(self):
        with mock.patch.object(discover, "local_ipv4", return_value="192.168.1.20"):
            code, output = run_check("--host", f"127.0.0.1:{closed_port()}", "--serial", OTHER_SERIAL)
        self.assertEqual(code, 1, output)
        self.assertEqual(digits_hidden(output), expected_output("check_output_unreachable.txt"))


class TestEnvironmentTests(unittest.TestCase):
    def test_clean_environment_hides_real_pvs_and_billing_settings_and_restores_them(self):
        real = {"PVS_HOST": "192.168.1.50", "PVS_SERIAL": "ZT000000000000T0001", "BILLING_PLAN": "x"}
        with mock.patch.dict(os.environ, real):
            with clean_environment():
                for name in real:
                    self.assertNotIn(name, os.environ)
            for name, value in real.items():
                self.assertEqual(os.environ.get(name), value)


class FormatTests(unittest.TestCase):
    def test_ages(self):
        for seconds, text in (
            (-5, "in the future (PVS clock is ahead)"),
            (170, "3 min ago"),
            (5400, "1.5 hours ago"),
            (3 * 86400, "3 days ago"),
        ):
            self.assertEqual(check.fmt_age(seconds), text)

    def test_times_that_cannot_be_read_are_shown_as_they_are(self):
        self.assertEqual(check.local_time("28/11/2026 00:40", None), "28/11/2026 00:40")
        self.assertEqual(check.local_time(None, None), "n/a")

    def test_times_are_in_the_time_zone_of_the_settings(self):
        for zone, shown in (("America/Los_Angeles", "2026-11-27 16:40"), ("Asia/Tokyo", "2026-11-28 09:40")):
            tz = check.Report(zone, echo=False).tz
            self.assertEqual(check.local_time("2026-11-28T00:40:00Z", tz), shown)


class CaptureTests(unittest.TestCase):
    def test_the_command_says_where_it_saved_the_readings_or_why_it_could_not(self):
        """A container's own files can be read-only."""
        for saved, text in (
            ([check.CAPTURES_DIR / "now" / "readings.json"], f"to {Path('captures/now/readings.json')}"),
            (PermissionError("read-only"), "could not be saved: read-only"),
        ):
            out = io.StringIO()
            with (
                self.subTest(text=text),
                tempfile.TemporaryDirectory() as tmp,
                clean_environment(),
                MockPVS() as pvs,
                mock.patch.object(check, "save_readings", side_effect=saved),
                redirect_stdout(out),
            ):
                options = ["--host", pvs.address, "--serial", pvs.state.serial]
                code = check.main([*options, "--config", str(Path(tmp) / "missing.toml")])
                self.assertEqual(code, 0, out.getvalue())
                self.assertIn(text, out.getvalue())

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
            text = path.read_text(encoding="utf-8")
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

"""The launchd service definition and its install guard."""

import unittest
from pathlib import Path
from unittest import mock

from solar_monitor import service


class ServiceTests(unittest.TestCase):
    def test_plist_runs_the_app_and_restarts_it(self):
        plist = service.plist_contents("/usr/bin/python3", Path("/Users/x/solar-monitor"))
        self.assertEqual(plist["ProgramArguments"][:3], ["/usr/bin/python3", "-m", "solar_monitor.run"])
        self.assertIn("--log-file", plist["ProgramArguments"])
        self.assertTrue(plist["KeepAlive"])
        self.assertTrue(plist["RunAtLoad"])
        self.assertEqual(plist["WorkingDirectory"], "/Users/x/solar-monitor")

    def test_protected_folders_are_detected(self):
        with mock.patch.object(Path, "home", return_value=Path("/Users/x")):
            self.assertEqual(service.protected_folder(Path("/Users/x/Downloads/solar-monitor")), "Downloads")
            self.assertIsNone(service.protected_folder(Path("/Users/x/solar-monitor")))

    def test_install_refuses_inside_downloads(self):
        with (
            mock.patch.object(service, "protected_folder", return_value="Downloads"),
            mock.patch.object(service, "_launchctl") as launchctl,
            mock.patch("builtins.print"),
        ):
            self.assertEqual(service.install(), 1)
            launchctl.assert_not_called()


if __name__ == "__main__":
    unittest.main()

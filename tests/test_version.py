"""The app's version: one number, in the package (where the ESP32 firmware finds it) and in pyproject.toml."""

import re
import tomllib
import unittest

from solar_monitor import __version__, config


class VersionTests(unittest.TestCase):
    def test_pyproject_and_the_package_carry_the_same_semantic_version(self):
        with (config.PROJECT_ROOT / "pyproject.toml").open("rb") as file:
            project = tomllib.load(file)["project"]
        self.assertEqual(project["version"], __version__)
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")

    def test_the_firmware_finds_the_version_in_the_package(self):
        cmake = (config.PROJECT_ROOT / "esp/esp32/CMakeLists.txt").read_text("utf-8")
        source, pattern = re.search(r'STRINGS "\S+?}/(\S+)" version_line REGEX "(.+)"', cmake).groups()
        lines = (config.PROJECT_ROOT / "esp/esp32" / source).read_text("utf-8").splitlines()
        found = [line for line in lines if re.search(pattern, line)]
        self.assertEqual(found, [f'__version__ = "{__version__}"'])


if __name__ == "__main__":
    unittest.main()

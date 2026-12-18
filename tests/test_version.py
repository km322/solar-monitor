"""The app's version: one number, in the package and in pyproject.toml."""

import tomllib
import unittest

from solar_monitor import __version__, config


class VersionTests(unittest.TestCase):
    def test_pyproject_and_the_package_carry_the_same_semantic_version(self):
        with (config.PROJECT_ROOT / "pyproject.toml").open("rb") as file:
            project = tomllib.load(file)["project"]
        self.assertEqual(project["version"], __version__)
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")


if __name__ == "__main__":
    unittest.main()

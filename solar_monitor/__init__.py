"""Local logger and dashboard for a SunPower PVS solar system."""

import sys

if sys.version_info < (3, 11):  # noqa: UP036 - must run on old Pythons to explain the problem
    raise SystemExit(
        f"Solar Monitor needs Python 3.11 or newer, but {sys.executable} is Python "
        f"{sys.version.split()[0]}. Install a newer Python (for example from python.org) "
        "and run the command again with it, for example python3.13 instead of python3."
    )

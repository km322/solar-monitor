"""Local logger and dashboard for a SunPower PVS solar system.

``__version__`` is the app's version (semantic versioning). ``pyproject.toml`` carries the same
number, and a test keeps the two equal.

On a Python older than 3.11, importing the package stops with a message that names the
Python it found and says to use a newer one. The ruff rule UP036 calls that version check
outdated, but it has to stay: it runs on exactly those old Pythons to explain the problem.
"""

__version__ = "0.9.1"

import sys

if sys.version_info < (3, 11):  # noqa: UP036
    example = "py -3.13 instead of python" if sys.platform == "win32" else "python3.13 instead of python3"
    raise SystemExit(
        f"Solar Monitor needs Python 3.11 or newer, but {sys.executable} is Python "
        f"{sys.version.split()[0]}. Install a newer Python (for example from python.org) "
        f"and run the command again with it, for example {example}."
    )

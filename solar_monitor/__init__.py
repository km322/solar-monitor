"""Local logger and dashboard for a SunPower PVS solar system.

Importing it on a Python older than 3.11 stops with a message that says what to do.
"""

__version__ = "0.12.0"

import sys

if sys.version_info < (3, 11):
    example = "py -3.13 instead of python" if sys.platform == "win32" else "python3.13 instead of python3"
    raise SystemExit(
        f"Solar Monitor needs Python 3.11 or newer, but {sys.executable} is Python "
        f"{sys.version.split()[0]}. Install a newer Python (for example from python.org) "
        f"and run the command again with it, for example {example}."
    )

"""Test suite. Logger output is silenced here; tests that care use ``assertLogs``."""

import logging

logging.getLogger("solar_monitor").addHandler(logging.NullHandler())

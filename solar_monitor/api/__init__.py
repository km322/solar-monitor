"""The dashboard's answers, one module per screen. Each function only reads, and returns plain JSON data.

The words for energy and the panel status colors follow the SunStrong Connect app (docs/research-brief.md,
section 2).
"""

from ..energy import RANGES
from .history_view import history
from .home_view import now
from .panels_view import panel_detail, panels
from .pge_view import pge_report
from .timelapse_view import timelapse

__all__ = [
    "RANGES",
    "history",
    "now",
    "panel_detail",
    "panels",
    "pge_report",
    "timelapse",
]

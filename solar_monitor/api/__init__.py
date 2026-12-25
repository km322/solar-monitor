"""Read-side queries that power the dashboard. Every function returns plain JSON-able data.

Period wording follows the SunStrong Connect app (Solar Production, Home
Consumption, Net Grid Usage (Import/Export), Energy Mix, panel status colors);
see docs/research-brief.md section 2. Right-now power uses plainer words on the
dashboard (Solar, Home, Grid).

* ``home_view``: ``/api/now``, with Home's short version of the check against PG&E.
* ``history_view``: ``/api/history``.
* ``panels_view``: ``/api/panels`` and ``/api/panels/<serial>``.
* ``timelapse_view``: ``/api/timelapse``, one day of every panel for the Panels screen's replay.
* ``pge_view``: ``/api/pge``, the PVS's grid readings checked hour by hour against PG&E's meter,
  and ``pge_check``, the short version Home warns with.
* ``scales``: fixed chart axes shared by History and Panels, cached for 15 minutes.
* ``common``: site-counter reads and helpers the views share.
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

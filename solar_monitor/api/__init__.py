"""Read-side queries that power the dashboard. Every function returns plain JSON-able data.

Period wording follows the SunStrong Connect app (Solar Production, Home
Consumption, Net Grid Usage (Import/Export), Energy Mix, panel status colors);
see docs/research-brief.md section 2. Right-now power uses plainer words on the
dashboard (Solar, Home, Grid).

* ``home_view``: ``/api/now``.
* ``history_view``: ``/api/history``.
* ``panels_view``: ``/api/panels`` and ``/api/panels/<serial>``.
* ``scales``: fixed chart axes shared by History and Panels, cached for 15 minutes.
* ``common``: site-counter reads and helpers the views share.
"""

from ..energy import RANGES
from .history_view import history
from .home_view import now
from .panels_view import panel_detail, panels
from .scales import clear_scale_cache

__all__ = ["RANGES", "clear_scale_cache", "history", "now", "panel_detail", "panels"]

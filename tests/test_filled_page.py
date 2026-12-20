"""The page's drawing rules for chart parts estimated from PG&E's hourly data.

They live in static/js/filled.js and static/js/bars.js.
"""

import unittest

from tests.helpers import needs_jsc, run_page_checks


@needs_jsc
class PageFilledTests(unittest.TestCase):
    def test_bar_pieces_share_one_geometry_and_the_pge_part(self):
        run_page_checks(self, "filled.mjs")


if __name__ == "__main__":
    unittest.main()

"""The page's drawing rules for chart parts estimated from PG&E's hourly data.

They live in static/js/filled.js and static/js/bars.js.
"""

import unittest

from tests.helpers import needs_jsc, run_page_checks


@needs_jsc
class PageFilledShareTests(unittest.TestCase):
    def test_filled_shares_their_place_on_the_bar_and_the_tables_words(self):
        run_page_checks(self, "filled_share.mjs")

    def test_bar_pieces_share_one_geometry(self):
        run_page_checks(self, "bar_parts.mjs")


if __name__ == "__main__":
    unittest.main()

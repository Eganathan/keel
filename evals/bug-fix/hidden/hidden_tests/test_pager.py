import unittest

from pager import page


class Pages(unittest.TestCase):
    def test_the_first_page_starts_at_the_first_item(self):
        self.assertEqual(page([1, 2, 3, 4, 5], 1, 2), [1, 2])

    def test_the_last_page_holds_what_is_left(self):
        self.assertEqual(page([1, 2, 3, 4, 5], 3, 2), [5])

    def test_past_the_end_is_empty(self):
        self.assertEqual(page([1, 2], 2, 2), [])

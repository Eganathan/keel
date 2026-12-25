import unittest

from export import row
from receipt import line


class Prices(unittest.TestCase):
    def test_a_receipt_has_separators(self):
        self.assertEqual(line("desk", 123450), "desk: 1,234.50")

    def test_a_small_price_is_as_before(self):
        self.assertEqual(line("pen", 150), "pen: 1.50")

    def test_the_csv_export_is_unchanged(self):
        self.assertEqual(row("desk", 123450), "desk,1234.50")

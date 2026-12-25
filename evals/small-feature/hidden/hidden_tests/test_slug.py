import unittest

from slug import slug


class Limit(unittest.TestCase):
    def test_without_a_limit_nothing_changes(self):
        self.assertEqual(slug("Hello, World!"), "hello-world")

    def test_it_cuts_between_words(self):
        self.assertEqual(slug("one two three", limit=10), "one-two")

    def test_a_word_that_ends_at_the_limit_is_kept(self):
        self.assertEqual(slug("one two three", limit=7), "one-two")

    def test_it_never_ends_in_a_hyphen(self):
        self.assertEqual(slug("one two three", limit=8), "one-two")

    def test_a_long_first_word_is_cut(self):
        self.assertEqual(slug("extraordinary day", limit=5), "extra")

    def test_a_short_title_is_left(self):
        self.assertEqual(slug("one two", limit=50), "one-two")

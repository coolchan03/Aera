import unittest

from aera.plain_errors import plain


class Tests(unittest.TestCase):
    def test_programming_words_are_replaced(self):
        for make in (lambda: int("zz"), lambda: "".get("a"), lambda: set([[1]]), lambda: list(5), lambda: {}["x"]):
            try:
                make()
            except Exception as error:
                self.assertRegex(plain(error), "whole number|wrong kind")

    def test_the_apps_own_messages_are_kept(self):
        self.assertEqual(plain(ValueError("Choose a customer for the invoice.")),
                         "Choose a customer for the invoice.")

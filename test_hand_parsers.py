"""Three places that used a slow-prone regular expression are now split by hand; they must answer as the regex did."""
from __future__ import annotations

import re
import time
import unittest

from aigen.fake_lmstudio import pairs
from server import looks_like_email

OLD_EMAIL = re.compile(r"[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+")
OLD_PAIR = re.compile(r"^(\d+)\. (.+) \+ (.+)$", re.M)

EMAILS = ["a@b.co", "first.last@mail.example.org", "a@b", "a@.co", "a@b.", "@b.co", "a@@b.co", "a b@c.de", "a@b c.de", "a@b.c>",
          "a<@b.co", 'a@b".co', "a@b.c'o", "", "plain text", "a@b@c.de", "a@b..c", "a@.b.", "x@y.z", "tab\t@b.co"]


class EmailTests(unittest.TestCase):
    def test_it_agrees_with_the_old_regular_expression(self) -> None:
        for text in EMAILS:
            self.assertEqual(looks_like_email(text), OLD_EMAIL.fullmatch(text) is not None, repr(text))

    def test_a_hostile_string_is_answered_at_once(self) -> None:
        start = time.perf_counter()
        looks_like_email("a@" + "b." * 20000 + "!" + " ")
        self.assertLess(time.perf_counter() - start, 1.0)


class PairTests(unittest.TestCase):
    PROMPT = "Pairs:\n1. fire + water\n2. a + b + c\n3. no pair here\nx. a + b\n4.  + b\n5. a + \n12. moon + bread\n"

    def test_it_agrees_with_the_old_regular_expression(self) -> None:
        self.assertEqual(pairs(self.PROMPT), OLD_PAIR.findall(self.PROMPT))

    def test_the_numbers_and_both_names_come_back(self) -> None:
        self.assertEqual(pairs("1. fire + water\n2. a + b + c"), [("1", "fire", "water"), ("2", "a + b", "c")])
        self.assertEqual(pairs("nothing here"), [])


if __name__ == "__main__":
    unittest.main()

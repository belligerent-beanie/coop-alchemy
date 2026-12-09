"""The preview tool only accepts sensible numbers for its port and its unlock count."""
from __future__ import annotations

import argparse
import unittest

from ops.preview import achievement_count, port_number


class PreviewArgumentTests(unittest.TestCase):
    def test_in_range_numbers_are_accepted(self) -> None:
        self.assertEqual(port_number("1"), 1)
        self.assertEqual(port_number("65535"), 65535)
        self.assertEqual(achievement_count("0"), 0)
        self.assertEqual(achievement_count("1000"), 1000)

    def test_out_of_range_numbers_are_refused(self) -> None:
        for text in ("0", "65536", "-5"):
            with self.assertRaises(argparse.ArgumentTypeError):
                port_number(text)
        for text in ("-1", "1001"):
            with self.assertRaises(argparse.ArgumentTypeError):
                achievement_count(text)


if __name__ == "__main__":
    unittest.main()

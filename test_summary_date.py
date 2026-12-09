"""The summary's --date becomes a file name, so only a real calendar day is accepted."""
from __future__ import annotations

import argparse
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from ops import daily_summary


class SummaryDateTests(unittest.TestCase):
    def test_a_real_day_is_accepted_and_written_in_full(self) -> None:
        self.assertEqual(daily_summary.calendar_day("2026-11-05"), "2026-11-05")
        self.assertEqual(daily_summary.calendar_day("2026-1-5"), "2026-01-05")

    def test_anything_else_is_refused(self) -> None:
        for text in ("../x", "..\\..\\x", "2026-13-01", "2026-11-05/../../x", "", "yesterday"):
            with self.assertRaises(argparse.ArgumentTypeError, msg=text):
                daily_summary.calendar_day(text)

    def test_main_refuses_a_path_as_the_date_and_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as live, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as stopped:
                daily_summary.main(["--live-dir", live, "--date", "../escape"])
            self.assertEqual(stopped.exception.code, 2)
            self.assertFalse((Path(live) / "summaries").exists())
            self.assertFalse((Path(live) / "escape.txt").exists())


if __name__ == "__main__":
    unittest.main()

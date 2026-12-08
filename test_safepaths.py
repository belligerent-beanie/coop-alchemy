"""Paths from the command line stay inside the approved folders."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from safepaths import OutsideFolders, approved


class ApprovedTests(unittest.TestCase):
    def test_inside_is_accepted_and_outside_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            inside = Path(folder) / "a.json"
            self.assertEqual(approved(inside), os.path.realpath(inside))
        with self.assertRaises(OutsideFolders):
            approved(Path(__file__).resolve().anchor + "not-an-approved-folder")


if __name__ == "__main__":
    unittest.main()

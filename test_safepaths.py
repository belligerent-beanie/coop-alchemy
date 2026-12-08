"""Paths from the command line stay inside the approved folders."""
from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import image_check
import recipe_flowchart
import recipe_report
import validate_recipes
from ops import backup, daily_summary
from safepaths import OutsideFolders, approved
from test_coop import RECIPES

# a folder that is neither the game's, nor the temporary one, nor above the home folder; it need not exist
OUTSIDE = os.path.join(Path(__file__).resolve().anchor, "not-an-approved-folder")


class ApprovedTests(unittest.TestCase):
    def test_inside_is_accepted_and_outside_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            inside = Path(folder) / "a.json"
            self.assertEqual(approved(inside), os.path.realpath(inside))
        with self.assertRaises(OutsideFolders):
            approved(os.path.join(OUTSIDE, "a.json"))

    def test_the_data_and_live_folders_are_approved_when_named(self) -> None:
        for variable in ("ALCHEMY_DATA_DIR", "ALCHEMY_LIVE_DIR"):
            with mock.patch.dict(os.environ, {variable: OUTSIDE}):
                self.assertTrue(approved(os.path.join(OUTSIDE, "a.json")))

    def test_starting_from_the_drive_root_does_not_approve_everything(self) -> None:
        with mock.patch("os.getcwd", return_value=Path(__file__).resolve().anchor):
            with self.assertRaises(OutsideFolders):
                approved(os.path.join(OUTSIDE, "a.json"))

    def test_a_refused_restore_is_a_backup_error(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            made = Path(folder) / "one"
            made.mkdir()
            (made / "backup.json").write_text("{}", encoding="utf-8")
            with self.assertRaises(backup.BackupError):
                backup.restore(Path(folder), "one", Path(OUTSIDE), force=True)


class ToolTests(unittest.TestCase):
    """The tools still read and write files in an approved folder, and say so plainly when refused."""

    def test_an_svg_outside_the_folders_is_refused(self) -> None:
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
            code = recipe_flowchart.main(["recipe_flowchart", str(RECIPES), "--svg", os.path.join(OUTSIDE, "a.svg")])
        self.assertEqual(code, 1)
        self.assertIn("outside the folders", errors.getvalue())

    def test_the_daily_summary_refuses_without_a_crash(self) -> None:
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertEqual(daily_summary.main(["--live-dir", OUTSIDE]), 2)
        self.assertIn("outside the folders", errors.getvalue())

    def test_the_recipe_tools_run(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            book = Path(folder) / "recipes.json"
            book.write_bytes(RECIPES.read_bytes())
            out = Path(folder)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                validate_recipes.main(["validate_recipes", str(book)])
                image_check.main(["image_check", str(book), "--images", folder])
                recipe_report.main(["recipe_report", str(book), "-o", str(out / "report.txt")])
                recipe_flowchart.main(["recipe_flowchart", str(book), "-o", str(out / "a.mmd"),
                                       "--html", str(out / "a.html"), "--dot", str(out / "a.dot")])
            for name in ("report.txt", "a.mmd", "a.html", "a.dot"):
                self.assertTrue((out / name).is_file(), name)


if __name__ == "__main__":
    unittest.main()

"""The test groups (testgroups.py) stay complete and agree with what the tests import."""
from __future__ import annotations

import contextlib
import io
import re
import subprocess
import unittest
from unittest import mock

import run_tests
import testgroups
from testgroups import GROUPS, HERE, NARROW, groups_for


def imported(text: str) -> set[str]:
    """The modules a file imports at top level, including `mod` in `from package import mod`."""
    found = set(re.findall(r"^(?:from|import)\s+([\w.]+)", text, re.MULTILINE))
    for package, names in re.findall(r"^from\s+([\w.]+)\s+import\s+\(?([\w ,]+)", text, re.MULTILINE):
        found.update(f"{package}.{name.split()[0]}" for name in names.split(",") if name.strip())
    return found


class Groups(unittest.TestCase):
    def test_every_test_file_is_in_exactly_one_group(self):
        listed = [module for group in GROUPS for module in testgroups.tests_in(group)]
        self.assertEqual(sorted(listed), sorted(f.stem for f in HERE.glob("test_*.py")))

    def test_narrow_names_only_real_groups(self):
        for pattern, groups in NARROW:
            self.assertLessEqual(set(groups.split()), set(GROUPS), pattern)

    def test_a_test_that_imports_a_narrow_module_is_in_one_of_its_groups(self):
        for test in HERE.glob("test_*.py"):
            text = test.read_text(encoding="utf-8")
            for dotted in imported(text):
                path = dotted.replace(".", "/") + ".py"
                if (HERE / path).is_file() and not dotted.startswith("test"):
                    self.assertIn(testgroups.group_of(test.stem), groups_for(path), f"{test.name} imports {path}")

    def test_what_a_change_runs(self):
        self.assertEqual(groups_for("bots.py"), {"play"})
        self.assertEqual(groups_for("HUMAN_TODO.md"), set())
        self.assertEqual(groups_for("test_bots.py"), {"play"})
        for core in ("server.py", "games.py", "a_new_module.py", "test_recipes.json", "run_tests.py"):
            self.assertEqual(groups_for(core), set(GROUPS), core)

    def test_a_borrowed_test_helper_runs_its_borrowers(self):
        self.assertLessEqual({"play", "connections", "accounts"}, groups_for("test_coop.py"))

    def test_no_narrow_module_is_imported_by_core_code(self):
        narrow = {f.relative_to(HERE).as_posix() for f in [*HERE.glob("*.py"), *HERE.glob("*/*.py")]
                  if not f.name.startswith("test_")}
        narrow = {path for path in narrow if groups_for(path) != set(GROUPS)}
        core = [f for f in HERE.glob("*.py") if f.name != "server.py" and not f.name.startswith("test_")
                and groups_for(f.name) == set(GROUPS)]
        for importer in core:
            text = importer.read_text(encoding="utf-8")
            for name in (dotted.replace(".", "/") for dotted in imported(text)):
                self.assertNotIn(f"{name}.py", narrow, f"{importer.name} imports {name}.py, so it cannot be narrow")


class Changed(unittest.TestCase):
    def test_changed_files_joins_tracked_and_new_files(self):
        replies = {"merge-base": "abc\n", "diff": "b.py\na.py\n", "ls-files": "new.py\n"}

        def run(command, **_):
            return subprocess.CompletedProcess(command, 0, stdout=replies[command[3]])
        with mock.patch.object(testgroups.subprocess, "run", run):
            self.assertEqual(testgroups.changed_files(), ["a.py", "b.py", "new.py"])

    def test_changed_files_is_none_when_git_fails(self):
        with mock.patch.object(testgroups.subprocess, "run", side_effect=OSError):
            self.assertIsNone(testgroups.changed_files())

    def select(self, files):
        out = io.StringIO()
        with mock.patch.object(testgroups, "changed_files", return_value=files), contextlib.redirect_stdout(out):
            return run_tests.select_changed(), out.getvalue()

    def test_select_changed(self):
        self.assertEqual(self.select(["bots.py"])[0], testgroups.tests_in("play"))
        self.assertEqual(self.select([])[0], [])
        for files in (None, ["server.py"]):
            selected, said = self.select(files)
            self.assertIsNone(selected)
            self.assertIn("running everything", said.lower())

    def test_nothing_to_run_and_the_list(self):
        out = io.StringIO()
        with mock.patch.object(testgroups, "changed_files", return_value=["HUMAN_TODO.md"]), contextlib.redirect_stdout(out):
            self.assertEqual(run_tests.main(["--changed"]), 0)
            self.assertEqual(run_tests.main(["--list"]), 0)
        self.assertIn("nothing to run", out.getvalue())
        self.assertIn("connections", out.getvalue())


if __name__ == "__main__":
    unittest.main()

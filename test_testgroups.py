"""The test groups (testgroups.py) stay complete and agree with what the tests import."""
from __future__ import annotations

import re
import unittest

import testgroups
from testgroups import GROUPS, HERE, NARROW, groups_for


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
            for dotted in re.findall(r"^(?:from|import)\s+([\w.]+)", text, re.MULTILINE):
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
        self.assertLess({"play", "connections", "accounts"}, groups_for("test_coop.py") | {""})


if __name__ == "__main__":
    unittest.main()

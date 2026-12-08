"""The strictly shaped objects behind the recipe book and the challenge pool (models.py, recipes.py, pool.py)."""
from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from pydantic import ValidationError

from pool import PoolEntry, PoolError, find_pool_problems, load_pool
from recipes import Element, ElementEntry, RecipeEntry, find_problems, load_recipes, parse_recipes

ROOT = Path(__file__).resolve().parent
BOOK_DATA: dict[str, Any] = {
    "starters": ["earth", "water"],
    "elements": {"earth": {"label": "Earth"}, "water": {"label": " Water ", "emoji": "w"}, "mud": {"label": "Mud", "credit": " Ann "}},
    "recipes": [{"a": "earth", "b": "water", "result": "mud", "credit": "Ann"}],
}


def changed(path: tuple[Any, ...], value: Any) -> dict[str, Any]:
    """BOOK_DATA with the value at `path` replaced (or added)."""
    data = copy.deepcopy(BOOK_DATA)
    spot: Any = data
    for key in path[:-1]:
        spot = spot[key]
    spot[path[-1]] = value
    return data


class RecipeShapeTests(unittest.TestCase):
    def problems(self, path: tuple[Any, ...], value: Any) -> str:
        return "\n".join(find_problems(changed(path, value)))

    def test_a_good_book_has_no_problems_and_keeps_its_cleanups(self) -> None:
        self.assertEqual(find_problems(BOOK_DATA), [])
        book = parse_recipes(BOOK_DATA)
        self.assertEqual(book.elements["water"], Element("water", "Water", "w", ""))
        self.assertEqual(book.elements["mud"].credit, "Ann")
        self.assertEqual(book.combine("water", "earth"), ("mud",))

    def test_unknown_fields_are_refused_by_name(self) -> None:
        self.assertIn("element 'mud': unknown field 'emojii' (did you mean 'emoji'?)", self.problems(("elements", "mud", "emojii"), "x"))
        self.assertIn("recipe #1: unknown field 'resutl' (did you mean 'result'?)", self.problems(("recipes", 0, "resutl"), "mud"))
        self.assertIn("unknown top-level field 'recipies' (did you mean 'recipes'?)", self.problems(("recipies",), []))

    def test_nothing_is_converted_silently(self) -> None:
        self.assertIn("element 'mud' needs a non-empty string 'label'", self.problems(("elements", "mud", "label"), 12))
        self.assertIn("element 'mud' needs a non-empty string 'label'", self.problems(("elements", "mud", "label"), "   "))
        self.assertIn("element 'mud': 'emoji' must be a string", self.problems(("elements", "mud", "emoji"), b"x"))
        self.assertIn("recipe #1: 'credit' must be a string", self.problems(("recipes", 0, "credit"), 7))
        for field, bad in (("a", 1), ("b", None), ("result", []), ("result", ["mud", 3]), ("result", 5)):
            self.assertIn("recipe #1: needs string 'a' and 'b'", self.problems(("recipes", 0, field), bad), (field, bad))

    def test_entries_that_are_not_objects(self) -> None:
        self.assertIn("element 'mud' needs a non-empty string 'label'", self.problems(("elements", "mud"), "Mud"))
        self.assertIn("recipe #1: must be an object", self.problems(("recipes", 0), ["earth", "water", "mud"]))

    def test_every_problem_is_reported_at_once(self) -> None:
        data = changed(("elements", "mud", "label"), 1)
        data["recipes"].append({"a": "earth", "b": "watr", "result": "mud"})
        text = "\n".join(find_problems(data))
        self.assertIn("'label'", text)
        self.assertIn("did you mean 'water'", text)

    def test_the_objects_cannot_be_built_or_changed_loosely(self) -> None:
        with self.assertRaises(ValidationError):
            Element("mud", 3)  # type: ignore[arg-type]
        with self.assertRaises(ValidationError):
            ElementEntry.model_validate({"label": "Mud", "extra": 1})
        entry = RecipeEntry.model_validate({"a": "earth", "b": "water", "result": "mud"})
        self.assertEqual(entry.results, ["mud"])
        with self.assertRaises(ValidationError):
            entry.a = "water"  # type: ignore[misc]
        with self.assertRaises(AttributeError):
            Element("mud", "Mud").label = "Clay"  # type: ignore[misc]


POOL_DATA: dict[str, Any] = {
    "about": "test pool", "notes": [],
    "elements": [
        {"label": "brick", "category": "Things", "status": "added", "made_by": [["mud", "earth"]]},
        {"label": "wall", "category": "Things", "status": "added", "made_by": [["brick", "mud"]], "vagueness": 3},
        {"label": "idea", "category": "Things", "status": "added", "made_by": []},
    ],
}


class PoolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.book = parse_recipes(BOOK_DATA)

    def problems(self, change: Any) -> str:
        data = copy.deepcopy(POOL_DATA)
        change(data["elements"])
        return "\n".join(find_pool_problems(data, self.book))

    def test_a_good_pool_loads_with_defaults(self) -> None:
        self.assertEqual(find_pool_problems(POOL_DATA, self.book), [])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pool.json"
            path.write_text(json.dumps(POOL_DATA), encoding="utf-8")
            with mock.patch.dict(os.environ, {"ALCHEMY_DATA_DIR": folder}):
                pool = load_pool(path, self.book)
        self.assertEqual(list(pool), ["brick", "wall", "idea"])
        self.assertIsInstance(pool["brick"], PoolEntry)
        self.assertEqual((pool["brick"].emoji, pool["brick"].vagueness, pool["wall"].vagueness), ("", 1, 3))

    def test_shape_problems_name_the_entry(self) -> None:
        self.assertIn("pool element 'brick': unknown field 'vagness'", self.problems(lambda e: e[0].update(vagness=2)))
        self.assertIn("pool element 'brick': 'vagueness'", self.problems(lambda e: e[0].update(vagueness=4)))
        self.assertIn("pool element 'brick': 'vagueness'", self.problems(lambda e: e[0].update(vagueness="2")))
        self.assertIn("pool element 'brick': 'made_by", self.problems(lambda e: e[0].update(made_by=[["mud"]])))
        self.assertIn("pool element #1: ", self.problems(lambda e: e[0].pop("label")))

    def test_names_must_fit_the_book(self) -> None:
        self.assertIn("unknown ingredient 'mudd' (did you mean 'mud'?)", self.problems(lambda e: e[0].update(made_by=[["mudd", "earth"]])))
        self.assertIn("already in the recipe book", self.problems(lambda e: e[2].update(label="Mud")))
        self.assertIn("listed twice", self.problems(lambda e: e[2].update(label="Brick")))
        self.assertIn("whitespace", self.problems(lambda e: e[2].update(label="idea ")))

    def test_a_file_outside_the_approved_folders_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pool.json"
            path.write_text(json.dumps(POOL_DATA), encoding="utf-8")
            with mock.patch.dict(os.environ, {"ALCHEMY_DATA_DIR": ""}), self.assertRaises(PoolError) as caught:
                load_pool(path, self.book)
        self.assertIn("outside the folders", str(caught.exception.problems))

    def test_an_invalid_or_unreadable_file_raises(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pool.json"
            with self.assertRaises(PoolError):
                load_pool(path, self.book)
            path.write_text("[]", encoding="utf-8")
            with self.assertRaises(PoolError):
                load_pool(path, self.book)


class RealFileTests(unittest.TestCase):
    def test_the_dummy_book_passes(self) -> None:
        load_recipes(ROOT / "test_recipes.json")

    @unittest.skipUnless((ROOT / "recipes.json").is_file() and (ROOT / "challenge_pool.json").is_file(),
                         "the private book and pool are not in this checkout")
    def test_the_private_book_and_pool_pass(self) -> None:
        pool = load_pool(ROOT / "challenge_pool.json", load_recipes(ROOT / "recipes.json"))
        self.assertTrue(pool)


if __name__ == "__main__":
    unittest.main()

"""categories.json sorts every element of recipes.json into exactly one category."""
import json
import unittest
from pathlib import Path

import categories
import notes
from games import GameRegistry
from test_coop import RECIPES, load_recipes

HERE = Path(__file__).parent


@unittest.skipUnless((HERE / "recipes.json").is_file(), "the private recipe book is not in this checkout")
class CategoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.elements = json.loads((HERE / "recipes.json").read_text(encoding="utf-8"))["elements"]
        self.categories = json.loads((HERE / "categories.json").read_text(encoding="utf-8"))["categories"]

    def test_every_element_is_in_exactly_one_category(self) -> None:
        placed = [label for c in self.categories for label in c["elements"]]
        self.assertEqual(sorted(placed), sorted(self.elements), "add new elements to categories.json (and remove deleted ones)")

    def test_categories_are_named_and_not_empty(self) -> None:
        names = [c["name"] for c in self.categories]
        self.assertEqual(len(names), len(set(names)))
        for c in self.categories:
            self.assertTrue(c["name"] and c["description"], c["name"])   # a category may be empty: it waits for elements we add later


class JournalCategoryTests(unittest.TestCase):
    def test_the_journal_counts_each_category_without_naming_what_is_missing(self) -> None:
        registry = GameRegistry(load_recipes(RECIPES))
        game = registry.create("Cats", "ann")
        token = game.join("ann").token
        journal = game.journal(token)
        tally = journal["progress"]["categories"]
        self.assertEqual(sum(c["total"] for c in tally), journal["progress"]["total"])
        self.assertEqual(sum(c["found"] for c in tally), journal["progress"]["found"])
        self.assertTrue(all(set(c) == {"name", "found", "total"} for c in tally))
        self.assertTrue(all(c["total"] > 0 for c in tally), "a category with nothing in it is not shown")
        by_name = {c["name"]: c for c in tally}
        self.assertEqual(by_name["Materials & Substances"]["found"], 4, "the four starters")
        self.assertEqual({e["category"] for e in journal["elements"]}, {"Materials & Substances"})

    def test_an_unsorted_element_falls_into_other(self) -> None:
        self.assertEqual(categories.of("Fire"), "Materials & Substances")
        self.assertEqual(categories.of("something new"), categories.OTHER)


@unittest.skipUnless((HERE / "recipes.json").is_file(), "the private recipe book is not in this checkout")
class NoteTests(unittest.TestCase):
    def test_notes_are_for_real_elements_and_short(self) -> None:
        elements = {label.casefold() for label in json.loads((HERE / "recipes.json").read_text(encoding="utf-8"))["elements"]}
        for label, text in json.loads((HERE / "notes.json").read_text(encoding="utf-8"))["notes"].items():
            self.assertIn(label.casefold(), elements, f"{label!r} has a note but is not an element")
            self.assertTrue(text.strip() and len(text) <= notes.MAX_NOTE, f"note for {label!r} is empty or over {notes.MAX_NOTE} characters")

    def test_the_journal_shows_a_note_only_for_found_elements(self) -> None:
        self.assertTrue(notes.of("AURORA"))
        self.assertEqual(notes.of("water"), "")
        registry = GameRegistry(load_recipes(RECIPES))
        game = registry.create("Notes", "ann")
        journal = game.journal(game.join("ann").token)
        self.assertEqual([e["note"] for e in journal["elements"]], ["", "", "", ""])
        self.assertNotIn("Norse", json.dumps(journal))


if __name__ == "__main__":
    unittest.main()

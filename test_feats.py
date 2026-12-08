"""Combination feats: an achievement for making one particular combination (achievements.FEATS)."""
from __future__ import annotations

import unittest
from typing import Any

from achievements import ACHIEVEMENTS, FEATS, Progress, earned_ids, feat_of
from recipes import parse_recipes
from state import GameState

BOOK = parse_recipes({
    "starters": ["earth", "fire", "water", "air"],
    "elements": {name: {"label": name} for name in ("earth", "fire", "water", "air", "night", "rainbow", "aurora", "mud")},
    "recipes": [
        {"a": "air", "b": "earth", "result": "night"},
        {"a": "fire", "b": "water", "result": "rainbow"},
        {"a": "night", "b": "rainbow", "result": "aurora"},
        {"a": "earth", "b": "water", "result": "mud"},
    ],
})


def progress(feats: frozenset[str] = frozenset()) -> Progress:
    return Progress(discovered=0, complete=False, deepest=0, djinn=False, wishes=0, time=False, hints=0, feats=feats)


class FeatAchievementTests(unittest.TestCase):
    def test_the_feat_is_earned_only_by_having_made_it(self) -> None:
        self.assertNotIn("moonlight", earned_ids(progress()))
        self.assertIn("moonlight", earned_ids(progress(frozenset({"moonlight"}))))

    def test_either_order_makes_the_feat_and_other_pairs_do_not(self) -> None:
        self.assertEqual(feat_of("night", "rainbow"), "moonlight")
        self.assertEqual(feat_of("rainbow", "night"), "moonlight")
        self.assertIsNone(feat_of("night", "night"))
        self.assertIsNone(feat_of("water", "fire"))

    def test_every_feat_has_an_achievement(self) -> None:
        self.assertTrue(set(FEATS) <= {a.id for a in ACHIEVEMENTS})


class FeatGameTests(unittest.TestCase):
    def setUp(self) -> None:
        self.earned: set[str] = set()
        self.saved: list[dict[str, Any]] = []

        def solo(export: dict[str, Any], found: int, total: int, complete: bool, earned: set[str]) -> list[str]:
            self.saved.append(export)
            new = sorted(earned - self.earned)
            self.earned |= earned
            return new

        self.solo = solo
        self.game = GameState(BOOK, solo=solo, creator="Alice")
        self.token = self.game.join("Alice").token

    def combine(self, game: GameState, token: str, a: str, b: str) -> None:
        first = game.add_tile(token, a, 0.2, 0.2)
        other = game.add_tile(token, b, 0.6, 0.6)
        game.grab_tile(token, first["id"])
        game.combine(token, other["id"], tile=first["id"], x=0.6, y=0.6)

    def make_both_parts(self) -> None:
        self.combine(self.game, self.token, "air", "earth")      # night
        self.combine(self.game, self.token, "fire", "water")     # rainbow

    def test_making_the_combination_earns_the_achievement(self) -> None:
        self.make_both_parts()
        self.assertNotIn("moonlight", self.earned)               # having both parts is not the feat
        self.combine(self.game, self.token, "night", "rainbow")
        self.assertIn("moonlight", self.earned)

    def test_other_combinations_do_not(self) -> None:
        self.make_both_parts()
        self.combine(self.game, self.token, "earth", "water")
        self.assertNotIn("moonlight", self.earned)

    def test_it_counts_even_when_the_result_was_already_found(self) -> None:
        self.make_both_parts()
        # Aurora is already known (a saved game), so combining the pair discovers nothing new.
        data = self.game.export()
        data["discovered"]["aurora"] = "Alice"
        again = GameState(BOOK, solo=self.solo, creator="Alice")
        again.restore(data)
        token = again.join("Alice").token
        self.assertNotIn("moonlight", self.earned)
        self.combine(again, token, "night", "rainbow")
        self.assertIn("moonlight", self.earned)

    def test_the_feat_is_saved_and_restored_with_the_game(self) -> None:
        self.make_both_parts()
        self.combine(self.game, self.token, "night", "rainbow")
        data = self.game.export()
        self.assertEqual(data["feats"], ["moonlight"])
        restored = GameState(BOOK, solo=self.solo, creator="Alice")
        restored.restore(data)
        self.assertEqual(restored.export()["feats"], ["moonlight"])

    def test_unknown_feats_in_a_save_are_ignored(self) -> None:
        data = self.game.export()
        data["feats"] = ["moonlight", "not-a-feat", 7]
        restored = GameState(BOOK, solo=self.solo, creator="Alice")
        restored.restore(data)
        self.assertEqual(restored.export()["feats"], ["moonlight"])


if __name__ == "__main__":
    unittest.main()

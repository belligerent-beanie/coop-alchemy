"""The route search (routes.py), on the bundled dummy book: water + fire = steam, air + steam = cloud, cloud + water = rain and
cloud + rain = storm, so "steam", "cloud" and "storm" need 1, 2 and 4 elements."""
from __future__ import annotations

import unittest
from pathlib import Path

from recipes import depths, load_recipes
from routes import TIERS, best_route, reference_sizes, target_pools

BOOK = load_recipes(Path(__file__).resolve().parent / "test_recipes.json")


class RouteSearchTests(unittest.TestCase):
    def test_known_routes_can_be_followed(self) -> None:
        depth = depths(BOOK)
        self.assertEqual([best_route(BOOK, depth, t)[0] for t in ("steam", "cloud", "storm")], [1, 2, 4])
        have = set(BOOK.starters)
        for a, b, makes in best_route(BOOK, depth, "storm")[1]:
            self.assertTrue({a, b} <= have)
            self.assertEqual(tuple(makes), BOOK.combine(a, b))
            have.update(makes)
        self.assertIn("storm", have)
        sizes = reference_sizes(BOOK, depth)
        self.assertEqual((sizes["steam"], sizes["cloud"]), (1, 2))
        self.assertNotIn("water", sizes)
        with self.assertRaises(ValueError):
            best_route(BOOK, depth, "water")

    def test_race_targets_come_in_three_bands_that_are_never_empty(self) -> None:
        depth = depths(BOOK)
        pools = target_pools(BOOK, depth, reference_sizes(BOOK, depth))
        self.assertEqual(list(pools), list(TIERS))
        for names in pools.values():
            self.assertTrue(names)
            self.assertFalse(set(names) & set(BOOK.starters))


if __name__ == "__main__":
    unittest.main()

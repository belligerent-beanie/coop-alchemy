"""The challenge object and the access check (challenges.py): who may open a challenge, and how hard it is for them."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from challenges import (
    STARTERS,
    UNLOCK_AT,
    Attempt,
    Challenge,
    ChallengeError,
    creator_problems,
    open_challenge,
    overlay,
    route_to,
)
from pool import PoolEntry
from recipes import RecipeBook, load_recipes, parse_recipes, reachable

NOW = datetime(2026, 11, 28)


def book_of(recipes: list[tuple[str, str, str]], extra: tuple[str, ...] = (), starters: tuple[str, ...] = STARTERS) -> RecipeBook:
    names = dict.fromkeys([*starters, *(n for r in recipes for n in r), *extra])
    return parse_recipes({"starters": list(starters), "elements": {n: {"label": n} for n in names},
                          "recipes": [{"a": a, "b": b, "result": r} for a, b, r in recipes]})


# a small book: mud and steam from the starters, brick and wall after them, and 120 fillers so an Almanac can reach 100
FILLERS = tuple(f"filler {i}" for i in range(120))
BOOK = book_of([("earth", "water", "mud"), ("fire", "water", "steam"), ("mud", "fire", "brick"), ("brick", "brick", "wall"),
                ("wall", "wall", "house"), ("house", "house", "village"), ("village", "village", "town"),
                ("town", "town", "city"), ("city", "city", "empire"), ("empire", "empire", "world")] + [("air", "air", f) for f in FILLERS])
POOL = {
    "kiln": PoolEntry(label="kiln", category="Things", status="added", made_by=[["brick", "fire"], ["wall", "fire"]]),
    "pot": PoolEntry(label="pot", category="Things", status="added", made_by=[["kiln", "mud"]]),
    "riddle": PoolEntry(label="riddle", category="Things", status="added", made_by=[["mud", "steam"], ["mud", "mud"]], vagueness=3),
}
NEWCOMER = set(STARTERS)
VETERAN = set(STARTERS) | set(FILLERS[:100]) | {"mud", "steam", "brick"}


def custom(**changes: Any) -> Challenge:
    return Challenge(**{"id": "c1", "kind": "custom", "creator": "ann", "targets": ("brick",), **changes})


def prize(target: str = "kiln") -> Challenge:
    return Challenge(id="p1", kind="prize", targets=(target,), enable_solo_playbook=True, opens_at=NOW,
                     closes_at=NOW + timedelta(hours=12))


HELL = {"custom_elements": ({"id": "custom:hell", "label": "Hell"},),
        "custom_recipes": ({"a": "fire", "b": "earth", "result": "custom:hell"},)}


class ShapeTests(unittest.TestCase):
    def test_what_the_object_refuses(self) -> None:
        bad: dict[str, dict[str, Any]] = {
            "targets and a count": {"goal_count": 5},
            "no goal": {"targets": ()},
            "four targets": {"targets": ("a", "b", "c", "d")},
            "a repeated target": {"targets": ("brick", "brick")},
            "a starting element as target": {"targets": ("fire",)},
            "no starting element": {"starting_elements": ()},
            "a repeated starting element": {"starting_elements": ("fire", "fire")},
            "playbook and chosen elements": {"enable_solo_playbook": True, "starting_elements": ("fire",)},
            "playbook with a count": {"targets": (), "goal_count": 9, "enable_solo_playbook": True},
            "an unknown field": {"bonus": 1},
            "a custom id without its prefix": {"custom_elements": ({"id": "hell", "label": "Hell"},)},
            "repeated custom ids": {"custom_elements": HELL["custom_elements"] * 2},
            "a custom recipe making a real element": {"custom_recipes": ({"a": "fire", "b": "earth", "result": "wall"},)},
            "a zero limit": {"limits": {"combines": 0}},
            "no creator": {"creator": None},
            "text for a flag": {"allow_retry": "yes"},
            "a client's verdict": {"is_completable": True},
        }
        for why, changes in bad.items():
            with self.assertRaises(ValidationError, msg=why):
                custom(**changes)

    def test_what_a_prize_must_be(self) -> None:
        good = prize().model_dump()
        self.assertTrue(prize().writes_to_almanac)
        self.assertFalse(custom().writes_to_almanac)
        for why, changes in {"a creator": {"creator": "ann"}, "two targets": {"targets": ("kiln", "pot")},
                             "no window": {"closes_at": None}, "a window that ends first": {"closes_at": NOW},
                             "limits": {"limits": {"combines": 3}}, "chosen elements": {"enable_solo_playbook": False},
                             "custom rules": HELL, "no retry": {"allow_retry": False}}.items():
            with self.assertRaises(ValidationError, msg=why):
                Challenge(**{**good, **changes})

    def test_it_survives_a_round_trip_through_json(self) -> None:
        challenge = custom(**HELL, limits={"combines": 5, "seconds": 60}, proof_route=(("earth", "water"),))
        self.assertEqual(Challenge.model_validate_json(challenge.model_dump_json()), challenge)
        with self.assertRaises(ValidationError):
            challenge.allow_retry = False  # type: ignore[misc]


class OverlayTests(unittest.TestCase):
    def test_a_custom_recipe_is_added_beside_the_real_one(self) -> None:
        book = book_of([("fire", "earth", "lava")])
        mine = custom(targets=("lava", "custom:hell"), **HELL)
        self.assertEqual(overlay(book, {}, mine).combine("earth", "fire"), ("lava", "custom:hell"))
        self.assertEqual(book.combine("earth", "fire"), ("lava",))   # the real book is untouched

    def test_a_prize_switches_on_its_own_recipes_and_its_pool_ingredients_only(self) -> None:
        full = overlay(BOOK, POOL, prize("pot"))
        self.assertEqual(full.combine("brick", "fire"), ("kiln",))
        self.assertEqual(full.combine("kiln", "mud"), ("pot",))
        self.assertEqual(full.combine("mud", "steam"), ())

    def test_what_cannot_be_overlaid(self) -> None:
        for why, challenge in {"an unknown target": custom(targets=("dragon",)),
                               "a pool prize in a custom challenge": custom(targets=("kiln",)),
                               "an unknown ingredient": custom(custom_elements=HELL["custom_elements"],
                                                               custom_recipes=({"a": "fire", "b": "dragon", "result": "custom:hell"},)),
                               "an undeclared custom result": custom(custom_recipes=HELL["custom_recipes"]),
                               "an unknown starting element": custom(starting_elements=("dragon",)),
                               "a prize that is not in the pool": prize("brick")}.items():
            with self.assertRaises(ChallengeError, msg=why):
                overlay(BOOK, POOL, challenge)


class RouteTests(unittest.TestCase):
    def test_the_second_search_finds_the_long_thin_way_the_first_misses(self) -> None:
        recipes = [("e", "e", "b1"), ("e", "f", "b2"), ("f", "f", "b3"), ("e", "g", "b4"), ("b1", "b2", "m1"), ("b3", "b4", "m2"),
                   ("m1", "m2", "bushy"), ("bushy", "e", "T"), ("w", "w", "c1"), ("c1", "w", "c2"), ("c2", "w", "c3"),
                   ("c3", "w", "c4"), ("c4", "w", "T")]
        book = book_of(recipes, starters=("e", "f", "g", "w"))
        route = route_to(book, {"e", "f", "g", "w"}, ("T",))
        assert route is not None
        self.assertEqual(len(route), 5)

    def test_a_route_replays_from_the_start_and_reaches_every_target(self) -> None:
        route = route_to(BOOK, set(STARTERS), ("wall", "steam"))
        assert route is not None
        have = set(STARTERS)
        for a, b in route:
            self.assertTrue({a, b} <= have)
            have |= set(BOOK.combine(a, b))
        self.assertTrue({"wall", "steam"} <= have)
        self.assertEqual(len(route), 4)

    def test_no_route(self) -> None:
        self.assertIsNone(route_to(BOOK, {"fire"}, ("brick",)))

    def test_a_proof_route_is_used_only_when_it_really_works(self) -> None:
        good = (("earth", "water"), ("fire", "mud"))
        self.assertEqual(route_to(BOOK, set(STARTERS), ("brick",), proof=good), [("earth", "water"), ("fire", "mud")])
        for broken in ((("fire", "mud"),), (("earth", "water"),), (("water", "water"),)):
            route = route_to(BOOK, set(STARTERS), ("brick",), proof=broken)
            assert route is not None
            self.assertEqual(len(route), 2)   # the searches still answer


class AccessTests(unittest.TestCase):
    def open(self, challenge: Challenge, almanac: set[str], attempt: Attempt | None = None) -> Any:
        return open_challenge(BOOK, POOL, challenge, almanac, attempt)

    def test_locked_below_a_hundred(self) -> None:
        answer = self.open(custom(), NEWCOMER)
        self.assertEqual((answer.is_completable, answer.reason, answer.almanac_size, answer.unlock_at, answer.colour),
                         (False, "locked", 4, UNLOCK_AT, None))
        almost = set(STARTERS) | set(FILLERS[:UNLOCK_AT - 5])
        self.assertEqual(self.open(custom(), almost).reason, "locked")
        self.assertTrue(self.open(custom(), almost | {"mud"}).is_completable)

    def test_chosen_elements_give_everyone_the_same_answer(self) -> None:
        possible = custom(starting_elements=("earth", "water", "fire"), limits={"combines": 2})
        for owner in (VETERAN, set(STARTERS) | set(FILLERS)):
            answer = self.open(possible, owner)
            self.assertEqual((answer.is_completable, answer.colour), (True, "green"))
        tight = custom(starting_elements=("earth", "water", "fire"), limits={"combines": 1})
        self.assertEqual(self.open(tight, VETERAN).reason, "out_of_reach")
        self.assertEqual(self.open(custom(starting_elements=("fire",)), VETERAN).reason, "out_of_reach")

    def test_the_playbook_is_the_players_own_without_the_targets(self) -> None:
        mine = custom(targets=("wall",), enable_solo_playbook=True, limits={"combines": 1})
        self.assertTrue(self.open(mine, VETERAN).is_completable)               # has brick: one step
        self.assertTrue(self.open(mine, VETERAN | {"wall"}).is_completable)    # owns the target: makes it again
        without = VETERAN - {"mud", "steam", "brick"} | {FILLERS[110], FILLERS[111], FILLERS[112]}
        self.assertEqual(self.open(mine, without).reason, "out_of_reach")      # three steps for this player

    def test_a_count_goal(self) -> None:
        chain = book_of([("earth", "water", "mud"), ("fire", "water", "steam"), ("mud", "fire", "brick"), ("brick", "brick", "wall")])

        def reach(count: int, limit: int | None = 3) -> Any:
            return open_challenge(chain, {}, custom(targets=(), goal_count=count, limits={"combines": limit}), VETERAN)

        self.assertTrue(reach(7).is_completable)                      # four to start with, one more per combination
        self.assertEqual(reach(8).reason, "out_of_reach")             # needs a fourth
        self.assertTrue(reach(8, None).is_completable)
        self.assertEqual(reach(999, None).reason, "out_of_reach")     # there are not that many
        # one combination that makes many elements at once counts once
        self.assertTrue(self.open(custom(targets=(), goal_count=60, limits={"combines": 1}), VETERAN).is_completable)

    def test_saved_play_and_retries(self) -> None:
        going = Attempt(found=("mud",), combines=1)
        resumed = self.open(custom(limits={"combines": 1}), NEWCOMER, going)   # never withdrawn once started
        self.assertEqual((resumed.is_completable, resumed.attempt), (True, going))
        lost = Attempt(combines=3, failed=True)
        self.assertEqual(self.open(custom(), VETERAN, lost).is_completable, True)
        closed = self.open(custom(allow_retry=False), VETERAN, lost)
        self.assertEqual((closed.is_completable, closed.reason, closed.attempt), (False, "no_retry", lost))
        self.assertEqual(self.open(custom(starting_elements=("fire",)), VETERAN, lost).reason, "out_of_reach")

    def test_colours_follow_the_steps_and_never_say_how_many(self) -> None:
        owned = set(STARTERS) | set(FILLERS[:100])
        for target, colour in (("steam", "green"), ("brick", "green"), ("wall", "yellow"), ("town", "orange"),
                               ("empire", "orange"), ("world", "red")):
            answer = self.open(custom(targets=(target,)), owned)
            self.assertEqual(answer.colour, colour, target)
            self.assertNotIn("steps", answer.model_dump())

    def test_a_prize_with_one_recipe_or_a_vague_one_is_a_colour_harder(self) -> None:
        self.assertEqual(self.open(prize("kiln"), VETERAN).colour, "green")     # 1 step, two recipes
        self.assertEqual(self.open(prize("pot"), VETERAN).colour, "yellow")     # 2 steps (green), one recipe
        self.assertEqual(self.open(prize("riddle"), VETERAN).colour, "yellow")  # 1 step, vagueness 3

    def test_time_comes_with_a_hundred_elements(self) -> None:
        book = book_of([("time", "earth", "ruins")] + [("air", "air", f) for f in FILLERS], extra=("time",))
        pool = {"relic": PoolEntry(label="relic", category="Things", status="added", made_by=[["ruins", "earth"], ["ruins", "air"]])}
        owner = set(STARTERS) | set(FILLERS[:100])
        self.assertTrue(open_challenge(book, pool, prize("relic"), owner).is_completable)


class CreatorTests(unittest.TestCase):
    def test_only_what_the_creator_has_may_be_used(self) -> None:
        mine = custom(targets=("brick", "custom:hell"), starting_elements=("earth", "wall"), **HELL)
        self.assertEqual(creator_problems(mine, VETERAN | {"wall"}), [])
        problems = creator_problems(mine, set(STARTERS))
        self.assertEqual(sorted(problems), ["brick is not in your Almanac", "wall is not in your Almanac"])


@unittest.skipUnless((Path(__file__).resolve().parent / "challenge_pool.json").is_file(), "the private pool is not in this checkout")
class RealPoolTests(unittest.TestCase):
    def test_every_playable_prize_opens_for_a_full_almanac(self) -> None:
        root = Path(__file__).resolve().parent
        from pool import load_pool
        book = load_recipes(root / "recipes.json")
        pool = load_pool(root / "challenge_pool.json", book)
        almanac = reachable(book) | {"time"}
        closed = [name for name, entry in pool.items() if entry.made_by
                  and not open_challenge(book, pool, prize(name), almanac).is_completable]
        self.assertEqual(closed, [])


if __name__ == "__main__":
    unittest.main()

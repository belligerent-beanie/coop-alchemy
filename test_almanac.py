"""The Almanac (almanac.py, solo.py): size and level, level hints, shared-game credit, prizes and merged saving."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from typing import Any

import api
from almanac import STARTING_SIZE, level
from games import GameRegistry
from hints import MAX_HINTS, STARTING_HINTS
from recipes import parse_recipes
from solo import SoloStore
from state import GameState

STARTERS = ("earth", "water", "fire", "air")
THINGS = [f"thing {i}" for i in range(30)]
BOOK = parse_recipes({
    "starters": list(STARTERS),
    "elements": {n: {"label": n} for n in (*STARTERS, "mud", "steam", "brick", "wall", *THINGS)},
    "recipes": [{"a": "earth", "b": "water", "result": "mud"}, {"a": "fire", "b": "water", "result": "steam"},
                {"a": "mud", "b": "fire", "result": "brick"}, {"a": "brick", "b": "brick", "result": "wall"},
                *({"a": "air", "b": "air", "result": t} for t in THINGS[:5])],
})


class LevelTests(unittest.TestCase):
    def test_levels(self) -> None:
        for size, expected in ((0, 1), (4, 1), (8, 1), (9, 2), (24, 3), (25, 4), (99, 8), (100, 9), (441, 20), (813, 27)):
            self.assertEqual(level(size), expected, size)
        self.assertEqual(STARTING_SIZE, 4)


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "solo.json"

    def store(self) -> SoloStore:
        store = SoloStore(self.path)
        store.known_elements = set(BOOK.elements)
        return store

    def user(self, name: str = "ann") -> dict[str, Any]:
        return json.loads(self.path.read_text(encoding="utf-8"))["users"][name]

    def found(self, store: SoloStore, ids: list[str], name: str = "ann") -> None:
        store.record(name, {"discovered": {i: name for i in (*STARTERS, *ids)}}, 4 + len(ids), len(BOOK.elements), False)


class SizeAndHintTests(StoreCase):
    def test_a_new_player_has_the_starting_elements(self) -> None:
        self.assertEqual(self.store().almanac("Ann"), {"size": 4, "level": 1, "prizes": {}})

    def test_each_new_level_pays_one_hint_once(self) -> None:
        store = self.store()
        self.found(store, ["mud", "steam", "brick", "wall", "thing 0"])      # 9 elements: level 2
        self.assertEqual((store.almanac("ann")["level"], store.hints("ann")), (2, STARTING_HINTS + 1))
        self.found(store, ["mud", "steam", "brick", "wall", "thing 0"])
        self.assertEqual(store.hints("ann"), STARTING_HINTS + 1)
        self.found(store, THINGS[:21])                                      # all merged: 4 + 4 + 21 = 29: level 4
        self.assertEqual((store.almanac("ann")["level"], store.hints("ann")), (4, STARTING_HINTS + 3))
        self.assertEqual(self.user()["level_paid"], 4)

    def test_players_from_before_levels_get_no_back_pay(self) -> None:
        old = {"complete": False, "hints": 0, "found": 29,
               "game": {"discovered": {i: "ann" for i in (*STARTERS, *THINGS[:25])}}}
        self.path.write_text(json.dumps({"version": 1, "users": {"ann": old}}), encoding="utf-8")
        store = self.store()
        self.found(store, [])
        self.assertEqual((store.almanac("ann")["level"], store.hints("ann"), self.user()["level_paid"]), (4, 0, 4))
        self.found(store, ["mud", "steam", "brick", "wall", "thing 25", "thing 26", "thing 27"])   # 36 elements: level 5
        self.assertEqual(store.hints("ann"), 1)

    def test_hints_stop_at_the_most_an_account_can_hold(self) -> None:
        self.path.write_text(json.dumps({"version": 1, "users": {"ann": {"hints": MAX_HINTS, "level_paid": 1}}}), encoding="utf-8")
        store = self.store()
        self.found(store, THINGS[:20])
        self.assertEqual(store.hints("ann"), MAX_HINTS)

    def test_elements_the_book_dropped_do_not_count_and_found_prizes_do(self) -> None:
        self.path.write_text(json.dumps({"version": 1, "users": {"ann": {"game": {"discovered": {
            "water": "ann", "scuba tank": "ann", "gone for good": "ann"}}}}}), encoding="utf-8")
        store = self.store()
        store.prize_names = {"scuba tank"}
        summary = store.almanac("ann")
        self.assertEqual((summary["size"], list(summary["prizes"])), (5, ["scuba tank"]))   # four starters and one prize
        self.found(store, ["mud"])
        self.assertIn("scuba tank", self.user()["prizes"])
        self.assertIn("gone for good", self.user()["game"]["discovered"])


class CreditTests(StoreCase):
    def test_credit_needs_every_ingredient_in_the_almanac(self) -> None:
        store = self.store()
        self.assertEqual(store.credit("Ann", ("mud", "fire"), ("brick",), STARTERS), [])
        self.assertEqual(store.credit("Ann", ("earth", "water"), ("mud",), STARTERS), ["mud"])
        self.assertEqual(store.credit("ann", ("mud", "fire"), ("brick",), STARTERS), ["brick"])
        self.assertEqual(store.credit("ann", ("earth", "water"), ("mud",), STARTERS), [])   # had it
        self.assertEqual(store.almanac("ann")["size"], 6)

    def test_credit_is_written_in_batches_and_survives_other_saves(self) -> None:
        store = self.store()
        store.credit("ann", ("earth", "water"), ("mud",), STARTERS)
        self.assertFalse(self.path.exists())
        self.found(store, ["steam"])                    # a solo game that knows nothing of the credit saves over it
        self.assertEqual(set(self.user()["game"]["discovered"]) - set(STARTERS), {"mud", "steam"})
        store.credit("ann", ("mud", "fire"), ("brick",), STARTERS)
        self.assertTrue(store.flush())
        self.assertFalse(store.flush())
        self.assertIn("brick", self.user()["game"]["discovered"])
        self.assertEqual(self.store().almanac("ann")["size"], 7)

    def test_a_damaged_record_is_not_credited_over_and_deleting_forgets_everything(self) -> None:
        self.path.write_text(json.dumps({"version": 1, "users": {"bob": {"found": "many"}}}), encoding="utf-8")
        store = self.store()
        self.assertEqual(store.credit("bob", ("earth", "water"), ("mud",), STARTERS), [])
        store.credit("ann", ("earth", "water"), ("mud",), STARTERS)
        store.delete_user("ann")
        store.flush()
        data = json.loads(self.path.read_text(encoding="utf-8"))["users"]
        self.assertEqual(data, {"bob": {"found": "many"}})
        self.assertEqual(store.almanac("ann")["size"], 4)


class SharedGameTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = GameRegistry(BOOK)
        self.game = self.registry.create("Room", "ann")
        self.ann, self.bob = self.game.join("ann"), self.game.join("bob")
        self.subs = {p.name: self.game.subscribe(p.token) for p in (self.ann, self.bob)}
        for name in self.subs:
            self.events(name)

    def events(self, name: str) -> list[tuple[str, Any]]:
        out = []
        while not self.subs[name].messages.empty():
            message = self.subs[name].messages.get()
            if message is None:
                continue
            kind, data = re.match(r"event: (\w+)\ndata: (.*)\n\n", message, re.S).groups()
            api.EVENTS[kind].model_validate_json(data)
            out.append((kind, json.loads(data)))
        return out

    def make(self, player: Any, a: str, b: str) -> None:
        tile = self.game.add_tile(player.token, a, 0.3, 0.3)
        self.game.combine(player.token, tile["id"], element=b)

    def test_the_maker_gets_it_and_only_they_are_told(self) -> None:
        self.make(self.ann, "earth", "water")
        mine, theirs = self.events("ann"), self.events("bob")
        gained = [d for k, d in mine if k == "almanac"]
        self.assertEqual([e["id"] for e in gained[0]["elements"]], ["mud"])
        self.assertNotIn("almanac", [k for k, _ in theirs])
        self.assertEqual((self.registry.solo.almanac("ann")["size"], self.registry.solo.almanac("bob")["size"]), (5, 4))

    def test_remaking_what_the_room_has_counts_without_telling_the_room(self) -> None:
        self.make(self.ann, "earth", "water")
        self.events("ann"), self.events("bob")
        self.make(self.bob, "earth", "water")
        self.assertIn("almanac", [k for k, _ in self.events("bob")])
        self.assertNotIn("discovered", [k for k, _ in self.events("ann")])
        self.assertEqual(self.registry.solo.almanac("bob")["size"], 5)

    def test_nothing_is_credited_without_the_chain(self) -> None:
        self.make(self.ann, "earth", "water")
        self.make(self.bob, "mud", "fire")          # bob never made mud
        self.assertEqual(self.registry.solo.almanac("bob")["size"], 4)
        self.assertEqual(self.registry.solo.almanac("ann")["size"], 5)

    def test_levels_are_shown_and_change(self) -> None:
        self.assertEqual({p["name"]: p["level"] for p in self.game._online_players()}, {"ann": 1, "bob": 1})
        for a, b in (("earth", "water"), ("fire", "water"), ("mud", "fire"), ("brick", "brick"), ("air", "air")):
            self.make(self.ann, a, b)
        seen = [d for k, d in self.events("bob") if k == "players"]
        self.assertEqual({p["name"]: p["level"] for p in seen[-1]["players"]}["ann"], 2)

    def test_the_solo_game_shows_what_was_earned_elsewhere(self) -> None:
        solo = self.registry.start_solo("ann")
        self.make(self.ann, "earth", "water")
        self.assertNotIn("mud", solo.discovered())
        self.assertIs(self.registry.start_solo("ann"), solo)
        self.assertIn("mud", solo.discovered())

    def test_private_games_and_games_without_a_store_credit_nothing(self) -> None:
        registry = GameRegistry(BOOK)
        for game in (GameState(BOOK), registry.start_solo("ann")):
            player = game.join("ann")
            sub = game.subscribe(player.token)
            tile = game.add_tile(player.token, "earth", 0.2, 0.2)
            game.combine(player.token, tile["id"], element="water")
            sent = [sub.messages.get() for _ in range(sub.messages.qsize())]
            self.assertFalse([m for m in sent if m and m.startswith("event: almanac")])
            self.assertNotIn("level", game._online_players()[0])


if __name__ == "__main__":
    unittest.main()

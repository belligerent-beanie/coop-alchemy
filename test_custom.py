"""Built challenges ("Build your own"): what may be made, who may play it, how a play runs, and the endpoints."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable
from unittest import mock

import api
from accounts import AccountStore
from achievements import unlock_progress
from challenges import open_challenge
from custom import DAMAGED, MAX_STORED, CustomStore
from games import GameRegistry
from namefilter import NameFilter
from pool import PoolEntry
from profiles import ProfileStore
from recipes import RecipeBook, parse_recipes
from server import AlchemyServer
from solo import SoloStore
from state import GameError

ROOT = Path(__file__).resolve().parent
STARTERS = ("earth", "water", "fire", "air")
FILLERS = [f"filler {i}" for i in range(120)]
BOOK: RecipeBook = parse_recipes({
    "starters": list(STARTERS),
    "elements": {n: {"label": n} for n in (*STARTERS, "mud", "brick", "wall", *FILLERS)},
    "recipes": [{"a": "earth", "b": "water", "result": "mud"}, {"a": "mud", "b": "fire", "result": "brick"},
                {"a": "brick", "b": "brick", "result": "wall"}, *({"a": "air", "b": "air", "result": f} for f in FILLERS)],
})
POOL = {"kiln": PoolEntry(label="kiln", category="Things", status="added", made_by=[["brick", "fire"], ["brick", "air"]], emoji="k")}
VETERAN = ("mud", "brick", "wall", *FILLERS[:100])


def fields(**changes: Any) -> dict[str, Any]:
    """What the builder sends for "make a brick from the four starting elements"."""
    return {"targets": ["brick"], "starting_elements": list(STARTERS), **changes}


class Clock:
    def __init__(self) -> None:
        self.value = time.time()

    def __call__(self) -> float:
        return self.value


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.store = CustomStore(None, BOOK, clock=self.clock)
        self.almanac = {*STARTERS, "mud", "brick"}

    def refused(self, status: int, **changes: Any) -> str:
        with self.assertRaises(GameError) as caught:
            self.store.create("ann", fields(**changes), self.almanac)
        self.assertEqual(caught.exception.status, status, caught.exception.message)
        return caught.exception.message

    def test_a_challenge_gets_a_code_and_the_servers_own_fields(self) -> None:
        made = self.store.create("ann", fields(), self.almanac)
        self.assertEqual((made.kind, made.creator), ("custom", "ann"))
        self.assertGreaterEqual(len(made.id), 10)
        self.assertEqual(self.store.get(made.id), made)
        self.assertEqual([c.id for c, _ in self.store.mine("Ann")], [made.id])

    def test_a_builder_cannot_set_what_the_server_sets(self) -> None:
        self.assertIn("unknown field", self.refused(400, kind="prize"))
        self.assertIn("unknown field", self.refused(400, creator="bob"))

    def test_only_what_the_maker_has_found_or_invented(self) -> None:
        self.assertIn("wall is not in your Almanac", self.refused(400, targets=["wall"]))
        self.assertIn("lava is not in your Almanac", self.refused(400, starting_elements=["lava"]))

    def test_rules_that_make_no_sense_are_refused_in_words(self) -> None:
        self.assertIn("either targets or goal_count", self.refused(400, goal_count=9))
        self.assertIn("more elements than the players start with", self.refused(400, targets=[], goal_count=4))
        self.assertIn("needs a combination", self.refused(400, targets=["custom:1"],
                                                          custom_elements=[{"id": "custom:1", "label": "Hell"}]))
        for label in (" Hell", "He\nll", "He\u202ell"):
            self.assertIn("ordinary text", self.refused(400, custom_elements=[{"id": "custom:1", "label": label}]))

    def test_an_invented_element_can_be_the_goal(self) -> None:
        made = self.store.create("ann", fields(targets=["custom:1"], custom_elements=[{"id": "custom:1", "label": "Hell"}],
                                               custom_recipes=[{"a": "fire", "b": "earth", "result": "custom:1"}]), self.almanac)
        self.assertEqual(self.store.book_for(made).combine("fire", "earth"), ("custom:1",))
        self.assertEqual(BOOK.combine("fire", "earth"), ())   # the real book is untouched

    def test_a_limit_nobody_can_meet_is_refused_and_a_proof_cannot_break_the_rules(self) -> None:
        self.assertIn("proof", self.refused(409, limits={"combines": 1}))
        self.assertIn("proof", self.refused(409, limits={"combines": 1}, proof_route=[["earth", "water"]]))

    def test_an_account_keeps_a_few(self) -> None:
        for _ in range(MAX_STORED):
            self.store.create("ann", fields(), self.almanac)
        self.assertIn("delete one", self.refused(409))
        self.store.create("bob", fields(), self.almanac)   # the limit is each account's own

    def test_only_the_maker_or_an_administrator_deletes(self) -> None:
        one, two = (self.store.create("ann", fields(), self.almanac) for _ in range(2))
        with self.assertRaises(GameError):
            self.store.delete("bob", one.id)
        self.store.delete("Ann", one.id)
        self.store.delete(None, two.id)
        self.assertEqual(self.store.listing(), [])

    def test_time_running_out_fails_a_saved_play(self) -> None:
        made = self.store.create("ann", fields(limits={"seconds": 60}), self.almanac)
        self.store.save_play(made.id, "bob", ["mud"], 1, self.clock(), False, False)
        self.assertFalse(self.store.attempt(made.id, "Bob").failed)  # type: ignore[union-attr]
        self.clock.value += 61
        self.assertTrue(self.store.attempt(made.id, "bob").failed)  # type: ignore[union-attr]

    def test_deleting_an_account_removes_its_challenges_and_its_play(self) -> None:
        mine, theirs = self.store.create("ann", fields(), self.almanac), self.store.create("bob", fields(), self.almanac)
        self.store.save_play(mine.id, "bob", [], 1, None, False, False)
        self.store.save_play(theirs.id, "Ann", [], 1, None, False, False)
        self.assertEqual(self.store.delete_user("ANN"), 2)
        self.assertIsNone(self.store.attempt(theirs.id, "ann"))
        with self.assertRaises(GameError):
            self.store.get(mine.id)

    def test_the_file_is_kept_and_one_damaged_record_blocks_only_itself(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "challenges.json"
            store = CustomStore(path, BOOK)
            good, bad = (store.create("ann", fields(), self.almanac) for _ in range(2))
            data = json.loads(path.read_text(encoding="utf-8"))
            data["challenges"][bad.id]["definition"]["targets"] = "brick"
            path.write_text(json.dumps(data), encoding="utf-8")
            again = CustomStore(path, BOOK)
            with self.assertRaises(GameError) as caught:
                again.get(bad.id)
            self.assertEqual(caught.exception.message, DAMAGED)
            self.assertEqual([c.id for c, _ in again.mine("ann")], [good.id])
            again.save_play(good.id, "bob", ["mud"], 1, time.time(), False, False)
            self.assertIn(bad.id, json.loads(path.read_text(encoding="utf-8"))["challenges"])   # never dropped
            self.assertEqual(CustomStore(path).delete_user("ann"), 2)   # accounts_admin.py opens it without recipes


class RunCase(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = GameRegistry(BOOK, pool=POOL)
        self.give("ann", *VETERAN)
        self.give("bob", *FILLERS[:100])

    def give(self, name: str, *elements: str) -> None:
        self.registry.solo.record(name, {"discovered": {n: name for n in (*STARTERS, *elements)}}, 4 + len(elements), 200, False)

    def build(self, who: str = "ann", **changes: Any) -> str:
        return self.registry.create_custom(who, fields(**changes))["id"]

    def play(self, who: str, code: str) -> tuple[Any, Any]:
        game = self.registry.start_custom(who, code)
        return game, game.join(who)

    @staticmethod
    def make(game: Any, player: Any, a: str, b: str) -> dict[str, Any]:
        tile = game.add_tile(player.token, a, 0.3, 0.3)
        return game.combine(player.token, tile["id"], element=b)

    def refused(self, status: int, action: Callable[[], Any]) -> str:
        with self.assertRaises(GameError) as caught:
            action()
        self.assertEqual(caught.exception.status, status, caught.exception.message)
        return caught.exception.message


class RunTests(RunCase):
    def test_the_builder_is_locked_below_100_and_offers_only_found_elements(self) -> None:
        locked = self.registry.build_data("new")
        self.assertEqual((locked["unlocked"], locked["elements"]), (False, []))
        self.refused(403, lambda: self.build("new"))
        self.give("ann", *VETERAN, "kiln")   # a Prize Element is not part of the recipe book, so it is not offered
        offered = {e["id"] for e in self.registry.build_data("ann")["elements"]}
        self.assertIn("brick", offered)
        self.assertNotIn("kiln", offered)

    def test_building_counts_for_badges_that_unlock_nothing(self) -> None:
        codes = [self.build() for _ in range(5)]
        self.registry.shared_custom("ann", codes[0])
        earned = set(self.registry.profiles.achievements("ann"))
        self.assertEqual(earned & {"bd_shared", "bd_made_5"}, {"bd_shared", "bd_made_5"})
        counters = self.registry.profiles.counters("ann")
        self.assertEqual(unlock_progress(4, [], earned, counters, False)["earned"], 4)
        self.refused(404, lambda: self.registry.shared_custom("bob", codes[0]))

    def test_the_link_shows_where_each_player_stands(self) -> None:
        code = self.build()
        locked = self.registry.custom_info("new", code)
        self.assertEqual((locked["is_completable"], locked["reason"], locked["targets"], locked["unlock_at"]), (False, "locked", [], 100))
        info = self.registry.custom_info("bob", code)
        self.assertEqual((info["is_completable"], info["colour"], info["targets"][0]["id"], info["yours"]), (True, "green", "brick", False))
        self.assertNotIn("steps", json.dumps(info))
        playbook = self.registry.create_custom("ann", {"targets": ["wall"], "enable_solo_playbook": True,
                                                       "limits": {"combines": 1}})["id"]
        self.assertEqual(self.registry.custom_info("bob", playbook)["reason"], "out_of_reach")
        self.assertTrue(self.registry.custom_info("ann", playbook)["is_completable"])   # ann has bricks already
        self.refused(404, lambda: self.registry.custom_info("bob", "nowhere"))

    def test_the_search_runs_once_for_each_almanac(self) -> None:
        code = self.build()
        with mock.patch("games.open_challenge", wraps=open_challenge) as search:
            for _ in range(3):
                self.registry.custom_info("bob", code)
            self.assertEqual(search.call_count, 1)
            self.give("bob", *FILLERS[:100], "mud")   # a changed Almanac is looked at again
            self.registry.custom_info("bob", code)
            self.assertEqual(search.call_count, 2)

    def test_a_run_starts_with_the_chosen_elements_and_changes_no_almanac(self) -> None:
        code = self.build()
        game, bob = self.play("bob", code)
        self.assertEqual(set(game.discovered()), set(STARTERS))
        self.assertEqual((game.private, game.name), (True, "Challenge"))
        self.refused(403, lambda: game.hint(bob.token, "can_make", None))
        self.refused(403, lambda: game.join("ann"))
        self.make(game, bob, "earth", "water")
        self.make(game, bob, "mud", "fire")
        self.assertTrue(game.live_export()["puzzle"])
        self.assertNotIn("brick", self.registry.solo.elements("bob"))
        self.assertTrue(self.registry.custom_info("bob", code)["won"])
        self.refused(409, lambda: self.make(game, bob, "earth", "water"))
        self.refused(409, lambda: self.registry.start_custom("bob", code))

    def test_every_try_counts_and_running_out_ends_it(self) -> None:
        code = self.build(limits={"combines": 2})
        game, bob = self.play("bob", code)
        sub = game.subscribe(bob.token)
        self.make(game, bob, "fire", "water")   # nothing: still a try
        self.make(game, bob, "earth", "water")
        self.assertIn("run out", self.refused(409, lambda: self.make(game, bob, "mud", "fire")))
        seen = []
        while not sub.messages.empty():
            message = sub.messages.get()
            if message and message.startswith("event: puzzle\n"):
                seen.append(api.PuzzleInfo.model_validate_json(message.split("data: ", 1)[1]))
        self.assertEqual([(p.combines, p.failed) for p in seen[:2]], [(1, False), (2, True)])
        info = self.registry.custom_info("bob", code)
        self.assertEqual((info["failed"], info["is_completable"]), (True, True))
        again, bob = self.play("bob", code)   # a retry starts afresh
        self.assertNotEqual(again.slug, game.slug)
        self.assertEqual((set(again.discovered()), again.live_export()["puzzle"]["code"]), (set(STARTERS), code))
        self.assertEqual(self.registry.custom_info("bob", code)["combines"], 0)

    def test_without_retries_there_is_one_try(self) -> None:
        code = self.build(limits={"combines": 2}, allow_retry=False)
        game, bob = self.play("bob", code)
        self.make(game, bob, "fire", "water")
        self.make(game, bob, "fire", "water")
        self.assertEqual(self.registry.custom_info("bob", code)["reason"], "no_retry")
        self.assertIn("had your try", self.refused(403, lambda: self.registry.start_custom("bob", code)))

    def test_a_time_limit_runs_from_the_first_try(self) -> None:
        code = self.build(limits={"seconds": 60})
        game, bob = self.play("bob", code)
        self.assertIsNone(self.registry.custom.attempt(code, "bob"))
        self.make(game, bob, "earth", "water")
        self.registry.custom._clock = lambda: time.time() + 61
        self.assertTrue(self.registry.custom_info("bob", code)["failed"])

    def test_play_carries_on_and_only_one_challenge_runs_at_a_time(self) -> None:
        first, second = self.build(), self.build(targets=["mud"])
        game, bob = self.play("bob", first)
        self.make(game, bob, "earth", "water")
        self.assertIs(self.registry.start_custom("bob", first), game)
        other, _ = self.play("bob", second)
        self.assertIsNone(self.registry.get(game.slug))
        resumed, _ = self.play("bob", first)
        self.assertIsNone(self.registry.get(other.slug))
        self.assertIn("mud", resumed.discovered())
        self.assertEqual(self.registry.custom_info("bob", first)["combines"], 1)

    def test_a_count_goal(self) -> None:
        code = self.build(targets=[], goal_count=6)
        game, bob = self.play("bob", code)
        self.make(game, bob, "earth", "water")
        self.assertFalse(self.registry.custom_info("bob", code)["won"])
        self.make(game, bob, "mud", "fire")
        self.assertTrue(self.registry.custom_info("bob", code)["won"])

    def test_the_solo_playbook_brings_the_almanac_without_the_target(self) -> None:
        code = self.registry.create_custom("ann", {"targets": ["brick"], "enable_solo_playbook": True})["id"]
        game, ann = self.play("ann", code)
        self.assertIn("wall", game.discovered())
        self.assertNotIn("brick", game.discovered())
        self.make(game, ann, "mud", "fire")
        self.assertTrue(self.registry.custom_info("ann", code)["won"])

    def test_deleting_a_challenge_ends_the_runs(self) -> None:
        code = self.build()
        game, _ = self.play("bob", code)
        self.registry.delete_custom("ann", code)
        self.assertTrue(game.ended)
        self.assertIsNone(self.registry.get(game.slug))

    def test_a_run_comes_back_after_a_restart(self) -> None:
        code = self.build(limits={"combines": 5})
        game, bob = self.play("bob", code)
        self.make(game, bob, "earth", "water")
        parked = json.loads(json.dumps(self.registry.live_export()))
        again = GameRegistry(BOOK, pool=POOL, solo=self.registry.solo, custom=self.registry.custom)
        self.assertEqual(again.live_restore(parked), 1)
        back = again.get(game.slug)
        assert back is not None
        self.assertIn("mud", back.discovered())
        self.make(back, bob, "mud", "fire")
        info = again.custom_info("bob", code)
        self.assertEqual((info["won"], info["combines"]), (True, 2))


class EndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.registry = GameRegistry(BOOK, pool=POOL, solo=SoloStore(root / "solo.json"), profiles=ProfileStore(root / "p.json"),
                                     custom=CustomStore(root / "challenges.json", BOOK))
        self.accounts = AccountStore(root / "accounts.json", iterations=1000)
        self.server = AlchemyServer(("127.0.0.1", 0), self.registry, ROOT / "static", self.accounts)
        self.server.names = NameFilter(["rudeword"])
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method: str, path: str, body: Any = None, session: str = "") -> tuple[int, Any]:
        request = urllib.request.Request(f"http://127.0.0.1:{self.server.server_address[1]}{path}", method=method,
                                         data=None if body is None else json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", **({"X-Session": session} if session else {})})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                raw = response.read()
                is_json = response.headers.get("Content-Type", "").startswith("application/json")
                return response.status, json.loads(raw) if is_json else raw.decode()
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def register(self, name: str, veteran: bool = True) -> str:
        session = self.call("POST", "/register", {"username": name, "password": "a long enough passphrase"})[1]["session"]
        if veteran:
            found = {n: name for n in (*STARTERS, *VETERAN)}
            self.registry.solo.record(name.lower(), {"discovered": found}, len(found), 200, False)
        return session

    def test_build_open_play_report_and_delete(self) -> None:
        ann, bob = self.register("Ann"), self.register("Bob")
        self.assertIn("Build your own", self.call("GET", "/build")[1])
        self.assertEqual(self.call("GET", "/build/data")[0], 401)
        self.assertTrue(self.call("GET", "/build/data", session=ann)[1]["unlocked"])
        status, made = self.call("POST", "/build/create", {**fields(), "kind": "prize", "extra": 1}, ann)
        self.assertEqual(status, 200, made)   # fields only the server sets are ignored
        code = made["id"]
        self.assertEqual(self.registry.custom.get(code).kind, "custom")
        self.assertEqual(self.call("POST", "/build/shared", {"id": code}, ann)[0], 200)
        self.assertIn("A challenge", self.call("GET", made["url"])[1])
        self.assertEqual(self.call("GET", f"{made['url']}/info")[0], 401)
        self.assertEqual(self.call("GET", f"{made['url']}/info", session=bob)[1]["creator"], "Ann")
        self.assertEqual(self.call("GET", "/c/nothing/info", session=bob)[0], 404)
        status, run = self.call("POST", f"{made['url']}/play", {}, bob)
        self.assertEqual((status, run["url"].startswith("/g/custom-")), (200, True))
        joined = self.call("POST", f"{run['url']}/join", {}, bob)   # below the shared-game unlock is no obstacle
        self.assertEqual(joined[0], 200, joined[1])
        self.assertEqual(self.call("POST", f"{made['url']}/report", {"reason": "name"}, ann)[0], 400)
        self.assertEqual(self.call("POST", f"{made['url']}/report", {"reason": "spam"}, bob)[0], 400)
        self.assertEqual(self.call("POST", f"{made['url']}/report", {"reason": "name", "note": "rude"}, bob)[0], 200)
        report = self.server.reports.listing()[0]
        self.assertEqual((report["user"], report["game"]), ("Ann", f"challenge {code}"))
        self.assertEqual(self.call("GET", "/ops/challenges", session=bob)[0], 403)
        self.assertEqual(self.call("POST", "/ops/challenges/delete", {"id": code}, bob)[0], 403)
        self.accounts.set_admin("Bob", True)
        listed = self.call("GET", "/ops/challenges", session=bob)[1]["challenges"]
        self.assertEqual((listed[0]["id"], listed[0]["creator"]), (code, "Ann"))
        self.assertEqual(self.call("POST", "/ops/challenges/delete", {"id": code}, bob)[0], 200)
        self.assertEqual(self.call("GET", f"{made['url']}/info", session=ann)[0], 404)

    def test_wrong_shapes_get_a_sentence(self) -> None:
        ann = self.register("Ann")
        status, body = self.call("POST", "/build/create", {"targets": "brick"}, ann)
        self.assertEqual((status, body["problems"]), (400, [{"field": "targets", "problem": "must be a list"}]))
        status, body = self.call("POST", "/build/create", fields(limits={"combines": -1}), ann)
        self.assertEqual(status, 400)
        self.assertIn("limits combines", body["error"])
        self.assertEqual(self.call("POST", "/build/create", {}, ann)[0], 400)

    def test_invented_names_pass_the_word_check(self) -> None:
        ann = self.register("Ann")
        for element in ({"id": "custom:1", "label": "Rude word"}, {"id": "custom:rudeword", "label": "Fine"}):
            status, body = self.call("POST", "/build/create", fields(custom_elements=[element]), ann)
            self.assertEqual(status, 400, body)
            self.assertIn("not allowed", body["error"])
        self.assertEqual(self.registry.custom.listing(), [])

    def test_a_deleted_account_takes_its_challenges_with_it(self) -> None:
        ann, bob = self.register("Ann"), self.register("Bob")
        code = self.call("POST", "/build/create", fields(), ann)[1]["id"]
        status, body = self.call("POST", "/account/delete", {"password": "a long enough passphrase"}, ann)
        self.assertEqual((status, body["deleted"]["challenges"]), (200, 1))
        self.assertEqual(self.call("GET", f"/c/{code}/info", session=bob)[0], 404)


if __name__ == "__main__":
    unittest.main()

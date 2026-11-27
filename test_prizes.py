"""Prize challenges: windows and rotation, wins and streaks, the unlocks, the run itself and the endpoints."""
from __future__ import annotations

import json
import re
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import api
from accounts import AccountStore
from achievements import unlock_progress
from games import GameRegistry
from pool import PoolEntry
from prizes import PrizeStore, window_end, window_of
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
    "elements": {n: {"label": n} for n in (*STARTERS, "mud", "brick", "time", *FILLERS)},
    "recipes": [{"a": "earth", "b": "water", "result": "mud"}, {"a": "mud", "b": "fire", "result": "brick"},
                *({"a": "air", "b": "air", "result": f} for f in FILLERS)],
})
POOL = {
    "kiln": PoolEntry(label="kiln", category="Things", status="added", made_by=[["brick", "fire"], ["brick", "air"]], emoji="k"),
    "pot": PoolEntry(label="pot", category="Things", status="added", made_by=[["kiln", "mud"]], emoji="p"),
    "idea": PoolEntry(label="idea", category="Things", status="added", made_by=[]),
}
MORNING = datetime(2026, 11, 28, 9, 0)


class Clock:
    def __init__(self, start: datetime = MORNING) -> None:
        self.value = start

    def __call__(self) -> datetime:
        return self.value

    def forward(self, **delta: float) -> None:
        self.value += timedelta(**delta)


class WindowTests(unittest.TestCase):
    def test_two_windows_a_day(self) -> None:
        self.assertEqual(window_of(datetime(2026, 11, 28, 0, 0)), "2026-11-28T00")
        self.assertEqual(window_of(datetime(2026, 11, 28, 11, 59)), "2026-11-28T00")
        self.assertEqual(window_of(datetime(2026, 11, 28, 12, 0)), "2026-11-28T12")
        self.assertEqual(window_end("2026-11-28T12"), datetime(2026, 11, 29, 0, 0))

    def test_never_offered_first_then_the_longest_ago_and_unplayable_ones_never(self) -> None:
        clock = Clock()
        store = PrizeStore(None, POOL, now=clock)
        seen = []
        for _ in range(6):
            window, target = store.current()  # type: ignore[misc]
            self.assertEqual(store.current(), (window, target))   # the same all window
            seen.append(target)
            clock.forward(hours=12)
        self.assertEqual(sorted(seen[:2]), ["kiln", "pot"])
        self.assertEqual(seen, seen[:2] * 3)
        self.assertIsNone(PrizeStore(None, {"idea": POOL["idea"]}).current())
        self.assertIsNone(PrizeStore(None).current())

    def test_the_choice_survives_a_restart_and_a_damaged_file_is_never_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prizes.json"
            first = PrizeStore(path, POOL, now=Clock()).current()
            self.assertEqual(PrizeStore(path, POOL, now=Clock()).current(), first)
            path.write_text("broken", encoding="utf-8")
            with self.assertRaises(GameError):
                PrizeStore(path, POOL, now=Clock()).current()
            self.assertEqual(path.read_text(encoding="utf-8"), "broken")


class StreakTests(unittest.TestCase):
    def test_either_window_keeps_a_streak_and_a_missed_day_ends_it(self) -> None:
        clock = Clock()
        store = PrizeStore(None, POOL, now=clock)
        self.assertEqual(store.streak("ann"), {"current": 0, "best": 0})
        for hours in (0, 3, 24, 48):       # day 1 twice (both windows), day 2, day 3
            clock.value = MORNING + timedelta(hours=hours)
            store.win(window_of(clock.value), "Ann")
        self.assertEqual(store.streak("ann"), {"current": 3, "best": 3})
        self.assertFalse(store.win(window_of(clock.value), "ann"))
        clock.forward(days=1)
        self.assertEqual(store.streak("ann")["current"], 3)    # today not won yet
        clock.forward(days=1)
        self.assertEqual(store.streak("ann"), {"current": 0, "best": 3})

    def test_streaks_come_over_from_the_daily_challenge_and_deleting_clears_both_files(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            daily = Path(folder) / "daily.json"
            score = {"ann": {"name": "Ann", "score": 5}, "bob": {"name": "Bob", "score": 9}}
            daily.write_text(json.dumps({"version": 2, "days": {
                "2026-11-26": {"tiers": {"easy": {"scores": score, "attempts": {"ann": 1}}}},
                "2026-11-27": {"scores": {"ann": score["ann"]}}}}), encoding="utf-8")   # the second day in the oldest layout
            store = PrizeStore(Path(folder) / "prizes.json", POOL, now=Clock(), legacy_daily=daily)
            self.assertEqual(store.streak("ann"), {"current": 2, "best": 2})
            store.current()
            self.assertEqual(store.streak("bob")["best"], 1)
            self.assertGreater(store.delete_user("Ann"), 0)
            self.assertEqual(store.streak("ann"), {"current": 0, "best": 0})
            self.assertNotIn("ann", daily.read_text(encoding="utf-8").lower().replace("tiers", ""))
            self.assertIn("bob", daily.read_text(encoding="utf-8"))


class UnlockTests(unittest.TestCase):
    def test_shared_games_open_at_25_elements_or_by_what_already_opened_them(self) -> None:
        solo = {"found_10": 1, "found_50": 1, "hint": 1}
        self.assertFalse(unlock_progress(24, {}, {}, {})["unlocked"])
        self.assertEqual(unlock_progress(25, {}, {}, {}), {"unlocked": True, "earned": 25, "needed": 25, "reason": "almanac"})
        self.assertEqual(unlock_progress(4, {}, {}, {"games": 1})["reason"], "played")
        self.assertEqual(unlock_progress(4, {}, {}, {}, admin=True)["reason"], "admin")
        self.assertFalse(unlock_progress(4, solo, {}, {})["unlocked"])
        ten = dict.fromkeys(("found_10", "found_50", "found_100", "found_250", "deep_8", "deep_14", "djinn", "wish", "time", "hint"), 1)
        self.assertEqual(unlock_progress(4, ten, {}, {})["reason"], "achievements")

    def test_prizes_open_at_100_or_for_someone_who_played_challenges_before(self) -> None:
        registry = GameRegistry(BOOK, pool=POOL)
        self.assertEqual(registry.prize_access("ann"), {"unlocked": False, "almanac_size": 4, "needed": 100})
        registry.solo.record("ann", {"discovered": {n: "ann" for n in (*STARTERS, *FILLERS[:96])}}, 100, 200, False)
        self.assertTrue(registry.prize_access("ann")["unlocked"])
        registry.profiles.bump("old", {"daily_done": 1})
        self.assertTrue(registry.prize_access("old")["unlocked"])
        self.assertFalse(registry.prize_access("new")["unlocked"])


class RunCase(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock(datetime.now().replace(minute=0, second=0, microsecond=0))
        self.prizes = PrizeStore(None, POOL, now=self.clock)
        self.registry = GameRegistry(BOOK, pool=POOL, prizes=self.prizes)
        self.give("ann", "mud", "brick", *FILLERS[:100])

    def give(self, name: str, *elements: str) -> None:
        self.registry.solo.record(name, {"discovered": {n: name for n in (*STARTERS, *elements)}}, 4 + len(elements), 200, False)

    def offer(self, target: str) -> str:
        window = window_of(self.clock())
        data = self.prizes._load()
        data["windows"][window] = {"target": target}
        return window

    def make(self, game: Any, player: Any, a: str, b: str) -> dict[str, Any]:
        tile = game.add_tile(player.token, a, 0.3, 0.3)
        return game.combine(player.token, tile["id"], element=b)


class RunTests(RunCase):
    def test_a_locked_account_sees_progress_and_no_target(self) -> None:
        self.offer("kiln")
        status = self.registry.prize_status("bob")
        self.assertEqual((status["unlocked"], status["almanac_size"]), (False, 4))
        self.assertNotIn("target", status)
        with self.assertRaises(GameError) as caught:
            self.registry.start_prize("bob")
        self.assertEqual(caught.exception.status, 403)
        self.assertEqual(self.registry.prize_history("bob"), {"windows": []})

    def test_a_run_starts_from_the_almanac_and_winning_adds_the_prize_and_a_streak(self) -> None:
        window = self.offer("kiln")
        status = self.registry.prize_status("ann")
        self.assertEqual((status["target"]["id"], status["colour"], status["won"]), ("kiln", "green", False))
        game = self.registry.start_prize("ann")
        self.assertIs(self.registry.start_prize("ann"), game)
        self.assertEqual(self.registry.prize_status("ann")["running"], f"/g/{game.slug}")
        self.assertIn("brick", game.discovered())
        self.assertNotIn("kiln", game.discovered())
        self.assertEqual(game.name, "Prize challenge")
        self.assertLess(len(game.discovered()), game.total)   # the prize is still to be found
        player = game.join("ann")
        sub = game.subscribe(player.token)
        with self.assertRaises(GameError):
            game.hint(player.token, "try", None)
        self.make(game, player, "brick", "fire")
        self.assertTrue(game.finished)
        events = {}
        while not sub.messages.empty():
            kind, data = re.match(r"event: (\w+)\ndata: (.*)\n\n", sub.messages.get(), re.S).groups()
            api.EVENTS[kind].model_validate_json(data)
            events[kind] = json.loads(data)
        self.assertEqual(events["challenge_done"], {"target": {"id": "kiln", "label": "kiln", "emoji": "k"}, "streak": 1})
        self.assertIn("kiln", self.registry.solo.almanac("ann")["prizes"])
        self.assertTrue(self.prizes.won(window, "ann"))
        self.assertEqual(self.registry.profiles.counters("ann")["daily_done"], 1)
        with self.assertRaises(GameError):
            self.make(game, player, "earth", "water")   # nothing more after winning

    def test_the_count_includes_what_the_player_brought_along(self) -> None:
        self.offer("kiln")
        self.give("eve", "mud", "brick", "time", *FILLERS)    # Time has no recipe here, so a run cannot "find" it itself
        game = self.registry.start_prize("eve")
        self.assertEqual(game.total, len(game.discovered()) + 1)

    def test_what_is_found_on_the_way_stays_and_both_prizes_of_a_chain_are_won(self) -> None:
        self.offer("pot")
        self.give("cat", *FILLERS[:100])                    # no mud, no brick
        game = self.registry.start_prize("cat")
        player = game.join("cat")
        self.make(game, player, "earth", "water")
        self.assertIn("mud", self.registry.solo.elements("cat"))
        self.make(game, player, "mud", "fire")
        self.make(game, player, "brick", "fire")
        self.assertEqual(list(self.registry.solo.almanac("cat")["prizes"]), ["kiln"])
        self.make(game, player, "kiln", "mud")
        self.assertEqual(sorted(self.registry.solo.almanac("cat")["prizes"]), ["kiln", "pot"])
        self.assertTrue(game.finished)

    def test_an_owned_prize_is_made_again_without_a_second_copy(self) -> None:
        self.offer("kiln")
        self.registry.solo.award("ann", ["kiln"])
        before = self.registry.solo.almanac("ann")["prizes"]["kiln"]
        game = self.registry.start_prize("ann")
        self.assertNotIn("kiln", game.discovered())
        self.make(game, game.join("ann"), "brick", "air")
        self.assertEqual(self.registry.solo.almanac("ann")["prizes"], {"kiln": before})
        self.assertEqual(self.prizes.streak("ann")["current"], 1)

    def test_a_closed_window_takes_no_more_combinations_and_the_next_one_gets_a_new_run(self) -> None:
        self.clock.value -= timedelta(days=2)
        self.offer("kiln")
        old = self.registry.start_prize("ann")
        player = old.join("ann")
        with self.assertRaises(GameError) as caught:
            self.make(old, player, "brick", "fire")
        self.assertIn("closed", caught.exception.message)
        self.clock.value += timedelta(days=2)
        self.offer("pot")
        new = self.registry.start_prize("ann")
        self.assertIsNot(new, old)
        self.assertIsNone(self.registry.get(old.slug))
        history = self.registry.prize_history("ann")["windows"]
        self.assertEqual([(w["target"]["id"], w["won"]) for w in history], [("kiln", False)])
        self.assertTrue(history[0]["route"])

    def test_a_run_comes_back_after_a_restart(self) -> None:
        self.offer("pot")
        game = self.registry.start_prize("ann")
        player = game.join("ann")
        self.make(game, player, "brick", "fire")
        items = self.registry.live_export()
        fresh = GameRegistry(BOOK, pool=POOL, prizes=self.prizes, solo=self.registry.solo, profiles=self.registry.profiles)
        self.assertEqual(fresh.live_restore(items), 1)
        again = fresh.get(game.slug)
        assert again is not None
        self.assertIn("kiln", again.discovered())
        self.assertNotIn("pot", again.discovered())
        self.make(again, again.authorize(player.token), "kiln", "mud")
        self.assertTrue(again.finished)
        old_style = {"slug": "daily-abc", "name": "Daily", "creator": "ann", "challenge": {"date": "2026-11-01", "target": "mud"}}
        self.assertEqual(GameRegistry(BOOK, pool=POOL).live_restore([old_style]), 0)


class EndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.registry = GameRegistry(BOOK, pool=POOL, solo=SoloStore(root / "solo.json"), profiles=ProfileStore(root / "p.json"),
                                     prizes=PrizeStore(root / "prizes.json", POOL))
        self.server = AlchemyServer(("127.0.0.1", 0), self.registry, ROOT / "static",
                                    AccountStore(root / "accounts.json", iterations=1000))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method: str, path: str, body: Any = None, session: str = "") -> tuple[int, Any]:
        request = urllib.request.Request(f"http://127.0.0.1:{self.server.server_address[1]}{path}", method=method,
                                         data=None if body is None else json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", **({"X-Session": session} if session else {})})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_status_start_and_the_old_addresses(self) -> None:
        self.assertEqual(self.call("GET", "/prize")[0], 401)
        session = self.call("POST", "/register", {"username": "Ann", "password": "a long enough passphrase"})[1]["session"]
        status, body = self.call("GET", "/prize", session=session)
        self.assertEqual((status, body["available"], body["unlocked"]), (200, True, False))
        self.assertEqual(self.call("POST", "/prize/start", {}, session)[0], 403)
        self.assertEqual(self.call("GET", "/daily", session=session)[0], 404)
        status, body = self.call("POST", "/games", {"name": "Room"}, session)
        self.assertEqual(status, 403)
        self.assertIn("25 elements", body["error"])
        self.registry.solo.record("ann", {"discovered": {n: "ann" for n in (*STARTERS, "mud", "brick", *FILLERS[:100])}}, 106, 200, False)
        status, body = self.call("POST", "/prize/start", {}, session)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["url"].startswith("/g/prize-"))
        self.assertEqual(self.call("POST", "/games", {"name": "Room"}, session)[0], 200)
        started = time.monotonic()
        self.assertIn("colour", self.call("GET", "/prize", session=session)[1])
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(self.call("GET", "/prize/history", session=session)[0], 200)


if __name__ == "__main__":
    unittest.main()

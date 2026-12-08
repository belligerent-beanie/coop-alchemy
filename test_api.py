"""The wire models (api.py): requests are refused gracefully, and what the server really sends fits its description."""
from __future__ import annotations

import json
import re
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import api
from accounts import AccountStore
from games import GameRegistry
from recipes import load_recipes, parse_recipes
from server import AlchemyServer
from state import Challenge, DailyRun, GameError, GameState, Puzzle, Race, heartbeat
from visitor import VisitorPolicy

ROOT = Path(__file__).resolve().parent
BOOK = load_recipes(ROOT / "test_recipes.json")


class RequestTests(unittest.TestCase):
    def refused(self, path: str, body: dict[str, Any]) -> GameError:
        with self.assertRaises(GameError) as caught:
            api.check_request(path, body)
        return caught.exception

    def test_wrong_types_are_refused_with_a_sentence_for_the_player(self) -> None:
        error = self.refused("/g/room-1/tile/move", {"player": "t", "tile": "t1", "x": "left", "y": True})
        self.assertEqual(error.status, 400)
        self.assertIn("did not come through", error.message)
        self.assertEqual(error.details, [{"field": "x", "problem": "must be a number"}, {"field": "y", "problem": "must be a number"}])
        self.assertIn("your password", self.refused("/login", {"username": "ann", "password": 12345}).message)
        self.assertEqual(self.refused("/ops/bots/host", {"on": "yes"}).message, api.FALLBACK)

    def test_nothing_sent_is_repeated_back(self) -> None:
        error = self.refused("/register", {"username": "ann", "password": ["hunter2-secret"]})
        self.assertNotIn("hunter2", error.message + json.dumps(error.details))

    def test_extra_fields_missing_values_and_odd_tokens_pass(self) -> None:
        api.check_request("/g/room/combine", {"player": 5, "b": "t1", "element": "water", "from_a_newer_page": [1]})
        api.check_request("/login", {})
        api.check_request("/games", {"name": None})
        api.check_request("/g/room/cursor", {"x": 1, "y": 0})        # a whole number is a number
        api.check_request("/no/such/path", {"x": "anything"})

    def test_every_post_path_of_the_server_has_a_model(self) -> None:
        source = (ROOT / "server.py").read_text(encoding="utf-8")
        actions = re.findall(r'"(/[a-z/]+)"', re.search(r"^ACTIONS = \((.*?)\)$", source, re.M | re.S).group(1))
        for action in actions:
            self.assertIsNotNone(api.request_model(f"/g/room{action}"), action)
        docs = (ROOT / "API.md").read_text(encoding="utf-8")
        for path in sorted(set(re.findall(r"`POST (/[^`\s?]+)`", docs))):
            sample = path.replace("<id>", "room").replace("<action>", "disable")
            self.assertIsNotNone(api.request_model(sample), path)


class EventTests(unittest.TestCase):
    def drain(self, sub: Any, seen: set[str]) -> None:
        while not sub.messages.empty():
            message = sub.messages.get()
            if message is None:
                continue
            kind, data = re.match(r"event: (\w+)\ndata: (.*)\n\n", message, re.S).groups()
            api.EVENTS[kind].model_validate_json(data)
            seen.add(kind)

    def check(self, path: str, reply: Any) -> None:
        api.REPLIES[f"POST /g/<id>/{path}"].model_validate_json(json.dumps(reply))

    def test_a_played_game_sends_only_what_is_described(self) -> None:
        book = parse_recipes({
            "starters": ["water", "fire", "earth", "air"],
            "elements": {n: {"label": n.title(), "emoji": "x"} for n in ("water", "fire", "earth", "air", "steam", "mud", "Djinn", "cloud", "clay")},
            "recipes": [{"a": "water", "b": "fire", "result": "steam"}, {"a": "earth", "b": "water", "result": "mud"},
                        {"a": "air", "b": "air", "result": "Djinn"}, {"a": "mud", "b": "fire", "result": "clay"},
                        {"a": "steam", "b": "air", "result": "cloud"}],
        })
        registry = GameRegistry(book)
        game = GameState(book, visitors=VisitorPolicy(chance=1.0), creator="ann", almanac=registry.almanac)
        ann, bob = game.join("ann"), game.join("bob")
        subs = [game.subscribe(ann.token), game.subscribe(bob.token)]
        seen: set[str] = set()
        game.set_cursor(ann.token, 0.5, 0.5)
        self.check("journal", game.journal(ann.token))
        first = game.add_tile(ann.token, "water", 0.1, 0.1)
        self.check("tile/add", first)
        other = game.add_tile(ann.token, "fire", 0.4, 0.4)
        self.check("tile/grab", game.grab_tile(ann.token, first["id"]))
        self.check("tile/move", game.move_tile(ann.token, first["id"], 0.2, 0.2, None, None))
        self.check("tile/drop", game.drop_tile(ann.token, first["id"], 0.2, 0.2))
        game.grab_tile(ann.token, first["id"])
        self.check("combine", game.combine(ann.token, other["id"], tile=first["id"]))
        extra = game.add_tile(ann.token, "air", 0.6, 0.6)
        self.check("tile/remove", game.remove_tile(ann.token, extra["id"]))
        another = game.add_tile(ann.token, "air", 0.7, 0.7)
        self.check("combine", game.combine(ann.token, another["id"], element="air"))   # unlocks the Djinn
        self.check("genie", game.genie_use(ann.token, "water"))
        self.check("emote", game.emote(ann.token, api_emote()))
        for kind in ("can_make", "try"):
            self.check("hint", game.hint(bob.token, kind, None)) if game.solo is not None else None
        self.check("tiles/clear", game.clear_tiles(ann.token))
        game.visit(force=True)
        for sub in subs:
            self.drain(sub, seen)
        game.close("ann", False)
        for sub in subs:
            self.drain(sub, seen)
        attempt = GameState(book, creator="ann", daily=DailyRun("2026-11-04", "easy", "steam", 1))
        runner = attempt.join("ann")
        sub = attempt.subscribe(runner.token)
        tile = attempt.add_tile(runner.token, "water", 0.5, 0.5)
        attempt.combine(runner.token, tile["id"], element="fire")
        self.drain(sub, seen)
        solo = GameState(book, creator="ann", solo=lambda *args: ["found_10"])
        player = solo.join("ann")
        sub = solo.subscribe(player.token)
        for kind, target in (("can_make", None), ("try", None), ("find", "steam")):
            self.check("hint", solo.hint(player.token, kind, target))
        self.drain(sub, seen)
        challenge = GameState(book, creator="ann", challenge=Challenge("2026-11-27T00", "steam", "green", 4e9))
        player = challenge.join("ann")
        sub = challenge.subscribe(player.token)
        a = challenge.add_tile(player.token, "fire", 0.2, 0.2)
        challenge.combine(player.token, a["id"], element="water")
        self.drain(sub, seen)
        racing = GameState(book, creator="ann",
                           race=Race("r1", "target", "mud", 9, lambda count, reached: reached, lambda: True))
        player = racing.join("ann")
        sub = racing.subscribe(player.token)
        a = racing.add_tile(player.token, "earth", 0.2, 0.2)
        racing.combine(player.token, a["id"], element="water")
        self.drain(sub, seen)
        puzzle = GameState(book, creator="ann", puzzle=Puzzle("code", "bob", ("mud",), max_seconds=600))
        player = puzzle.join("ann")
        sub = puzzle.subscribe(player.token)
        a = puzzle.add_tile(player.token, "earth", 0.2, 0.2)
        puzzle.combine(player.token, a["id"], element="water")
        sub.messages.put(heartbeat())   # the stream adds these itself (server.py)
        self.drain(sub, seen)
        self.assertEqual(sorted(set(api.EVENTS) - seen), [])

    def test_every_event_the_code_publishes_is_described(self) -> None:
        published = set()
        for name in ("state.py", "games.py", "race.py"):
            published |= set(re.findall(r'(?:_publish|format_event)\(\s*"(\w+)"', (ROOT / name).read_text(encoding="utf-8")))
        self.assertEqual(sorted(published - set(api.EVENTS)), [])


def api_emote() -> str:
    from emotes import EMOTE_IDS
    return sorted(EMOTE_IDS)[0]


class OverHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import tempfile
        cls.folder = tempfile.TemporaryDirectory()
        accounts = AccountStore(Path(cls.folder.name) / "accounts.json", iterations=1000)
        cls.server = AlchemyServer(("127.0.0.1", 0), GameRegistry(BOOK), ROOT / "static", accounts)
        cls.server.registry.multiplayer_unlock_at = 0
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.folder.cleanup()

    def call(self, method: str, path: str, body: Any = None, session: str = "") -> tuple[int, Any]:
        request = urllib.request.Request(f"http://127.0.0.1:{self.server.server_address[1]}{path}", method=method,
                                         data=None if body is None else json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", **({"X-Session": session} if session else {})})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_refusals_and_replies_fit_the_models(self) -> None:
        status, body = self.call("POST", "/login", {"username": "ann", "password": 5})
        self.assertEqual(status, 400)
        api.Refusal.model_validate_json(json.dumps(body))
        self.assertEqual(body["problems"], [{"field": "password", "problem": "must be text"}])
        session = self.call("POST", "/register", {"username": "Wire", "password": "a long enough passphrase", "extra": 1})[1]["session"]
        token = ""
        for method, path, send, name in (("GET", "/games", None, "GET /games"), ("POST", "/games", {"name": "Room"}, "POST /games"),
                                         ("POST", "/g/room/join", {}, "POST /g/<id>/join"), ("GET", "/games", None, "GET /games"),
                                         ("POST", "/solo/start", {}, "POST /solo/start")):
            status, body = self.call(method, path, send, session)
            self.assertEqual(status, 200, (path, body))
            api.REPLIES[name].model_validate_json(json.dumps(body))
            token = body.get("token", token)
        api.REPLIES["POST /g/<id>/ticket"].model_validate_json(json.dumps(self.call("POST", "/g/room/ticket", {"player": token}, session)[1]))
        status, body = self.call("POST", "/g/room/tile/add", {"player": token, "element": "water", "x": "wide", "y": 0.5}, session)
        self.assertEqual((status, body["problems"][0]["field"]), (400, "x"))
        api.REPLIES["POST /g/<id>/end"].model_validate_json(json.dumps(self.call("POST", "/g/room/end", {"player": token, "save": False}, session)[1]))


class ReferenceTests(unittest.TestCase):
    def test_the_reference_file_matches_the_models(self) -> None:
        self.assertEqual(api.REFERENCE.read_text(encoding="utf-8"), api.reference(), "run: python api.py")


if __name__ == "__main__":
    unittest.main()

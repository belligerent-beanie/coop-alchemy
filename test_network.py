"""What the server does for a failing connection: a heartbeat the page can see, and refusal of actions that arrive late.
(net_check.py checks the page itself in a browser.)"""
from __future__ import annotations

import time
import unittest
from typing import Any

import api
from games import GameRegistry
from server import ACTION_MAX_AGE_MS, KEEPALIVE_SECONDS, TOO_LATE, too_late
from state import stamp
from test_coop import RECIPES, SSEClient, call, load_recipes, login_as, serve

LATE = ACTION_MAX_AGE_MS + 5_000


class AgeTests(unittest.TestCase):
    def test_only_a_stamped_old_action_is_late(self) -> None:
        self.assertTrue(too_late({"sent": stamp() - LATE}))
        self.assertTrue(too_late({"sent": float(stamp() - LATE)}))
        for body in ({}, {"sent": None}, {"sent": stamp()}, {"sent": stamp() + LATE}, {"sent": stamp() - ACTION_MAX_AGE_MS + 2_000},
                     {"sent": True}, {"sent": "yesterday"}, {"sent": float("nan")}):
            self.assertFalse(too_late(body), body)


class OverHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server, cls.port = serve(GameRegistry(load_recipes(RECIPES), max_games=20, max_per_account=0))
        cls.counter = 0

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        type(self).counter += 1
        status, game = call(self.port, "POST", "/games", {"name": f"network {self.counter}"})
        self.assertEqual(status, 200, game)
        self.slug = game["id"]
        session = login_as(self.port, f"net{self.counter}")
        status, joined = call(self.port, "POST", f"/g/{self.slug}/join", {}, headers={"X-Session": session})
        self.assertEqual(status, 200, joined)
        self.token = joined["token"]
        self.game = self.server.registry.get(self.slug)

    def send(self, path: str, age: int | None, **body: Any) -> tuple[int, Any]:
        stamped = {} if age is None else {"sent": stamp() - age}
        return call(self.port, "POST", f"/g/{self.slug}/{path}", {"player": self.token, **body, **stamped})

    def add(self, element: str, age: int | None = None) -> str:
        status, tile = self.send("tile/add", age, element=element, x=0.5, y=0.5)
        self.assertEqual(status, 200, tile)
        return str(tile["id"])

    def tiles(self) -> list[tuple[str, float]]:
        return [(t["element"], t["x"]) for t in self.game.tiles()]

    def test_a_late_action_changes_nothing_and_says_why(self) -> None:
        under = self.add("earth", 0)
        held = self.add("water", None)    # no stamp (an older page, a bot): accepted as before
        self.assertEqual(self.send("tile/grab", 0, tile=held)[0], 200)
        before = (self.tiles(), set(self.game.discovered()))
        for path, body in (("tile/add", {"element": "fire", "x": 0.1, "y": 0.1}),
                           ("combine", {"a": held, "b": under, "x": 0.5, "y": 0.5}),
                           ("tile/move", {"tile": held, "x": 0.9, "y": 0.9}),
                           ("tile/drop", {"tile": held, "x": 0.9, "y": 0.9}),
                           ("tile/remove", {"tile": held}),
                           ("tiles/clear", {}),
                           ("emote", {"emote": "wave"})):
            status, reply = self.send(path, LATE, **body)
            self.assertEqual((status, reply["error"]), (409, TOO_LATE), path)
            api.Refusal.model_validate(reply)
        self.assertEqual((self.tiles(), set(self.game.discovered())), before)

    def test_the_same_actions_arriving_in_time_are_carried_out(self) -> None:
        under, held = self.add("earth", 0), self.add("water", 2_000)
        self.assertEqual(self.send("tile/grab", 0, tile=held)[0], 200)
        status, made = self.send("combine", 1_000, a=held, b=under, x=0.5, y=0.5)
        self.assertEqual(status, 200, made)
        self.assertEqual(made["results"][0]["id"], "mud")

    def test_a_late_pointer_is_ignored_without_an_error_and_a_late_journal_is_answered(self) -> None:
        self.assertEqual(self.send("cursor", LATE, x=0.5, y=0.5), (200, {}))
        self.assertEqual(self.send("journal", LATE)[0], 200)

    def test_a_late_request_to_end_leaves_the_game_running(self) -> None:
        status, reply = self.send("end", LATE, save=False)
        self.assertEqual((status, reply["error"]), (409, TOO_LATE))
        self.assertIsNotNone(self.server.registry.get(self.slug))
        self.assertEqual(self.send("end", 0, save=False)[0], 200)

    def test_a_stamp_of_the_wrong_type_is_refused_in_words(self) -> None:
        status, reply = call(self.port, "POST", f"/g/{self.slug}/tiles/clear", {"player": self.token, "sent": "now"})
        self.assertEqual((status, reply["problems"][0]["field"]), (400, "sent"))
        self.assertIn("reload the page", reply["error"])

    def test_the_stream_beats_when_quiet_and_when_busy(self) -> None:
        stream = SSEClient(self.port, self.slug, self.token)
        self.addCleanup(stream.close)
        snapshot = stream.until("snapshot")
        first = stream.until("ping")   # nothing else is happening
        api.Ping.model_validate(first)
        self.assertAlmostEqual(snapshot["now"], stamp(), delta=15_000)
        self.assertGreaterEqual(first["now"], snapshot["now"])
        # a room with something happening more often than the heartbeat still beats
        other = self.game.join(f"busy{self.counter}")
        beats = 0
        tile = self.game.add_tile(other.token, "water", 0.1, 0.1)
        self.game.grab_tile(other.token, tile["id"])
        end = time.monotonic() + KEEPALIVE_SECONDS * 2 + 1
        step = 0
        while time.monotonic() < end:
            step += 1
            self.game.move_tile(other.token, tile["id"], (step % 9) / 10, 0.5)
            time.sleep(0.25)
        while beats < 2:
            name, _ = stream.next()
            beats += name == "ping"
        self.assertEqual(beats, 2)


if __name__ == "__main__":
    unittest.main()

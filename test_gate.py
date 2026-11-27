"""Shared games open at 25 Almanac elements (achievements.unlock_progress and the checks in server.py)."""
from __future__ import annotations

import unittest

from achievements import ACHIEVEMENTS, MULTIPLAYER_UNLOCK_AT, unlock_progress
from games import GameRegistry
from test_coop import RECIPES, call, load_recipes, login_as, serve

SOLO_IDS = [a.id for a in ACHIEVEMENTS]


class UnlockProgressTests(unittest.TestCase):
    def solo(self, n: int) -> dict[str, int]:
        return {a: 1 for a in SOLO_IDS[:n]}

    def test_twenty_five_elements_unlock_twenty_four_do_not(self) -> None:
        self.assertEqual(MULTIPLAYER_UNLOCK_AT, 25)
        short = unlock_progress(24, {}, {}, {})
        self.assertEqual((short["unlocked"], short["earned"], short["needed"]), (False, 24, 25))
        self.assertEqual(unlock_progress(25, {}, {}, {})["reason"], "almanac")

    def test_the_ten_achievements_that_used_to_open_them_still_do(self) -> None:
        self.assertFalse(unlock_progress(4, self.solo(9), {}, {})["unlocked"])
        self.assertEqual(unlock_progress(4, self.solo(10), {}, {})["reason"], "achievements")
        badges = {"mp_together": 1, "mp_emote": 1, "ch_daily": 1, "ch_race": 1, "no_such_badge": 1}
        self.assertFalse(unlock_progress(4, self.solo(7), badges, {})["unlocked"])    # shared-game and unknown ones do not count
        self.assertTrue(unlock_progress(4, self.solo(8), badges, {})["unlocked"])
        self.assertFalse(unlock_progress(4, {"made_up": 1}, {}, {})["unlocked"])

    def test_an_account_that_already_played_shared_games_keeps_access_and_admins_are_never_locked(self) -> None:
        self.assertEqual(unlock_progress(4, {}, {}, {"games": 1})["reason"], "played")
        self.assertEqual(unlock_progress(4, {}, {}, {}, admin=True)["reason"], "admin")
        self.assertFalse(unlock_progress(4, {}, {}, {"games": 0, "finds": 50})["unlocked"])

    def test_the_threshold_can_be_changed_and_zero_opens_everything(self) -> None:
        self.assertTrue(unlock_progress(4, {}, {}, {}, needed=0)["unlocked"])
        self.assertFalse(unlock_progress(4, {}, {}, {}, needed=5)["unlocked"])
        self.assertTrue(unlock_progress(5, {}, {}, {}, needed=5)["unlocked"])


class GateHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.registry = GameRegistry(load_recipes(RECIPES), max_games=20)
        cls.registry.solo.known_elements = set()   # any ids count, so an Almanac of any size can be given
        cls.server, cls.port = serve(cls.registry)
        cls.registry.multiplayer_unlock_at = MULTIPLAYER_UNLOCK_AT   # serve() opens it for the other tests

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def user(self, name: str) -> dict[str, str]:
        return {"X-Session": login_as(self.port, name)}

    def req(self, who: dict[str, str], method: str, path: str, body: object = None) -> tuple[int, object]:
        return call(self.port, method, path, body, headers=who)

    def grow(self, name: str, size: int) -> None:
        self.registry.solo.record(name, {"discovered": {f"element {i}": name for i in range(size)}}, size, 500, False)

    def test_a_new_account_cannot_create_resume_or_join_shared_games(self) -> None:
        who = self.user("gatenew")
        status, data = self.req(who, "POST", "/games", {"name": "My room"})
        self.assertEqual(status, 403)
        self.assertIn("25 elements", data["error"])
        self.assertIn("you have 4", data["error"])
        self.assertEqual(self.req(who, "POST", "/games/resume", {"id": "nothing"})[0], 403)
        shared = self.registry.create("Open room", "Somebody")
        status, _ = self.req(who, "POST", f"/g/{shared.slug}/join", {})
        self.assertEqual(status, 403)

    def test_solo_and_the_prize_card_are_never_gated(self) -> None:
        who = self.user("gatesolo")
        self.assertEqual(self.req(who, "POST", "/solo/start", {})[0], 200)
        self.assertEqual(self.req(who, "GET", "/prize")[0], 200)
        status, data = self.req(who, "GET", "/solo")
        self.assertEqual(status, 200)
        self.assertEqual(data["multiplayer"], {"unlocked": False, "earned": 4, "needed": 25, "reason": ""})

    def test_the_lobby_list_carries_the_progress(self) -> None:
        who = self.user("gatelobby")
        self.grow("gatelobby", 12)
        status, data = self.req(who, "GET", "/games")
        self.assertEqual(status, 200)
        self.assertEqual((data["multiplayer"]["earned"], data["multiplayer"]["unlocked"]), (12, False))

    def test_reaching_the_size_opens_everything(self) -> None:
        who = self.user("gatebig")
        self.grow("gatebig", 24)
        self.assertEqual(self.req(who, "POST", "/games", {"name": "Almost"})[0], 403)
        self.grow("gatebig", 25)
        status, created = self.req(who, "POST", "/games", {"name": "Unlocked"})
        self.assertEqual(status, 200)
        self.assertEqual(self.req(who, "POST", f"/g/{created['id']}/join", {})[0], 200)

    def test_players_of_shared_games_before_the_gate_and_admins_keep_access(self) -> None:
        veteran = self.user("gateveteran")
        self.registry.profiles.bump("gateveteran", add={"games": 1})
        self.assertEqual(self.req(veteran, "POST", "/games", {"name": "Old hand"})[0], 200)
        boss = self.user("gateboss")
        self.server.accounts.set_admin("gateboss", True)
        self.assertEqual(self.req(boss, "POST", "/games", {"name": "Admin room"})[0], 200)

    def test_races_stay_open_to_locked_accounts(self) -> None:
        who = self.user("gaterace")
        self.assertEqual(self.req(who, "GET", "/races")[0], 200)


if __name__ == "__main__":
    unittest.main()

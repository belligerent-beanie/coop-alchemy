"""Stored records (records.py) and what the stores do with them: damaged records, unknown fields, nothing lost."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

import records
from accounts import AccountStore
from drafts import DraftStore
from games import GameRegistry
from invites import InviteStore, digest
from players import Player
from profiles import ProfileStore
from recipes import parse_recipes
from reports import ReportStore
from saves import SaveStore
from solo import SoloStore
from state import GameError, GameState

BOOK = parse_recipes({
    "starters": ["earth", "water", "fire", "air"],
    "elements": {n: {"label": n} for n in ("earth", "water", "fire", "air", "ground", "mud", "night", "rainbow")},
    "recipes": [{"a": "earth", "b": "water", "result": "mud"}, {"a": "air", "b": "earth", "result": "night"},
                {"a": "fire", "b": "water", "result": "rainbow"}, {"a": "earth", "b": "earth", "result": "ground"},
                {"a": "night", "b": "rainbow", "result": "mud"}],
})
PASSWORD = "correct horse battery staple"


class CheckTests(unittest.TestCase):
    def test_problems_name_fields_and_never_repeat_values(self) -> None:
        why = records.problem(records.Account, {"name": "ann", "salt": "zz-secret-salt", "hash": 12345, "iterations": "7"})
        assert why is not None
        for field in ("salt", "hash", "iterations"):
            self.assertIn(field, why)
        self.assertNotIn("zz-secret-salt", why)
        self.assertNotIn("12345", why)

    def test_unknown_fields_are_accepted_and_types_are_strict(self) -> None:
        self.assertIsNone(records.problem(records.Profile, {"counters": {}, "from_the_future": [1]}))
        self.assertIsNotNone(records.problem(records.Profile, {"counters": {"games": "3"}}))
        self.assertIsNone(records.problem(records.Profile, {"achievements": {"x": 3}}))   # a whole number is a fine time

    def test_split_keeps_the_damaged_ones_apart(self) -> None:
        checked = records.split(records.Profile, {"good": {}, "bad": {"counters": 5}, "worse": "text"}, "test profile")
        self.assertEqual(list(checked), ["good"])
        self.assertEqual(checked.damaged, {"bad": {"counters": 5}, "worse": "text"})
        self.assertEqual(set(checked.everything()), {"good", "bad", "worse"})


class FileCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "store.json"

    def write(self, data: Any) -> None:
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def read(self) -> Any:
        return json.loads(self.path.read_text(encoding="utf-8"))


BAD_ACCOUNT = {"name": "Bob", "salt": "00ff", "hash": "x", "iterations": "many", "email_key": "bob@example.test"}


class AccountTests(FileCase):
    def store(self) -> AccountStore:
        return AccountStore(self.path, iterations=1000)

    def damage(self) -> AccountStore:
        store = self.store()
        store.register("Ann", PASSWORD)
        data = self.read()
        data["accounts"]["bob"] = BAD_ACCOUNT
        data["accounts"]["ann"]["added_later"] = {"keep": True}
        self.write(data)
        return store

    def test_everyone_else_plays_and_nothing_is_rewritten_or_lost(self) -> None:
        store = self.damage()
        self.assertTrue(store.login("ann", PASSWORD))
        store.set_admin("ann", True)
        saved = self.read()["accounts"]
        self.assertEqual(saved["bob"], BAD_ACCOUNT)
        self.assertEqual(saved["ann"]["added_later"], {"keep": True})
        self.assertEqual(store.usernames(), ["Ann"])

    def test_the_owner_is_refused_and_the_name_stays_taken(self) -> None:
        store = self.damage()
        with self.assertRaises(GameError) as caught:
            store.login("Bob", PASSWORD)
        self.assertIn("administrator", caught.exception.message)
        with self.assertRaises(GameError) as caught:
            store.register("BOB", PASSWORD)
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(self.read()["accounts"]["bob"], BAD_ACCOUNT)

    def test_deleting_the_account_removes_the_damaged_record(self) -> None:
        store = self.damage()
        store.delete("Bob")
        self.assertNotIn("bob", self.read()["accounts"])

    def test_a_record_that_would_be_written_wrong_is_refused(self) -> None:
        store = self.damage()
        accounts = store._load()
        accounts["ann"]["iterations"] = "oops"
        with self.assertRaises(GameError):
            store._save(accounts)
        self.assertEqual(self.read()["accounts"]["ann"]["iterations"], 1000)


class SoloTests(FileCase):
    def game(self, store: SoloStore, name: str = "ann") -> GameState:
        game = GameState(BOOK, creator=name, solo=lambda *args: store.record(name, *args))
        game.restore(store.load(name))
        return game

    def test_feats_are_saved_and_come_back(self) -> None:
        store = SoloStore(self.path)
        game = self.game(store)
        game._feats.add("moonlight")
        game.report_solo()
        self.assertEqual(self.read()["users"]["ann"]["game"]["feats"], ["moonlight"])
        self.assertEqual(self.game(store).export()["feats"], ["moonlight"])

    def test_elements_the_book_no_longer_has_are_kept(self) -> None:
        self.write({"users": {"ann": {"complete": False, "game": {"discovered": {"scuba tank": "ann"}, "added_later": 1},
                                      "from_the_future": 2}}})
        self.game(SoloStore(self.path)).report_solo()
        user = self.read()["users"]["ann"]
        self.assertEqual(user["game"]["discovered"]["scuba tank"], "ann")
        self.assertEqual((user["game"]["added_later"], user["from_the_future"]), (1, 2))

    def test_a_renamed_element_arrives_under_its_new_name_and_the_old_one_stays(self) -> None:
        self.write({"users": {"ann": {"game": {"discovered": {"land": "ann"}}}}})
        store = SoloStore(self.path)
        game = self.game(store)
        self.assertIn("ground", game.discovered())
        game.report_solo()
        self.assertLessEqual({"land", "ground"}, set(self.read()["users"]["ann"]["game"]["discovered"]))

    def test_a_damaged_record_refuses_only_its_owner_and_can_be_erased(self) -> None:
        bad = {"found": "many"}
        self.write({"users": {"bob": bad}})
        store = SoloStore(self.path)
        for call in (lambda: store.load("bob"), lambda: store.status("bob"), lambda: store.spend_hint("bob"),
                     lambda: store.record("bob", {}, 1, 2, False)):
            with self.assertRaises(GameError):
                call()
        store.record("ann", {"discovered": {}}, 4, 8, False)
        self.assertEqual(self.read()["users"]["bob"], bad)
        self.assertEqual(store.delete_user("bob"), 1)
        self.assertNotIn("bob", self.read()["users"])


class ProfileTests(FileCase):
    def test_a_damaged_profile_is_not_counted_over_and_can_be_erased(self) -> None:
        bad = {"counters": {"games": "3"}}
        self.write({"version": 1, "users": {"bob": bad}})
        store = ProfileStore(self.path)
        self.assertEqual(store.bump("bob", {"games": 1}), [])
        self.assertEqual((store.counters("bob"), store.achievements("bob")), ({}, {}))
        store.bump("ann", {"games": 1})
        store.flush()
        self.assertEqual(self.read()["users"]["bob"], bad)
        self.assertEqual(store.delete_user("bob"), 1)
        self.assertNotIn("bob", self.read()["users"])


class PlayerTests(FileCase):
    def test_the_three_records_read_as_one_player(self) -> None:
        accounts = AccountStore(self.folder / "accounts.json", iterations=1000)
        solo, profiles = SoloStore(self.folder / "solo.json"), ProfileStore(self.folder / "profiles.json")
        self.assertIsNone(Player.load("ann", accounts, solo, profiles))
        accounts.register("Ann", PASSWORD)
        new = Player.load("ann", accounts, solo, profiles)
        assert new is not None
        self.assertEqual((new.name, new.almanac.game, new.profile.counters), ("Ann", None, {}))
        solo.record("ann", {"discovered": {"mud": "Ann"}}, 5, 8, False, ["hint"])
        profiles.bump("ann", {"games": 1})
        played = Player.load("ann", accounts, solo, profiles)
        assert played is not None and played.almanac.game is not None
        self.assertEqual((played.almanac.found, played.almanac.game.discovered, played.profile.counters),
                         (5, {"mud": "Ann"}, {"games": 1}))
        played.profile.counters["games"] = 99   # a copy: the store is not changed
        self.assertEqual(profiles.counters("ann"), {"games": 1})


class SnapshotTests(unittest.TestCase):
    def test_a_malformed_running_game_is_skipped_and_the_rest_come_back(self) -> None:
        registry = GameRegistry(BOOK)
        good = {"slug": "room", "name": "Room", "discovered": {"mud": "ann"}}
        self.assertEqual(registry.live_restore([good, {"slug": "bad", "discovered": "everything"}, "junk"]), 1)
        self.assertIn("mud", registry.get("room").discovered())


class SaveTests(FileCase):
    def test_a_damaged_save_is_not_offered_but_is_still_erased(self) -> None:
        folder = self.folder / "saves"
        folder.mkdir()
        path = folder / "room.json"
        path.write_text(json.dumps({"slug": "room", "saved_at": 1e12, "players": ["bob"], "discovered": "all"}), encoding="utf-8")
        store = SaveStore(folder, now=lambda: 1e12)
        self.assertIsNone(store.load("room"))
        self.assertEqual(store.for_player("bob"), [])
        self.assertTrue(path.exists())
        self.assertEqual(store.delete_for_player("bob"), ["room"])
        self.assertFalse(path.exists())


class ListStoreTests(FileCase):
    def test_a_damaged_report_survives_other_reports_until_its_account_goes(self) -> None:
        bad = {"id": "dead", "user": "bob", "reason": "name", "at": 5e9, "count": "lots"}
        self.write({"version": 1, "reports": [bad]})
        store = ReportStore(self.path, clock=lambda: 5e9)
        store.add("cat", "name", "", "", "dan")
        self.assertIn(bad, self.read()["reports"])
        self.assertEqual([r["user"] for r in store.listing()], ["cat"])
        self.assertEqual(store.delete_user("bob"), 1)
        self.assertNotIn(bad, self.read()["reports"])

    def test_a_damaged_invite_cannot_be_used_and_forgets_a_deleted_name(self) -> None:
        code = "ABCDEFGHJKLM"
        self.write({"version": 1, "codes": {digest(code): {"note": 5, "used_by": "Bob"}}})
        store = InviteStore(self.path)
        with self.assertRaises(GameError):
            store.claim(code)
        store.create()
        self.assertEqual(self.read()["codes"][digest(code)]["note"], 5)
        self.assertEqual(store.forget_user("bob"), 1)
        self.assertEqual(self.read()["codes"][digest(code)]["used_by"], "(deleted)")

    def test_damaged_drafts_stay_and_are_erased_with_the_account(self) -> None:
        bad_user, bad_proposal = {"name": "Bob", "seq": "one"}, {"id": "p1", "user": "Bob", "status": 4}
        self.write({"version": 2, "users": {"bob": bad_user}, "proposals": [bad_proposal], "seq": 1})
        store = DraftStore(self.path)
        with self.assertRaises(GameError):
            store.create("bob", BOOK, "mud", "mud", "clay")
        store.create("ann", BOOK, "mud", "mud", "clay")
        data = self.read()
        self.assertEqual((data["users"]["bob"], data["proposals"]), (bad_user, [bad_proposal]))
        store.delete_user("bob")
        data = self.read()
        self.assertNotIn("bob", data["users"])
        self.assertEqual(data["proposals"], [])


if __name__ == "__main__":
    unittest.main()

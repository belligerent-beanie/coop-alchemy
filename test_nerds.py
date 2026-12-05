"""The Nerd Council: the file, what a player sees, showing articles, the Ancient Table, and how it is kept."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from games import GameRegistry
from nerds import NerdBook, NerdsError, TentError, _inspect, build_nerds, check_submission, find_nerd_problems, load_nerds, met, try_table, view
from ops import deploy
from recipes import RecipeBook, load_recipes
from solo import SoloStore
from state import GameError
from test_coop import RECIPES, call, login_as, serve

ROOT = Path(__file__).resolve().parent

PAGE = {"result": {"label": "thunderhead", "emoji": "T"}, "ingredients": ["water", "fire", "air"], "shown": "water"}
FILE = {"nerds": [{"id": "cloud", "name": "The cloud nerd", "base": "cloud", "greeting": "Did someone say cloud?",
                   "articles": [{"element": "rain", "page": PAGE}, {"element": "storm"}]}]}


def data(**changes: Any) -> dict[str, Any]:
    out = copy.deepcopy(FILE)
    out.update(changes)
    return out


def with_page(**changes: Any) -> dict[str, Any]:
    out = copy.deepcopy(FILE)
    out["nerds"][0]["articles"][0]["page"].update(changes)
    return out


def council_of(content: dict[str, Any], book: RecipeBook) -> NerdBook:
    problems, nerds = _inspect(content, book.elements)
    assert not problems, problems
    return build_nerds(nerds)


class FileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.book = load_recipes(RECIPES)

    def problems(self, content: Any) -> list[str]:
        return find_nerd_problems(content, self.book)

    def test_a_good_file_has_no_problems(self) -> None:
        self.assertEqual(self.problems(FILE), [])

    def test_an_article_may_wait_for_its_page(self) -> None:
        council = council_of(FILE, self.book)
        self.assertIsNone(council.page_of("storm"))
        page = council.page_of("rain")
        assert page is not None
        self.assertEqual(page.result.label, "thunderhead")

    def test_a_triple_never_repeats_an_ingredient(self) -> None:
        self.assertTrue(any("must all be different" in p for p in self.problems(with_page(ingredients=["water", "water", "air"]))))

    def test_the_shown_ingredient_is_one_of_the_three(self) -> None:
        self.assertTrue(any("not one of the three" in p for p in self.problems(with_page(shown="earth"))))

    def test_a_page_needs_exactly_three_ingredients(self) -> None:
        self.assertTrue(self.problems(with_page(ingredients=["water", "fire"])))

    def test_an_unknown_element_is_named_with_a_suggestion(self) -> None:
        problems = self.problems(with_page(ingredients=["watr", "fire", "air"], shown="fire"))
        self.assertTrue(any("'watr'" in p and "did you mean 'water'" in p for p in problems), problems)

    def test_a_result_may_not_be_a_recipe_book_element(self) -> None:
        self.assertTrue(any("already in the recipe book" in p for p in self.problems(with_page(result={"label": "Steam"}))))

    def test_two_pages_may_not_share_ingredients_or_a_result(self) -> None:
        both = data()
        both["nerds"][0]["articles"][1]["page"] = {**PAGE, "result": {"label": "other"}, "ingredients": ["air", "water", "fire"]}
        self.assertTrue(any("same three ingredients" in p for p in self.problems(both)))
        both["nerds"][0]["articles"][1]["page"] = {**PAGE, "ingredients": ["air", "earth", "fire"], "shown": "air"}
        self.assertTrue(any("made by another page" in p for p in self.problems(both)))

    def test_an_article_belongs_to_one_nerd_and_is_not_the_base(self) -> None:
        twice = data()
        twice["nerds"].append({**twice["nerds"][0], "id": "second", "base": "stone"})
        self.assertTrue(any("already loved by" in p for p in self.problems(twice)))
        base = data()
        base["nerds"][0]["articles"].append({"element": "cloud"})
        self.assertTrue(any("cannot also be an article" in p for p in self.problems(base)))

    def test_five_seats_only_and_no_unknown_fields(self) -> None:
        crowd = data(nerds=[{**FILE["nerds"][0], "id": f"n{i}", "articles": []} for i in range(6)])
        self.assertTrue(self.problems(crowd))
        self.assertTrue(self.problems(data(extra=1)))

    def test_a_broken_file_stops_the_load(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "nerds.json"
            path.write_text(json.dumps(with_page(shown="earth")), encoding="utf-8")
            with self.assertRaises(NerdsError):
                load_nerds(path, self.book)
            with self.assertRaises(NerdsError):
                load_nerds(Path(folder) / "missing.json", self.book)


class PlayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.book = load_recipes(RECIPES)
        self.council = council_of(FILE, self.book)
        self.owned = {"water", "fire", "earth", "air"}

    @staticmethod
    def describe(eid: str) -> dict[str, Any]:
        return {"id": eid}

    def test_a_nerd_shows_himself_only_when_his_base_element_is_owned(self) -> None:
        self.assertEqual(met(self.council, self.owned), [])
        self.assertFalse(view(self.council, self.owned, {}, {}, self.describe)["unlocked"])
        self.owned.add("cloud")
        shown = view(self.council, self.owned, {}, {}, self.describe)
        self.assertTrue(shown["unlocked"])
        self.assertEqual(shown["nerds"][0]["greeting"], "Did someone say cloud?")

    def test_only_articles_you_own_are_listed_and_no_page_is_given_away(self) -> None:
        self.owned.add("cloud")
        self.assertEqual(view(self.council, self.owned, {}, {}, self.describe)["nerds"][0]["articles"], [])
        self.owned.add("rain")
        shown = view(self.council, self.owned, {}, {}, self.describe)
        self.assertEqual([a["element"]["id"] for a in shown["nerds"][0]["articles"]], ["rain"])
        self.assertEqual(shown["pages"], [])
        self.assertNotIn("thunderhead", json.dumps(shown))

    def test_a_held_page_shows_one_ingredient_and_hides_the_result_until_made(self) -> None:
        self.owned.update({"cloud", "rain"})
        page = view(self.council, self.owned, {"rain": 1}, {}, self.describe)["pages"][0]
        self.assertEqual((page["shown"]["id"], page["made"], page["result"]), ("water", False, None))
        self.assertNotIn("thunderhead", json.dumps(page))
        done = view(self.council, self.owned, {"rain": 1}, {"thunderhead": 2}, self.describe)["pages"][0]
        self.assertEqual((done["made"], done["result"]["id"]), (True, "thunderhead"))

    def test_showing_an_article(self) -> None:
        self.owned.update({"cloud", "rain", "storm", "stone"})
        page = check_submission(self.council, self.owned, {}, "cloud", "rain")
        assert page is not None
        self.assertEqual(page.result.label, "thunderhead")
        self.assertIsNone(check_submission(self.council, self.owned, {}, "cloud", "storm"))   # no page yet
        for nerd, article, status in (("nobody", "rain", 404), ("cloud", "stone", 409), ("cloud", "dust", 409)):
            with self.assertRaises(TentError) as caught:
                check_submission(self.council, self.owned, {}, nerd, article)
            self.assertEqual(caught.exception.status, status, (nerd, article))
        with self.assertRaises(TentError):
            check_submission(self.council, self.owned, {"rain": 1}, "cloud", "rain")
        with self.assertRaises(TentError):   # a nerd you have not met
            check_submission(self.council, {"rain"}, {}, "cloud", "rain")

    def test_the_table(self) -> None:
        held = {"rain": 1}
        self.assertEqual(try_table(self.council, self.owned, held, {}, ["fire", "air", "water"]), ("thunderhead", True))   # any order
        self.assertEqual(try_table(self.council, self.owned, held, {"thunderhead": 3}, ["water", "fire", "air"]), ("thunderhead", False))
        self.assertIsNone(try_table(self.council, self.owned, held, {}, ["water", "fire", "earth"]))
        self.assertIsNone(try_table(self.council, self.owned, {}, {}, ["water", "fire", "air"]), "no page, no result")

    def test_the_table_refuses_what_is_not_three_different_owned_things(self) -> None:
        for things in (["water", "fire"], ["water", "water", "fire"], ["water", "fire", "air", "earth"], ["water", "fire", "tower"]):
            with self.assertRaises(TentError, msg=things):
                try_table(self.council, self.owned, {"rain": 1}, {}, things)


class RegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "solo.json"
        self.book = load_recipes(RECIPES)
        self.council = council_of(FILE, self.book)
        self.solo = SoloStore(self.file)
        self.registry = GameRegistry(self.book, solo=self.solo, nerds=self.council)

    def find(self, *elements: str, who: str = "Alice") -> None:
        found = {e: None for e in ("water", "fire", "earth", "air", *elements)}
        self.solo.record(who, {"discovered": found}, len(found), 27, False)

    def test_the_tent_is_closed_until_the_base_element_is_found(self) -> None:
        self.find()
        self.assertFalse(self.registry.tent_status("Alice")["unlocked"])
        self.find("cloud")
        self.assertTrue(self.registry.tent_status("Alice")["unlocked"])

    def test_a_page_is_recorded_once_and_the_table_pays_a_find(self) -> None:
        self.find("cloud", "rain")
        before = self.solo.almanac("Alice")["size"]
        self.assertTrue(self.registry.tent_submit("Alice", "cloud", "rain")["page"])
        with self.assertRaises(GameError) as caught:
            self.registry.tent_submit("Alice", "cloud", "rain")
        self.assertEqual(caught.exception.status, 409)
        nothing = self.registry.tent_table("Alice", ["water", "fire", "earth"])
        self.assertEqual((nothing["made"], nothing["new"]), (None, False))
        made = self.registry.tent_table("Alice", ["air", "fire", "water"])
        self.assertEqual((made["made"]["label"], made["made"]["emoji"], made["new"]), ("thunderhead", "T", True))
        self.assertEqual(self.solo.almanac("Alice")["size"], before + 1)
        again = self.registry.tent_table("Alice", ["air", "fire", "water"])
        self.assertEqual((again["made"]["id"], again["new"]), ("thunderhead", False))
        self.assertEqual(self.solo.almanac("Alice")["size"], before + 1, "a second make adds nothing")
        self.assertIn("thunderhead", self.solo.elements("Alice"))

    def test_the_table_does_not_work_without_the_page(self) -> None:
        self.find("cloud", "rain")
        self.assertIsNone(self.registry.tent_table("Alice", ["water", "fire", "air"])["made"])

    def test_an_article_without_a_page_is_not_used_up(self) -> None:
        self.find("cloud", "storm")
        self.assertFalse(self.registry.tent_submit("Alice", "cloud", "storm")["page"])
        self.assertEqual(self.solo.tent("Alice")["submitted"], {})

    def test_refusals_come_as_game_errors(self) -> None:
        self.find()
        with self.assertRaises(GameError):
            self.registry.tent_submit("Alice", "cloud", "rain")
        with self.assertRaises(GameError):
            self.registry.tent_table("Alice", ["water", "fire"])

    def test_it_is_kept_between_runs_and_goes_with_the_account(self) -> None:
        self.find("cloud", "rain")
        self.registry.tent_submit("Alice", "cloud", "rain")
        self.registry.tent_table("Alice", ["water", "fire", "air"])
        again = SoloStore(self.file)
        self.assertEqual(list(again.tent("Alice")["made"]), ["thunderhead"])
        self.assertEqual(list(again.tent("Alice")["submitted"]), ["rain"])
        self.assertEqual(again.tent("Bob"), {"submitted": {}, "made": {}})
        again.delete_user("Alice")
        self.assertEqual(again.tent("Alice"), {"submitted": {}, "made": {}})

    def test_an_empty_council_means_no_tent(self) -> None:
        plain = GameRegistry(self.book, solo=self.solo)
        self.find("cloud")
        self.assertFalse(plain.tent_status("Alice")["unlocked"])


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        book = load_recipes(RECIPES)
        cls.solo = SoloStore(None)
        cls.server, cls.port = serve(GameRegistry(book, solo=cls.solo, nerds=council_of(FILE, book)))
        cls.session = login_as(cls.port, "Ann")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def ask(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        return call(self.port, method, path, body, headers={"X-Session": self.session})

    def test_the_tent_over_http(self) -> None:
        self.assertEqual(call(self.port, "GET", "/tent/data", headers={"X-Session": ""})[0], 401)
        status, tent = self.ask("GET", "/tent/data")
        self.assertEqual((status, tent["unlocked"]), (200, False))
        found = {e: None for e in ("water", "fire", "earth", "air", "cloud", "rain")}
        self.solo.record("Ann", {"discovered": found}, len(found), 27, False)
        self.assertEqual(self.ask("POST", "/tent/submit", {"nerd": "cloud", "article": "rain"})[0], 200)
        status, reply = self.ask("POST", "/tent/table", {"ingredients": ["water", "fire", "air"]})
        self.assertEqual((status, reply["made"]["label"]), (200, "thunderhead"))
        self.assertEqual(self.ask("POST", "/tent/table", {"ingredients": ["water", "fire"]})[0], 400)
        self.assertEqual(self.ask("POST", "/tent/table", {"ingredients": "water"})[0], 400)
        self.assertEqual(self.ask("POST", "/tent/submit", {"nerd": 5})[0], 400)
        self.assertEqual(self.ask("GET", "/tent")[0], 200)


class StartTests(unittest.TestCase):
    def test_a_broken_file_stops_the_start_and_says_why(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "nerds.json"
            path.write_text(json.dumps(with_page(shown="earth")), encoding="utf-8")
            done = subprocess.run([sys.executable, str(ROOT / "server.py"), "--recipes", str(ROOT / "test_recipes.json"),
                                   "--nerds-file", str(path), "--port", "0"], capture_output=True, text=True, timeout=60, cwd=folder)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("not one of the three", done.stderr)

    def test_the_private_file_stays_out_of_git_and_the_image_and_survives_a_deploy(self) -> None:
        for name in (".gitignore", ".dockerignore"):
            self.assertIn("nerds.json", (ROOT / name).read_text(encoding="utf-8").splitlines(), name)
        self.assertIn("nerds.json", deploy.PRIVATE_PATHS)
        self.assertIn('"--nerds-file", "/data/nerds.json"', (ROOT / "Dockerfile").read_text(encoding="utf-8"))


@unittest.skipUnless((ROOT / "nerds.json").is_file() and (ROOT / "recipes.json").is_file(), "the private council is not in this checkout")
class RealFileTests(unittest.TestCase):
    def test_the_real_council_loads(self) -> None:
        council = load_nerds(ROOT / "nerds.json", load_recipes(ROOT / "recipes.json"))
        self.assertTrue(council.nerds)


if __name__ == "__main__":
    unittest.main()

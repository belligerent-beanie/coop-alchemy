"""The prize pool as game data: the server option, a start with and without it, and keeping it private."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from games import GameRegistry
from ops import deploy
from pool import load_pool
from recipes import load_recipes
from server import default_pool

ROOT = Path(__file__).resolve().parent


class StartTests(unittest.TestCase):
    def test_a_broken_pool_stops_the_start_and_says_why(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            pool = Path(folder) / "pool.json"
            pool.write_text(json.dumps({"elements": [{"label": "clay", "category": "x", "status": "added",
                                                      "made_by": [["watr", "fire"]]}]}), encoding="utf-8")
            done = subprocess.run([sys.executable, str(ROOT / "server.py"), "--recipes", str(ROOT / "test_recipes.json"),
                                   "--pool-file", str(pool), "--port", "0"], capture_output=True, text=True, timeout=60, cwd=folder)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("unknown ingredient 'watr'", done.stderr)

    def test_the_registry_holds_the_pool(self) -> None:
        book = load_recipes(ROOT / "test_recipes.json")
        self.assertEqual(GameRegistry(book).pool, {})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pool.json"
            path.write_text(json.dumps({"elements": [{"label": "clay", "category": "x", "status": "added",
                                                      "made_by": [["water", "fire"]], "emoji": "c"}]}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"ALCHEMY_DATA_DIR": folder}):
                registry = GameRegistry(book, pool=load_pool(path, book))
        self.assertEqual(list(registry.pool), ["clay"])


class DefaultTests(unittest.TestCase):
    def test_only_the_private_book_gets_the_private_pool_by_default(self) -> None:
        self.assertEqual(default_pool("/data/recipes.json", None), Path("/data/challenge_pool.json"))
        self.assertIsNone(default_pool(str(ROOT / "test_recipes.json"), None))
        self.assertEqual(default_pool(str(ROOT / "test_recipes.json"), "mine.json"), Path("mine.json"))


class PrivacyTests(unittest.TestCase):
    def test_the_pool_is_kept_out_of_git_and_the_image_and_survives_a_deploy(self) -> None:
        for name in (".gitignore", ".dockerignore"):
            self.assertIn("challenge_pool.json", (ROOT / name).read_text(encoding="utf-8").splitlines(), name)
        self.assertIn("challenge_pool.json", deploy.PRIVATE_PATHS)
        self.assertIn('"--pool-file", "/data/challenge_pool.json"', (ROOT / "Dockerfile").read_text(encoding="utf-8"))


@unittest.skipUnless((ROOT / "challenge_pool.json").is_file() and (ROOT / "recipes.json").is_file(),
                     "the private pool is not in this checkout")
class RealPoolTests(unittest.TestCase):
    def test_every_prize_has_a_picture_sign_and_a_rating(self) -> None:
        pool = load_pool(ROOT / "challenge_pool.json", load_recipes(ROOT / "recipes.json"))
        self.assertEqual([name for name, entry in pool.items() if not entry.emoji], [])
        raw = json.loads((ROOT / "challenge_pool.json").read_text(encoding="utf-8"))
        self.assertEqual([e["label"] for e in raw["elements"] if "vagueness" not in e], [])


if __name__ == "__main__":
    unittest.main()

"""The game's own packages (requirements.txt): pinned and hash-locked, installed wherever the game runs, and checked before a deploy."""
from __future__ import annotations

import re
import sys
import tempfile
import unittest
from importlib import metadata
from pathlib import Path
from unittest import mock

from ops import deploy

ROOT = Path(__file__).resolve().parent
REQUIREMENTS = ROOT / "requirements.txt"
INSTALL = "--require-hashes --only-binary :all:"


class PinTests(unittest.TestCase):
    def test_every_package_is_pinned_and_hash_locked(self) -> None:
        text = REQUIREMENTS.read_text(encoding="utf-8").replace("\\\n", " ")
        lines = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]
        self.assertIn("pydantic", {line.split("==")[0] for line in lines})
        for line in lines:
            self.assertRegex(line, r"^[A-Za-z0-9_.-]+==[0-9][A-Za-z0-9.]*\s+--hash=sha256:[0-9a-f]{64}")

    def test_the_pins_are_read_back(self) -> None:
        pins = deploy.pinned_packages(REQUIREMENTS)
        self.assertEqual(set(pins), {"pydantic", "pydantic-core", "annotated-types", "typing-extensions", "typing-inspection"})
        self.assertRegex(pins["pydantic"], r"^\d+\.\d+\.\d+$")

    def test_the_image_and_the_ci_install_them_with_hash_checking(self) -> None:
        for name in ("Dockerfile", ".github/workflows/ci.yml"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertTrue(any(INSTALL in line and "-r requirements.txt" in line for line in text.splitlines()), name)

    def test_the_conda_environment_pins_the_same_version(self) -> None:
        version = deploy.pinned_packages(REQUIREMENTS)["pydantic"]
        self.assertTrue(re.search(rf"pydantic={re.escape(version)}\b", (ROOT / "environment.yml").read_text(encoding="utf-8")))


class LivePythonTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dev, self.live = Path(folder.name) / "dev", Path(folder.name) / "live"
        self.dev.mkdir()
        self.live.mkdir()

    def require(self, text: str) -> None:
        (self.dev / "requirements.txt").write_text(text, encoding="utf-8")

    def test_installed_versions_pass(self) -> None:
        self.require(f"# comment\npydantic=={metadata.version('pydantic')} \\\n    --hash=sha256:{'0' * 64}\n")
        self.assertEqual(deploy.check_packages(self.dev, self.live), [])

    def test_another_version_and_a_missing_package_are_named(self) -> None:
        self.require("pydantic==0.0.1\nno-such-package-here==1.0\n")
        with mock.patch.object(deploy, "ALLOWED_PACKAGES", ("pydantic", "no-such-package-here")):
            problems = "\n".join(deploy.check_packages(self.dev, self.live))
        self.assertIn(f"pydantic {metadata.version('pydantic')} is installed, 0.0.1 is required", problems)
        self.assertIn("no-such-package-here is not installed", problems)

    def test_a_package_that_is_not_allowed_is_refused(self) -> None:
        self.require("something-else==1.0\n")
        self.assertIn("does not allow: something-else", "\n".join(deploy.check_packages(self.dev, self.live)))

    def test_every_required_package_is_allowed(self) -> None:
        self.assertLessEqual(set(deploy.pinned_packages(REQUIREMENTS)), set(deploy.ALLOWED_PACKAGES))

    def test_the_live_folders_own_python_is_asked(self) -> None:
        self.require("pydantic==0.0.1\n")
        self.assertEqual(deploy.live_python(self.live), sys.executable)
        (self.live / "python-path.txt").write_text(str(self.live / "no-python-here") + "\n", encoding="utf-8")
        self.assertEqual(deploy.live_python(self.live), str(self.live / "no-python-here"))
        self.assertIn("cannot run", "\n".join(deploy.check_packages(self.dev, self.live)))

    def test_no_requirements_means_nothing_to_check(self) -> None:
        self.assertEqual(deploy.check_packages(self.dev, self.live), [])

    def test_a_deploy_stops_before_touching_anything(self) -> None:
        said: list[str] = []
        touched: list[str] = []
        deployer = deploy.Deployer(self.dev, self.live, say=said.append, packages=lambda: ["pydantic is not installed"],
                                   run_tests=lambda: touched.append("tests") or [], smoke=lambda: [], backup=lambda: touched.append("backup"),
                                   restart=lambda: touched.append("restart"), healthy=lambda: None)
        deployer.preflight = lambda: ("a" * 40, "b" * 40)  # type: ignore[method-assign]
        original = deploy.git
        deploy.git = lambda *args, **kwargs: "one commit"
        self.addCleanup(setattr, deploy, "git", original)
        self.assertFalse(deployer.deploy())
        self.assertEqual(touched, [])
        self.assertTrue(any("NOT DEPLOYED" in line and "pip install" in line for line in said), said)


if __name__ == "__main__":
    unittest.main()

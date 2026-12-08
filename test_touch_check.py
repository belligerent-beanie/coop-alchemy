"""touch_check.py runs what --chrome names, so only browser names are accepted."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from touch_check import find_chrome


class FindChromeTests(unittest.TestCase):
    def test_a_browser_name_is_accepted_and_another_program_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            for name in ("chrome.exe", "google-chrome-stable", "microsoft-edge"):
                path = Path(folder) / name
                path.write_bytes(b"")
                self.assertEqual(find_chrome(str(path)), str(path))
            other = Path(folder) / "cmd.exe"
            other.write_bytes(b"")
            with self.assertRaises(SystemExit):
                find_chrome(str(other))


if __name__ == "__main__":
    unittest.main()

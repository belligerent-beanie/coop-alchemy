"""touch_check.py only runs browsers from its own list, whatever --chrome says."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import touch_check


class FindChromeTests(unittest.TestCase):
    def test_only_a_listed_browser_is_returned(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            listed, other = Path(folder) / "chrome", Path(folder) / "other" / "chrome"
            other.parent.mkdir()
            listed.write_bytes(b"")
            other.write_bytes(b"")
            with mock.patch.object(touch_check, "CHROME_PATHS", (str(listed),)), \
                    mock.patch.object(touch_check.shutil, "which", return_value=None):
                self.assertEqual(touch_check.find_chrome(str(listed)), str(listed))
                with self.assertRaises(SystemExit):
                    touch_check.find_chrome(str(other))


if __name__ == "__main__":
    unittest.main()

"""Fairy Chess is told when an account is disabled or enabled again (notify.py)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

import accounts_admin
import notify
from accounts import AccountStore


class AccountNoticeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.received: list[tuple[str, dict[str, Any]]] = []
        self.status = 204
        test = self

        class Chess(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                test.received.append((self.headers["Authorization"], json.loads(body)))
                self.send_response(test.status)
                self.send_header("Location", "/elsewhere")
                self.end_headers()

            def log_message(self, *args: Any) -> None:
                pass

        chess = ThreadingHTTPServer(("127.0.0.1", 0), Chess)
        threading.Thread(target=chess.serve_forever, daemon=True).start()
        self.addCleanup(chess.server_close)
        self.addCleanup(chess.shutdown)
        self.url = f"http://127.0.0.1:{chess.server_address[1]}/account"
        self.settings(self.url, "s3cret")

    def settings(self, url: str, secret: str) -> None:
        patcher = mock.patch.dict(os.environ, {notify.URL_VARIABLE: url, notify.SECRET_VARIABLE: secret})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_command_line_tells_of_both_changes_with_the_registered_spelling(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "accounts.json"
        AccountStore(path, iterations=1000).register("AnnLee", "a long enough pass 1")
        for command in ("disable", "enable"):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(accounts_admin.main(["accounts_admin.py", "--file", str(path), command, "annlee"]), 0)
        self.assertEqual(self.received, [("Bearer s3cret", {"username": "AnnLee", "disabled": True}),
                                         ("Bearer s3cret", {"username": "AnnLee", "disabled": False})])

    def test_a_refusal_or_redirect_is_not_an_error(self) -> None:
        for status in (500, 302):
            self.status = status
            self.assertFalse(notify.account_changed("ann", True))
        self.assertEqual(len(self.received), 2)

    def test_nothing_is_sent_without_an_address_a_secret_and_http(self) -> None:
        for url, secret in (("", "s3cret"), (self.url, ""), ("file:///etc/passwd", "s3cret"), ("http://[::1", "s3cret")):
            self.settings(url, secret)
            self.assertFalse(notify.account_changed("ann", True))
        self.assertEqual(self.received, [])


if __name__ == "__main__":
    unittest.main()

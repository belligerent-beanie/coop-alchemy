"""Tell Fairy Chess when an account is disabled or enabled again (server.py's operations page and accounts_admin.py).

Off unless both environment variables are set: ALCHEMY_ACCOUNT_NOTIFY_URL (where to POST) and ALCHEMY_ACCOUNT_NOTIFY_SECRET
(sent as a bearer token, so the receiver can tell our notice from anyone else's). One try, never an error for the caller: a
missed notice is covered by GET /me, which answers 403 to a disabled account's session.
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger("alchemy")

URL_VARIABLE = "ALCHEMY_ACCOUNT_NOTIFY_URL"
SECRET_VARIABLE = "ALCHEMY_ACCOUNT_NOTIFY_SECRET"  # noqa: S105  (the variable's name, not a secret)
TIMEOUT_SECONDS = 2.0


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None   # the secret must not follow a redirect somewhere else


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def account_changed(username: str, disabled: bool) -> bool:
    """Send the notice if it is set up; True if it was accepted."""
    url, secret = os.environ.get(URL_VARIABLE, ""), os.environ.get(SECRET_VARIABLE, "")
    if not url:
        return False
    try:
        scheme = urlsplit(url).scheme   # raises ValueError on an address such as "http://[::1"
    except ValueError:
        scheme = ""
    if not secret or scheme not in ("http", "https"):
        log.warning("account notice not sent: it needs an http(s) address in ALCHEMY_ACCOUNT_NOTIFY_URL, and a shared "
                    "key in the matching _SECRET setting")
        return False
    try:
        request = urllib.request.Request(  # noqa: S310  (the scheme is checked above)
            url, data=json.dumps({"username": username, "disabled": disabled}).encode(), method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {secret}"})
        with _opener.open(request, timeout=TIMEOUT_SECONDS):
            return True
    except (OSError, ValueError, http.client.HTTPException) as exc:
        if isinstance(exc, urllib.error.HTTPError):
            exc.close()
        log.warning("account notice not accepted: %s", exc)
        return False

"""Custom challenges ("Build your own"): the ones players have made, and each player's saved play (challenges.json).

A custom challenge is a challenges.Challenge with a random code that its link carries. It is checked when it is made: the
creator may use only what is in their Almanac plus their own custom elements, and the access check must find a way to solve it
from their Almanac. The same check runs for everyone who opens the link. Nothing done in a custom challenge reaches any
Almanac. For each player who has played one, their elements found, combinations used and start time are kept, so they can carry
on; the creator never sees them. Everything about an account goes when the account is deleted.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Collection, Iterable, Mapping

from pydantic import ValidationError

import records
from accounts import key_of
from challenges import Attempt, Challenge, ChallengeError, creator_problems, open_challenge, overlay
from pool import PoolEntry
from recipes import RecipeBook
from state import GameError

MAX_STORED = 10          # challenges one account keeps at a time
CODE_BYTES = 9           # 12 characters in the link
DAMAGED = "this challenge's record is damaged: ask the administrator"
NOT_FOUND = "there is no challenge at that link (it may have been deleted)"
UNPROVEN = ("it could not be confirmed that this can be solved from your Almanac within the limit: loosen the limit, or add the "
            "combinations that solve it as proof")
# the fields a builder may send; everything else (id, kind, creator) is the server's
BUILDER_FIELDS = ("targets", "goal_count", "enable_solo_playbook", "starting_elements", "custom_elements", "custom_recipes",
                  "limits", "proof_route", "allow_retry")


def _definition(fields: Mapping[str, Any]) -> Challenge:
    """The object from JSON-shaped fields (lists for tuples), strictly checked; GameError(400) with the reason in words."""
    try:
        return Challenge.model_validate_json(json.dumps(fields))
    except ValidationError as exc:
        first = exc.errors(include_input=False, include_url=False)[0]
        where = " ".join(str(part).replace("_", " ") for part in first["loc"] if not isinstance(part, int))
        why = first["msg"].removeprefix("Value error, ")
        raise GameError(400, f"that challenge cannot be made: {where + ': ' if where else ''}{why}") from None


class CustomStore:
    """`path=None` keeps everything in memory (tests)."""

    def __init__(self, path: str | Path | None, book: RecipeBook | None = None, pool: Mapping[str, PoolEntry] | None = None, *,
                 clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path) if path else None
        self._book = book
        self.pool = dict(pool or {})
        self._clock = clock
        self._lock = threading.RLock()
        self._memory: dict[str, Any] = {"version": 1, "challenges": {}}

    @property
    def book(self) -> RecipeBook:
        if self._book is None:
            raise RuntimeError("this store was opened without the recipes: it can only delete")
        return self._book

    # ---- the file ---------------------------------------------------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        if self.path is None:
            return self._memory
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"version": 1, "challenges": {}}
        except (OSError, ValueError) as exc:
            raise GameError(500, f"the challenges file ({self.path.name}) cannot be read; fix or move it") from exc
        if not isinstance(data, dict) or not isinstance(data.get("challenges"), dict):
            raise GameError(500, f"the challenges file ({self.path.name}) is not in the expected format")
        return data

    def _save(self, data: dict[str, Any]) -> None:
        if self.path is None:
            return
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:
            raise GameError(500, "the challenge could not be saved (see the server console)") from exc

    def _entry(self, data: dict[str, Any], code: object) -> tuple[dict[str, Any], Challenge]:
        entry = data["challenges"].get(code) if isinstance(code, str) else None
        if entry is None:
            raise GameError(404, NOT_FOUND)
        why = records.problem(records.CustomChallenge, entry)
        if why is None:
            try:
                return entry, _definition(entry["definition"])
            except GameError as exc:
                why = exc.message
        records.warn("custom challenge", str(code), why)
        raise GameError(500, DAMAGED)

    # ---- making ------------------------------------------------------------------------------------------------------

    def create(self, username: str, fields: Mapping[str, Any], almanac: Collection[str]) -> Challenge:
        """Check what a builder sent and store it; returns the challenge, whose id is the code in its link."""
        unknown = sorted(set(fields) - set(BUILDER_FIELDS))
        if unknown:
            raise GameError(400, f"that challenge cannot be made: unknown field {unknown[0]!r}")
        wanted = {name: value for name, value in fields.items() if value is not None}
        with self._lock:
            data = self._load()
            if len(self._mine(data, username)) >= MAX_STORED:
                raise GameError(409, f"you can keep {MAX_STORED} challenges: delete one to make another")
            code = next(c for c in (secrets.token_urlsafe(CODE_BYTES) for _ in range(100)) if c not in data["challenges"])
            challenge = _definition({**wanted, "id": code, "kind": "custom", "creator": username})
            have = {*almanac, *self.book.starters}
            missing = creator_problems(challenge, have)
            if missing:
                raise GameError(400, f"you can only use what you have found: {missing[0]}")
            try:
                opening = open_challenge(self.book, {}, challenge, have, unlocked=True)
            except ChallengeError as exc:
                raise GameError(400, f"that challenge cannot be made: {exc}") from None
            if not opening.is_completable:
                raise GameError(409, UNPROVEN)
            data["challenges"][code] = {"definition": challenge.model_dump(mode="json"), "creator": username,
                                        "created": int(self._clock()), "plays": {}}
            self._save(data)
            return challenge

    @staticmethod
    def _mine(data: dict[str, Any], username: str) -> list[tuple[str, dict[str, Any]]]:
        key = key_of(username)
        return [(code, entry) for code, entry in data["challenges"].items()
                if isinstance(entry, dict) and key_of(str(entry.get("creator"))) == key]

    def mine(self, username: str) -> list[tuple[Challenge, int]]:
        """The account's stored challenges, newest first: (challenge, when made). Damaged ones are left out."""
        with self._lock:
            data = self._load()
            out = []
            for code, _ in self._mine(data, username):
                try:
                    entry, challenge = self._entry(data, code)
                except GameError:
                    continue
                out.append((challenge, int(entry.get("created", 0))))
            return sorted(out, key=lambda item: -item[1])

    def get(self, code: object) -> Challenge:
        with self._lock:
            return self._entry(self._load(), code)[1]

    def owns(self, username: str, code: object) -> bool:
        return key_of(str(self.get(code).creator)) == key_of(username)

    def delete(self, username: str | None, code: object) -> None:
        """Remove a challenge and everyone's saved play of it. `username` None: an administrator; otherwise only the creator."""
        with self._lock:
            data = self._load()
            entry = data["challenges"].get(code) if isinstance(code, str) else None
            if not isinstance(entry, dict) or (username is not None and key_of(str(entry.get("creator"))) != key_of(username)):
                raise GameError(404, NOT_FOUND)
            del data["challenges"][code]
            self._save(data)

    def listing(self) -> list[dict[str, Any]]:
        """For administrators: every stored challenge with its creator and the names they chose."""
        with self._lock:
            out = []
            for code, entry in self._load()["challenges"].items():
                definition = entry.get("definition") if isinstance(entry, dict) else None
                names = [e.get("label") for e in (definition or {}).get("custom_elements", []) if isinstance(e, dict)]
                if isinstance(entry, dict):
                    out.append({"id": code, "creator": str(entry.get("creator", "")), "created": int(entry.get("created", 0)),
                                "names": [str(n) for n in names], "players": len(entry.get("plays", {}))})
            return sorted(out, key=lambda c: -c["created"])

    # ---- saved play -----------------------------------------------------------------------------------------------

    def attempt(self, code: object, username: str) -> Attempt | None:
        """The player's saved play of this challenge; one whose time has run out is returned as failed."""
        with self._lock:
            entry, challenge = self._entry(self._load(), code)
            saved = entry.get("plays", {}).get(key_of(username))
        if saved is None:
            return None
        attempt = Attempt.model_validate_json(json.dumps({k: v for k, v in saved.items() if k in Attempt.model_fields}))
        limit = challenge.limits.seconds
        if not saved.get("won") and limit and attempt.started_at \
                and self._clock() - attempt.started_at.timestamp() >= limit:
            attempt = attempt.model_copy(update={"failed": True})
        return attempt

    def won(self, code: object, username: str) -> bool:
        with self._lock:
            entry, _ = self._entry(self._load(), code)
            return bool(entry.get("plays", {}).get(key_of(username), {}).get("won"))

    def save_play(self, code: str, username: str, found: Iterable[str], combines: int, started_at: float | None,
                  failed: bool, won: bool) -> None:
        with self._lock:
            data = self._load()
            entry = data["challenges"].get(code)
            if not isinstance(entry, dict):
                return   # deleted while it was being played
            started = None if started_at is None else datetime.fromtimestamp(started_at).isoformat()
            entry.setdefault("plays", {})[key_of(username)] = {"found": list(found), "combines": combines, "started_at": started,
                                                               "failed": failed, "won": won}
            self._save(data)

    def forget_play(self, code: object, username: str) -> None:
        """Start afresh (a retry)."""
        with self._lock:
            data = self._load()
            entry, _ = self._entry(data, code)
            if entry.get("plays", {}).pop(key_of(username), None) is not None:
                self._save(data)

    def book_for(self, challenge: Challenge) -> RecipeBook:
        return overlay(self.book, {}, challenge)

    # ---- accounts -------------------------------------------------------------------------------------------------

    def delete_user(self, username: str) -> int:
        """Remove an account's challenges (with everyone's play of them) and its play of other people's; returns how many."""
        key, removed = key_of(username), 0
        with self._lock:
            data = self._load()
            for code, _ in self._mine(data, username):
                del data["challenges"][code]
                removed += 1
            for entry in data["challenges"].values():
                if isinstance(entry, dict) and isinstance(entry.get("plays"), dict) and entry["plays"].pop(key, None) is not None:
                    removed += 1
            if removed:
                self._save(data)
        return removed

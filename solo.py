"""Solo mode: one account, one private game that remembers what it has found.

A solo game is an ordinary game with a single player. Every discovery is written here at once, so closing the tab (or the
server restarting) loses nothing, and a game picks up where the account left off. When the account has found every
element that can be found, `complete` is set for good: that is what unlocks proposing recipes (see server.py).

The same record is the account's Almanac (almanac.py): the elements found, the Prize Elements won, and the level hints paid.
Finds made in shared games are held in memory and written with the next save, or by flush() every few seconds.

Everything lives in one JSON file (solo.json), written atomically. A damaged file is never overwritten.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable

import records
from accounts import key_of
from almanac import STARTING_SIZE, level
from hints import MAX_HINTS, STARTING_HINTS
from state import GameError

DAMAGED = "your solo progress record is damaged: ask the administrator"


class SoloStore:
    """Per-account solo progress. `path=None` keeps everything in memory (tests)."""

    def __init__(self, path: str | Path | None, *, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path) if path else None
        self._clock = clock
        self._lock = threading.RLock()
        self._memory: dict[str, Any] = {"version": 1, "users": {}}
        self.known_elements: set[str] = set()   # the recipe book's ids: what counts in an Almanac (empty: everything counts)
        self.prize_names: set[str] = set()      # the pool's ids: one found before it became a prize counts as won
        self._pending: dict[str, dict[str, Any]] = {}   # account -> {"finds": {element: name}, "starters": [...]}, not yet written
        self._almanacs: dict[str, set[str]] = {}        # account -> every id in its Almanac, so a combination does not read the file

    def _load(self) -> dict[str, Any]:
        """The file's content with the finds still waiting to be written already in it."""
        data = self._read_file()
        for key, waiting in self._pending.items():
            self._apply(data, key, waiting)
        return data

    def _read_file(self) -> dict[str, Any]:
        if self.path is None:
            return self._memory
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"version": 1, "users": {}}
        except (OSError, ValueError) as exc:
            raise GameError(500, f"the solo file ({self.path.name}) cannot be read; fix or move it") from exc
        if not isinstance(data, dict) or not isinstance(data.get("users"), dict):
            raise GameError(500, f"the solo file ({self.path.name}) is not in the expected format")
        return data

    def _save(self, data: dict[str, Any]) -> None:
        if self.path is None:
            self._pending.clear()
            return
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")  # NOSONAR (path comes from the --solo-file option, not from a request)
            os.replace(tmp, self.path)
        except OSError as exc:
            raise GameError(500, "solo progress could not be saved (see the server console)") from exc
        self._pending.clear()   # every waiting find was in what has just been written

    # ---- the Almanac ---------------------------------------------------------------------------------------------------

    def _size(self, user: dict[str, Any]) -> int:
        found = set((user.get("game") or {}).get("discovered", {}))
        if self.known_elements:
            found &= self.known_elements
        return max(len(found), STARTING_SIZE) + len(user.get("prizes", {})) + len((user.get("tent") or {}).get("made", {}))

    def _pay_levels(self, user: dict[str, Any], size_before: int) -> None:
        """One hint for each level reached since the last one paid. An account from before levels starts where it is."""
        paid = user.get("level_paid")
        if paid is None:
            paid = level(size_before)
        reached = level(self._size(user))
        if reached > paid:
            balance = user.get("hints")
            user["hints"] = min(MAX_HINTS, (STARTING_HINTS if balance is None else balance) + reached - paid)
        user["level_paid"] = max(paid, reached)

    def _convert_prizes(self, user: dict[str, Any]) -> None:
        """An element found while it was in the recipe book, and since moved to the pool, is a prize already won."""
        old = [e for e in (user.get("game") or {}).get("discovered", {}) if e in self.prize_names and e not in user.get("prizes", {})]
        if old:
            user.setdefault("prizes", {}).update({e: int(self._clock()) for e in old})

    def _apply(self, data: dict[str, Any], key: str, waiting: dict[str, Any]) -> None:
        user = data["users"].get(key)
        if user is None:
            user = data["users"][key] = {"complete": False}
        elif records.problem(records.Almanac, user) is not None:
            return   # a damaged record is never written over
        self._convert_prizes(user)
        before = self._size(user)
        game = user.get("game") or {}
        have = {**{s: None for s in waiting["starters"]}, **game.get("discovered", {})}
        new = {e: by for e, by in waiting["finds"].items() if e not in have}
        user["game"] = {**game, "discovered": {**have, **new}}
        user["found"] = user.get("found", 0) + len(new) if user.get("found") else len(user["game"]["discovered"])
        self._pay_levels(user, before)

    def _elements(self, key: str) -> set[str] | None:
        """Every id in the account's Almanac (None if its record is damaged)."""
        known = self._almanacs.get(key)
        if known is None:
            try:
                user = self._user(self._load(), key) or {}
            except GameError:
                return None
            known = self._almanacs[key] = {*(user.get("game") or {}).get("discovered", {}), *user.get("prizes", {}),
                                           *(user.get("tent") or {}).get("made", {})}
        return known

    def almanac(self, username: str) -> dict[str, Any]:
        """{"size", "level", "prizes": {element: unix time}}; a new account has the starting elements."""
        with self._lock:
            user = self._user(self._load(), username) or {}
            size = self._size(user)
            return {"size": size, "level": level(size), "prizes": {k: int(v) for k, v in user.get("prizes", {}).items()}}

    def elements(self, username: str) -> set[str]:
        """Every id in the account's Almanac: found elements and prizes (empty for a new account)."""
        with self._lock:
            self._user(self._load(), username)   # a damaged record refuses its owner
            return set(self._elements(key_of(username)) or ())

    def credit(self, username: str, ingredients: Iterable[str], results: Iterable[str], starters: Iterable[str]) -> list[str]:
        """Count a combination made in a shared game: its results join the Almanac if every ingredient is already there.

        Returns what was new. Written with the next save (see flush)."""
        key = key_of(username)
        starting = list(starters)
        with self._lock:
            known = self._elements(key)
            if known is None:
                return []
            have = known | set(starting)
            new = [r for r in dict.fromkeys(results) if r not in have]
            if not new or not have.issuperset(ingredients):
                return []
            waiting = self._pending.setdefault(key, {"finds": {}, "starters": starting})
            waiting["finds"].update({r: username for r in new})
            known.update(new)
            return new

    def award(self, username: str, prizes: Iterable[str]) -> list[str]:
        """Add Prize Elements to the Almanac, written at once; returns the ones that were new."""
        key = key_of(username)
        with self._lock:
            data = self._load()
            user = self._user(data, username) or data["users"].setdefault(key, {"complete": False})
            have = user.get("prizes", {})
            new = [p for p in dict.fromkeys(prizes) if p not in have]
            if not new:
                return []
            before = self._size(user)
            user["prizes"] = {**have, **{p: int(self._clock()) for p in new}}
            self._pay_levels(user, before)
            self._write(data, user)
            self._almanacs.pop(key, None)
            return new

    def tent(self, username: str) -> dict[str, dict[str, int]]:
        """{"submitted": {article: unix time}, "made": {triple result: unix time}} for the Nerd Council (empty for a new account)."""
        with self._lock:
            tent = (self._user(self._load(), username) or {}).get("tent") or {}
            return {name: {k: int(v) for k, v in tent.get(name, {}).items()} for name in ("submitted", "made")}

    def tent_add(self, username: str, kind: str, key: str) -> bool:
        """Record an article shown ("submitted") or a triple made ("made"), written at once; True if it was new.

        A triple result joins the Almanac and counts towards its size, so it may pay a level."""
        if kind not in ("submitted", "made"):
            raise ValueError(kind)
        name = key_of(username)
        with self._lock:
            data = self._load()
            user = self._user(data, username) or data["users"].setdefault(name, {"complete": False})
            have = user.setdefault("tent", {}).setdefault(kind, {})
            if key in have:
                return False
            before = self._size(user)
            have[key] = int(self._clock())
            self._pay_levels(user, before)
            self._write(data, user)
            self._almanacs.pop(name, None)
            return True

    def flush(self) -> bool:
        """Write the finds waiting from shared games. Returns True if it wrote."""
        with self._lock:
            if not self._pending:
                return False
            self._save(self._load())
            return True

    def _user(self, data: dict[str, Any], username: str) -> dict[str, Any] | None:
        """The account's record, checked (records.Almanac); None if it has none. A damaged one refuses its owner only."""
        user = data["users"].get(key_of(username))
        if user is None:
            return None
        why = records.problem(records.Almanac, user)
        if why is not None:
            records.warn("solo", key_of(username), why)
            raise GameError(500, DAMAGED)
        self._convert_prizes(user)
        return user

    def _write(self, data: dict[str, Any], user: dict[str, Any]) -> None:
        why = records.problem(records.Almanac, user)
        if why is not None:   # a fault in this program: writing it would lock the player out
            records.warn("solo (about to be written)", str(len(data["users"])), why)
            raise GameError(500, "solo progress could not be saved (see the server console)")
        self._save(data)

    def stored(self, username: str) -> records.Almanac:
        """A copy of the account's record as an object (empty if it has none)."""
        with self._lock:
            return records.Almanac.model_validate(self._user(self._load(), username) or {})

    def load(self, username: str) -> dict[str, Any]:
        """What GameState.export() wrote for this account last time (empty for a new account)."""
        with self._lock:
            user = self._user(self._load(), username)
            return dict(user["game"]) if user and user.get("game") else {}

    def record(self, username: str, game: dict[str, Any], found: int, total: int, complete: bool,
               earned: Iterable[str] = ()) -> list[str]:
        """Keep the game's progress and the achievements it has earned; returns the achievements that are new.

        Once `complete` is set it stays set, whatever the recipes do later, and an achievement is never taken back.
        """
        with self._lock:
            data = self._load()
            user = self._user(data, username) or data["users"].setdefault(key_of(username), {"complete": False})
            was = bool(user.get("complete"))
            before = self._size(user)
            old = user.get("game") or {}
            # Nothing found is ever dropped: an element the recipe book no longer has stays in the record, though no game shows it.
            user["game"] = {**old, "discovered": {**old.get("discovered", {}), **game.get("discovered", {})},
                            "genie": game.get("genie", {}), "feats": game.get("feats", []),
                            "hints": game.get("hints", {})}   # the balance itself lives beside the game (see hints())
            user["found"], user["total"] = found, total
            if complete and not was:
                user["complete"] = True
                user["completed_at"] = int(self._clock())
            have = user.setdefault("achievements", {})
            new = [a for a in earned if a not in have]
            for a in new:
                have[a] = int(self._clock())
            self._convert_prizes(user)
            self._pay_levels(user, before)
            self._write(data, user)
            self._almanacs.pop(key_of(username), None)
            return new

    def status(self, username: str) -> dict[str, Any]:
        """{"found", "total", "complete"} as last recorded; zeros for an account that never played solo."""
        with self._lock:
            user = self._user(self._load(), username) or {}
            return {"found": int(user.get("found", 0)), "total": int(user.get("total", 0)),
                    "complete": bool(user.get("complete"))}

    def achievements(self, username: str) -> dict[str, int]:
        """{achievement id: unix time it was earned}."""
        with self._lock:
            user = self._user(self._load(), username) or {}
            return {k: int(v) for k, v in user.get("achievements", {}).items()}

    def is_complete(self, username: str) -> bool:
        return self.status(username)["complete"]

    # ---- hints: a balance per account, shared by every solo game; each new Almanac level pays one --------------------------

    def hints(self, username: str) -> int:
        """Hints this account has left. An account that never spent or earned one has STARTING_HINTS."""
        with self._lock:
            user = self._user(self._load(), username) or {}
            balance = user.get("hints")
            return STARTING_HINTS if balance is None else balance

    def spend_hint(self, username: str) -> int:
        """Use one hint; returns what is left. 429 if there are none."""
        with self._lock:
            data = self._load()
            user = self._user(data, username) or data["users"].setdefault(key_of(username), {"complete": False})
            left = self.hints(username)
            if left <= 0:
                raise GameError(429, "you are out of hints: each new Almanac level gives you one more")
            user["hints"] = left - 1
            self._write(data, user)
            return left - 1

    def wallet(self, username: str) -> "StoreWallet":
        return StoreWallet(self, username)

    def delete_user(self, username: str) -> int:
        """Remove an account's solo progress (used when the account is deleted); returns 1 if there was any."""
        with self._lock:
            data = self._load()
            self._pending.pop(key_of(username), None)
            self._almanacs.pop(key_of(username), None)
            removed = data["users"].pop(key_of(username), None)
            if removed is not None:
                self._save(data)
            return 1 if removed is not None else 0


class StoreWallet:
    """One account's hint balance in a SoloStore, in the shape GameState uses (see hints.LocalWallet)."""

    def __init__(self, store: SoloStore, username: str) -> None:
        self._store = store
        self._username = username

    def balance(self) -> int:
        return self._store.hints(self._username)

    def spend(self) -> int:
        return self._store.spend_hint(self._username)

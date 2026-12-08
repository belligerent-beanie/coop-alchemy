"""The prize challenges: one prize in every 12-hour window, who has won it, and streaks (prizes.json).

A window starts at 00:00 or 12:00 on the server's clock and is named after its start ("2026-11-28T00"). Its prize is chosen
once and stored: one never offered before while there is any, then the one offered longest ago. A streak counts days in a row
on which an account won a prize; either window of a day keeps it. Streaks from the earlier daily challenge (daily.json) are
carried over when this file is first made. Nothing here compares players with each other.
"""
from __future__ import annotations

import json
import os
import random
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping

import records
from accounts import key_of
from pool import PoolEntry
from state import GameError

WINDOW_HOURS = 12
KEEP_WINDOWS = 800       # past windows remembered for the history (400 days)
KEEP_DAYS = 400          # played days kept per account
HISTORY_WINDOWS = 20     # past windows shown
DAMAGED = "your prize record is damaged: ask the administrator"


def window_of(moment: datetime) -> str:
    return f"{moment.date().isoformat()}T{'00' if moment.hour < WINDOW_HOURS else '12'}"


def window_start(window: str) -> datetime:
    return datetime.fromisoformat(f"{window}:00")


def window_end(window: str) -> datetime:
    return window_start(window) + timedelta(hours=WINDOW_HOURS)


class PrizeStore:
    """`path=None` keeps everything in memory (tests)."""

    def __init__(self, path: str | Path | None, pool: Mapping[str, PoolEntry] | None = None, *,
                 now: Callable[[], datetime] = datetime.now, clock: Callable[[], float] = time.time,
                 legacy_daily: str | Path | None = None) -> None:
        self.path = Path(path) if path else None
        self.pool = dict(pool or {})
        self.now = now
        self._clock = clock
        self.legacy_daily = Path(legacy_daily) if legacy_daily else None
        self._lock = threading.RLock()
        self._memory: dict[str, Any] | None = None

    # ---- the file ---------------------------------------------------------------------------------------------------

    def _fresh(self) -> dict[str, Any]:
        """A new file's content, with the days people played the earlier daily challenge."""
        players: dict[str, dict[str, Any]] = {}
        for day, key, name in _daily_players(self.legacy_daily):
            player = players.setdefault(key, {"name": name, "days": [], "won": {}})
            if day not in player["days"]:
                player["days"].append(day)
        for player in players.values():
            player["days"] = sorted(player["days"])[-KEEP_DAYS:]
        return {"version": 1, "windows": {}, "players": players}

    def _load(self) -> dict[str, Any]:
        if self.path is None:
            if self._memory is None:
                self._memory = self._fresh()
            return self._memory
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return self._fresh()
        except (OSError, ValueError) as exc:
            raise GameError(500, f"the prize file ({self.path.name}) cannot be read; fix or move it") from exc
        if not isinstance(data, dict) or not isinstance(data.get("windows"), dict) or not isinstance(data.get("players"), dict):
            raise GameError(500, f"the prize file ({self.path.name}) is not in the expected format")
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
            raise GameError(500, "the prize could not be saved (see the server console)") from exc

    def _player(self, data: dict[str, Any], username: str) -> dict[str, Any] | None:
        player = data["players"].get(key_of(username))
        if player is None:
            return None
        why = records.problem(records.PrizePlayer, player)
        if why is not None:
            records.warn("prize player", key_of(username), why)
            raise GameError(500, DAMAGED)
        return player

    # ---- windows -----------------------------------------------------------------------------------------------------

    def current(self) -> tuple[str, str] | None:
        """(window, prize) offered now, choosing and storing it the first time. None if the pool has nothing playable."""
        with self._lock:
            window = window_of(self.now())
            data = self._load()
            stored = data["windows"].get(window)
            playable = sorted(name for name, entry in self.pool.items() if entry.made_by)
            if isinstance(stored, dict) and stored.get("target") in playable:
                return window, stored["target"]
            if not playable:
                return None
            offered = {w["target"]: when for when, w in sorted(data["windows"].items())
                       if isinstance(w, dict) and w.get("target") in self.pool and when != window}
            fresh = [name for name in playable if name not in offered]
            target = random.Random(window).choice(fresh) if fresh else min(playable, key=lambda name: (offered[name], name))
            data["windows"][window] = {"target": target}
            for old in sorted(data["windows"])[:-KEEP_WINDOWS]:
                del data["windows"][old]
            self._save(data)
            return window, target

    def seconds_left(self, window: str) -> int:
        return max(0, round((window_end(window) - self.now()).total_seconds()))

    # ---- players ---------------------------------------------------------------------------------------------------

    def won(self, window: str, username: str) -> bool:
        with self._lock:
            player = self._player(self._load(), username)
            return bool(player) and window in player.get("won", {})

    def win(self, window: str, username: str) -> bool:
        """Record that the account won this window's prize; False if it already had."""
        with self._lock:
            data = self._load()
            player = self._player(data, username) or data["players"].setdefault(key_of(username),
                                                                                {"name": username, "days": [], "won": {}})
            won = player.setdefault("won", {})
            if window in won:
                return False
            won[window] = int(self._clock())
            for old in sorted(won)[:-KEEP_WINDOWS]:
                del won[old]
            day = self.now().date().isoformat()
            days = player.setdefault("days", [])
            if day not in days:
                player["days"] = sorted([*days, day])[-KEEP_DAYS:]
            self._save(data)
            return True

    def streak(self, username: str) -> dict[str, int]:
        """Days in a row with a win: {"current", "best"}. The current one counts back from today, or from yesterday while today
        has not been won yet, so it only breaks once a whole day is missed."""
        with self._lock:
            player = self._player(self._load(), username) or {}
        days = set()
        for text in player.get("days", []):
            try:
                days.add(date.fromisoformat(text))
            except ValueError:
                continue
        best = run = 0
        previous: date | None = None
        for day in sorted(days):
            run = run + 1 if previous is not None and day - previous == timedelta(days=1) else 1
            best, previous = max(best, run), day
        cursor = self.now().date()
        if cursor not in days:
            cursor -= timedelta(days=1)
        current = 0
        while cursor in days:
            current += 1
            cursor -= timedelta(days=1)
        return {"current": current, "best": best}

    def history(self, username: str, limit: int = HISTORY_WINDOWS) -> list[dict[str, Any]]:
        """Closed windows, newest first: {"window", "target", "won"}."""
        with self._lock:
            data = self._load()
            won = (self._player(data, username) or {}).get("won", {})
            now = window_of(self.now())
            closed = [(when, w) for when, w in sorted(data["windows"].items(), reverse=True)
                      if when < now and isinstance(w, dict) and w.get("target") in self.pool]
            return [{"window": when, "target": w["target"], "won": when in won} for when, w in closed[:limit]]

    def delete_user(self, username: str) -> int:
        """Remove an account's wins and days, here and from an old daily.json; returns how many entries went."""
        removed = 0
        with self._lock:
            data = self._load()
            if data["players"].pop(key_of(username), None) is not None:
                removed += 1
                self._save(data)
            if self.legacy_daily is not None:
                removed += forget_daily(self.legacy_daily, username)
        return removed


# ---- the earlier daily challenge's file -----------------------------------------------------------------------------------

def _read_daily(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        print(f"warning: cannot read the old daily challenge file ({path.name}): {exc}", file=sys.stderr)
        return None
    return data if isinstance(data, dict) and isinstance(data.get("days"), dict) else None


def _daily_tiers(entry: object) -> list[dict[str, Any]]:
    """The parts of a stored day that hold scores (the oldest files had no tiers)."""
    if not isinstance(entry, dict):
        return []
    tiers = entry.get("tiers")
    return [t for t in tiers.values() if isinstance(t, dict)] if isinstance(tiers, dict) else [entry]


def _daily_players(path: Path | None) -> list[tuple[str, str, str]]:
    """(day, account key, name) for every finished daily challenge."""
    data = _read_daily(path)
    found = []
    for day, entry in (data or {}).get("days", {}).items():
        for tier in _daily_tiers(entry):
            scores = tier.get("scores")
            for key, row in scores.items() if isinstance(scores, dict) else []:
                name = row.get("name") if isinstance(row, dict) else None
                found.append((day, key, name if isinstance(name, str) else key))
    return found


def forget_daily(path: Path, username: str) -> int:
    """Remove an account's scores and attempt counts from an old daily.json; returns how many entries went."""
    data = _read_daily(path)
    if data is None:
        return 0
    key, removed = key_of(username), 0
    for entry in data["days"].values():
        for tier in _daily_tiers(entry):
            for field in ("scores", "attempts"):
                bucket = tier.get(field)
                if isinstance(bucket, dict) and bucket.pop(key, None) is not None:
                    removed += 1
    if removed:
        tmp = path.with_name(path.name + ".tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            raise GameError(500, "the old daily challenge scores could not be removed") from exc
    return removed

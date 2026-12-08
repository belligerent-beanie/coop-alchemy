"""Running several games at once.

Each game has a readable id (a slug of its name) that is also its URL: /g/<id>.
At most MAX_GAMES run at a time. A game closes by itself once nobody has been in
it for a while, which frees its slot (it is not saved).
A game can also be ended by a player, optionally saving it; a saved game can be
resumed later (for three days) even when all the slots are taken.

A prize challenge run (see prizes.py) is also a game, but a private one: it does not appear in the
list of running games, does not use one of the slots, and cannot be saved. So is each racer's world in a race
(see race.py).
"""
from __future__ import annotations

import dataclasses
import random
import re
import secrets
import string
import sys
import threading
import time
import unicodedata
from datetime import timedelta
from typing import Any, Callable, Mapping

import records
from accounts import key_of
from achievements import MULTIPLAYER_UNLOCK_AT, unlock_progress
from challenges import UNLOCK_AT, Attempt, ChallengeError, Opening, open_challenge, overlay, route_to, start_elements
from challenges import Challenge as ChallengeDefinition
from custom import MAX_STORED, CustomStore
from daily import MAX_ATTEMPTS, TIERS, DailyStore
from hints import find_element
from pictures import PictureIndex
from pool import PoolEntry
from prizes import WINDOW_HOURS, PrizeStore, window_end
from profiles import ProfileStore
from race import GOALS, RaceRoom
from recipes import RecipeBook, depths
from routes import reference_sizes, target_pools
from saves import SaveStore
from solo import SoloStore
from state import TIME, Challenge, DailyRun, GameError, GameState, Puzzle
from visitor import VisitorPolicy

MAX_GAMES = 3
MAX_RACES = 4
IDLE_CLOSE_SECONDS = 600.0
MAX_GAME_NAME_LEN = 30


def clean_game_name(raw: object) -> str:
    """Collapse spaces, drop control characters and cap the length; '' if nothing is left."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise GameError(400, "the game name must be text")
    collapsed = " ".join(raw.split())
    cleaned = "".join(ch for ch in collapsed if unicodedata.category(ch)[0] != "C")
    return cleaned[:MAX_GAME_NAME_LEN].strip()


def random_room_name() -> str:
    """A random 6-character lowercase alphanumeric room name, for games created without one."""
    return "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(6))


def slugify(name: str) -> str:
    """URL-safe id from a name: lowercase letters, digits and single hyphens ('' if none)."""
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")


class SharedAlmanac:
    """The players' Almanacs, as shared games see them (state.AlmanacLink)."""

    def __init__(self, solo: SoloStore, starters: tuple[str, ...]) -> None:
        self._solo = solo
        self._starters = starters

    def level(self, username: str) -> int:
        return self._solo.almanac(username)["level"]

    def credit(self, username: str, ingredients: tuple[str, str], results: list[str]) -> list[str]:
        return self._solo.credit(username, ingredients, results, self._starters)


class GameRegistry:
    def __init__(self, book: RecipeBook, *, max_games: int = MAX_GAMES,
                 idle_seconds: float = IDLE_CLOSE_SECONDS,
                 clock: Callable[[], float] = time.monotonic,
                 saves: SaveStore | None = None,
                 prizes: PrizeStore | None = None,
                 daily: DailyStore | None = None,
                 solo: SoloStore | None = None,
                 pictures: PictureIndex | None = None,
                 visitors: VisitorPolicy | None = None,
                 profiles: ProfileStore | None = None,
                 max_per_account: int = 0,
                 pool: Mapping[str, PoolEntry] | None = None,
                 custom: CustomStore | None = None) -> None:
        self.book = book
        self.pool = dict(pool or {})   # the challenge prizes (pool.py); empty: no prizes
        self.prizes = prizes or PrizeStore(None, self.pool)
        self.prizes.pool = self.pool
        self.daily = daily or DailyStore(None, book)
        self._colours: dict[tuple[str, str, int], str | None] = {}   # (account, window, Almanac size) -> how hard its prize is
        self._routes: dict[str, list[dict[str, Any]]] = {}           # prize -> a route to it from the starting elements
        self._openings: dict[tuple[str, int, bool, bool], Opening] = {}   # access checks of built challenges (each is a search)
        self.custom = custom or CustomStore(None, book)              # challenges players built (custom.py)
        self.max_per_account = max_per_account  # running public games one account may have started (0 = no limit)
        self.saves = saves or SaveStore(None)
        self.solo = solo or SoloStore(None)
        self.solo.known_elements = set(book.elements)
        self.solo.prize_names = set(pool or {})
        self.almanac = SharedAlmanac(self.solo, book.starters)
        self.multiplayer_unlock_at = MULTIPLAYER_UNLOCK_AT   # achievements an account needs before shared games open (0: open to all)
        self.pictures = pictures   # None: no element has a picture
        self.visitors = visitors   # when Mr Alchemy visits public games; None: never
        self.profiles = profiles or ProfileStore(None)   # account-wide counters and achievements (profiles.py)
        self.lobby_seen = float("-inf")   # when someone last looked at the list of games (a person on the home page): companions host only for them
        self.bots: Any = None      # the BotRunner (bots.py), set by the server when companions are switched on
        self.max_games = max_games
        self.idle_seconds = idle_seconds
        self._clock = clock
        self._games: dict[str, GameState] = {}
        self._rooms: dict[str, RaceRoom] = {}
        self._race_targets: list[str] | None = None   # elements a target race may use, worked out on first use
        self._lock = threading.Lock()

    def _expire(self) -> None:
        for slug in [s for s, g in self._games.items() if g.is_expired(self.idle_seconds)]:
            del self._games[slug]
        for room in list(self._rooms.values()):
            room.prune()
            if room.expired():
                self._drop_room(room.id)

    def _drop_room(self, rid: str) -> None:
        """Remove a race room and its racers' games (call with the lock held)."""
        self._rooms.pop(rid, None)
        for slug in [s for s, g in self._games.items() if g.race is not None and g.race.id == rid]:
            game = self._games.pop(slug)
            game.close("", False)

    def _check_per_account(self, creator: str) -> None:
        """Refuse a new game from an account that already has one running, so one person cannot hold every slot (lock held)."""
        if self.max_per_account <= 0 or not creator:
            return
        mine = [g for g in self._games.values() if not g.private and key_of(g.creator) == key_of(creator)]
        if len(mine) >= self.max_per_account:
            raise GameError(409, f"you already have a game running ({mine[0].name}): join it, or end it first")

    def create(self, raw_name: object, creator: str = "", reserve: int = 0) -> GameState:
        """Start a public game. `reserve` keeps that many of the game slots free (a companion hosting a room leaves one for a person)."""
        name = clean_game_name(raw_name)
        with self._lock:
            self._expire()
            if sum(1 for g in self._games.values() if not g.private) >= self.max_games - max(0, reserve):
                raise GameError(409, f"{self.max_games} games are already running: join one, or wait for one "
                                     f"to end (a game closes {round(self.idle_seconds / 60)} minutes after "
                                     f"the last player leaves)")
            self._check_per_account(creator)
            if not name:
                name = next(n for n in (random_room_name() for _ in range(100)) if slugify(n) not in self._games)
            slug = slugify(name) or secrets.token_hex(3)
            if slug in self._games:
                raise GameError(409, f"a game called {self._games[slug].name!r} is already running")
            game = GameState(self.book, pictures=self.pictures, visitors=self.visitors, profile=self._profile, name=name, slug=slug, creator=creator, clock=self._clock,
                             almanac=self.almanac)
            self._games[slug] = game
            return game

    def flush(self) -> None:
        """Write what is held in memory: account counters and Almanac finds from shared games."""
        self.profiles.flush()
        self.solo.flush()

    # ---- solo mode ----------------------------------------------------------------

    def start_solo(self, username: str) -> GameState:
        """The account's solo game: the one running, or a new one that carries on from what the account found before.

        Solo games are private, do not count towards the limit on running games, and save after every discovery.
        """
        with self._lock:
            self._expire()
            for game in self._games.values():
                if game.solo is not None and key_of(game.creator) == key_of(username):
                    game.absorb(self.solo.load(username).get("discovered", {}))
                    return game
            slug = next(s for s in (f"solo-{secrets.token_hex(4)}" for _ in range(100)) if s not in self._games)
            game = GameState(self.book, pictures=self.pictures, visitors=self.visitors, profile=self._profile, name=f"Solo: {username}", slug=slug, creator=username, clock=self._clock,
                             solo=self._solo_saver(username), hint_wallet=self.solo.wallet(username))
            game.restore(self.solo.load(username))
            game.report_solo()   # so the status is right before the first discovery
            self._games[slug] = game
            return game

    def _solo_saver(self, username: str) -> Callable[[dict[str, Any], int, int, bool, set[str]], list[str]]:
        def save(export: dict[str, Any], found: int, total: int, complete: bool, earned: set[str]) -> list[str]:
            return self.solo.record(username, export, found, total, complete, earned)
        return save

    def multiplayer_status(self, username: str, admin: bool = False) -> dict[str, Any]:
        """Whether this account may play shared games yet, and its progress towards the unlock (see achievements.unlock_progress)."""
        return unlock_progress(self.solo.almanac(username)["size"], self.solo.achievements(username), self.profiles.achievements(username),
                               self.profiles.counters(username), admin, self.multiplayer_unlock_at)

    def solo_status(self, username: str) -> dict[str, Any]:
        """{"found", "total", "complete"}: the account's solo progress. A running game is more up to date than the file."""
        almanac = self.solo.almanac(username)
        return {**self.solo.status(username), "hints": self.solo.hints(username), "level": almanac["level"],
                "almanac_size": almanac["size"], "prizes": len(almanac["prizes"])}

    def overview(self) -> list[dict[str, Any]]:
        """Every running game for the administrator: its summary, its kind (game, prize or race) and whether it is private."""
        with self._lock:
            self._expire()
            return [{**game.summary(), "kind": "custom" if game.puzzle is not None else "prize" if game.challenge is not None else "daily" if game.daily is not None else "race" if game.race is not None
                     else "solo" if game.solo is not None else "game",
                     "private": game.private} for game in self._games.values()]

    def public_games(self) -> list[GameState]:
        """The running public games (what companions may join)."""
        with self._lock:
            self._expire()
            return [g for g in self._games.values() if not g.private]

    def visitor_tick(self) -> list[str]:
        """Let Mr Alchemy visit whichever public games are due (the server calls this every few seconds). Returns their names."""
        with self._lock:
            games = list(self._games.values())
        return [game.name for game in games if game.visitor_tick()]

    def admin_visit(self, slug: str) -> dict[str, Any]:
        """An administrator sends Mr Alchemy to one game now, whatever the schedule says (a public game, with something left to give)."""
        with self._lock:
            game = self._games.get(slug)
        if game is None:
            raise GameError(404, "that game does not exist (it may have ended)")
        announced = game.visit(force=True)
        if announced is None:
            raise GameError(409, "Mr Alchemy only visits public games that still have elements to find")
        return {"gave": [e["label"] for e in announced["elements"]]}

    def admin_end(self, slug: str) -> None:
        """End a running game for everyone, without saving it (the administrator's way; players use end())."""
        with self._lock:
            game = self._games.pop(slug, None)
        if game is None:
            raise GameError(404, "that game does not exist (it may have ended)")
        game.close("an administrator", False)

    def evict_account(self, username: str) -> int:
        """Take an account's player out of every running game (it was disabled or deleted); returns how many seats were freed."""
        with self._lock:
            games = list(self._games.values())
        return sum(game.kick(username) for game in games)

    def end(self, slug: str, token: object, save: bool) -> dict[str, Any]:
        """End a running game on behalf of one of its players, optionally saving it first."""
        with self._lock:
            game = self._games.get(slug)
            if game is None:
                raise GameError(404, "that game does not exist (it may have ended)")
            player = game.authorize(token)
            if save and (game.challenge is not None or game.puzzle is not None or game.daily is not None):
                raise GameError(400, "a challenge cannot be saved this way: your play is kept by itself")
            if game.solo is not None:
                save = False   # a solo game keeps its progress by itself, after every discovery
            if save and game.creator and key_of(player.name) != key_of(game.creator):
                raise GameError(403, f"only {game.creator}, who started this game, can save it")
            if save:
                self.saves.save(game)  # raises (game stays open) if it cannot be written
            del self._games[slug]
        game.close(player.name, save)
        return {"saved": save}

    def _profile(self, username: str, add: dict[str, int], best: dict[str, int]) -> list[str]:
        """Count something for an account; the achievements it earns come back for the game to announce."""
        return self.profiles.bump(username, add, best)

    def _element(self, eid: str) -> dict[str, str]:
        element = self.book.elements.get(eid) or self.pool.get(eid)
        return {"id": eid, "label": element.label if element else eid, "emoji": element.emoji if element else ""}

    def _route_json(self, book: RecipeBook, steps: list[tuple[str, str]]) -> list[dict[str, Any]]:
        return [{"a": self._element(a), "b": self._element(b), "makes": [self._element(r) for r in book.combine(a, b)]}
                for a, b in steps]

    # ---- the daily challenge --------------------------------------------------------

    @staticmethod
    def _pairs(steps: list[tuple[str, str, tuple[str, ...]]]) -> list[tuple[str, str]]:
        return [(a, b) for a, b, _ in steps]

    def _daily_run(self, date: str, tier: str, target: str, reference: int | None) -> DailyRun:
        def finish(name: str, score: int) -> int:
            self.daily.submit(date, tier, name, score)
            return self.daily.streak(name)["best"]

        return DailyRun(date, tier, target, reference, finish)

    def _attempts(self, username: str) -> list[GameState]:
        """This account's daily challenge attempts that are still running (call with the lock held)."""
        return [g for g in self._games.values()
                if g.daily is not None and key_of(g.creator) == key_of(username)]

    def _daily_today(self) -> dict[str, Any]:
        try:
            return self.daily.today()
        except ValueError as exc:  # a damaged daily.json, or no element that could be a target
            raise GameError(500, str(exc)) from exc

    @staticmethod
    def _tier(raw: object) -> str:
        if raw not in TIERS:
            raise GameError(400, "the difficulty must be easy, medium or hard")
        return str(raw)

    def daily_status(self, username: str) -> dict[str, Any]:
        """Today's challenges for the home page: per tier the target, reference, the caller's best,
        attempts and attempt in progress (and the reference route once the caller can no longer play that tier),
        plus the caller's streak."""
        info = self._daily_today()
        day = info["date"]
        with self._lock:
            self._expire()
            mine = self._attempts(username)
        tiers = []
        for tier in TIERS:
            running = next((g for g in mine if g.daily.tier == tier and g.daily.date == day
                            and not g.finished), None)
            used = self.daily.attempts(day, tier, username)
            tiers.append({
                "tier": tier,
                "target": self._element(info["tiers"][tier]["target"]),
                "reference": info["tiers"][tier]["reference"],
                "best": self.daily.best(day, tier, username),
                "attempts_used": used,
                "running": f"/g/{running.slug}" if running else None,
                "route": self._route_json(self.book, self._pairs(self.daily.route(day, tier))) if used >= MAX_ATTEMPTS and running is None
                else None,
            })
        return {"date": day, "attempts_max": MAX_ATTEMPTS, "streak": self.daily.streak(username),
                "tiers": tiers}

    def daily_history(self, username: str) -> dict[str, Any]:
        """The latest days with each tier's target, the caller's best; routes of finished days."""
        self._daily_today()  # also reports a damaged file
        days = self.daily.history(username)
        for day in days:
            for entry in day["tiers"].values():
                entry["target"] = self._element(entry["target"])
                entry["route"] = self._route_json(self.book, self._pairs(entry["route"]))
        return {"days": days}

    def start_daily(self, username: str, tier: object, fresh: bool = False) -> GameState:
        """Today's attempt in `tier` for this account: the one in progress, or a new one (always new if `fresh`).

        Carrying on with an attempt in progress is free. A new one uses up one of the account's MAX_ATTEMPTS
        for that tier today, and is refused (409) when none are left.
        """
        tier = self._tier(tier)
        info = self._daily_today()
        day = info["date"]
        with self._lock:
            self._expire()
            same = [g for g in self._attempts(username) if g.daily.tier == tier]
            for game in same:
                if not fresh and game.daily.date == day and not game.finished:
                    return game
            if self.daily.attempts(day, tier, username) >= MAX_ATTEMPTS:
                raise GameError(409, f"you have used all {MAX_ATTEMPTS} of today's {tier} attempts: "
                                     f"come back tomorrow")
            for game in same:
                del self._games[game.slug]
            self.daily.use_attempt(day, tier, username)
            slug = next(s for s in (f"daily-{secrets.token_hex(4)}" for _ in range(100)) if s not in self._games)
            data = info["tiers"][tier]
            game = GameState(self.book, pictures=self.pictures, visitors=self.visitors, profile=self._profile, name=f"Daily challenge: {tier} {day}", slug=slug, creator=username,
                             clock=self._clock, daily=self._daily_run(day, tier, data["target"], data["reference"]))
            self._games[slug] = game
        for old in same:  # tell any open page of the replaced attempt that it has ended
            old.close(username, False)
        return game

    def reveal_daily(self, username: str, tier: object) -> dict[str, Any]:
        """Give up the rest of today's attempts in `tier` (closing one in progress) and show its reference route."""
        tier = self._tier(tier)
        info = self._daily_today()
        day = info["date"]
        with self._lock:
            self._expire()
            running = [g for g in self._attempts(username)
                       if g.daily.tier == tier and g.daily.date == day and not g.finished]
            for game in running:
                del self._games[game.slug]
        self.daily.forfeit(day, tier, username)
        for game in running:
            game.close(username, False)
        return {"tier": tier, "route": self._route_json(self.book, self._pairs(self.daily.route(day, tier)))}

    # ---- prize challenges -----------------------------------------------------------

    def prize_access(self, username: str) -> dict[str, Any]:
        """{"unlocked", "almanac_size", "needed"}: whether the account may play prize challenges."""
        size = self.solo.almanac(username)["size"]
        played = self.profiles.counters(username).get("daily_done", 0) >= 1   # it played challenges before there was a lock
        return {"unlocked": size >= UNLOCK_AT or played, "almanac_size": size, "needed": UNLOCK_AT}

    def _definition(self, window: str, target: str) -> ChallengeDefinition:
        end = window_end(window)
        return ChallengeDefinition(id=window, kind="prize", targets=(target,), enable_solo_playbook=True,
                                   opens_at=end - timedelta(hours=WINDOW_HOURS), closes_at=end)

    def _colour(self, username: str, window: str, target: str, size: int) -> str | None:
        """How hard this window's prize is for the account (None: out of reach). Worked out once per Almanac size."""
        key = (key_of(username), window, size)
        if key not in self._colours:
            if len(self._colours) > 2000:
                self._colours.clear()
            opening = open_challenge(self.book, self.pool, self._definition(window, target), self.solo.elements(username), unlocked=True)
            self._colours[key] = opening.colour
        return self._colours[key]

    def _runs(self, username: str) -> list[GameState]:
        """This account's prize runs that are still open (call with the lock held)."""
        return [g for g in self._games.values() if g.challenge is not None and key_of(g.creator) == key_of(username)]

    def prize_status(self, username: str) -> dict[str, Any]:
        """The home page's prize card: the window, the streak, whether the account is unlocked, and if so this window's target,
        how hard it is for them, whether they have won it and a run in progress."""
        offered = self.prizes.current()
        out = {"available": offered is not None, **self.prize_access(username), "streak": self.prizes.streak(username)}
        if offered is None:
            return out
        window, target = offered
        out.update(window=window, closes_in=self.prizes.seconds_left(window))
        if not out["unlocked"]:
            return out
        with self._lock:
            self._expire()
            running = next((g for g in self._runs(username) if g.challenge.window == window and not g.finished), None)
        out.update(target=self._element(target), colour=self._colour(username, window, target, out["almanac_size"]),
                   won=self.prizes.won(window, username), running=f"/g/{running.slug}" if running else None)
        return out

    def _prize_run(self, username: str, slug: str, window: str, target: str, colour: str) -> GameState:
        """A prize run: the player's Almanac without the target, with the prize's recipes switched on."""
        definition = self._definition(window, target)
        played = overlay(self.book, self.pool, definition)
        almanac = self.solo.elements(username)
        start = start_elements(played, definition, almanac)
        time_element = find_element(self.book, TIME)
        starters = [*self.book.starters, *([time_element] if time_element and time_element in start else [])]

        def found(name: str, ingredients: tuple[str, str], results: list[str]) -> list[str]:
            new = self.solo.award(name, [r for r in results if r in self.pool])   # prize elements first: they may be ingredients
            return new + self.solo.credit(name, ingredients, [r for r in results if r in self.book.elements], starters)

        def finish(name: str) -> int:
            self.prizes.win(window, name)
            self.solo.award(name, [target])
            return self.prizes.streak(name)["best"]

        challenge = Challenge(window, target, colour, window_end(window).timestamp(), finish, found)
        return GameState(played, pictures=self.pictures, visitors=self.visitors, profile=self._profile, name="Prize challenge",
                         slug=slug, creator=username, clock=self._clock, challenge=challenge,
                         known={*self.book.starters, *start})

    def start_prize(self, username: str) -> GameState:
        """The account's run at the prize offered now: the one in progress, or a new one from its Almanac."""
        offered = self.prizes.current()
        if offered is None:
            raise GameError(404, "there is no prize challenge right now")
        window, target = offered
        access = self.prize_access(username)
        if not access["unlocked"]:
            raise GameError(403, f"prize challenges open at {access['needed']} elements in your Almanac: you have {access['almanac_size']}")
        colour = self._colour(username, window, target, access["almanac_size"])
        with self._lock:
            self._expire()
            running = next((g for g in self._runs(username) if g.challenge.window == window and not g.finished), None)
            if running is not None:
                return running
            if colour is None:
                raise GameError(409, "this prize is out of reach for now: find more elements and come back")
            old = self._runs(username)
            for game in old:
                del self._games[game.slug]
            slug = next(s for s in (f"prize-{secrets.token_hex(4)}" for _ in range(100)) if s not in self._games)
            game = self._prize_run(username, slug, window, target, colour)
            self._games[slug] = game
        for game_over in old:  # tell any open page of an earlier run that it has ended
            game_over.close(username, False)
        return game

    def prize_history(self, username: str) -> dict[str, Any]:
        """Closed windows: the prize, whether the account won it, and a way to make it from the starting elements."""
        windows = self.prizes.history(username) if self.prize_access(username)["unlocked"] else []
        for entry in windows:
            target = entry["target"]
            if target not in self._routes:
                try:
                    played = overlay(self.book, self.pool, self._definition(entry["window"], target))
                    time_element = find_element(self.book, TIME)
                    start = {*self.book.starters, *([time_element] if time_element else [])}
                    self._routes[target] = self._route_json(played, route_to(played, start, (target,)) or [])
                except ChallengeError:
                    self._routes[target] = []
            entry.update(target=self._element(target), route=self._routes[target])
        return {"windows": windows}

    # ---- custom challenges ----------------------------------------------------------

    @staticmethod
    def _summary(challenge: ChallengeDefinition, label: Callable[[str], str]) -> str:
        goal = f"reach {challenge.goal_count} elements" if challenge.goal_count else "make " + ", ".join(label(t) for t in challenge.targets)
        def counted(number: int, word: str) -> str:
            return f"{number} {word}{'' if number == 1 else 's'}"

        limits = [counted(challenge.limits.combines, "combination") if challenge.limits.combines else "",
                  counted(max(1, round(challenge.limits.seconds / 60)), "minute") if challenge.limits.seconds else ""]
        return " · ".join([goal[0].upper() + goal[1:], *[text for text in limits if text]])

    def _custom_label(self, challenge: ChallengeDefinition) -> Callable[[str], str]:
        own = {e.id: e.label for e in challenge.custom_elements}
        return lambda eid: own.get(eid) or self._element(eid)["label"]

    def _require_challenges(self, username: str) -> None:
        access = self.prize_access(username)
        if not access["unlocked"]:
            raise GameError(403, f"challenges open at {access['needed']} elements in your Almanac: you have {access['almanac_size']}")

    def build_data(self, username: str) -> dict[str, Any]:
        """What the builder offers: only what the account has found, and the challenges it keeps."""
        access = self.prize_access(username)
        have = (self.solo.elements(username) | set(self.book.starters)) & set(self.book.elements)
        elements = sorted((self._element(e) for e in have), key=lambda e: e["label"].casefold()) if access["unlocked"] else []
        mine = [{"id": c.id, "url": f"/c/{c.id}", "created": made, "summary": self._summary(c, self._custom_label(c))}
                for c, made in self.custom.mine(username)]
        return {**access, "elements": elements, "starters": list(self.book.starters), "mine": mine, "max": MAX_STORED}

    def create_custom(self, username: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        self._require_challenges(username)
        challenge = self.custom.create(username, fields, self.solo.elements(username))
        self.profiles.bump(username, {"challenges_made": 1})
        return {"id": challenge.id, "url": f"/c/{challenge.id}", "summary": self._summary(challenge, self._custom_label(challenge))}

    def shared_custom(self, username: str, code: object) -> dict[str, Any]:
        if not self.custom.owns(username, code):
            raise GameError(404, "that is not one of your challenges")
        self.profiles.bump(username, {"challenges_shared": 1})
        return {}

    def delete_custom(self, username: str | None, code: object) -> dict[str, Any]:
        """Remove a challenge (`username` None: an administrator) and end any play of it under way."""
        self.custom.delete(username, code)
        with self._lock:
            running = [g for g in self._games.values() if g.puzzle is not None and g.puzzle.code == code]
            for game in running:
                del self._games[game.slug]
        for game in running:
            game.close("an administrator" if username is None else username, False)
        return {}

    def _opening(self, challenge: ChallengeDefinition, almanac: set[str], attempt: Attempt | None, unlocked: bool) -> Opening:
        """The access check for a built challenge. A definition never changes, so the answer is kept for each Almanac: the
        route search behind it takes a good part of a second on the whole recipe book."""
        if attempt is not None and not attempt.failed:
            return open_challenge(self.book, {}, challenge, almanac, attempt, unlocked)   # under way: nothing to search
        key = (challenge.id, hash(frozenset(almanac)), attempt is not None, unlocked)
        opening = self._openings.get(key)
        if opening is None:
            if len(self._openings) >= 2000:
                self._openings.clear()
            opening = self._openings[key] = open_challenge(self.book, {}, challenge, almanac, attempt, unlocked)
        return opening

    def custom_info(self, username: str, code: str) -> dict[str, Any]:
        """Where the account stands with a challenge: what its link's page shows."""
        challenge = self.custom.get(code)
        access = self.prize_access(username)
        attempt = self.custom.attempt(code, username)
        almanac = self.solo.elements(username) | set(self.book.starters)
        try:
            opening = self._opening(challenge, almanac, attempt, access["unlocked"])
            book = self.custom.book_for(challenge)
        except ChallengeError:
            raise GameError(409, "this challenge uses an element the game no longer has") from None
        won = attempt is not None and self.custom.won(code, username)
        locked = opening.reason == "locked"
        targets = [] if locked else [{"id": t, "label": book.elements[t].label, "emoji": book.elements[t].emoji} for t in challenge.targets]
        return {"id": code, "creator": challenge.creator, "yours": key_of(str(challenge.creator)) == key_of(username),
                "is_completable": opening.is_completable, "reason": opening.reason, "colour": opening.colour,
                "almanac_size": opening.almanac_size, "unlock_at": opening.unlock_at, "allow_retry": challenge.allow_retry,
                "playbook": challenge.enable_solo_playbook, "targets": targets, "goal_count": None if locked else challenge.goal_count,
                "limits": {"combines": challenge.limits.combines, "seconds": challenge.limits.seconds},
                "combines": attempt.combines if attempt else 0, "failed": bool(attempt and attempt.failed), "won": won}

    def _custom_run(self, username: str, slug: str, code: str) -> GameState:
        """A play of a challenge, carrying on from what is saved."""
        challenge = self.custom.get(code)
        attempt = self.custom.attempt(code, username)
        played = self.custom.book_for(challenge)
        start = start_elements(played, challenge, self.solo.elements(username) | set(self.book.starters))
        played = dataclasses.replace(played, starters=tuple(sorted(start)))

        def save(found: list[str], combines: int, started: float | None, failed: bool, won: bool) -> None:
            self.custom.save_play(code, username, found, combines, started, failed, won)

        puzzle = Puzzle(code, str(challenge.creator), challenge.targets, challenge.goal_count, challenge.limits.combines,
                        challenge.limits.seconds, attempt.combines if attempt else 0,
                        attempt.started_at.timestamp() if attempt and attempt.started_at else None,
                        self.custom.won(code, username) if attempt else False, save)
        return GameState(played, pictures=self.pictures, profile=self._profile, name="Challenge", slug=slug, creator=username,
                         clock=self._clock, puzzle=puzzle, known=attempt.found if attempt else ())

    def start_custom(self, username: str, code: str) -> GameState:
        info = self.custom_info(username, code)
        if info["won"]:
            raise GameError(409, "you have solved this challenge")
        if not info["is_completable"]:
            why = {"locked": f"challenges open at {info['unlock_at']} elements in your Almanac",
                   "no_retry": "you have had your try at this challenge"}.get(str(info["reason"]), "this challenge is out of reach for now")
            raise GameError(403, why)
        if info["failed"]:
            self.custom.forget_play(code, username)   # a retry starts afresh
        with self._lock:
            self._expire()
            mine = [g for g in self._games.values() if g.puzzle is not None and key_of(g.creator) == key_of(username)]
            running = next((g for g in mine if g.puzzle.code == code and not info["failed"]), None)
            if running is not None:
                return running
            for game in mine:   # one challenge at a time; its play is saved
                del self._games[game.slug]
            slug = next(s for s in (f"custom-{secrets.token_hex(4)}" for _ in range(100)) if s not in self._games)
            game = self._custom_run(username, slug, code)
            self._games[slug] = game
        for old in mine:
            old.close(username, False)
        return game

    def find_saved(self, username: str) -> list[dict[str, Any]]:
        """Saved games this account played in that are not running right now."""
        with self._lock:
            self._expire()
            return [m for m in self.saves.for_player(username) if m["id"] not in self._games]

    def resume(self, slug: object, username: str) -> GameState:
        """Bring a saved game back for an account that played in it. This ignores the limit on running games."""
        if not isinstance(slug, str):
            raise GameError(400, "missing game id")
        with self._lock:
            self._expire()
            if slug in self._games:
                raise GameError(409, "that game is already running")
            data = self.saves.load(slug)
            if data is None:
                raise GameError(404, "there is no saved game like that (saves are kept for 3 days)")
            if not self.saves.has_player(data, username):
                raise GameError(403, "only players who were in that game can resume it")
            name = clean_game_name(data.get("name")) or slug
            creator = data.get("creator") if isinstance(data.get("creator"), str) else ""
            self._check_per_account(creator or username)
            # Saves from before games had a creator belong to whoever brings them back first.
            game = GameState(self.book, pictures=self.pictures, visitors=self.visitors, profile=self._profile, name=name, slug=slug, creator=creator or username, clock=self._clock,
                             almanac=self.almanac)
            game.restore(data)
            self._games[slug] = game
            return game

    def live_export(self) -> list[dict[str, Any]]:
        """Every running game with its workspace and players, to carry across a server restart."""
        with self._lock:
            self._expire()   # races are not carried across a restart: they end with it
            return [game.live_export() for game in self._games.values() if game.race is None]

    def live_restore(self, items: object) -> int:
        """Bring back games from live_export(); returns how many came back. Bad entries are skipped."""
        restored = 0
        if not isinstance(items, list):
            return 0
        with self._lock:
            for data in items:
                why = records.problem(records.LiveGame, data)
                if why is not None:
                    records.warn("running game", str(data.get("slug") if isinstance(data, dict) else "?"), why)
                    continue
                slug = data.get("slug")
                name = clean_game_name(data.get("name")) or str(slug)
                if not isinstance(slug, str) or not slugify(slug) == slug or slug in self._games:
                    continue
                creator = data.get("creator") if isinstance(data.get("creator"), str) else ""
                attempt = data.get("daily")
                if isinstance(attempt, dict):
                    day, tier, target, reference = (attempt.get(k) for k in ("date", "tier", "target", "reference"))
                    if not isinstance(day, str) or tier not in TIERS or target not in self.book.elements or not creator:
                        continue
                    run = GameState(self.book, pictures=self.pictures, visitors=self.visitors, profile=self._profile, name=name,
                                    slug=slug, creator=creator, clock=self._clock,
                                    daily=self._daily_run(day, tier, target, reference if isinstance(reference, int) else None))
                    run.live_restore(data)
                    self._games[slug] = run
                    restored += 1
                    continue
                saved = data.get("challenge")
                if isinstance(saved, dict):
                    window, target = saved.get("window"), saved.get("target")
                    if not isinstance(window, str) or target not in self.pool or not creator:
                        continue   # an attempt at the earlier daily challenge, or a prize that has gone
                    try:
                        size = self.solo.almanac(creator)["size"]
                        run = self._prize_run(creator, slug, window, target, self._colour(creator, window, target, size) or "red")
                        run.live_restore(data)
                    except (GameError, ChallengeError, ValueError) as exc:
                        print(f"warning: could not bring back a prize run: {exc}", file=sys.stderr)
                        continue
                    self._games[slug] = run
                    restored += 1
                    continue
                saved_puzzle = data.get("puzzle")
                if isinstance(saved_puzzle, dict):
                    try:
                        run = self._custom_run(creator, slug, str(saved_puzzle.get("code")))
                        run.live_restore(data)
                    except (GameError, ChallengeError, ValueError) as exc:
                        print(f"warning: could not bring back a challenge: {exc}", file=sys.stderr)
                        continue
                    self._games[slug] = run
                    restored += 1
                    continue
                solo = self._solo_saver(creator) if data.get("solo") is True and creator else None
                game = GameState(self.book, pictures=self.pictures, visitors=self.visitors, profile=self._profile, name=name, slug=slug, creator=creator, clock=self._clock,
                                 solo=solo, almanac=self.almanac,
                                 hint_wallet=self.solo.wallet(creator) if solo is not None else None)
                game.live_restore(data)
                self._games[slug] = game
                restored += 1
        return restored

    def get(self, slug: str) -> GameState | None:
        with self._lock:
            self._expire()
            return self._games.get(slug)

    def list(self, username: str = "") -> list[dict[str, Any]]:
        """Every running game; with a username, each is marked `recent` if that account just left it.

        A prize run or a racer's world is listed only to its owner, marked `"private": true`, so that its own
        page can look it up. The home page leaves such entries out.
        """
        with self._lock:
            self._expire()
            self.lobby_seen = self._clock()
            return [{**game.summary(), "recent": bool(username) and game.recently_left(username),
                     **({"private": True} if game.private else {})}
                    for game in self._games.values()
                    if not game.private or (username and key_of(game.creator) == key_of(username))]

    # ---- races ----------------------------------------------------------------------

    def _race_target(self) -> str:
        """A random element of medium difficulty (computed once: the search takes about half a second)."""
        if self._race_targets is None:
            depth = depths(self.book)
            self._race_targets = target_pools(self.book, depth, reference_sizes(self.book, depth))["medium"]
        if not self._race_targets:
            raise GameError(500, "there is no element that could be a race target")
        return random.choice(self._race_targets)

    def _room(self, rid: object) -> RaceRoom:
        room = self._rooms.get(rid) if isinstance(rid, str) else None
        if room is None:
            raise GameError(404, "that race does not exist (it may have ended)")
        return room

    def _room_of(self, username: str) -> RaceRoom | None:
        """The race this account is in and that has not finished (call with the lock held)."""
        for room in self._rooms.values():
            if room.state != "finished" and room.has(username):
                return room
        return None

    def _race_json(self, room: RaceRoom, username: str) -> dict[str, Any]:
        status = room.status()
        status["target"] = self._element(room._target_id()) if room.goal == "target" else None
        status["you"] = room.has(username)
        status["game"] = f"/g/{room.slug_of(username)}" if status["you"] and room.slug_of(username) else None
        status["is_host"] = key_of(status["host"]) == key_of(username)
        return status

    def create_race(self, username: str, goal: object, count: int | None = None) -> dict[str, Any]:
        if goal not in GOALS:
            raise GameError(400, "the goal must be 'target' or 'count'")
        target = self._race_target() if goal == "target" else None
        with self._lock:
            self._expire()
            current = self._room_of(username)
            if current is not None:
                raise GameError(409, "you are already in a race: leave it first")
            if sum(1 for r in self._rooms.values() if r.state != "finished") >= MAX_RACES:
                raise GameError(409, f"{MAX_RACES} races are already open or running: join one, or wait")
            rid = next(r for r in (f"r{secrets.token_hex(3)}" for _ in range(100)) if r not in self._rooms)
            kwargs: dict[str, Any] = {"target": target, "clock": self._clock}
            if count is not None:
                kwargs["count"] = count
            room = RaceRoom(rid, username, str(goal), **kwargs)
            self._rooms[rid] = room
            return self._race_json(room, username)

    def list_races(self, username: str) -> dict[str, Any]:
        """Races waiting for racers, and the one this account is in."""
        with self._lock:
            self._expire()
            mine = self._room_of(username)
            lobbies = []
            for room in self._rooms.values():
                status = room.status()
                if status["state"] != "lobby":
                    continue
                lobbies.append({"id": room.id, "host": status["host"], "goal": room.goal,
                                "goal_count": room.goal_count, "racers": len(status["racers"]),
                                "max_racers": status["max_racers"],
                                "target": self._element(room._target_id()) if room.goal == "target" else None})
            return {"races": lobbies, "mine": mine.id if mine else None, "max_races": MAX_RACES}

    def race_status(self, rid: object, username: str) -> dict[str, Any]:
        with self._lock:
            self._expire()
            room = self._room(rid)
            room.touch(username)
            return self._race_json(room, username)

    def join_race(self, rid: object, username: str) -> dict[str, Any]:
        with self._lock:
            self._expire()
            room = self._room(rid)
            if not room.has(username):
                other = self._room_of(username)
                if other is not None:
                    raise GameError(409, "you are already in a race: leave it first")
                room.join(username)
            return self._race_json(room, username)

    def leave_race(self, rid: object, username: str) -> dict[str, Any]:
        with self._lock:
            self._expire()
            room = self._room(rid)
            games = [g for g in self._games.values() if g.race is not None and g.race.id == room.id
                     and key_of(g.creator) == key_of(username)]
            if room.leave(username):
                self._drop_room(room.id)
            else:
                for game in games:
                    self._games.pop(game.slug, None)
        for game in games:
            game.close(username, False)
        return {"left": True}

    def start_race(self, rid: object, username: str) -> dict[str, Any]:
        """The host starts the countdown; every racer gets a private world with only the starting elements."""
        with self._lock:
            self._expire()
            room = self._room(rid)
            names = room.start(username)
            for name in names:
                slug = next(s for s in (f"race-{secrets.token_hex(4)}" for _ in range(100)) if s not in self._games)
                game = GameState(self.book, pictures=self.pictures, visitors=self.visitors, profile=self._profile, name=f"Race {room.id}", slug=slug, creator=name, clock=self._clock,
                                 race=room.hook(name))
                self._games[slug] = game
                room.attach(name, slug, len(game.discovered()))
            return self._race_json(room, username)

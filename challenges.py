"""Challenges: the one object that describes a prize or a custom challenge, and the check that says who may play it.

Challenge   the definition, the same for everybody
Attempt     one player's saved play
Opening     the answer when one player opens a challenge: load it, or show them where they stand

The access check is the same for the creator and for anyone with the link: from this player's starting elements, is there a
route to the goal within the combine limit? The starting elements are the player's own Almanac without the targets, or the
elements the challenge names. See DESIGN_challenges.md.

Two route searches are run and the shorter route is taken, together with the creator's own proof route when it works; none of
them promises the shortest route, so a very tight limit can be refused although a better player could meet it. A route found
assumes no wrong try, and a time limit cannot be checked.

Prize challenges are played through games.py; custom challenges are built and kept by custom.py and played through games.py.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime
from typing import Annotated, Collection, Iterable, Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field, model_validator

from hints import find_element
from pool import PoolEntry
from recipes import MAX_ID_LEN, Element, RecipeBook, depths, pair_key
from routes import best_route
from state import TIME, TIME_UNLOCK_AT

STARTERS = ("water", "fire", "earth", "air")
UNLOCK_AT = 100          # Almanac size (starting elements included) from which challenges open
CUSTOM = "custom:"
COLOURS = ("green", "yellow", "orange", "red")
STEP_BANDS = (2, 5, 8)   # most steps for green, yellow and orange; more is red

Route = list[tuple[str, str]]            # the combinations to make, in order
CustomId = Annotated[str, Field(pattern=r"^custom:.+$", max_length=MAX_ID_LEN)]
Positive = Annotated[int, Field(gt=0)]
Colour = Literal["green", "yellow", "orange", "red"]


class ChallengeError(ValueError):
    """A challenge that names something that does not exist, or may not be used."""


class _Shape(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class CustomElement(_Shape):
    id: CustomId
    label: Annotated[str, Field(min_length=1, max_length=MAX_ID_LEN)]
    emoji: Annotated[str, Field(max_length=8)] = ""

    @model_validator(mode="after")
    def plain_text(self) -> CustomElement:
        if self.label != self.label.strip() or not self.label.isprintable():
            raise ValueError("an invented element's name is ordinary text, without spaces around it")
        return self


class CustomRecipe(_Shape):
    a: str
    b: str
    result: CustomId             # added beside whatever the pair really makes


class Limits(_Shape):
    seconds: Positive | None = None
    combines: Positive | None = None


class Challenge(_Shape):
    id: str                                        # set by the server
    kind: Literal["prize", "custom"]               # set by the server
    creator: str | None = None                     # set by the server

    targets: Annotated[tuple[str, ...], Field(max_length=3)] = ()
    goal_count: Positive | None = None             # instead of targets: reach this many elements

    enable_solo_playbook: bool = False             # the player brings their own Almanac ...
    starting_elements: Annotated[tuple[str, ...], Field(min_length=1)] = STARTERS    # ... or starts with these

    custom_elements: Annotated[tuple[CustomElement, ...], Field(max_length=10)] = ()
    custom_recipes: Annotated[tuple[CustomRecipe, ...], Field(max_length=10)] = ()
    limits: Limits = Limits()
    proof_route: Annotated[tuple[tuple[str, str], ...], Field(max_length=200)] = ()  # the creator's own way to the goal
    allow_retry: bool = True                       # custom: the maker's choice

    opens_at: datetime | None = None               # prizes
    closes_at: datetime | None = None

    @property
    def writes_to_almanac(self) -> bool:
        """Only prizes do; derived, so no request can switch it on."""
        return self.kind == "prize"

    @model_validator(mode="after")
    def consistent(self) -> Challenge:
        if bool(self.targets) == (self.goal_count is not None):
            raise ValueError("give either targets or goal_count")
        for name, ids in (("targets", self.targets), ("starting_elements", self.starting_elements),
                          ("custom element ids", tuple(e.id for e in self.custom_elements))):
            if len(set(ids)) != len(ids):
                raise ValueError(f"{name} repeats an element")
        if self.enable_solo_playbook:
            if self.starting_elements != STARTERS:
                raise ValueError("choose the solo playbook or starting elements, not both")
            if self.goal_count is not None:
                raise ValueError("a count goal needs chosen starting elements")
        elif set(self.targets) & set(self.starting_elements):
            raise ValueError("a target cannot be a starting element")
        if self.enable_solo_playbook and set(self.targets) & set(STARTERS):
            raise ValueError("a target cannot be a starting element")
        if self.kind == "custom":
            if not self.creator:
                raise ValueError("a custom challenge needs a creator")
            if self.goal_count is not None and self.goal_count <= len(self.starting_elements):
                raise ValueError("ask for more elements than the players start with")
            made = {r.result for r in self.custom_recipes}
            for custom in self.custom_elements:
                if custom.id in self.targets and custom.id not in made:
                    raise ValueError(f"{custom.label} needs a combination that makes it")
        else:
            self._check_prize()
        return self

    def _check_prize(self) -> None:
        plain = not (self.creator or self.custom_elements or self.custom_recipes or self.proof_route) \
            and self.limits == Limits() and self.allow_retry
        if not plain or len(self.targets) != 1 or not self.enable_solo_playbook:
            raise ValueError("a prize is one target, played with the solo playbook, without custom rules")
        if self.opens_at is None or self.closes_at is None or self.closes_at <= self.opens_at:
            raise ValueError("a prize needs the window it is offered in")


class Attempt(_Shape):
    found: tuple[str, ...] = ()
    combines: Annotated[int, Field(ge=0)] = 0
    started_at: datetime | None = None
    failed: bool = False                    # ran out of time or combines


class Opening(_Shape):
    is_completable: bool                    # True: load the challenge. False: show the player where they stand
    almanac_size: int
    reason: Literal["locked", "out_of_reach", "no_retry"] | None = None
    colour: Colour | None = None            # how hard it is for this player; the number of steps is never given
    unlock_at: int | None = None            # when locked
    attempt: Attempt | None = None          # saved play to show or resume


# ---- the recipes a challenge is played with --------------------------------------------------------------------------------

def overlay(book: RecipeBook, pool: Mapping[str, PoolEntry], challenge: Challenge) -> RecipeBook:
    """The book as this challenge plays it: its custom recipes added, or a prize's recipes switched on. The book is unchanged."""
    elements = dict(book.elements)
    for custom in challenge.custom_elements:
        elements[custom.id] = Element(custom.id, custom.label, custom.emoji)
    added: list[tuple[str, str, str]] = []

    if challenge.kind == "prize":
        wanted, done = list(challenge.targets), set()
        if wanted[0] not in pool:
            raise ChallengeError(f"{wanted[0]} is not a prize")
        while wanted:      # a prize needs its own recipes and those of any pool element it is made from
            name = wanted.pop()
            if name in done:
                continue
            done.add(name)
            entry = pool[name]
            elements[name] = Element(name, entry.label, entry.emoji)
            for a, b in entry.made_by:
                added.append((a, b, name))
                wanted += [i for i in (a, b) if i in pool]
    for recipe in challenge.custom_recipes:
        if recipe.result not in elements:
            raise ChallengeError(f"{recipe.result} is made by a recipe but not declared")
        added.append((recipe.a, recipe.b, recipe.result))

    lookup = dict(book.lookup)
    for a, b, result in added:
        for name in (a, b):
            if name not in elements:
                raise ChallengeError(f"there is no element called {name}")
        key = pair_key(a, b)
        lookup[key] = tuple(dict.fromkeys((*lookup.get(key, ()), result)))
    named = (*challenge.targets, *(() if challenge.enable_solo_playbook else challenge.starting_elements))
    for name in named:
        if name not in elements:
            raise ChallengeError(f"there is no element called {name}")
    return RecipeBook(book.starters, elements, lookup)


def creator_problems(challenge: Challenge, almanac: Collection[str]) -> list[str]:
    """What a creator uses without having found it (the builder offers only their Almanac, so it spoils nothing)."""
    used = {*challenge.targets, *(i for r in challenge.custom_recipes for i in (r.a, r.b)),
            *(() if challenge.enable_solo_playbook else challenge.starting_elements)}
    return [f"{name} is not in your Almanac" for name in sorted(used - set(almanac)) if not name.startswith(CUSTOM)]


# ---- routes ---------------------------------------------------------------------------------------------------------------

def _in_order(book: RecipeBook, start: set[str], pairs: Iterable[tuple[str, str]]) -> Route:
    have, left, route = set(start), set(pairs), []
    while left:
        pair = next(p for p in sorted(left) if p[0] in have and p[1] in have)
        left.remove(pair)
        route.append(pair)
        have.update(book.lookup[pair])
    return route


def _shallow_search(book: RecipeBook, start: set[str], targets: tuple[str, ...]) -> Route | None:
    """The shallow search (routes.best_route), one target after another."""
    have, route = set(start), []
    for target in targets:
        if target in have:
            continue
        here = dataclasses.replace(book, starters=tuple(sorted(have)))
        depth = depths(here)
        if target not in depth:
            return None
        for a, b, results in best_route(here, depth, target)[1]:
            route.append(pair_key(a, b))
            have.update(results)
    return route


def _fewest_search(book: RecipeBook, start: set[str], targets: tuple[str, ...]) -> Route | None:
    """Build for every element the smallest set of combinations that leads to it. Finds long thin chains the first search skips."""
    needs: dict[str, frozenset[tuple[str, str]]] = {name: frozenset() for name in start}
    changed = True
    while changed:
        changed = False
        for (a, b), results in book.lookup.items():
            if a in needs and b in needs:
                candidate = needs[a] | needs[b] | {(a, b)}
                for result in results:
                    if result not in needs or len(candidate) < len(needs[result]):
                        needs[result] = candidate
                        changed = True
    if any(target not in needs for target in targets):
        return None
    return _in_order(book, start, frozenset().union(*(needs[t] for t in targets)))


def _replay(book: RecipeBook, start: set[str], targets: tuple[str, ...], proof: Iterable[tuple[str, str]]) -> Route | None:
    """The creator's route as this player would make it, leaving out what they already have; None if it does not work."""
    have, route = set(start), []
    for a, b in proof:
        results = book.combine(a, b)
        if a not in have or b not in have or not results:
            return None
        if not have.issuperset(results):
            route.append((a, b))
            have.update(results)
    return route if have.issuperset(targets) else None


def route_to(book: RecipeBook, start: Collection[str], targets: tuple[str, ...],
             proof: Iterable[tuple[str, str]] = ()) -> Route | None:
    """The shortest route found from `start` to every target, or None."""
    have = set(start)
    proof = tuple(proof)
    found = [_shallow_search(book, have, targets), _fewest_search(book, have, targets),
             _replay(book, have, targets, proof) if proof else None]
    return min((route for route in found if route is not None), key=len, default=None)


def route_to_count(book: RecipeBook, start: Collection[str], count: int) -> Route | None:
    """A route to having `count` elements, taking each time the combination that adds the most; None if there are not that many."""
    have, route = set(start), []
    while len(have) < count:
        pair, gain = None, 0
        for (a, b), results in book.lookup.items():
            if a in have and b in have:
                new = sum(result not in have for result in results)
                if new > gain:
                    pair, gain = (a, b), new
        if pair is None:
            return None
        route.append(pair)
        have.update(book.lookup[pair])
    return route


# ---- the access check -------------------------------------------------------------------------------------------------------

def start_elements(book: RecipeBook, challenge: Challenge, almanac: Collection[str]) -> set[str]:
    if not challenge.enable_solo_playbook:
        return set(challenge.starting_elements)
    have = {name for name in almanac if name in book.elements}   # an Almanac may remember elements the book has dropped
    time = find_element(book, TIME)
    if time and len(set(almanac)) >= TIME_UNLOCK_AT:
        have.add(time)                                           # handed out free at this size
    return have - set(challenge.targets)                         # a target already owned has to be made again


def difficulty(steps: int, prize: PoolEntry | None = None) -> Colour:
    """The colour for a route of `steps`; a prize with only one recipe, or a very vague one, is one colour harder."""
    level = sum(steps > most for most in STEP_BANDS)
    if prize is not None and (len(prize.made_by) == 1 or prize.vagueness == 3):
        level += 1
    return COLOURS[min(level, len(COLOURS) - 1)]  # type: ignore[return-value]


def open_challenge(book: RecipeBook, pool: Mapping[str, PoolEntry], challenge: Challenge, almanac: Collection[str],
                   attempt: Attempt | None = None, unlocked: bool = False) -> Opening:
    # `unlocked`: the account may play challenges whatever its size (it played them before there was a lock)
    """What happens when a player with this Almanac opens the challenge. A started attempt is never withdrawn."""
    size = len(set(almanac))
    if attempt is not None and not attempt.failed:
        return Opening(is_completable=True, almanac_size=size, attempt=attempt)
    if attempt is not None and not challenge.allow_retry:
        return Opening(is_completable=False, almanac_size=size, reason="no_retry", attempt=attempt)
    if size < UNLOCK_AT and not unlocked:
        return Opening(is_completable=False, almanac_size=size, reason="locked", unlock_at=UNLOCK_AT)

    played = overlay(book, pool, challenge)
    start = start_elements(played, challenge, almanac)
    if challenge.goal_count is not None:
        route = route_to_count(played, start, challenge.goal_count)
    else:
        route = route_to(played, start, challenge.targets, challenge.proof_route)
    limit = challenge.limits.combines
    if route is None or (limit is not None and len(route) > limit):
        return Opening(is_completable=False, almanac_size=size, reason="out_of_reach")
    prize = pool[challenge.targets[0]] if challenge.kind == "prize" else None
    return Opening(is_completable=True, almanac_size=size, colour=difficulty(len(route), prize))

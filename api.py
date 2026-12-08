"""What goes over the wire, as strictly shaped objects (Pydantic).

Requests are checked as they arrive (check_request, called where server.py reads a body):

  - a value of the wrong type is refused with 400 and a sentence a page can show the player ("error"), plus the field names for
    whoever is debugging ("problems"). Values are never repeated back;
  - extra fields are ignored, so an older page or a bot that sends one keeps working;
  - a missing value is let through, because the code that handles the request already answers each case in its own words.

Replies and live events are described by the models further down. The server does not check what it sends (pointer events go out
many times a second); test_api.py checks real ones against these models, and refuses a field that is not described here.

    python api.py          rewrite API_MODELS.md, the field-by-field reference made from these models
"""
from __future__ import annotations

import re
import sys
import types
from pathlib import Path
from typing import Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict, ValidationError

from state import GameError

REFERENCE = Path(__file__).with_name("API_MODELS.md")


# ---- requests -------------------------------------------------------------------------------------------------------------

class Request(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore", hide_input_in_errors=True)


class Empty(Request):
    """No fields."""


class Register(Request):
    username: str | None = None
    password: str | None = None
    email: str | None = None
    invite: str | None = None
    captcha: str | None = None


class Login(Request):
    username: str | None = None
    password: str | None = None


class VerifyEmail(Request):
    token: str | None = None


class ResendVerification(Request):
    email: str | None = None
    captcha: str | None = None


class ChangePassword(Request):
    current: str | None = None
    new: str | None = None


class DeleteAccount(Request):
    password: str | None = None


class CreateGame(Request):
    name: str | None = None


class ById(Request):
    id: str | None = None


class StartDaily(Request):
    tier: str | None = None
    fresh: bool | None = None


class RevealDaily(Request):
    tier: str | None = None


class CreateRace(Request):
    goal: str | None = None


class BuildChallenge(Request):
    """A challenge as the builder sends it; custom.py checks that it makes sense and can be solved."""
    targets: list[str] | None = None
    goal_count: int | None = None
    enable_solo_playbook: bool | None = None
    starting_elements: list[str] | None = None
    custom_elements: list[dict[str, Any]] | None = None
    custom_recipes: list[dict[str, Any]] | None = None
    limits: dict[str, Any] | None = None
    proof_route: list[list[str]] | None = None
    allow_retry: bool | None = None


class ReportChallenge(Request):
    reason: str | None = None
    note: str | None = None


class InGame(Request):
    """Every request from inside a game names its player. The token is checked by the game itself, which answers 403."""
    player: Any = None
    sent: float | None = None     # the server time the page saw when it sent this; an action over 10 s old is refused (409)


class EndGame(InGame):
    save: bool | None = None


class ReportPlayer(InGame):
    target: str | None = None
    reason: str | None = None
    note: str | None = None


class Combine(InGame):
    b: str | None = None          # the tile combined onto
    a: str | None = None          # the held tile, or ...
    element: str | None = None    # ... an element from the list
    x: float | None = None
    y: float | None = None


class Cursor(InGame):
    x: float | None = None
    y: float | None = None


class AddTile(InGame):
    element: str | None = None
    x: float | None = None
    y: float | None = None


class OnTile(InGame):
    tile: str | None = None


class MoveTile(OnTile):
    x: float | None = None
    y: float | None = None
    cx: float | None = None
    cy: float | None = None


class DropTile(OnTile):
    x: float | None = None
    y: float | None = None


class Emote(InGame):
    emote: str | None = None


class Genie(InGame):
    element: str | None = None


class Hint(InGame):
    kind: str | None = None
    target: str | None = None


class CreateInvites(Request):
    count: int | None = None
    note: str | None = None


class BotsHost(Request):
    on: bool | None = None


class AddBot(ById):
    level: int | None = None


class RemoveBot(ById):
    name: str | None = None


class OnAccount(Request):
    username: str | None = None


class SetPatch(Request):
    name: str | None = None
    state: str | None = None


class Review(ById):
    action: str | None = None
    reply: str | None = None


class PreviewIcon(ById):
    on: bool | None = None


class OnIcon(Request):
    element: str | None = None


class SaveIcon(OnIcon):
    doc: dict[str, Any] | None = None
    png: str | None = None


class ProposeIcon(OnIcon):
    note: str | None = None


class DraftPair(Request):
    a: str | None = None
    b: str | None = None


class DraftRecipe(DraftPair):
    name: str | None = None


class Promote(ById):
    note: str | None = None


REQUESTS: dict[str, type[Request]] = {
    "/register": Register, "/login": Login, "/logout": Empty, "/verify-email": VerifyEmail,
    "/resend-verification": ResendVerification,
    "/account/change-password": ChangePassword, "/account/delete": DeleteAccount,
    "/games": CreateGame, "/games/resume": ById, "/solo/start": Empty,
    "/daily/start": StartDaily, "/daily/reveal": RevealDaily, "/prize/start": Empty, "/races": CreateRace,
    "/build/create": BuildChallenge, "/build/delete": ById, "/build/shared": ById,
    "/c/<id>/play": Empty, "/c/<id>/report": ReportChallenge, "/ops/challenges/delete": ById,
    "/races/<id>/join": Empty, "/races/<id>/leave": Empty, "/races/<id>/start": Empty,
    "/g/<id>/join": Empty, "/g/<id>/ticket": InGame, "/g/<id>/report": ReportPlayer, "/g/<id>/end": EndGame,
    "/g/<id>/combine": Combine, "/g/<id>/cursor": Cursor, "/g/<id>/emote": Emote, "/g/<id>/genie": Genie, "/g/<id>/hint": Hint,
    "/g/<id>/journal": InGame, "/g/<id>/tile/add": AddTile, "/g/<id>/tile/grab": OnTile, "/g/<id>/tile/move": MoveTile,
    "/g/<id>/tile/drop": DropTile, "/g/<id>/tile/remove": OnTile, "/g/<id>/tiles/clear": InGame,
    "/ops/invites/create": CreateInvites, "/ops/invites/revoke": ById, "/ops/reports/dismiss": ById,
    "/ops/bots/host": BotsHost, "/ops/bots/add": AddBot, "/ops/bots/remove": RemoveBot,
    "/ops/games/visit": ById, "/ops/games/end": ById, "/ops/accounts/<action>": OnAccount,
    "/patches/set": SetPatch,
    "/icons/undo": ById, "/icons/handle": Review, "/icons/preview": PreviewIcon, "/icons/save": SaveIcon,
    "/icons/propose": ProposeIcon, "/icons/delete": OnIcon,
    "/create/combine": DraftPair, "/create/recipe": DraftRecipe, "/create/delete": ById, "/create/promote": Promote,
    "/admin/handle": Review, "/admin/reopen": ById,
}

_PATTERNS = ((re.compile(r"^/g/[a-z0-9-]+(?=/)"), "/g/<id>"), (re.compile(r"^/races/[a-z0-9-]+(?=/)"), "/races/<id>"),
             (re.compile(r"^/c/[A-Za-z0-9_-]+(?=/)"), "/c/<id>"),
             (re.compile(r"^/ops/accounts/[a-z-]+$"), "/ops/accounts/<action>"))

# what the player is told when a value arrives as the wrong type, by field
_TRY_AGAIN = "please try again, and reload the page if it keeps happening"
_MOVE = f"that move did not come through properly: {_TRY_AGAIN}"
_FORM = "please type {} as ordinary text"
MESSAGES = {
    "username": _FORM.format("your username"),
    "password": _FORM.format("your password"), "current": _FORM.format("your current password"),
    "new": _FORM.format("your new password"),
    "email": _FORM.format("your email address"),
    "invite": _FORM.format("your invite code"),
    "name": _FORM.format("the name"),
    "note": _FORM.format("your note"), "reply": _FORM.format("your reply"),
    "x": _MOVE, "y": _MOVE, "sent": _MOVE, "cx": _MOVE, "cy": _MOVE, "tile": _MOVE, "a": _MOVE, "b": _MOVE,
    "element": f"that element did not come through properly: {_TRY_AGAIN}",
    "save": "please say whether to save the game",
    "goal_count": "please give the number of elements as a whole number",
    "captcha": "the \"are you human\" check did not come through: reload the page and try again",
}
FALLBACK = f"something in that request did not come through properly: {_TRY_AGAIN}"
_EXPECTED = {"string_type": "must be text", "float_type": "must be a number", "int_type": "must be a whole number",
             "bool_type": "must be true or false", "dict_type": "must be an object", "list_type": "must be a list", "finite_number": "must be a number"}


def request_model(path: str) -> type[Request] | None:
    """The model for a POST to `path` (None for a path that takes no requests)."""
    for pattern, replacement in _PATTERNS:
        path = pattern.sub(replacement, path)
    return REQUESTS.get(path)


def check_request(path: str, body: dict[str, Any]) -> None:
    """Refuse (400) a body with a value of the wrong type. Paths without a model are left to the router, which answers 404."""
    model = request_model(path)
    if model is None:
        return
    try:
        model.model_validate(body)
    except ValidationError as exc:
        problems = [{"field": str(e["loc"][0]), "problem": _EXPECTED.get(e["type"], "has the wrong form")}
                    for e in exc.errors(include_input=False, include_url=False)]
        raise GameError(400, MESSAGES.get(problems[0]["field"], FALLBACK), problems) from None


# ---- what the server sends ------------------------------------------------------------------------------------------------

class Sent(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Element(Sent):
    id: str
    label: str
    emoji: str
    credit: str | None = None      # who proposed it
    pic: str | None = None         # the address of its picture
    by: str | None = None          # who found it (None: nobody, as for the starting elements)
    rarity: Literal["common", "uncommon", "rare", "epic"] | None = None


class Tile(Sent):
    id: str
    element: str
    x: float
    y: float
    held_by: str | None


class Seat(Sent):
    pid: str
    name: str
    color: str
    level: int | None = None       # the person's Almanac level (shared games)


class GenieStatus(Sent):
    available: bool
    element: str | None = None
    unlocked: bool | None = None
    left: int | None = None
    total: int | None = None
    next_in: int | None = None


class ChallengeInfo(Sent):
    window: str
    target: Element
    colour: Literal["green", "yellow", "orange", "red"]
    closes_in: int                 # seconds until the window ends
    done: bool


class DailyInfo(Sent):
    date: str
    tier: Literal["easy", "medium", "hard"]
    target: Element
    reference: int | None          # elements a good route unlocks
    starters: int
    done: int | None               # the score, once the target has been made


class PuzzleInfo(Sent):
    code: str                      # the challenge's link is /c/<code>
    creator: str
    targets: list[Element]         # empty when the goal is a number of elements
    goal_count: int | None
    combines: int                  # tries made so far, misses included
    max_combines: int | None
    seconds_left: int | None       # None: no time limit; the clock starts with the first try
    started: bool
    won: bool
    failed: bool                   # out of tries or time


class RaceInfo(Sent):
    id: str
    goal: str
    goal_count: int
    target: Element | None


class GameInfo(Sent):
    id: str
    name: str
    creator: str
    solo: bool
    hints_left: int | None


class Award(Sent):
    id: str
    icon: str
    title: str
    player: str
    detail: str


class UsedBy(Sent):
    name: str
    element: Element


# ---- live events ----

class Snapshot(Sent):
    challenge: ChallengeInfo | None
    daily: DailyInfo | None
    puzzle: PuzzleInfo | None
    race: RaceInfo | None
    you: str
    now: int                       # the server's time in milliseconds
    game: GameInfo
    genie: GenieStatus
    total: int
    elements: list[Element]
    players: list[Seat]
    tiles: list[Tile]


class Ping(Sent):
    now: int                       # the server's time in milliseconds


class Players(Sent):
    players: list[Seat]


class CursorMoved(Sent):
    pid: str
    x: float | None
    y: float | None


class TileAdded(Sent):
    tile: Tile


class TileGrabbed(Sent):
    id: str
    pid: str


class TileMoved(Sent):
    id: str
    x: float
    y: float
    pid: str
    cx: float | None
    cy: float | None


class TileDropped(Sent):
    id: str
    x: float
    y: float
    pid: str


class TileRemoved(Sent):
    id: str


class TilesCleared(Sent):
    pid: str
    name: str


class Discovered(Element):
    pid: str | None
    found: int
    total: int
    unlocked: int | None = None    # the element was handed out free at this many discoveries


class Achievement(Sent):
    id: str
    icon: str
    title: str
    description: str


class ChallengeDone(Sent):
    target: Element
    streak: int                    # the account's best run of days with a win


class DailyDone(Sent):
    score: int
    reference: int | None
    target: Element


class RaceWon(Sent):
    name: str


class GenieChanged(Sent):
    status: GenieStatus
    used_by: UsedBy | None


class Visitor(Sent):
    name: str
    elements: list[Element]
    found: int
    total: int
    before: int


class AlmanacGained(Sent):
    elements: list[Element]        # new in your Almanac; sent to you alone
    level: int


class Emoted(Sent):
    pid: str
    name: str
    emote: str


class Ended(Sent):
    by: str
    saved: bool
    awards: list[Award]


EVENTS: dict[str, type[Sent]] = {
    "snapshot": Snapshot, "ping": Ping, "players": Players, "cursor": CursorMoved, "tile_added": TileAdded, "tile_grabbed": TileGrabbed,
    "tile_moved": TileMoved, "tile_dropped": TileDropped, "tile_removed": TileRemoved, "tiles_cleared": TilesCleared,
    "discovered": Discovered, "achievement": Achievement, "challenge_done": ChallengeDone, "daily_done": DailyDone, "race_won": RaceWon,
    "puzzle": PuzzleInfo, "genie": GenieChanged, "visitor": Visitor, "emote": Emoted, "ended": Ended, "almanac": AlmanacGained,
}


# ---- replies (playing a game) ----

class Nothing(Sent):
    """An empty object."""


class Problem(Sent):
    field: str
    problem: str


class Refusal(Sent):
    error: str                              # a sentence for the player
    problems: list[Problem] | None = None   # which fields were of the wrong type


class Joined(Sent):
    token: str
    pid: str
    name: str


class Ticket(Sent):
    ticket: str


class Started(Sent):
    id: str
    url: str


class Created(Started):
    name: str


class Combined(Sent):
    a: str
    b: str
    results: list[Element]
    new: list[str]
    tiles: list[Tile]
    removed: list[str]


class Cleared(Sent):
    cleared: int


class Wished(Sent):
    element: str
    results: list[Element]
    new: list[str]
    tiles: list[Tile]
    genie: GenieStatus


class RecipeElement(Element):
    known: bool


class HintAnswer(Sent):
    kind: Literal["can_make", "try", "find"]
    result: Element | None = None
    pair: list[Element] | None = None
    target: Element | None = None
    have: bool | None = None
    starter: bool | None = None
    recipe: list[RecipeElement] | None = None
    hints_left: int | None = None


class JournalEntry(Element):
    starter: bool
    category: str
    note: str
    made_from: list[list[str]]
    used_in: list[list[str]]


class CategoryCount(Sent):
    name: str
    found: int
    total: int


class Progress(Sent):
    found: int
    total: int
    locked: int
    categories: list[CategoryCount]


class Journal(Sent):
    elements: list[JournalEntry]
    progress: Progress


class GameSummary(Sent):
    id: str
    name: str
    players: int
    max_players: int
    found: int
    total: int
    genie: GenieStatus
    recent: bool
    private: bool | None = None


class Unlock(Sent):
    unlocked: bool
    earned: int
    needed: int
    reason: str


class GameList(Sent):
    games: list[GameSummary]
    max_games: int
    multiplayer: Unlock


class Saved(Sent):
    saved: bool


REPLIES: dict[str, type[Sent]] = {
    "any refusal": Refusal,
    "GET /games": GameList, "POST /games": Created, "POST /games/resume": Created,
    "POST /solo/start": Started, "POST /prize/start": Started, "POST /daily/start": Started,
    "POST /g/<id>/join": Joined, "POST /g/<id>/ticket": Ticket, "POST /g/<id>/end": Saved,
    "POST /g/<id>/combine": Combined, "POST /g/<id>/tile/add": Tile, "POST /g/<id>/tile/grab": Nothing,
    "POST /g/<id>/tile/move": Nothing, "POST /g/<id>/tile/drop": Nothing, "POST /g/<id>/tile/remove": Nothing,
    "POST /g/<id>/tiles/clear": Cleared, "POST /g/<id>/cursor": Nothing, "POST /g/<id>/emote": Nothing,
    "POST /g/<id>/genie": Wished, "POST /g/<id>/hint": HintAnswer, "POST /g/<id>/journal": Journal,
}


# ---- the reference file ---------------------------------------------------------------------------------------------------

def _type_name(annotation: Any) -> str:
    origin, args = get_origin(annotation), get_args(annotation)
    if origin in (Union, types.UnionType):
        return " or ".join(_type_name(a) for a in args)
    if origin is Literal:
        return " / ".join(f'"{a}"' for a in args)
    if origin is list:
        return f"list of {_type_name(args[0])}"
    if origin is dict:
        return "object"
    names = {str: "text", int: "whole number", float: "number", bool: "true/false", type(None): "null", Any: "anything"}
    if annotation in names:
        return names[annotation]
    return getattr(annotation, "__name__", str(annotation))


def _fields(model: type[BaseModel]) -> str:
    if not model.model_fields:
        return "(none)"
    return ", ".join(f"`{name}` {_type_name(f.annotation)}" for name, f in model.model_fields.items())


def _shared(models: list[type[BaseModel]]) -> list[type[BaseModel]]:
    """The models used inside others that have no row of their own, in order of first use."""
    found: list[type[BaseModel]] = []

    def visit(annotation: Any) -> None:
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            if annotation not in found:
                found.append(annotation)
                for f in annotation.model_fields.values():
                    visit(f.annotation)
        for arg in get_args(annotation):
            visit(arg)

    for model in models:
        for f in model.model_fields.values():
            visit(f.annotation)
    return found


def reference() -> str:
    """API_MODELS.md, made from the models above."""
    def table(title: str, first: str, rows: dict[str, Any]) -> list[str]:
        return [f"## {title}", "", f"| {first} | Fields |", "|---|---|",
                *[f"| `{name}` | {_fields(model)} |" for name, model in rows.items()], ""]

    sent = [*EVENTS.values(), *REPLIES.values()]
    shared = {m.__name__: m for m in _shared(sent) if m not in sent or m is Tile}
    lines = ["# API field reference", "",
             "Made from the models in `api.py` by `python api.py`; do not edit it by hand. What each request does and which",
             "status codes it answers is in [API.md](API.md).", "",
             "Request fields may be left out or be null (the request's own rules then apply). A wrong type is refused with `400`;",
             "extra fields are ignored. Requests from inside a game carry `player`, the token from `join`.", ""]
    lines += table("Requests (POST)", "Path", REQUESTS)
    lines += table("Live events", "Event", EVENTS)
    lines += table("Replies", "Request", REPLIES)
    lines += table("Objects inside them", "Object", shared)
    lines += ["Replies of the account, daily challenge, prize challenge, built challenge, race, drafts, icon and operations requests have no model yet.", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    REFERENCE.write_text(reference(), encoding="utf-8", newline="\n")
    print(f"wrote {REFERENCE.name}")
    sys.exit(0)

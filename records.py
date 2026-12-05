"""The records the server writes about players and games, as strictly shaped objects (Pydantic).

The rules differ from the files a person writes (models.Authored):

  - types are strict (the text "12" is not the number 12), but a field nobody knows is KEPT, so older code never erases what
    newer code wrote (ops/deploy.py can roll back);
  - records are checked one by one. A damaged one is set aside: only its owner is refused, it is never rewritten, and it is
    still removed when its account is deleted;
  - the stores keep working with the plain dictionaries, which are checked when they are read and again before they are written,
    so the files keep exactly the shape they had.

Error messages name fields and never repeat values, so password hashes and email addresses do not reach the logs.
"""
from __future__ import annotations

import logging
from typing import Annotated, Any, Iterable

from pydantic import BaseModel, ConfigDict, Field, ValidationError

log = logging.getLogger("alchemy.records")

Name = Annotated[str, Field(min_length=1)]
Count = Annotated[int, Field(ge=0)]


class Stored(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True, hide_input_in_errors=True)


# ---- accounts.json -------------------------------------------------------------------------------------------------------

class PendingVerification(Stored):
    hash: str
    expires: float


class Account(Stored):
    name: Name
    salt: Annotated[str, Field(pattern=r"^(?:[0-9a-fA-F]{2})+$")]
    hash: str
    iterations: Annotated[int, Field(ge=1)]
    created: float | None = None
    last_login: Any = None   # only housekeeping reads it, and treats anything unreadable as missing (never locks anyone out)
    email: str | None = None
    email_key: str | None = None
    verified: bool | None = None
    verify: PendingVerification | None = None
    admin: bool = False
    designer: bool = False
    bot: bool = False
    disabled: bool = False
    must_change: bool = False
    breached: bool = False
    breach_checked: float | None = None


# ---- solo.json (a player's Almanac) and profiles.json --------------------------------------------------------------------

class GenieState(Stored):
    unlocked_at: int | None = None
    used: Count = 0


class HintUse(Stored):
    total: Count = 0


class Game(Stored):
    """What a game has found: kept for a solo player, and in every saved game."""
    discovered: dict[str, str | None] = Field(default_factory=dict)   # element id -> who found it (None: nobody)
    genie: GenieState = Field(default_factory=GenieState)
    hints: HintUse = Field(default_factory=HintUse)
    feats: list[str] = Field(default_factory=list)


class Tent(Stored):
    """What an account has done at the Nerd Council (nerds.py): articles shown to the nerds, and triple combinations made."""
    submitted: dict[str, float] = Field(default_factory=dict)   # article element -> unix time it was shown
    made: dict[str, float] = Field(default_factory=dict)        # triple result -> unix time it was made at the table


class Almanac(Stored):
    complete: bool = False
    completed_at: float | None = None
    game: Game | None = None
    found: Count = 0
    total: Count = 0
    achievements: dict[str, float] = Field(default_factory=dict)   # achievement id -> unix time earned
    hints: Count | None = None                                     # hints left; None: the starting number
    hint_rewards: list[str] = Field(default_factory=list)          # daily-challenge rewards already paid
    prizes: dict[str, float] = Field(default_factory=dict)         # prize element -> unix time it was won
    level_paid: Count | None = None                                # the highest level that has paid its hint
    tent: Tent | None = None                                       # the Nerd Council: pages held and triples made (they count towards size)


class Profile(Stored):
    counters: dict[str, int] = Field(default_factory=dict)
    achievements: dict[str, float] = Field(default_factory=dict)


# ---- saved games and the restart snapshot --------------------------------------------------------------------------------

class SavedGame(Game):
    slug: Name
    saved_at: float
    name: str = ""
    creator: str = ""
    players: list[str] = Field(default_factory=list)


class LiveGame(Game):
    """A running game in the restart snapshot. What only matters while it runs (tiles, seats, awards) is checked as it is restored."""
    slug: Name
    name: str = ""
    creator: str = ""
    players: list[str] = Field(default_factory=list)


# ---- prizes.json ----------------------------------------------------------------------------------------------------------

class PrizePlayer(Stored):
    name: Name
    days: list[str] = Field(default_factory=list)          # days on which a prize was won (streaks)
    won: dict[str, float] = Field(default_factory=dict)    # window -> unix time its prize was won


# ---- challenges.json ------------------------------------------------------------------------------------------------------

class CustomChallenge(Stored):
    definition: dict[str, Any]                             # a challenges.Challenge, checked by that model
    creator: Name
    created: float = 0
    plays: dict[str, dict[str, Any]] = Field(default_factory=dict)   # account -> its saved play


# ---- drafts.json ----------------------------------------------------------------------------------------------------------

class DraftRecipe(Stored):
    id: Name
    a: Name
    b: Name
    result: Name
    status: Name
    note: str = ""
    proposal: str | None = None
    created: float | None = None


class DraftUser(Stored):
    name: Name
    elements: dict[str, str] = Field(default_factory=dict)
    recipes: list[DraftRecipe] = Field(default_factory=list)
    seq: Count = 0


class Proposal(Stored):
    id: Name
    user: Name
    a: Name
    b: Name
    result: Name
    status: Name
    created: float | None = None
    elements: dict[str, str] = Field(default_factory=dict)
    note: str = ""
    handled_by: str = ""
    handled_at: float | None = None
    reply: str = ""


# ---- reports.json and invites.json ---------------------------------------------------------------------------------------

class Report(Stored):
    id: Name
    user: Name
    reason: Name
    at: float
    count: Count = 0
    first: float | None = None
    note: str = ""
    game: str = ""


class Invite(Stored):
    note: str = ""
    created: float | None = None
    used_by: str | None = None
    used_at: float | None = None


# ---- checking ------------------------------------------------------------------------------------------------------------

_warned: set[tuple[str, str]] = set()


def problem(model: type[BaseModel], record: object) -> str | None:
    """Why `record` does not fit `model` (field names and reasons, never values), or None if it does."""
    try:
        model.model_validate(record)
    except ValidationError as exc:
        return "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'record'}: {e['msg']}"
                         for e in exc.errors(include_input=False, include_url=False)[:5])
    return None


def warn(kind: str, which: str, why: str) -> None:
    """Log a damaged record once per run."""
    if (kind, which) not in _warned:
        _warned.add((kind, which))
        log.warning("damaged %s record %r left untouched: %s", kind, which.replace("\r", " ").replace("\n", " "), why)


class Checked(dict):
    """The records that fit their model, by key. Those that do not are in `damaged`, to be written back exactly as they were."""

    def __init__(self, good: dict[str, Any] | None = None, damaged: dict[str, Any] | None = None) -> None:
        super().__init__(good or {})
        self.damaged: dict[str, Any] = damaged or {}

    def everything(self) -> dict[str, Any]:
        return {**self.damaged, **self}


class CheckedList(list):
    """As Checked, for records kept in a list."""

    def __init__(self, good: Iterable[Any] = (), damaged: Iterable[Any] = ()) -> None:
        super().__init__(good)
        self.damaged: list[Any] = list(damaged)


def split(model: type[BaseModel], records: dict[str, Any], kind: str) -> Checked:
    checked = Checked()
    for key, record in records.items():
        why = problem(model, record)
        if why is None:
            checked[key] = record
        else:
            warn(kind, key, why)
            checked.damaged[key] = record
    return checked


def split_list(model: type[BaseModel], records: Iterable[Any], kind: str) -> CheckedList:
    checked = CheckedList()
    for number, record in enumerate(records, 1):
        why = problem(model, record)
        if why is None:
            checked.append(record)
        else:
            warn(kind, str(record.get("id", number) if isinstance(record, dict) else number), why)
            checked.damaged.append(record)
    return checked

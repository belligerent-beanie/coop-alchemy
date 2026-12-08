"""The challenge pool: elements held back from the recipe book to be challenge prizes (challenge_pool.json).

The file holds recipes, so it is as private as recipes.json and is not in git. Format:

    {"about": "...", "notes": ["..."], "elements": [
        {"label": "brick", "category": "Things", "status": "added", "made_by": [["mud", "fire"]]}
    ]}

An element's id is its label. Each pair in "made_by" must be made of recipe-book or pool elements. Optional: "emoji",
"vagueness" (1 to 3, how hard the recipe is to guess), "difficulty", "was" and "note". An element may have no recipe yet.
Nothing in the running game reads the pool so far (see DESIGN_challenges.md).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, ValidationError

from models import Authored
from recipes import RecipeBook, id_problem, suggest

Pair = Annotated[list[str], Field(min_length=2, max_length=2)]


class PoolEntry(Authored):
    label: Annotated[str, Field(min_length=1)]
    category: str
    status: str
    made_by: list[Pair]
    emoji: str = ""
    vagueness: Annotated[int, Field(ge=1, le=3)] = 1
    difficulty: str | None = None
    was: str | None = None
    note: str | None = None


class PoolFile(Authored):
    elements: list[PoolEntry]
    about: str = ""
    notes: list[str] = Field(default_factory=list)


class PoolError(ValueError):
    """Raised when a pool file is unreadable or invalid."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("invalid challenge pool:\n  - " + "\n  - ".join(problems))


def _shape_problem(data: Any, error: Any) -> str:
    """One Pydantic error in words that name the entry."""
    loc = error["loc"]
    if len(loc) < 2 or loc[0] != "elements":
        return f"{'.'.join(str(part) for part in loc) or 'the file'}: {error['msg']}"
    entry = data["elements"][loc[1]]
    label = entry.get("label") if isinstance(entry, dict) else None
    who = f"pool element {label!r}" if isinstance(label, str) else f"pool element #{loc[1] + 1}"
    field = ".".join(str(part) for part in loc[2:])
    if error["type"] == "extra_forbidden":
        return f"{who}: unknown field {field!r}{suggest(field, PoolEntry.model_fields)}"
    return f"{who}: {field!r} {error['msg']}" if field else f"{who}: {error['msg']}"


def _inspect(data: Any, book: RecipeBook) -> tuple[list[str], list[PoolEntry]]:
    try:
        pool = PoolFile.model_validate(data)
    except ValidationError as exc:
        return [_shape_problem(data, error) for error in exc.errors()], []

    problems: list[str] = []
    in_book = {eid.lower() for eid in book.elements}
    seen: set[str] = set()
    for entry in pool.elements:
        who = f"pool element {entry.label!r}"
        reason = id_problem(entry.label)
        if reason:
            problems.append(f"{who}: the name {reason}")
        if entry.label.lower() in in_book:
            problems.append(f"{who}: is already in the recipe book")
        if entry.label.lower() in seen:
            problems.append(f"{who}: is listed twice")
        seen.add(entry.label.lower())
    known = set(book.elements) | {entry.label for entry in pool.elements}
    for entry in pool.elements:
        for name in dict.fromkeys(name for pair in entry.made_by for name in pair):
            if name not in known:
                problems.append(f"pool element {entry.label!r}: unknown ingredient {name!r}{suggest(name, known)}")
    return problems, pool.elements


def find_pool_problems(data: Any, book: RecipeBook) -> list[str]:
    """Every problem in the parsed JSON, checked against the recipe book (empty list = valid)."""
    return _inspect(data, book)[0]


def approved_path(path: str | Path) -> str:
    """The real path of a pool file, refused (PoolError) unless it is inside an approved folder: the game's own folder, the
    folder the server was started from, or ALCHEMY_DATA_DIR. Symbolic links and ".." are resolved first."""
    resolved = os.path.realpath(path)
    folders = [os.path.dirname(os.path.abspath(__file__)), os.getcwd(), os.environ.get("ALCHEMY_DATA_DIR")]
    for folder in folders:
        if folder and resolved.startswith(os.path.join(os.path.realpath(folder), "")):
            return resolved
    raise PoolError([f"{path} is outside the folders the pool may be read from: put it in the game's folder, "
                     "or set ALCHEMY_DATA_DIR to the folder that holds it"])


def load_pool(path: str | Path, book: RecipeBook) -> dict[str, PoolEntry]:
    """{element id: entry}, in file order; raises PoolError."""
    safe = approved_path(path)
    try:
        data = json.loads(Path(safe).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PoolError([f"cannot read {path}: {exc}"]) from exc
    problems, entries = _inspect(data, book)
    if problems:
        raise PoolError(problems)
    return {entry.label: entry for entry in entries}

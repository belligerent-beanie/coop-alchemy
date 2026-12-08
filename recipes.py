"""Recipe book: loading, validation and lookup.

File format (recipes.json):

    {
      "starters": ["water", ...],
      "elements": {"water": {"label": "Water", "emoji": "💧"}, ...},
      "recipes": [{"a": "water", "b": "fire", "result": "steam"}, ...]
    }

Element ids are free-form text (spaces, capitals and punctuation are fine) as
long as they are non-empty, have no leading/trailing whitespace or control
characters, and no two ids differ only by capitalisation.
`result` may also be a list of element ids, in which case the combination
yields several elements at once. `emoji` is optional.

A pair may be listed more than once (a + b and b + a are the same pair). Exact
repeats are dropped; if the repeats give different results, the pair yields all
of them, in file order. Such cleanups are reported in RecipeBook.notes instead
of being rejected.

Every entry is a strictly shaped object (ElementEntry, RecipeEntry; BookFile for the whole file): text is never converted from
another type, and a field nobody knows is refused, so a misspelt one cannot pass unnoticed.
"""
from __future__ import annotations

import difflib
import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Iterable

from pydantic import ConfigDict, Field, StringConstraints, ValidationError
from pydantic.dataclasses import dataclass as strict_dataclass

from models import Authored
from safepaths import approved

MAX_ID_LEN = 64


def id_problem(eid: str) -> str | None:
    """Why `eid` is not an acceptable element id, or None if it is fine.

    Ids may contain spaces, capitals and punctuation; they only need to be
    unambiguous and printable.
    """
    if not eid.strip():
        return "must not be empty"
    if eid != eid.strip():
        return "must not start or end with whitespace"
    if len(eid) > MAX_ID_LEN:
        return f"must be at most {MAX_ID_LEN} characters"
    if any(unicodedata.category(ch).startswith("C") for ch in eid):
        return "must not contain control characters"
    return None


class RecipeError(ValueError):
    """Raised when a recipe file is unreadable or invalid."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("invalid recipe file:\n  - " + "\n  - ".join(problems))


@strict_dataclass(frozen=True, config=ConfigDict(strict=True))
class Element:
    id: str
    label: str
    emoji: str = ""
    credit: str = ""    # who proposed it, for elements that came from an approved player proposal


def pair_key(a: str, b: str) -> tuple[str, str]:
    """Order-independent key for a pair of element ids."""
    return (a, b) if a <= b else (b, a)


@dataclass(frozen=True)
class RecipeBook:
    starters: tuple[str, ...]
    elements: dict[str, Element]
    lookup: dict[tuple[str, str], tuple[str, ...]]
    notes: tuple[str, ...] = ()  # what parse_recipes cleaned up (repeated recipes)

    def combine(self, a: str, b: str) -> tuple[str, ...]:
        """Element ids produced by combining a and b (empty if no recipe)."""
        return self.lookup.get(pair_key(a, b), ())


# ---- the shapes in the file ---------------------------------------------------------------------------------------------

class ElementEntry(Authored):
    """One value of "elements"; its id is the key."""
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    emoji: str = ""
    credit: Annotated[str, StringConstraints(strip_whitespace=True)] = ""


class RecipeEntry(Authored):
    """One item of "recipes". `credit` names who proposed it, in recipes pasted from an approved proposal."""
    a: str
    b: str
    result: str | Annotated[list[str], Field(min_length=1)]
    credit: str = ""

    @property
    def results(self) -> list[str]:
        return [self.result] if isinstance(self.result, str) else list(self.result)


class BookFile(Authored):
    """The whole recipe file. Loading checks it entry by entry (see _inspect), so that every problem is reported at once."""
    starters: Annotated[list[str], Field(min_length=1)]
    elements: Annotated[dict[str, ElementEntry], Field(min_length=1)]
    recipes: list[RecipeEntry]


# ---- checking -----------------------------------------------------------------------------------------------------------

def suggest(name: object, known: Any) -> str:
    close = difflib.get_close_matches(str(name), list(known), n=1)
    return f" (did you mean '{close[0]}'?)" if close else ""


def _element_problems(eid: str, exc: ValidationError) -> list[str]:
    problems = []
    for error in exc.errors():
        field = str(error["loc"][0]) if error["loc"] else "label"   # no location: the entry is not an object at all
        if error["type"] == "extra_forbidden":
            problems.append(f"element {eid!r}: unknown field {field!r}{suggest(field, ElementEntry.model_fields)}")
        elif field == "label":
            problems.append(f"element {eid!r} needs a non-empty string 'label'")
        else:
            problems.append(f"element {eid!r}: '{field}' must be a string")
    return list(dict.fromkeys(problems))


def _recipe_problems(where: str, exc: ValidationError) -> list[str]:
    problems = []
    for error in exc.errors():
        if not error["loc"]:
            return [f"{where}: must be an object"]
        field = str(error["loc"][0])
        if error["type"] == "extra_forbidden":
            problems.append(f"{where}: unknown field {field!r}{suggest(field, RecipeEntry.model_fields)}")
        elif field == "credit":
            problems.append(f"{where}: 'credit' must be a string")
        else:
            problems.append(f"{where}: needs string 'a' and 'b' and a 'result' string or non-empty list of strings")
    return list(dict.fromkeys(problems))


def _check_elements(elements: dict[Any, Any], problems: list[str]) -> dict[str, ElementEntry]:
    entries: dict[str, ElementEntry] = {}
    by_lower: dict[str, str] = {}
    for eid, info in elements.items():
        reason = id_problem(eid)
        if reason:
            problems.append(f"element id {eid!r} {reason}")
        elif eid.lower() in by_lower:
            problems.append(f"element ids {by_lower[eid.lower()]!r} and {eid!r} differ only by capitalisation")
        else:
            by_lower[eid.lower()] = eid
        try:
            entries[eid] = ElementEntry.model_validate(info)
        except ValidationError as exc:
            problems.extend(_element_problems(eid, exc))
    return entries


def _check_starters(starters: list[Any], elements: dict[Any, Any], problems: list[str]) -> None:
    seen: set[str] = set()
    for s in starters:
        if not isinstance(s, str) or s not in elements:
            problems.append(f"starter {s!r} is not a defined element{suggest(s, elements)}")
        elif s in seen:
            problems.append(f"starter {s!r} is listed twice")
        else:
            seen.add(s)


def _check_recipes(items: list[Any], elements: dict[Any, Any], problems: list[str]) -> list[RecipeEntry]:
    recipes: list[RecipeEntry] = []
    for i, item in enumerate(items, 1):
        where = f"recipe #{i}"
        try:
            recipe = RecipeEntry.model_validate(item)
        except ValidationError as exc:
            problems.extend(_recipe_problems(where, exc))
            continue
        recipes.append(recipe)
        for role, name in (("a", recipe.a), ("b", recipe.b), *[("result", r) for r in recipe.results]):
            if name not in elements:
                problems.append(f"{where}: unknown element {name!r} in '{role}'{suggest(name, elements)}")
    return recipes


def _inspect(data: Any) -> tuple[list[str], dict[str, ElementEntry], list[RecipeEntry]]:
    """Every problem in the parsed JSON, and the entries that have the right shape."""
    if not isinstance(data, dict):
        return ["top level must be a JSON object"], {}, []

    problems = [f"unknown top-level field {name!r}{suggest(name, BookFile.model_fields)}"
                for name in data if name not in BookFile.model_fields]
    elements = data.get("elements")
    starters = data.get("starters")
    recipes = data.get("recipes")

    if not isinstance(elements, dict) or not elements:
        problems.append("'elements' must be a non-empty object")
        elements = {}
    if not isinstance(starters, list) or not starters:
        problems.append("'starters' must be a non-empty list")
        starters = []
    if not isinstance(recipes, list):
        problems.append("'recipes' must be a list")
        recipes = []

    entries = _check_elements(elements, problems)
    _check_starters(starters, elements, problems)
    return problems, entries, _check_recipes(recipes, elements, problems)


def find_problems(data: Any) -> list[str]:
    """Return every structural problem in the parsed JSON (empty list = valid)."""
    return _inspect(data)[0]


def _build_lookup(recipes: list[RecipeEntry]) -> tuple[dict[tuple[str, str], tuple[str, ...]], list[str]]:
    """Merge recipes into one entry per pair (input must already be valid)."""
    lookup: dict[tuple[str, str], list[str]] = {}
    seen: set[tuple[str, str]] = set()
    notes: list[str] = []
    for i, recipe in enumerate(recipes, 1):
        a, b = recipe.a, recipe.b
        key = pair_key(a, b)
        results = lookup.setdefault(key, [])
        repeated_pair = key in seen
        seen.add(key)
        for r in recipe.results:
            if r in results:
                if repeated_pair:
                    notes.append(f"recipe #{i}: {a} + {b} -> {r} is already defined for this pair; ignored")
            else:
                results.append(r)
                if repeated_pair:
                    notes.append(f"recipe #{i}: {a} + {b} also gives {r}; merged into one combination")
    return {key: tuple(results) for key, results in lookup.items()}, notes


def parse_recipes(data: Any) -> RecipeBook:
    """Validate parsed JSON and build a RecipeBook; raises RecipeError.

    Repeated pairs are cleaned up rather than rejected (see the module docstring).
    """
    problems, entries, recipes = _inspect(data)
    if problems:
        raise RecipeError(problems)
    elements = {eid: Element(eid, entry.label, entry.emoji, entry.credit) for eid, entry in entries.items()}
    lookup, notes = _build_lookup(recipes)
    return RecipeBook(tuple(data["starters"]), elements, lookup, tuple(notes))


def load_recipes(path: str | Path) -> RecipeBook:
    try:
        data = json.loads(Path(approved(path)).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RecipeError([f"cannot read {path}: {exc}"]) from exc
    return parse_recipes(data)


def depths(book: RecipeBook, free: Iterable[str] = ()) -> dict[str, int]:
    """Minimum number of combination steps needed to obtain each reachable element.

    `free` are elements the game hands out without a recipe (Time), counted like starters: recipes that need them are reachable.
    """
    depth = {s: 0 for s in book.starters}
    depth.update({e: 0 for e in free if e in book.elements})
    changed = True
    while changed:
        changed = False
        for (a, b), results in book.lookup.items():
            if a in depth and b in depth:
                d = max(depth[a], depth[b]) + 1
                for r in results:
                    if d < depth.get(r, d + 1):
                        depth[r] = d
                        changed = True
    return depth


def reachable(book: RecipeBook) -> set[str]:
    """Elements a player can eventually discover starting from the starters."""
    return set(depths(book))

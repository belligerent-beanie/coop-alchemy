"""The Nerd Council and the Ancient Table: collectors who trade pages of triple combinations for things they love.

The file holds recipes, so it is as private as recipes.json and is not in git (see DESIGN_nerd_council.md). Format (nerds.json):

    {"about": "...", "nerds": [
        {"id": "airplane", "name": "The airplane nerd", "base": "airplane",
         "greeting": "Did someone say airplane? I love airplanes.",
         "articles": [{"element": "airbus"},
                      {"element": "fighter jet",
                       "page": {"result": {"label": "stealth bomber", "emoji": "..."},
                                "ingredients": ["fighter jet", "darkness", "bomb"], "shown": "darkness"}}]}
    ]}

A nerd appears once the player owns his `base` element. Each article he loves is tied to one page; an article without a page yet
is allowed (the council is "still discussing"). A page holds the three different ingredients of a triple combination, the result
(a new element that exists only here, never in the recipe book, the pool or any two-ingredient recipe) and the one ingredient
that is shown. The ingredients are elements of the book or the pool, so a page never depends on another page.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Callable, Iterable, Mapping

from pydantic import Field, ValidationError

from models import Authored
from recipes import RecipeBook, id_problem, suggest

MAX_NERDS = 5   # the seats at the table
Name = Annotated[str, Field(min_length=1)]


class ResultElement(Authored):
    label: Name
    emoji: str = ""


class Page(Authored):
    result: ResultElement
    ingredients: Annotated[list[Name], Field(min_length=3, max_length=3)]
    shown: Name


class Article(Authored):
    element: Name
    page: Page | None = None


class Nerd(Authored):
    id: Annotated[str, Field(pattern=r"^[a-z0-9-]+$")]
    name: Name
    base: Name
    greeting: Name
    articles: list[Article]


class NerdsFile(Authored):
    nerds: Annotated[list[Nerd], Field(max_length=MAX_NERDS)]
    about: str = ""


class NerdsError(ValueError):
    """Raised when the nerds file is unreadable or invalid."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("invalid nerds file:\n  - " + "\n  - ".join(problems))


def _shape_problem(data: Any, error: Any) -> str:
    loc = [str(part) for part in error["loc"]]
    where = ".".join(loc) or "the file"
    if error["type"] == "extra_forbidden":
        return f"{where}: unknown field"
    return f"{where}: {error['msg']}"


def _inspect(data: Any, known: Iterable[str]) -> tuple[list[str], list[Nerd]]:
    """Every problem in the parsed JSON, checked against the elements pages may use (book and pool)."""
    try:
        parsed = NerdsFile.model_validate(data)
    except ValidationError as exc:
        return [_shape_problem(data, error) for error in exc.errors()], []

    known = set(known)
    lower = {name.lower() for name in known}
    problems: list[str] = []
    seen_nerds: set[str] = set()
    seen_results: set[str] = set()
    seen_triples: dict[frozenset[str], str] = {}
    seen_articles: dict[str, str] = {}

    def need(who: str, role: str, name: str) -> None:
        if name not in known:
            problems.append(f"{who}: unknown element {name!r} as {role}{suggest(name, known)}")

    for nerd in parsed.nerds:
        who = f"nerd {nerd.id!r}"
        if nerd.id in seen_nerds:
            problems.append(f"{who}: is listed twice")
        seen_nerds.add(nerd.id)
        need(who, "base", nerd.base)
        for article in nerd.articles:
            need(who, "article", article.element)
            if article.element == nerd.base:
                problems.append(f"{who}: the base element {article.element!r} cannot also be an article")
            if article.element in seen_articles:
                problems.append(f"{who}: article {article.element!r} is already loved by {seen_articles[article.element]}")
            seen_articles[article.element] = nerd.id
            page = article.page
            if page is None:
                continue
            at = f"{who}, page for {article.element!r}"
            for name in page.ingredients:
                need(at, "ingredient", name)
            if len(set(page.ingredients)) != 3:
                problems.append(f"{at}: the three ingredients must all be different")
            if page.shown not in page.ingredients:
                problems.append(f"{at}: the shown ingredient {page.shown!r} is not one of the three")
            key = frozenset(page.ingredients)
            if key in seen_triples:
                problems.append(f"{at}: the same three ingredients as the page for {seen_triples[key]!r}")
            seen_triples[key] = article.element
            label = page.result.label
            reason = id_problem(label)
            if reason:
                problems.append(f"{at}: the result name {reason}")
            if label.lower() in lower:
                problems.append(f"{at}: the result {label!r} is already in the recipe book or the pool")
            if label.lower() in seen_results:
                problems.append(f"{at}: the result {label!r} is made by another page too")
            seen_results.add(label.lower())
    return problems, parsed.nerds


def find_nerd_problems(data: Any, book: RecipeBook, pool: Iterable[str] = ()) -> list[str]:
    """Every problem in the parsed JSON (empty list = valid)."""
    return _inspect(data, [*book.elements, *pool])[0]


@dataclass(frozen=True)
class NerdBook:
    """The council as the game uses it."""
    nerds: tuple[Nerd, ...] = ()
    results: Mapping[str, ResultElement] = field(default_factory=dict)            # result id -> its label and emoji
    pages: Mapping[frozenset[str], tuple[str, str]] = field(default_factory=dict)  # three ingredients -> (article, result id)

    def nerd(self, nerd_id: str) -> Nerd | None:
        return next((n for n in self.nerds if n.id == nerd_id), None)

    def owner_of(self, article: str) -> Nerd | None:
        return next((n for n in self.nerds if any(a.element == article for a in n.articles)), None)

    def page_of(self, article: str) -> Page | None:
        nerd = self.owner_of(article)
        return next((a.page for a in nerd.articles if a.element == article), None) if nerd else None


def build_nerds(nerds: Iterable[Nerd]) -> NerdBook:
    nerds = tuple(nerds)
    results = {a.page.result.label: a.page.result for n in nerds for a in n.articles if a.page}
    pages = {frozenset(a.page.ingredients): (a.element, a.page.result.label) for n in nerds for a in n.articles if a.page}
    return NerdBook(nerds, results, pages)


def load_nerds(path: str | Path, book: RecipeBook, pool: Iterable[str] = ()) -> NerdBook:
    """The council in a nerds file; raises NerdsError."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise NerdsError([f"cannot read {path}: {exc}"]) from exc
    problems, nerds = _inspect(data, [*book.elements, *pool])
    if problems:
        raise NerdsError(problems)
    return build_nerds(nerds)


# ---- what a player sees and does ------------------------------------------------------------------------------------------

class TentError(Exception):
    """A move at the council or the table that cannot be made. `status` is the HTTP code to answer with."""

    def __init__(self, status: int, message: str) -> None:
        self.status = status
        self.message = message
        super().__init__(message)


Describe = Callable[[str], dict[str, Any]]


def met(council: NerdBook, owned: set[str]) -> list[Nerd]:
    """The nerds who have shown themselves: those whose base element the player owns."""
    return [n for n in council.nerds if n.base in owned]


def view(council: NerdBook, owned: set[str], submitted: Mapping[str, Any], made: Mapping[str, Any], describe: Describe) -> dict[str, Any]:
    """The tent for one player. Nothing is sent about a nerd not yet met, an article not yet owned or a page not yet held."""
    nerds = []
    for nerd in met(council, owned):
        articles = [{"element": describe(a.element), "submitted": a.element in submitted}
                    for a in nerd.articles if a.element in owned or a.element in submitted]
        nerds.append({"id": nerd.id, "name": nerd.name, "base": describe(nerd.base), "greeting": nerd.greeting, "articles": articles})
    pages = []
    for nerd in met(council, owned):
        for article in nerd.articles:
            if article.page is not None and article.element in submitted:
                result = article.page.result.label
                got = result in made
                pages.append({"nerd": nerd.id, "article": describe(article.element), "shown": describe(article.page.shown),
                              "made": got, "result": describe(result) if got else None})
    return {"unlocked": bool(nerds), "nerds": nerds, "pages": pages,
            "totals": {"nerds": len(nerds), "pages": len(pages), "made": len(made), "submitted": len(submitted)}}


def check_submission(council: NerdBook, owned: set[str], submitted: Mapping[str, Any], nerd_id: str, article: str) -> Page | None:
    """Whether `article` may be given to the nerd; returns its page (None: the council has not finished it yet).

    Raises TentError. A player who has not met the nerd or does not own the article gets the same refusal."""
    nerd = council.nerd(nerd_id)
    if nerd is None or nerd.base not in owned:
        raise TentError(404, "nobody by that name is at the table")
    if article not in owned or council.owner_of(article) is not nerd:
        raise TentError(409, "they are not interested in that")
    if article in submitted:
        raise TentError(409, "you have already shown them that")
    return council.page_of(article)


def try_table(council: NerdBook, owned: set[str], submitted: Mapping[str, Any], made: Mapping[str, Any],
              ingredients: list[str]) -> tuple[str, bool] | None:
    """(result id, whether it is new) if the three ingredients make a triple whose page the player holds; None: nothing happens.

    Raises TentError for three things that are not three different elements the player owns. A triple whose page is not held
    gives the same answer as one that does not exist, so the table cannot be used to find pages."""
    if len(ingredients) != 3 or len(set(ingredients)) != 3:
        raise TentError(400, "put three different things on the table")
    if not owned.issuperset(ingredients):
        raise TentError(409, "you do not have all of those")
    page = council.pages.get(frozenset(ingredients))
    if page is None or page[0] not in submitted:
        return None
    return page[1], page[1] not in made

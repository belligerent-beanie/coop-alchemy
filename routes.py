"""Finding routes through the recipe book: which combinations lead from a set of elements to another.

Used for race targets and, by challenges.py, for the access check. The searches are greedy: what they find is a way, not a
proven shortest one.
"""
from __future__ import annotations

import random
from typing import Iterator

from recipes import RecipeBook

TIERS = ("easy", "medium", "hard")
# tier: (fewest steps from the starters, most steps, most elements the route may unlock); races draw targets from the middle band
TIER_BANDS = {"easy": (3, 5, 10), "medium": (6, 8, 16), "hard": (9, 10, 24)}
SEARCH_PASSES = 40   # randomised greedy passes used to improve the routes

Step = tuple[str, str, tuple[str, ...]]   # ingredient, ingredient, everything the recipe makes


# ---- picking targets and routes -------------------------------------------------------------------

def _passes(book: RecipeBook, depth: dict[str, int], passes: int) -> Iterator[tuple[dict[str, frozenset[str]], dict[str, Step]]]:
    """Greedy route building, once plainly and then `passes` times with random tie-breaks.

    Elements are handled from the shallowest up. Each takes the recipe whose whole route (the ingredients'
    routes, plus everything the recipe itself makes) is smallest. A recipe may only use elements shallower
    than its result, so every route can be followed in order. Yields, per pass, the elements each route
    unlocks and the recipe chosen for each element.
    """
    starters = set(book.starters)
    producers: dict[str, list[Step]] = {}
    for (a, b), results in book.lookup.items():
        if a in depth and b in depth:
            for result in results:
                if depth[a] < depth.get(result, -1) and depth[b] < depth.get(result, -1):
                    producers.setdefault(result, []).append((a, b, results))
    order = sorted((e for e in depth if e not in starters and e in producers), key=lambda e: (depth[e], e))
    for n in range(passes + 1):
        rng = random.Random(n) if n else None   # pass 0 is the plain greedy choice
        route: dict[str, frozenset[str]] = {s: frozenset() for s in starters}
        how: dict[str, Step] = {}
        for element in order:
            options = [(route[a] | route[b] | {r for r in results if r not in starters}, (a, b, results))
                       for a, b, results in producers[element] if a in route and b in route]
            if not options:
                continue
            smallest = min(len(found) for found, _ in options)
            pool = [o for o in options if len(o[0]) <= smallest + (1 if rng else 0)]
            route[element], how[element] = rng.choice(pool) if rng else pool[0]
        yield route, how


def reference_sizes(book: RecipeBook, depth: dict[str, int], passes: int = SEARCH_PASSES) -> dict[str, int]:
    """For each reachable element that is not a starter, how many elements the best route found unlocks."""
    starters = set(book.starters)
    best: dict[str, int] = {}
    for route, _ in _passes(book, depth, passes):
        for element, found in route.items():
            if element not in starters:
                best[element] = min(best.get(element, len(found)), len(found))
    return best


def _extract(target: str, how: dict[str, Step], depth: dict[str, int], starters: set[str]) -> list[Step]:
    """The recipes one greedy pass uses to reach `target`, in an order that can be followed."""
    chosen: dict[tuple[str, str], tuple[str, ...]] = {}
    made: set[str] = set()
    needed = {target}
    while needed:
        element = max(needed, key=lambda e: (depth[e], e))   # deepest first, so side effects can cover shallower ones
        needed.discard(element)
        if element in starters or element in made:
            continue
        a, b, results = how[element]
        chosen[(a, b)] = results
        made.update(results)
        needed.update(i for i in (a, b) if i not in starters and i not in made)
    have = set(starters)
    steps: list[Step] = []
    while chosen:
        ready = sorted((p for p in chosen if p[0] in have and p[1] in have),
                       key=lambda p: (min(depth.get(r, 0) for r in chosen[p]), p))
        pair = ready[0] if ready else min(chosen, key=lambda p: (min(depth.get(r, 0) for r in chosen[p]), p))
        results = chosen.pop(pair)
        steps.append((pair[0], pair[1], results))
        have.update(results)
    return steps


def _unlocked(steps: list[Step], starters: set[str]) -> int:
    return len({r for _, _, results in steps for r in results if r not in starters})


def best_route(book: RecipeBook, depth: dict[str, int], target: str,
               passes: int = SEARCH_PASSES) -> tuple[int, list[Step]]:
    """(elements unlocked, recipes in order) for the smallest route to `target` that the search found."""
    starters = set(book.starters)
    best: tuple[int, list[Step]] | None = None
    for _, how in _passes(book, depth, passes):
        if target in how:
            steps = _extract(target, how, depth, starters)
            size = _unlocked(steps, starters)
            if best is None or size < best[0]:
                best = (size, steps)
    if best is None:
        raise ValueError(f"no route to {target!r}")
    return best


def target_pools(book: RecipeBook, depth: dict[str, int], sizes: dict[str, int]) -> dict[str, list[str]]:
    """The elements each tier may pick its target from. A small recipe file is split into thirds by depth instead."""
    pools = {tier: sorted(e for e, size in sizes.items() if lo <= depth[e] <= hi and size <= cap)
             for tier, (lo, hi, cap) in TIER_BANDS.items()}
    ranked = sorted(sizes, key=lambda e: (depth[e], e))
    for i, tier in enumerate(TIERS):
        if not pools[tier] and ranked:
            pools[tier] = ranked[round(i * len(ranked) / 3):round((i + 1) * len(ranked) / 3)] or ranked
    return pools

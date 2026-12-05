"""Helper for the recipe-trim skill: rank over-made elements, and dry-run or apply a trim plan to the private recipe book.

    python .claude/skills/recipe-trim/recipe_tools.py rank [--min 8] [--show 5]
    python .claude/skills/recipe-trim/recipe_tools.py plan PLAN.json [--write] [--allow-stranded] [--root DIR]

A plan is JSON:
    {"keep":  {"x": [["a", "b"], ["b", "c"]]},                         # keep ONLY these recipes for that result
     "add":   [["a", "c", "y"]],                                        # new recipes (the result element is created if missing)
     "move":  ["z"],                                                   # to the challenge pool: out of the book, recorded in challenge_pool.json
     "drop":  ["steel"],                                               # deleted outright
     "difficulty": {"z": "extra hard"}}                                # optional tag written on a moved element's pool entry

Without --write nothing is changed: it prints what would happen. --write refuses when elements would be stranded (unreachable) unless
--allow-stranded is given, and backs up recipes.json, categories.json, challenge_pool.json and nerds.json to _private-backup-2026-11-12/ first.
Run with PYTHONIOENCODING=utf-8 on Windows (element names contain non-ASCII characters).
"""
from __future__ import annotations

import argparse
import collections
import json
import shutil
import sys
from datetime import date
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[3]
BACKUPS = "_private-backup-2026-11-12"


def results_of(recipe: dict) -> list[str]:
    r = recipe["result"]
    return r if isinstance(r, list) else [r]


def pair(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a <= b else (b, a)


def load(root: Path) -> dict:
    return json.loads((root / "recipes.json").read_text(encoding="utf-8"))


def ways_to_make(data: dict) -> collections.Counter:
    return collections.Counter(t for r in data["recipes"] for t in results_of(r))


def rank(root: Path, minimum: int, show: int) -> None:
    data = load(root)
    made = ways_to_make(data)
    median = sorted(made.values())[len(made) // 2]
    print(f"{len(data['elements'])} elements, {sum(made.values())} recipes, median ways-to-make {median}")
    for element, n in made.most_common():
        if n < minimum:
            break
        rows = sorted(f"{r['a']} + {r['b']}" for r in data["recipes"] if element in results_of(r))
        print(f"\n{element} ({n}): " + "; ".join(rows[: max(show, 0) or len(rows)] if show else rows))


def apply_plan(data: dict, plan: dict) -> tuple[dict, dict]:
    """Return (new book, details). Order: keep-lists, additions, then removal of moved/dropped elements and every recipe naming them."""
    keep = {t: {pair(a, b) for a, b in pairs} for t, pairs in plan.get("keep", {}).items()}
    gone = set(plan.get("move", [])) | set(plan.get("drop", []))
    problems = [f"unknown element {e!r}" for e in [*keep, *gone] if e not in data["elements"]]
    for t, wanted in keep.items():
        have = {pair(r["a"], r["b"]) for r in data["recipes"] if t in results_of(r)}
        problems += [f"keep-list for {t!r} names a recipe that does not exist: {p}" for p in sorted(wanted - have)]
    if problems:
        raise SystemExit("plan problems:\n  " + "\n  ".join(problems))

    removed = collections.Counter()
    made_by: dict[str, list[list[str]]] = {e: [] for e in plan.get("move", [])}
    recipes = []
    for r in data["recipes"]:
        kept = []
        for t in results_of(r):
            if t in keep and pair(r["a"], r["b"]) not in keep[t]:
                removed[t] += 1
            elif t in gone or r["a"] in gone or r["b"] in gone:
                if t in made_by:
                    made_by[t].append([r["a"], r["b"]])
                removed["(removed element)"] += 1
            else:
                kept.append(t)
        if kept:
            recipes.append({**r, "result": kept[0] if len(kept) == 1 else kept})
    elements = {k: v for k, v in data["elements"].items() if k not in gone}
    for a, b, result in plan.get("add", []):
        for e in (a, b):
            if e not in elements:
                raise SystemExit(f"added recipe uses {e!r}, which is not an element")
        if result not in elements:
            elements[result] = {"label": result}
        existing = next((r for r in recipes if pair(r["a"], r["b"]) == pair(a, b)), None)
        if existing is not None:
            print(f"WARNING: {a} + {b} already makes {results_of(existing)}: a pair with several results makes ALL of them at once")
            existing["result"] = [*results_of(existing), result]
        else:
            recipes.append({"a": a, "b": b, "result": result})
    return {**data, "elements": elements, "recipes": recipes}, {"removed": removed, "made_by": made_by}


def report(root: Path, before: dict, after: dict) -> list[str]:
    sys.path.insert(0, str(root))
    from recipes import depths, parse_recipes
    b0, b1 = parse_recipes(before), parse_recipes(after)
    free = ["time"] if "time" in after["elements"] else []
    d0, d1 = depths(b0, free), depths(b1, free)
    stranded = [e for e in after["elements"] if e not in d1]
    ing0 = {x for k in b0.lookup for x in k}
    ing1 = {x for k in b1.lookup for x in k}
    def count(book: dict) -> int:
        return sum(len(results_of(r)) for r in book["recipes"])

    print(f"elements {len(before['elements'])} -> {len(after['elements'])}; recipes {count(before)} -> {count(after)}")
    print(f"stranded (unreachable): {stranded}")
    print(f"depth changed: {[(e, d0[e], d1[e]) for e in d1 if e in d0 and d0[e] != d1[e]][:40]}")
    print(f"newly terminal (lost their last use): {sorted((ing0 - ing1) & set(after['elements']))}")
    # the Nerd Council (nerds.json) uses elements as a nerd's base, what he loves and a page's ingredients: they must stay obtainable
    council = root / "nerds.json"
    if council.exists():
        used = set()
        for nerd in json.loads(council.read_text(encoding="utf-8")).get("nerds", []):
            used.add(nerd.get("base"))
            for article in nerd.get("articles", []):
                used.update([article.get("element"), *(article.get("page") or {}).get("ingredients", [])])
        lost = sorted(e for e in used if e and e in before["elements"] and e not in d1)
        gone = sorted(e for e in used if e and e not in after["elements"] and e in before["elements"])
        if lost or gone:
            print(f"nerds.json uses elements that would be lost or unreachable: {sorted(set(lost + gone))}")
            stranded = stranded + [f"nerds.json:{e}" for e in sorted(set(lost + gone))]
    return stranded


def write(root: Path, plan: dict, after: dict, details: dict) -> None:
    sys.path.insert(0, str(root))
    import categories
    label = date.today().isoformat()
    backup = root / BACKUPS
    backup.mkdir(exist_ok=True)
    for name in ("recipes.json", "categories.json", "challenge_pool.json", "nerds.json"):
        if (root / name).exists():
            shutil.copy2(root / name, backup / f"{Path(name).stem}-before-trim-{label}{Path(name).suffix}")
    before = load(root)
    moved = {e: categories.of(before["elements"][e].get("label", e)) for e in plan.get("move", [])}
    pool_path = root / "challenge_pool.json"
    pool = json.loads(pool_path.read_text(encoding="utf-8")) if pool_path.exists() else {"about": "", "notes": [], "elements": []}
    for e, category in moved.items():
        entry = {"label": before["elements"][e].get("label", e), "category": category,
                 "status": "moved from the recipe book", "made_by": details["made_by"][e]}
        if e in plan.get("difficulty", {}):
            entry["difficulty"] = plan["difficulty"][e]
        pool["elements"].append(entry)
    pool["elements"].sort(key=lambda p: (p["category"], p["label"].casefold()))
    cat_path = root / "categories.json"
    cats = json.loads(cat_path.read_text(encoding="utf-8"))
    labels = {before["elements"][e].get("label", e).casefold() for e in (*plan.get("move", []), *plan.get("drop", []))}
    for c in cats["categories"]:
        c["elements"] = [x for x in c["elements"] if x.casefold() not in labels]
    (root / "recipes.json").write_text(json.dumps(after, ensure_ascii=False, indent=2), encoding="utf-8")
    pool_path.write_text(json.dumps(pool, ensure_ascii=False, indent=1), encoding="utf-8")
    cat_path.write_text(json.dumps(cats, ensure_ascii=False, indent=1), encoding="utf-8")
    new = sorted(set(after["elements"]) - set(before["elements"]))
    print(f"written. Backups in {backup}. New elements need a category in categories.json: {new}" if new else f"written. Backups in {backup}.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("rank")
    r.add_argument("--min", type=int, default=8)
    r.add_argument("--show", type=int, default=0, help="recipes to list per element (0 = all)")
    p = sub.add_parser("plan")
    p.add_argument("plan")
    p.add_argument("--write", action="store_true")
    p.add_argument("--allow-stranded", action="store_true")
    for s in (r, p):
        s.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    args = parser.parse_args()
    if args.command == "rank":
        rank(args.root, args.min, args.show)
        return 0
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    before = load(args.root)
    after, details = apply_plan(before, plan)
    stranded = report(args.root, before, after)
    if not args.write:
        print("dry run: nothing written (add --write to apply)")
        return 0
    if stranded and not args.allow_stranded:
        print("refusing to write: elements would be stranded (use --allow-stranded to override)")
        return 1
    write(args.root, plan, after, details)
    return 0


if __name__ == "__main__":
    sys.exit(main())

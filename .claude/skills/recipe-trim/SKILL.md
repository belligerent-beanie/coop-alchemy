---
name: recipe-trim
description: Trim over-made elements in Co-op Alchemy's private recipes.json, move elements to the challenge pool, and keep every element reachable. Use when the owner says things like "which elements have the most recipes", "keep only these recipes for X", "move X to the challenge pool", "drop X", or asks for a recipe-book cleanup.
---

# Trim the recipe book

`recipes.json` is private (gitignored) and holds the real book. The aim of a trim is a book where an element has a handful of
meaningful recipes, not 30 mechanical ones (every member of one family crossed with every member of another). The median element has 4 ways to be made; anything
at 8+ is worth a look, and 15+ is almost always a generated family.

## Ground rules

- **The owner picks the keep-lists.** Show the candidates and a proposal; apply only what they confirm. Their answers are terse
  ("X: keep only the Y ones"): resolve them literally and say how you read anything ambiguous.
- **Words mean fixed things.** *Drop* = delete the element and every recipe naming it. *Move* = to the challenge pool: out of the book,
  recorded in `challenge_pool.json` with `made_by` (the recipes that made it), so nothing is lost. *Keep* = leave as is.
- **Back up before every write.** The helper does it (`_private-backup-2026-11-12/`, git-excluded). Never edit `recipes.json` without one.
- **Never touch the live server or its data** (`..\coop-alchemy-live`), and never deploy, unless asked. Live has its own book and saves;
  renamed or removed ids affect player saves, so check that before any deploy.
- **Do not edit the book while the test suite runs.** Tests read `recipes.json`; a mid-run edit gives misleading failures.

## Workflow

1. **Find candidates.** `PYTHONIOENCODING=utf-8 python .claude/skills/recipe-trim/recipe_tools.py rank --min 8`
   lists elements by ways-to-make with their recipes. Group them by pattern (family-cross, self-combos, one hub ingredient).
2. **Propose keep-lists** for the worst few. Prefer the recipes that read as the real idea; keep at least one route that does not
   depend on something deep, or the element gets pushed late-game.
3. **Dry-run a plan** (JSON, see the helper's docstring: `keep`, `add`, `move`, `drop`, `difficulty`):
   `python .claude/skills/recipe-trim/recipe_tools.py plan plan.json`
   Read the four lines it prints: counts, **stranded** (unreachable), **depth changed**, **newly terminal**.
4. **Stranded elements are a decision, not a detail.** Moving a non-terminal element removes every recipe that uses it, which can cut off
   others (moving a whole family can strand the elements that only its members lead to). Either
   keep the gate elements, give the stranded ones new routes, or move them too, and ask the owner. The helper refuses to write while
   anything is stranded (`--allow-stranded` overrides, only on the owner's say-so). A free element is not stranded.
5. **Apply:** the same command with `--write`. Then fix up what it cannot do:
   - new elements need a category in `categories.json` (and a rename is by hand in `recipes.json` and `categories.json`);
   - `notes.json` must only hold notes for elements that exist (`test_categories`): carry a moved element's note into its pool entry;
   - tests that hard-code an element (e.g. `test_aigen`, `test_solo` named `archeologist`; `test_categories` named `ANKH`) need a surviving one.
6. **Check:** `PYTHONIOENCODING=utf-8 python validate_recipes.py` (must print OK, all elements reachable), then `python run_tests.py`
   (full suite is about 5 minutes; use `run_tests.py <module> ...` while iterating, and run the whole suite once on the final book).
7. **Report in numbers:** recipes and elements before and after, what became deeper or newly terminal (those are the next candidates
   for the pool or for new recipes), and the backup names.

## Gotchas

- A pair with several results makes **all** of them at once. Never add a second result to a pair that already makes something.
  The helper warns when an added recipe hits an existing pair.
- Recipes that give back one of their ingredients exist on purpose; do not "clean them up" as part of a trim.
- Pointing a pair at a different element is not a trim: change it only if the owner asks.
- Windows: run Python with `PYTHONIOENCODING=utf-8` (element names such as Jörmungandr break the default code page).
- Stored daily-challenge routes (`daily.json`) keep old element ids; the game shows the raw id for removed ones and carries on. The
  owner chose to leave old routes as they are.
- The achievements system has recipe-specific "feats" (`achievements.FEATS`): a feat needs both of its elements to stay in the book.

## Files

| File | Role |
|---|---|
| `recipes.json` | the real book (private, gitignored) |
| `challenge_pool.json` | elements moved out; for hardest-tier daily targets and feats later (`made_by`, optional `difficulty`) |
| `categories.json`, `notes.json` | per-element data that must stay in step with the book |
| `_private-backup-2026-11-12/` | every backup, named `<file>-before-<step>-<date>` |
| `validate_recipes.py`, `run_tests.py` | the checks |

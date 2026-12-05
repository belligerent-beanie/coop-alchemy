# The Nerd Council and the Ancient Table: design

Draft 1, 2026-12-05. **Built (first slice), 2026-12-05; not committed or deployed.** "Decided" is what the owner said. "Proposed" fills a gap and can be changed. "Open" needs an answer.

## Why

The recipe overhaul removed hundreds of recipes that made the same thing (airplane had many; a few are left). Players now find fewer routes to the same element. This adds a new reason to explore: *themed* collections of related finds, rewarded with a new kind of combination, one that takes **three** things.

## Decided

### The tent

- A tavern / soothsayer's tent. In it a **circular table**. Drawn on the table: an **equilateral triangle**, a **square at the midpoint of each side**, and a **smaller gilded square in the middle**.
- **Five nerds** sit at the table. Launch with one: the **airplane nerd**, who collects airplanes. More nerds come later; the system must not assume one.
- Nerds are drawn as the **default faceless person silhouette** (the bathroom-sign figure). No gender, no faces.

### The loop

1. Make something a nerd loves (an *article of interest*).
2. Submit it to the Nerd Council.
3. The council talks it over and hands you a **page from the Ancient Book of Triple Combos**.
4. A page holds two things: **the result** of a triple combo, and **one of its three ingredients**.
5. You work out the other two and try the combination on the ancient table. Right combination: you get the result.
6. Keep submitting articles to unlock more pages.

### How a nerd appears and what they love

- A nerd reveals themselves when you first own their base element. Airplane nerd: *"Did someone say airplane? I love airplanes."*
- Articles of interest are the **flavours** of the base element, found by combining it with something specific:
  - airbus and fighter jet are the first two (each is made by combining airplane with something specific)
- So the surviving airplane-related elements and new ones such as airbus and fighter jet all feed this nerd.

## Proposed rules

### The table

| Part | Job |
|------|-----|
| Three midpoint squares | The three ingredient slots |
| Gilded centre square | Where the result appears |
| Triangle corners and the circle | Decoration and seats; nerds sit around the rim |

Assumption: the brief did not say which squares take ingredients. This reading uses the three midpoint squares for the three things and the gilded centre for the output.

- Order does not matter. The table accepts any element in your Almanac.
- A wrong combination does nothing and costs nothing. No attempt limit, no hints from the council beyond the page.
- A page you hold shows the result's silhouette (a "?" until made) and the one given ingredient, already placed in a slot.
- Making the result adds it to the Almanac. It counts towards size and level like any other find.

### Pages and articles

- Each nerd has a list of articles. Each article is tied to exactly one page. Submitting an article **keeps it** (nothing is consumed; you still own it) and can be done once per article.
- You cannot submit something the nerd does not love. The council says so in character ("Not my thing, but the airplane fellow might like it").
- A page unlocks only through its article. Results that need elements you do not yet own simply stay out of reach until you find them.

### Where it lives

- **Almanac only.** The tent opens from the Almanac, a solo feature. Triple combinations are not made in shared games, so nothing changes in the shared-board rules. (A shared-game find still feeds the Almanac, so articles found there count, by the existing Almanac rules.)
- Kept in each player's Almanac record: nerds met, articles submitted, pages held, triples made. All as strict records that keep unknown fields (DESIGN_models.md).

### Data

- **`nerds.json`** (authored, strict, not in git because it holds recipes): per nerd an id, name, base element, greeting, and a list of `{article, page}`. A `page` is `{result, ingredients: [a, b, c], shown: <one of the three>}`.
- `validate_recipes.py` learns triples: every ingredient and result exists, every article exists and is reachable, nothing is made only through a triple unless the owner wants it so. It also checks that a page's article is reachable **without** that page.
- `recipe-trim` must count triple ingredients as uses, so trimming never strands them.

### Code touch points

`records.py` and `solo.py` (Almanac fields, size), a new `nerds.py` (load, submit, try the table), `api.py` and `API.md` (new endpoints; `test_api_docs.py` enforces the docs), `routes.py`, a new tent page in `static/`, `erasure.py` and `/privacy` (new per-player data), tests alongside each.

## Decided (owner answers, 2026-12-05)

1. **The table:** the three midpoint squares hold the ingredients; the gilded centre square is the result.
2. **No repeats:** a triple may never repeat an ingredient. Three different elements, always.
3. **Airbus and fighter jet** are added now (done, see below). Every other flavour waits for a review of every element.
4. **Pages per article:** left for later.
5. **Triples are the only route.** A triple result is never also made by a two-ingredient recipe. They are unique and special.
6. **Never prize elements,** and never challenge goals.
7. **Silhouettes:** one identical figure for now. The owner will pay graphic designers for the real ones, so the art must be easy to swap (one image per nerd id).
8. **No more candidate triples drafted.** Only airbus and fighter jet for now.
9. **The tent has its own icon,** in the same family as the cleanup icon.
10. **Almanac Tent section:** once the tent is unlocked, the Almanac gets a Tent section that tracks nerds met, pages held, articles submitted and triples made.

## Done so far

- Added `airbus` and `fighter jet` to the private recipe book, both under Vehicles in `categories.json`. `validate_recipes.py`: OK, 661 elements, 2771 recipes. `test_categories.py`: 6 passed. A copy of the book before the change: `_transfer/recipes.before-airbus.json`.
- The brief named a falcon for fighter jet, but there is no falcon in the book, so a different bird was used. Say if you would rather add a falcon element.

## Decided, round 2

- **Unlock:** owning `airplane` opens the tent, at the moment the airplane nerd speaks. Airplane sits at depth 8 in the book (the deepest element is 13), so it is a mid-game find, not an early one.
- **Icon and nerd art:** left **blank** for a designer. No AI art anywhere in the project. Until the art arrives the tent icon and the silhouettes are plain placeholder shapes drawn in code (an empty frame and a flat grey figure), clearly temporary.

## Build status (2026-12-05)

Built and tested (full suite 915 passed, 2 skipped; the tent and the home card were also checked in real Chrome against a throwaway server with a made-up council).

- **Data:** `nerds.py` (strict models, `find_nerd_problems`, `NerdBook`, `load_nerds`, and the play rules `view`, `check_submission`, `try_table`). `nerds.json` is private (gitignored, dockerignored, in `deploy.PRIVATE_PATHS`, passed as `--nerds-file`; the Dockerfile uses `/data/nerds.json`). A broken file stops the start.
- **Rules enforced by the loader:** at most 5 nerds; ids unique; a nerd's article is never his base and is loved by one nerd only; three different ingredients; `shown` is one of them; no two pages share the same three; a result is never in the recipe book, the pool or another page. An article may have **no page yet**.
- **Unlock:** a nerd appears when the player owns his base element. Airplane (depth 8) opens the tent.
- **Storage:** `records.Tent` (`submitted`, `made`) on the Almanac record; `solo.tent()` and `solo.tent_add()`. A made triple counts towards Almanac size and level. Account deletion needs no extra step (it is in the Almanac record).
- **Server:** `GET /tent`, `GET /tent/data`, `POST /tent/submit`, `POST /tent/table` (API.md, API_MODELS.md). The view sends nothing about nerds not met, articles not owned or pages not held; the table answers "nothing happens" the same for a missing triple and an unheld page, so it cannot be used to find pages.
- **Pages:** `static/tent.html`, `tent.js`, the home Tent card (Solo tab), the `/privacy` text, and the Almanac "Tent" figures (nerds met, articles shown, pages held, triples made) on the tent page itself.
- **Tools:** `validate_recipes.py` checks `nerds.json` (council ingredients count as uses, so they are not dead ends; pending articles are listed as a NOTE). `recipe-trim` backs up `nerds.json` and refuses a plan that would strand anything the council uses.
- **Tests:** `test_nerds.py` (28).
- **Art:** the tent icon is a dashed empty frame and the figure is one flat grey silhouette, both drawn in code. No AI art.

### Not done / waiting on the owner

- **Pages:** `airbus` and `fighter jet` have no pages yet (no triples were to be drafted), so nothing can be made at the table in the real game until the owner writes some into `nerds.json`.
- **Art:** a designer supplies the tent icon and the nerd silhouettes (`static/nerds/<id>.svg`).
- **Later:** how many pages an article gives; the review of every element for flavours; more nerds (up to 5).
- **Before deploying:** copy `nerds.json` to the live server's `/data`, and check player saves (`tent` is a new field on the Almanac record; older saves load as "no tent").
- **Not checked:** a phone-width layout and the "nothing happens" and page-less-article messages in the browser.

## Open

Nothing blocking. Pages per article and the full flavour review come later.

## Build order (as proposed; steps 1 to 3 and 5 are built, step 4 waits on the owner's pages)

1. Data model and `nerds.json` loader, with `validate_recipes.py` checks and tests.
2. Almanac storage, submit and try-the-table logic, API and `API.md`.
3. Tent page: table, silhouette, speech lines, page view.
4. Airplane nerd content: 4 to 6 flavours and pages.
5. Erasure, privacy text, phone and desktop checks.

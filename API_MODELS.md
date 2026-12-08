# API field reference

Made from the models in `api.py` by `python api.py`; do not edit it by hand. What each request does and which
status codes it answers is in [API.md](API.md).

Request fields may be left out or be null (the request's own rules then apply). A wrong type is refused with `400`;
extra fields are ignored. Requests from inside a game carry `player`, the token from `join`.

## Requests (POST)

| Path | Fields |
|---|---|
| `/register` | `username` text or null, `password` text or null, `email` text or null, `invite` text or null, `captcha` text or null |
| `/login` | `username` text or null, `password` text or null |
| `/logout` | (none) |
| `/verify-email` | `token` text or null |
| `/resend-verification` | `email` text or null, `captcha` text or null |
| `/account/change-password` | `current` text or null, `new` text or null |
| `/account/delete` | `password` text or null |
| `/games` | `name` text or null |
| `/games/resume` | `id` text or null |
| `/solo/start` | (none) |
| `/daily/start` | `tier` text or null, `fresh` true/false or null |
| `/daily/reveal` | `tier` text or null |
| `/prize/start` | (none) |
| `/races` | `goal` text or null |
| `/build/create` | `targets` list of text or null, `goal_count` whole number or null, `enable_solo_playbook` true/false or null, `starting_elements` list of text or null, `custom_elements` list of object or null, `custom_recipes` list of object or null, `limits` object or null, `proof_route` list of list of text or null, `allow_retry` true/false or null |
| `/build/delete` | `id` text or null |
| `/build/shared` | `id` text or null |
| `/c/<id>/play` | (none) |
| `/c/<id>/report` | `reason` text or null, `note` text or null |
| `/ops/challenges/delete` | `id` text or null |
| `/races/<id>/join` | (none) |
| `/races/<id>/leave` | (none) |
| `/races/<id>/start` | (none) |
| `/g/<id>/join` | (none) |
| `/g/<id>/ticket` | `player` anything, `sent` number or null |
| `/g/<id>/report` | `player` anything, `sent` number or null, `target` text or null, `reason` text or null, `note` text or null |
| `/g/<id>/end` | `player` anything, `sent` number or null, `save` true/false or null |
| `/g/<id>/combine` | `player` anything, `sent` number or null, `b` text or null, `a` text or null, `element` text or null, `x` number or null, `y` number or null |
| `/g/<id>/cursor` | `player` anything, `sent` number or null, `x` number or null, `y` number or null |
| `/g/<id>/emote` | `player` anything, `sent` number or null, `emote` text or null |
| `/g/<id>/genie` | `player` anything, `sent` number or null, `element` text or null |
| `/g/<id>/hint` | `player` anything, `sent` number or null, `kind` text or null, `target` text or null |
| `/g/<id>/journal` | `player` anything, `sent` number or null |
| `/g/<id>/tile/add` | `player` anything, `sent` number or null, `element` text or null, `x` number or null, `y` number or null |
| `/g/<id>/tile/grab` | `player` anything, `sent` number or null, `tile` text or null |
| `/g/<id>/tile/move` | `player` anything, `sent` number or null, `tile` text or null, `x` number or null, `y` number or null, `cx` number or null, `cy` number or null |
| `/g/<id>/tile/drop` | `player` anything, `sent` number or null, `tile` text or null, `x` number or null, `y` number or null |
| `/g/<id>/tile/remove` | `player` anything, `sent` number or null, `tile` text or null |
| `/g/<id>/tiles/clear` | `player` anything, `sent` number or null |
| `/ops/invites/create` | `count` whole number or null, `note` text or null |
| `/ops/invites/revoke` | `id` text or null |
| `/ops/reports/dismiss` | `id` text or null |
| `/ops/bots/host` | `on` true/false or null |
| `/ops/bots/add` | `id` text or null, `level` whole number or null |
| `/ops/bots/remove` | `id` text or null, `name` text or null |
| `/ops/games/visit` | `id` text or null |
| `/ops/games/end` | `id` text or null |
| `/ops/accounts/<action>` | `username` text or null |
| `/patches/set` | `name` text or null, `state` text or null |
| `/icons/undo` | `id` text or null |
| `/icons/handle` | `id` text or null, `action` text or null, `reply` text or null |
| `/icons/preview` | `id` text or null, `on` true/false or null |
| `/icons/save` | `element` text or null, `doc` object or null, `png` text or null |
| `/icons/propose` | `element` text or null, `note` text or null |
| `/icons/delete` | `element` text or null |
| `/create/combine` | `a` text or null, `b` text or null |
| `/create/recipe` | `a` text or null, `b` text or null, `name` text or null |
| `/create/delete` | `id` text or null |
| `/create/promote` | `id` text or null, `note` text or null |
| `/admin/handle` | `id` text or null, `action` text or null, `reply` text or null |
| `/admin/reopen` | `id` text or null |

## Live events

| Event | Fields |
|---|---|
| `snapshot` | `challenge` ChallengeInfo or null, `daily` DailyInfo or null, `puzzle` PuzzleInfo or null, `race` RaceInfo or null, `you` text, `now` whole number, `game` GameInfo, `genie` GenieStatus, `total` whole number, `elements` list of Element, `players` list of Seat, `tiles` list of Tile |
| `ping` | `now` whole number |
| `players` | `players` list of Seat |
| `cursor` | `pid` text, `x` number or null, `y` number or null |
| `tile_added` | `tile` Tile |
| `tile_grabbed` | `id` text, `pid` text |
| `tile_moved` | `id` text, `x` number, `y` number, `pid` text, `cx` number or null, `cy` number or null |
| `tile_dropped` | `id` text, `x` number, `y` number, `pid` text |
| `tile_removed` | `id` text |
| `tiles_cleared` | `pid` text, `name` text |
| `discovered` | `id` text, `label` text, `emoji` text, `credit` text or null, `pic` text or null, `by` text or null, `rarity` "common" / "uncommon" / "rare" / "epic" or null, `pid` text or null, `found` whole number, `total` whole number, `unlocked` whole number or null |
| `achievement` | `id` text, `icon` text, `title` text, `description` text |
| `challenge_done` | `target` Element, `streak` whole number |
| `daily_done` | `score` whole number, `reference` whole number or null, `target` Element |
| `race_won` | `name` text |
| `puzzle` | `code` text, `creator` text, `targets` list of Element, `goal_count` whole number or null, `combines` whole number, `max_combines` whole number or null, `seconds_left` whole number or null, `started` true/false, `won` true/false, `failed` true/false |
| `genie` | `status` GenieStatus, `used_by` UsedBy or null |
| `visitor` | `name` text, `elements` list of Element, `found` whole number, `total` whole number, `before` whole number |
| `emote` | `pid` text, `name` text, `emote` text |
| `ended` | `by` text, `saved` true/false, `awards` list of Award |
| `almanac` | `elements` list of Element, `level` whole number |

## Replies

| Request | Fields |
|---|---|
| `any refusal` | `error` text, `problems` list of Problem or null |
| `GET /games` | `games` list of GameSummary, `max_games` whole number, `multiplayer` Unlock |
| `POST /games` | `id` text, `url` text, `name` text |
| `POST /games/resume` | `id` text, `url` text, `name` text |
| `POST /solo/start` | `id` text, `url` text |
| `POST /prize/start` | `id` text, `url` text |
| `POST /daily/start` | `id` text, `url` text |
| `POST /g/<id>/join` | `token` text, `pid` text, `name` text |
| `POST /g/<id>/ticket` | `ticket` text |
| `POST /g/<id>/end` | `saved` true/false |
| `POST /g/<id>/combine` | `a` text, `b` text, `results` list of Element, `new` list of text, `tiles` list of Tile, `removed` list of text |
| `POST /g/<id>/tile/add` | `id` text, `element` text, `x` number, `y` number, `held_by` text or null |
| `POST /g/<id>/tile/grab` | (none) |
| `POST /g/<id>/tile/move` | (none) |
| `POST /g/<id>/tile/drop` | (none) |
| `POST /g/<id>/tile/remove` | (none) |
| `POST /g/<id>/tiles/clear` | `cleared` whole number |
| `POST /g/<id>/cursor` | (none) |
| `POST /g/<id>/emote` | (none) |
| `POST /g/<id>/genie` | `element` text, `results` list of Element, `new` list of text, `tiles` list of Tile, `genie` GenieStatus |
| `POST /g/<id>/hint` | `kind` "can_make" / "try" / "find", `result` Element or null, `pair` list of Element or null, `target` Element or null, `have` true/false or null, `starter` true/false or null, `recipe` list of RecipeElement or null, `hints_left` whole number or null |
| `POST /g/<id>/journal` | `elements` list of JournalEntry, `progress` Progress |

## Objects inside them

| Object | Fields |
|---|---|
| `ChallengeInfo` | `window` text, `target` Element, `colour` "green" / "yellow" / "orange" / "red", `closes_in` whole number, `done` true/false |
| `Element` | `id` text, `label` text, `emoji` text, `credit` text or null, `pic` text or null, `by` text or null, `rarity` "common" / "uncommon" / "rare" / "epic" or null |
| `DailyInfo` | `date` text, `tier` "easy" / "medium" / "hard", `target` Element, `reference` whole number or null, `starters` whole number, `done` whole number or null |
| `RaceInfo` | `id` text, `goal` text, `goal_count` whole number, `target` Element or null |
| `GameInfo` | `id` text, `name` text, `creator` text, `solo` true/false, `hints_left` whole number or null |
| `GenieStatus` | `available` true/false, `element` text or null, `unlocked` true/false or null, `left` whole number or null, `total` whole number or null, `next_in` whole number or null |
| `Seat` | `pid` text, `name` text, `color` text, `level` whole number or null |
| `Tile` | `id` text, `element` text, `x` number, `y` number, `held_by` text or null |
| `UsedBy` | `name` text, `element` Element |
| `Award` | `id` text, `icon` text, `title` text, `player` text, `detail` text |
| `Problem` | `field` text, `problem` text |
| `GameSummary` | `id` text, `name` text, `players` whole number, `max_players` whole number, `found` whole number, `total` whole number, `genie` GenieStatus, `recent` true/false, `private` true/false or null |
| `Unlock` | `unlocked` true/false, `earned` whole number, `needed` whole number, `reason` text |
| `RecipeElement` | `id` text, `label` text, `emoji` text, `credit` text or null, `pic` text or null, `by` text or null, `rarity` "common" / "uncommon" / "rare" / "epic" or null, `known` true/false |
| `JournalEntry` | `id` text, `label` text, `emoji` text, `credit` text or null, `pic` text or null, `by` text or null, `rarity` "common" / "uncommon" / "rare" / "epic" or null, `starter` true/false, `category` text, `note` text, `made_from` list of list of text, `used_in` list of list of text |
| `Progress` | `found` whole number, `total` whole number, `locked` whole number, `categories` list of CategoryCount |
| `CategoryCount` | `name` text, `found` whole number, `total` whole number |

Replies of the account, daily challenge, prize challenge, built challenge, race, drafts, icon and operations requests have no model yet.

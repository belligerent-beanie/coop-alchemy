# Browser behaviour: findings for the plan

2026-11-27. Phase 4 of the order in [DESIGN_models.md](DESIGN_models.md). This records what the game does **today**; the plan
comes in phase 4. **Nothing was changed.**

## How it was tested

Claude in Chrome against a throwaway server with its own data, on this PC. A relay between them could pass traffic, hold it
silently (connections open, nothing moving, as when WiFi quietly fails) or refuse it. One solo player. Not tested: phones,
shared games, several players, a server restart, a real WiFi switch-off (the browser kept reporting itself online here).

## Lost connection

| Case | What happened |
|------|---------------|
| Silent loss, 44 s | The connection dot stayed **green**. No message. A dropped tile sat on top of its partner, hiding it. Requests had no time limit and just waited |
| Silent loss ends | The old actions then ran: a grab completed after **61 s**, then the move and the combine |
| Refused connection | Dot turned red. A tile added then was lost after one retry, with the message **"Failed to fetch"** |
| Connection returns after refusal | Still **not reconnected 40 s** later |

Why, from the code:

- The server's keep-alive is a comment line, which the page cannot see, so the page cannot notice silence.
- Requests have no timeout.
- The reconnect wait doubles up to 60 s, and nothing listens for the browser's `online` event.
- The dot is the only connection sign.

A late combine is a risk in shared games: it could act on tiles after other players have moved on. This was not tested.

## Reload

| Case | What happened |
|------|---------------|
| Reload while connected | The workspace came back; the page finished loading in 0.34 s on this PC |
| Reload while disconnected | The browser's error page. The game is gone until the connection returns; there is no offline page |
| Cost of a reload | About 246 kB, 20 of 25 requests from the network |

The server sends no compression, and page files carry `no-cache` with no `ETag` or `Last-Modified`, so the browser downloads
them again every time.

## Resources

| Measure | 4 elements | All 629 elements |
|---------|-----------|------------------|
| Page elements | 218 to 235 | 3,155 (journal 3,817; collection view 4,550) |
| Script memory | 2.6 to 3.1 MB | 2.9 to 4.0 MB |
| Load, on this PC | 0.34 s | 0.29 s |
| Clearing the element search | not measured | 137 ms |
| Longest blocked stretch | not measured | 182 ms |

- Idle for 30 s (4 elements): one request besides the open event stream, no animation frames, no long tasks.
- With other players present, the code sends the pointer position up to 20 times a second, one request each (not measured).
- These are desktop numbers. Phones are slower, and a year of prizes would more than double the elements a veteran holds.

## Plan

### The five questions

| # | Question | Answer |
|---|----------|--------|
| 1 | How soon is a player told, and in what words? | Within about 10 s of silence, at once when the connection is refused. A banner: "Connection lost. Reconnecting… The board is paused." |
| 2 | Is an action made while disconnected dropped, retried or expired? | **Expired.** The page sends nothing while it knows it is offline, and the server refuses an action more than 10 s old. Pointer positions are ignored silently |
| 3 | How fast is reconnecting? | A first try after 1 to 2 s, then every 3 to 4.5 s; at once when the browser reports it is online or the tab comes back. A server that answers "busy" is still waited for |
| 4 | Own page for a reload without a connection? | **Your decision.** Recommended: yes, one small "no connection" page and nothing else cached (step B) |
| 5 | Budgets, and on which phone? | **Your decision.** Proposed in step D |

### Build order

| Step | What | Proof it works | State |
|------|------|----------------|-------|
| A | **Connection errors.** A heartbeat the page can see, a silence watchdog, banner and paused board, request time limits, server-side expiry, freeing held tiles on reconnect, fast reconnect, plain-language errors | `python net_check.py` (headless Chrome through a relay that goes silent or refuses) and the unit tests | Building now |
| B | **Reload while offline.** A service worker that only serves a "no connection, retrying" page when a page load fails. Needs HTTPS (the tunnel gives it; plain LAN addresses do not get the page). Must never cache the game itself, so updates keep arriving | A check that reloads with the relay refusing and sees our page; one that updates a file and sees the new one | Waiting for answer 4 |
| C | **Download size.** `ETag` on page files so an unchanged file costs one small request; compression for text if the host in front does not already add it | Repeat reload under 30 kB (246 kB today) | Planned |
| D | **Resource use.** Render the element list and journal only where visible (`content-visibility`), wait for a pause in typing before filtering | On Chrome with the processor slowed 4 times, standing in for a mid-range Android phone, with 1,300 elements: search under 100 ms, no blocked stretch over 100 ms | Waiting for answer 5 |
| E | **Shared-game traffic.** Measure pointer traffic with 6 players; lower the rate or batch if it matters. WebSockets stay with the scaling decision | Requests per second and delay with 6 players | Planned |
| F | **Real devices.** Wi-Fi off and on, Wi-Fi to mobile data, a locked phone, a server restart | A written run on one iPhone and one Android | Needs your phones |

### Choices made for step A (change any of them)

- **10 s** is the age at which an action is refused: long enough for a slow connection, short enough that nobody is surprised.
- The server stamps time itself and the page echoes it back, so a phone with a wrong clock is unaffected.
- A request without a stamp (an older open page, a bot) is accepted as before.
- Nothing new is stored about players.

"use strict";

// ---- constants and state --------------------------------------------------

const MIN_GAP_MS = 40;        // minimum time between cursor / move updates
const DRAG_THRESHOLD = 5;     // pixels before a press on the list counts as a drag
const LONG_PRESS_MS = 400;    // a finger held still this long on a tile or an element is a long press
const LONG_PRESS_SLOP = 10;   // pixels a finger may wander and still be holding

const $ = (id) => document.getElementById(id);

// This page is /g/<game-id>; everything it talks to lives under that prefix.
const GAME_ID = location.pathname.split("/")[2] || "";
const BASE = `/g/${GAME_ID}`;
const STORE_PREFIX = `alchemy:${GAME_ID}:`;
const workspace = $("workspace");
const cursorLayer = $("cursor-layer");
const sidebar = $("sidebar");
const itemsBox = $("items");
const tooltip = $("tooltip");

const me = { token: null, pid: null, name: null };
const elements = new Map();   // element id -> {id, label, emoji, by}
const itemEls = new Map();    // element id -> sidebar item node
const tiles = new Map();      // tile id -> {data: {id, element, x, y, held_by}, el}
const players = new Map();    // pid -> {pid, name, color}
const cursors = new Map();    // pid -> cursor node
let total = 0;
let source = null;
let rejoining = false;
let gameEnded = false;
let gameCreator = "";  // the username that started this game: only they can save it
let drag = null;              // active drag of a workspace tile
let itemDrag = null;          // active drag from the element list
let cursorShown = false;

// ---- helpers -----------------------------------------------------------------

const clamp01 = (v) => Math.min(1, Math.max(0, v));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// ---- the connection -------------------------------------------------------------------------------------------------------
// The server speaks on the event stream every 3 s. Silence means the connection is gone even if nothing says so (Wi-Fi often
// fails that way): the page then says so, pauses the board and keeps trying. Nothing is sent while it is gone, and every
// action carries the server's own time, so one that was stuck on the way is refused instead of happening much later.
const REQUEST_MS = 8000;      // a request still unanswered is given up
const TICKET_MS = 7000;
const SILENCE_MS = 9000;      // nothing heard for this long: the connection is gone
const OPENING_MS = 15000;     // the first message of a new stream may take this long on a slow link
const RETRY_MS = [3000, 4500]; // the longest wait between two tries to reconnect, picked at random in this range
const NOT_SENT = "No connection, so that was not done.";
const SENT_WHILE_LOST = new Set(["/ticket", "/join"]);   // what reconnecting needs
// Doing these twice is the same as doing them once, so they may be tried again; adding, combining, wishing and the like may not.
const REPEATABLE = new Set(["/cursor", "/tile/move", "/tile/grab", "/tile/drop", "/tile/remove", "/journal", "/join"]);
const CHANGES_BOARD = new Set(["/combine", "/tile/add", "/tile/grab", "/tile/drop", "/tile/remove", "/tiles/clear", "/genie"]);
let linkLost = false;
let serverClock = null;       // {server, at}: the server's time, and this page's clock when it was heard
let heardAt = 0;              // when the open stream last said anything
let streaming = false;        // the open stream has sent its first message
let attempt = 0;              // connect() calls so far: a later one cancels an earlier one still waiting

function setClock(now) {
  if (typeof now === "number") serverClock = { server: now, at: performance.now() };
}

/** One request with a time limit; resolves to [response, parsed body]. */
async function request(path, payload) {
  const control = new AbortController();
  const timer = setTimeout(() => control.abort(), path === "/ticket" ? TICKET_MS : REQUEST_MS);
  try {
    const res = await fetch(BASE + path, {
      method: "POST", headers: Auth.headers({ "Content-Type": "application/json" }), body: payload, signal: control.signal,
    });
    let data = {};
    try {
      data = await res.json();
    } catch (err) {
      if (control.signal.aborted) throw err;   // otherwise: a non-JSON error page
    }
    return [res, data];
  } catch (err) {
    if (!control.signal.aborted) throw err;
    Net.note(null);
    throw Object.assign(new Error(NO_CONNECTION), { offline: true, timedOut: true, cause: err });
  } finally {
    clearTimeout(timer);
  }
}

async function api(path, body = {}) {
  const refuse = () => Object.assign(new Error(NOT_SENT), { offline: true });
  if (linkLost && !SENT_WHILE_LOST.has(path)) throw refuse();
  const sent = serverClock ? { sent: Math.round(serverClock.server + performance.now() - serverClock.at) } : {};
  const payload = JSON.stringify({ ...body, ...sent, player: me.token });
  let res;
  let data;
  try {
    try {
      [res, data] = await request(path, payload);
    } catch (err) { // refused or cut, e.g. the server is reloading: try once more if a second go cannot do harm
      if (err.timedOut || !REPEATABLE.has(path)) throw err;
      await sleep(1500);
      if (linkLost && !SENT_WHILE_LOST.has(path)) throw refuse();
      [res, data] = await request(path, payload);
    }
  } catch (err) {
    // The server may or may not have done it. If the stream is alive, ask for the board again; if not, the watchdog will.
    if (CHANGES_BOARD.has(path) && !linkLost && performance.now() - heardAt < SILENCE_MS / 2) void connect();
    throw err;
  }
  if (!res.ok) {
    if (res.status === 401) { // the login session ended (server restarted, or the account was changed)
      Auth.clear();
      Auth.toLogin();
    }
    const err = new Error(data.error || `request failed (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return data;
}

/** Sends the most recent body only, one request at a time (for cursors and tile moves). */
class LatestSender {
  constructor(path) {
    this.path = path;
    this.busy = false;
    this.pending = null;
    this.waiters = [];
  }

  send(body) {
    this.pending = body;
    if (!this.busy) void this.pump();
  }

  async pump() {
    this.busy = true;
    while (this.pending) {
      const body = this.pending;
      this.pending = null;
      try {
        await api(this.path, body);
      } catch (_) { /* a lost position update is harmless */ }
      await sleep(MIN_GAP_MS);
    }
    this.busy = false;
    this.waiters.splice(0).forEach((resolve) => resolve());
  }

  idle() {
    return this.busy ? new Promise((resolve) => this.waiters.push(resolve)) : Promise.resolve();
  }
}


// Sharing my own pointer. The page only records where the pointer is; a timer sends the newest position at most 20
// times a second, skips a tick while the previous send is still on its way, never repeats a position, and sends nothing
// at all while I am alone in the room (prize challenges and races), since there is nobody to show it to.
const CURSOR_TICK_MS = 50;
let wantedCursor = null;   // the position to share next ({x, y}, or {x: null, y: null} to hide); null = nothing new
let lastSentCursor = null;
let cursorBusy = false;

function shareCursor(pos) {
  wantedCursor = pos;
}

async function sendCursorTick() {
  if (cursorBusy || wantedCursor === null || !me.token || linkLost) return;
  if (players.size <= 1) { // nobody else is here
    wantedCursor = null;
    lastSentCursor = null;
    return;
  }
  const pos = wantedCursor;
  wantedCursor = null;
  if (lastSentCursor && pos.x === lastSentCursor.x && pos.y === lastSentCursor.y) return;
  lastSentCursor = pos;
  cursorBusy = true;
  try {
    await api("/cursor", pos);
  } catch (_) { /* a lost position update is harmless: the next one replaces it */ } finally {
    cursorBusy = false;
  }
}

setInterval(sendCursorTick, CURSOR_TICK_MS);
const moveSender = new LatestSender("/tile/move");

function toast(message, kind = "") {
  const node = document.createElement("div");
  node.className = "toast" + (kind ? " " + kind : "");
  node.textContent = message;
  const box = $("toasts");
  box.appendChild(node);
  while (box.children.length > 4) box.firstElementChild.remove(); // keep a burst of events from covering the screen
  setTimeout(() => node.remove(), 3500);
}

function wsRect() {
  return workspace.getBoundingClientRect();
}

function inside(rect, x, y) {
  return x >= rect.left && x <= rect.right && y >= rect.top && y <= rect.bottom;
}

function animate(node, cls) {
  if (!node) return;
  node.classList.remove(cls);
  void node.offsetWidth; // restart the animation
  node.classList.add(cls);
  node.addEventListener("animationend", () => node.classList.remove(cls), { once: true });
}

// ---- elements (sidebar list) ---------------------------------------------------

function makeFace(el, tag) {
  const node = document.createElement(tag);
  const emoji = document.createElement("span");
  emoji.className = "emoji";
  const label = document.createElement("span");
  label.className = "label";
  node.append(emoji, label);
  setFace(node, el);
  return node;
}

function setFace(node, el) {
  applyImage(node, el);
  const glyph = node.querySelector(".emoji");
  glyph.textContent = el ? el.emoji : "";
  // Elements without an emoji show the first letter of their name in the picture slot (see the CSS).
  glyph.dataset.initial = el && el.label ? [...el.label][0].toUpperCase() : "";
  node.querySelector(".label").textContent = el ? el.label : "?";
}

function appendItem(el) {
  const node = makeFace(el, "div");
  node.classList.add("item");
  // The "art" box is the picture slot: it shows the emoji for now, and is the place
  // to put an <img> once elements have images.
  const art = document.createElement("div");
  art.className = "art";
  art.appendChild(node.querySelector(".emoji"));
  node.prepend(art);
  node.querySelector(":scope > img.pic")?.remove();  // setFace ran before the slot existed
  applyImage(node, el);
  node.dataset.element = el.id;
  node.dataset.rarity = el.rarity || "common";
  node.dataset.search = el.label.toLowerCase();
  if (el.credit) node.classList.add("player-made");   // a star in the corner; the tooltip says who proposed it
  node.addEventListener("pointerdown", onItemPointerDown);
  node.addEventListener("pointermove", onItemPointerMove);
  node.addEventListener("pointerup", onItemPointerUp);
  node.addEventListener("pointercancel", onItemPointerUp);
  node.hidden = !matchesFilter(node);
  insertSorted(itemsBox, node);
  itemEls.set(el.id, node);
}

function matchesFilter(node) {
  return node.dataset.search.includes($("filter").value.trim().toLowerCase());
}

function upsertElement(raw) {
  const el = { id: raw.id, label: raw.label, emoji: raw.emoji, by: raw.by ?? null, credit: raw.credit || "",
               rarity: raw.rarity || "common", pic: raw.pic || "" };
  const had = elements.has(el.id);
  elements.set(el.id, el);
  if (!had) appendItem(el);
  for (const t of tiles.values()) {
    if (t.data.element === el.id) setFace(t.el, el);
  }
  updateCounter();
  return el;
}

let race = null;        // {id, goal, goal_count, target} when this game is a racer's world
let raceTimer = null;
let challenge = null;   // {window, target, colour, closes_in, done} when this game is a prize run
let challengeCloses = 0;   // when its window closes, in this page's clock
let puzzle = null;      // {code, creator, targets, goal_count, ...} when this game is a built challenge
let puzzleEnds = null;  // when its time runs out, in this page's clock

let daily = null;       // {date, tier, target, reference, starters, done} when this game is a daily challenge attempt

/** A daily attempt: private, never saved, and scored by how many elements were unlocked. */
function setDaily(d) {
  daily = d;
  $("daily-bar").hidden = !d;
  if (!d) return;
  $("daily-target").textContent = `${d.target.emoji} ${d.target.label}`.trim();
  $("invite").hidden = true;
  $("hints").hidden = true;    // the server refuses them too
  $("end").textContent = "Leave";
  $("end-title").textContent = "Leave this attempt?";
  $("end-text").textContent = "You can come back to it from the home page today.";
  $("end-save").hidden = true;
  $("end-nosave").textContent = "Leave";
  $("end-cancel").textContent = "Keep trying";
}

function showDailyDone(score, reference) {
  daily.done = score;
  $("daily-count").textContent = `found with ${score} unlocked`;
  $("daily-done-text").textContent = `You found it after unlocking ${score} element${score === 1 ? "" : "s"}. The reference route unlocks ${reference}.`;
  if (!$("daily-done").open) $("daily-done").showModal();
}

function updateCounter() {
  if (daily && daily.done === null) $("daily-count").textContent = `${elements.size - daily.starters} unlocked so far`;
  $("count").textContent = `Found ${elements.size} / ${total}`;
}

function setRace(r) {
  race = r;
  $("race").hidden = !r;
  if (raceTimer) raceTimer.stop();
  if (!r) return;
  $("race-goal").textContent = r.goal === "target"
    ? `First to discover ${r.target.emoji} ${r.target.label}` : `First to reach ${r.goal_count} elements`;
  $("invite").hidden = true;   // a private world
  $("hints").hidden = true;    // no hints in a race (the server refuses them too)
  $("end").hidden = true;      // leaving goes through "Leave race"
  void pollRace();
  raceTimer = Net.poll(pollRace, 1500);
}

async function pollRace() {
  if (!race) return;
  try {
    const room = await Auth.fetch(`/races/${race.id}`);
    const me = Auth.user().toLowerCase();
    $("race-standings").textContent = room.state === "countdown" ? "Get ready…"
      : room.racers.map((r) => `${r.name.toLowerCase() === me ? "you" : r.name} ${r.count}`).join(" · ");
    if (room.state === "finished" && !$("race-done").open) {
      if (raceTimer) raceTimer.stop();
      const won = room.winner && room.winner.toLowerCase() === me;
      $("race-done-title").textContent = won ? "🏆 You won the race!" : `🏁 ${room.winner || "Nobody"} won the race`;
      $("race-done-text").textContent = room.racers.map((r) => `${r.name}: ${r.count}`).join(" · ");
      $("race-done-results").href = `/race/${race.id}`;
      $("race-done").showModal();
    }
  } catch (_) { /* the race ended or the network blipped; the next poll tries again */ }
}

$("race-leave").addEventListener("click", async () => {
  if (!window.confirm("Leave the race? You will be out of it.")) return;
  try { await Auth.fetch(`/races/${race.id}/leave`, {}); } catch (_) { /* already gone */ }
  location.href = "/";
});

function setChallenge(c) {
  challenge = c;
  $("challenge").hidden = !c;
  if (!c) return;
  challengeCloses = Date.now() + c.closes_in * 1000;
  $("challenge-target").textContent = `${c.target.emoji} ${c.target.label}`.trim();
  $("challenge-face").replaceChildren(difficultyFace(c.colour));
  paintChallengeTime();
  $("invite").hidden = true;   // a private run: nobody else can join it
  $("hints").hidden = true;    // no hints in a prize challenge (the server refuses them too)
  $("end").textContent = "Leave";
  $("end-title").textContent = "Leave this prize?";
  $("end-text").textContent = "What you have found stays in your Almanac. You can come back from the home page while the window is open.";
  $("end-save").hidden = true;
  $("end-nosave").textContent = "Leave";
  $("end-cancel").textContent = "Keep trying";
}

function paintChallengeTime() {
  if (!challenge) return;
  const left = Math.round((challengeCloses - Date.now()) / 1000);
  $("challenge-count").textContent = challenge.done ? "won ✓" : left > 0 ? `closes in ${timeLeft(left)}` : "closed";
}

setInterval(paintChallengeTime, 30000);

/** A challenge another player built: private, every try counts, and the play is kept by itself. */
function setPuzzle(p) {
  puzzle = p;
  $("puzzle").hidden = !p;
  if (!p) return;
  puzzleEnds = p.started && p.seconds_left !== null ? Date.now() + p.seconds_left * 1000 : null;
  $("puzzle-from").textContent = p.creator.toLowerCase() === Auth.user().toLowerCase() ? "Your challenge" : `From ${p.creator}`;
  paintPuzzle();
  $("invite").hidden = true;   // a private run: others play it through the challenge's own link
  $("hints").hidden = true;    // no hints in a challenge (the server refuses them too)
  $("end").textContent = "Leave";
  $("end-title").textContent = "Leave this challenge?";
  $("end-text").textContent = "Your play is kept: come back through the challenge's link. A time limit keeps running.";
  $("end-save").hidden = true;
  $("end-nosave").textContent = "Leave";
  $("end-cancel").textContent = "Keep trying";
}

function paintPuzzle() {
  if (!puzzle) return;
  const named = (t) => `${`${t.emoji} ${t.label}`.trim()}${elements.has(t.id) ? " ✓" : ""}`;
  $("puzzle-goal").textContent = puzzle.goal_count
    ? `Reach ${puzzle.goal_count} elements (${elements.size} so far)` : `Make ${puzzle.targets.map(named).join(", ")}`;
  const parts = [puzzle.max_combines ? `${puzzle.combines} / ${counted(puzzle.max_combines, "combination")}` : counted(puzzle.combines, "combination")];
  const left = puzzleEnds === null ? null : Math.max(0, Math.ceil((puzzleEnds - Date.now()) / 1000));
  if (left !== null) parts.push(`${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")} left`);
  else if (puzzle.seconds_left !== null) parts.push(`${timeLeft(puzzle.seconds_left)} from your first combination`);
  $("puzzle-count").textContent = puzzle.won ? "solved ✓" : puzzle.failed || left === 0 ? "over" : parts.join(" · ");
  if (left === 0 && !puzzle.won) showPuzzleEnd("Time's up");
}

function showPuzzleEnd(title) {
  if ($("puzzle-done").open) return;
  $("puzzle-done-title").textContent = title;
  $("puzzle-done-text").textContent = puzzle.won ? "You solved this challenge." : "The challenge page says whether you can try again.";
  $("puzzle-done-link").href = `/c/${puzzle.code}`;
  $("puzzle-done").showModal();
}

/** After joining or after a try: show where the challenge stands. */
function updatePuzzle(p) {
  setPuzzle(p);
  if (p && p.won) showPuzzleEnd("🎉 Solved!");
  else if (p && p.failed) showPuzzleEnd(puzzleEnds !== null && puzzleEnds <= Date.now() ? "Time's up" : "Out of tries");
}

setInterval(() => { if (puzzle && puzzleEnds !== null && !puzzle.won && !puzzle.failed) paintPuzzle(); }, 1000);

/** A solo game: private, saved after every discovery, so there is nothing to invite or to save. */
let solo = false;
function setSolo(on) {
  solo = on;
  if (!on) return;
  $("invite").hidden = true;
  $("end").textContent = "Leave";
  $("end-title").textContent = "Leave solo mode?";
  $("end-text").textContent = "Your progress is saved after every discovery. Solo carries on from here next time.";
  $("end-save").hidden = true;
  $("end-nosave").textContent = "Leave";
  $("end-cancel").textContent = "Stay";
}

function showChallengeDone(streak) {
  const target = challenge.target;
  const run = streak > 1 ? ` That makes ${streak} days in a row.` : "";
  $("challenge-done-text").textContent = `${`${target.emoji} ${target.label}`.trim()} is now a Prize Element in your Almanac.${run}`;
  challenge.done = true;
  paintChallengeTime();
  if (!$("challenge-done").open) $("challenge-done").showModal();
}

$("filter").addEventListener("input", () => {
  for (const node of itemEls.values()) node.hidden = !matchesFilter(node);
});

// ---- tooltip ------------------------------------------------------------------

function updateTooltip(e) {
  if (e.pointerType === "touch") { // there is no hovering with a finger
    tooltip.hidden = true;
    return;
  }
  const holder = drag || itemDrag ? null : e.target.closest?.("[data-element]");
  const el = holder ? elements.get(holder.dataset.element) : null;
  if (!el) {
    tooltip.hidden = true;
    return;
  }
  tooltip.replaceChildren();
  const title = document.createElement("div");
  title.textContent = `${el.emoji} ${el.label}`.trim();
  const by = document.createElement("div");
  by.className = "by";
  by.textContent = el.by === null ? "Starting element"
    : el.by === "" ? "Unlocked for free" : el.by === MR_ALCHEMY.name ? `A gift from ${MR_ALCHEMY.name}` : `Discovered by ${el.by}`;
  tooltip.append(title, by);
  if (el.credit) {
    const credit = document.createElement("div");
    credit.className = "by";
    credit.textContent = `★ Player recipe, proposed by ${el.credit}`;
    tooltip.append(credit);
  }
  tooltip.hidden = false;
  const w = tooltip.offsetWidth;
  const h = tooltip.offsetHeight;
  tooltip.style.left = Math.max(4, Math.min(e.clientX + 14, window.innerWidth - w - 4)) + "px";
  tooltip.style.top = Math.max(4, Math.min(e.clientY + 18, window.innerHeight - h - 4)) + "px";
}

// ---- players and the colour key -----------------------------------------------------

function setPlayers(list) {
  players.clear();
  for (const p of list) players.set(p.pid, p);

  const key = $("key");
  key.replaceChildren();
  const ordered = [...players.values()].sort((a, b) => (a.pid === me.pid ? -1 : b.pid === me.pid ? 1 : 0));
  for (const p of ordered) {
    const li = document.createElement("li");
    const dot = document.createElement("span");
    dot.className = "dot";
    dot.style.setProperty("--c", p.color);
    const name = document.createElement("span");
    name.textContent = p.name;
    li.dataset.pid = p.pid;
    li.append(dot, name);
    if (p.level) {
      const rank = document.createElement("span");
      rank.className = "level";
      rank.textContent = `Lv ${p.level}`;
      rank.title = `Almanac level ${p.level}`;
      li.append(rank);
    }
    if (p.pid === me.pid) {
      const you = document.createElement("span");
      you.className = "you";
      you.textContent = "(you)";
      li.append(you);
    } else {
      const flag = document.createElement("button");
      flag.type = "button";
      flag.className = "report";
      flag.textContent = "\u2691";
      flag.title = `Report ${p.name}`;
      flag.setAttribute("aria-label", `Report ${p.name}`);
      flag.addEventListener("click", () => openReport(p));
      li.append(flag);
    }
    key.appendChild(li);
    if (shownEmotes.has(p.pid)) paintEmote(p.pid);
  }

  for (const [pid, node] of cursors) {
    const p = players.get(pid);
    if (!p) {
      node.remove();
      cursors.delete(pid);
      cursorMotion.delete(pid);
    } else {
      paintCursor(node, p);
    }
  }
  for (const id of tiles.keys()) styleHeld(id);
}

// ---- remote cursors -------------------------------------------------------------

function paintCursor(node, player) {
  node.style.setProperty("--c", player.color);
  node.querySelector(".cursor-name").textContent = player.name;
}

function makeCursor(pid) {
  const node = document.createElement("div");
  node.className = "cursor";
  node.innerHTML =
    '<svg viewBox="0 0 18 22" aria-hidden="true"><path d="M2 2 L2 17 L6 13 L9.5 20 L12 19 L8.5 12.2 L14 12 Z" ' +
    'fill="currentColor" stroke="#fff" stroke-width="1.4" stroke-linejoin="round"/></svg>' +
    '<span class="cursor-name"></span>';
  const player = players.get(pid);
  if (player) paintCursor(node, player);
  cursorLayer.appendChild(node);
  cursors.set(pid, node);
  return node;
}

// A remote cursor glides to each new position instead of jumping, so 20 updates a second look smooth, and it fades out
// when its owner has stopped moving.
const CURSOR_SMOOTH_MS = 60;    // time constant of the glide
const CURSOR_IDLE_MS = 5000;    // a cursor that has not moved for this long fades out
const cursorMotion = new Map(); // pid -> {x, y, tx, ty, seen}: where it is drawn, where it is heading, when last heard of
let cursorFrameId = 0;
let cursorFrameAt = 0;

function moveCursor(pid, x, y) {
  if (pid === me.pid) return;
  let node = cursors.get(pid);
  if (x === null || y === null || x === undefined || y === undefined) {
    if (node) node.hidden = true;
    cursorMotion.delete(pid); // it reappears where it next shows up, rather than gliding in from where it left
    return;
  }
  if (!node) node = makeCursor(pid);
  let m = cursorMotion.get(pid);
  if (!m) {
    m = { x, y, tx: x, ty: y, seen: 0 };
    cursorMotion.set(pid, m);
    placeCursor(node, m);
  }
  m.tx = x;
  m.ty = y;
  m.seen = performance.now();
  node.hidden = false;
  node.classList.remove("idle");
  if (!cursorFrameId) {
    cursorFrameAt = performance.now();
    cursorFrameId = requestAnimationFrame(cursorFrame);
  }
}

function placeCursor(node, m) {
  node.style.left = m.x * 100 + "%";
  node.style.top = m.y * 100 + "%";
}

function cursorFrame(now) {
  const k = 1 - Math.exp(-Math.min(now - cursorFrameAt, 100) / CURSOR_SMOOTH_MS);
  cursorFrameAt = now;
  let moving = false;
  for (const [pid, m] of cursorMotion) {
    const node = cursors.get(pid);
    if (!node) continue;
    if (Math.abs(m.tx - m.x) < 0.0005 && Math.abs(m.ty - m.y) < 0.0005) {
      m.x = m.tx;
      m.y = m.ty;
    } else {
      m.x += (m.tx - m.x) * k;
      m.y += (m.ty - m.y) * k;
      moving = true;
    }
    placeCursor(node, m);
  }
  cursorFrameId = moving ? requestAnimationFrame(cursorFrame) : 0; // no frames at all while everyone is still
}

function fadeIdleCursors() {
  const now = performance.now();
  for (const [pid, m] of cursorMotion) {
    if (now - m.seen > CURSOR_IDLE_MS) cursors.get(pid)?.classList.add("idle");
  }
}

setInterval(fadeIdleCursors, 1000);

// ---- tiles ------------------------------------------------------------------------

function positionTile(id) {
  const t = tiles.get(id);
  t.el.style.left = t.data.x * 100 + "%";
  t.el.style.top = t.data.y * 100 + "%";
}

function styleHeld(id) {
  const t = tiles.get(id);
  if (!t) return;
  const holder = t.data.held_by;
  const other = holder && holder !== me.pid ? players.get(holder) : null;
  t.el.classList.toggle("held-other", Boolean(holder && holder !== me.pid));
  if (other) t.el.style.setProperty("--c", other.color);
}

function refreshHint() {
  workspace.classList.toggle("has-tiles", tiles.size > 0);
}

function addTile(data, pop = false) {
  removeTile(data.id);
  const el = makeFace(elements.get(data.element), "div");
  el.classList.add("tile");
  el.dataset.id = data.id;
  el.dataset.element = data.element;
  el.addEventListener("pointerdown", onTilePointerDown);
  el.addEventListener("pointermove", onTilePointerMove);
  el.addEventListener("pointerup", onTilePointerUp);
  el.addEventListener("pointercancel", onTilePointerUp);
  el.addEventListener("dblclick", (e) => duplicateTile(data.id, e.clientX, e.clientY));
  if (pop) el.classList.add("pop");
  workspace.appendChild(el);
  tiles.set(data.id, { data: { ...data }, el });
  positionTile(data.id);
  styleHeld(data.id);
  refreshHint();
}

function removeTile(id) {
  const t = tiles.get(id);
  if (!t) return;
  t.el.remove();
  tiles.delete(id);
  if (drag && drag.id === id) drag = null;
  refreshHint();
}

function clearAllTiles() {
  for (const id of [...tiles.keys()]) removeTile(id);
  drag = null;
}

function settle(id, x, y) {
  const t = tiles.get(id);
  if (!t) return;
  t.data.held_by = null;
  t.data.x = x;
  t.data.y = y;
  positionTile(id);
  styleHeld(id);
}

async function addNewTile(elementId, x, y) {
  try {
    addTile(await api("/tile/add", { element: elementId, x, y }), true);
  } catch (err) {
    toast(err.message, "error");
  }
}

/** A double click on a tile copies it, centred under the pointer (so it sits over the original). */
function duplicateTile(id, clientX, clientY) {
  const t = tiles.get(id);
  if (!t || t.data.held_by) return;
  const r = wsRect();
  void addNewTile(t.data.element, clamp01((clientX - r.left) / r.width), clamp01((clientY - r.top) / r.height));
}

// In the element list a click adds a tile, so the second click of a double click would add another: it is ignored.
const DOUBLE_CLICK_MS = 450;   // a second click on the same element this soon after the first…
const DOUBLE_CLICK_PX = 10;    // …and this close to it is part of a double click
let lastItemClick = null;      // {id, time, x, y}

function isSecondClick(last, id, e) {
  return last !== null && last.id === id && e.timeStamp - last.time < DOUBLE_CLICK_MS
    && Math.hypot(e.clientX - last.x, e.clientY - last.y) < DOUBLE_CLICK_PX;
}

/** The tile (other than `excludeId`) under a screen position, if it is free to combine with. */
function findTarget(clientX, clientY, excludeId) {
  for (const node of document.elementsFromPoint(clientX, clientY)) {
    const id = node.dataset && node.dataset.id;
    if (!id || id === excludeId || !node.classList.contains("tile")) continue;
    const t = tiles.get(id);
    if (t && !t.data.held_by) return id;
  }
  return null;
}

let highlighted = null;

function setTarget(id) {
  if (id === highlighted) return;
  if (highlighted && tiles.has(highlighted)) tiles.get(highlighted).el.classList.remove("target");
  highlighted = id;
  if (id && tiles.has(id)) tiles.get(id).el.classList.add("target");
}

function overSidebar(x, y) {
  return inside(sidebar.getBoundingClientRect(), x, y);
}

function applyCombine(res, ctx) {
  res.results.forEach(upsertElement);
  if (res.results.length === 0) {
    if (ctx.tileId && tiles.has(ctx.tileId)) {
      settle(ctx.tileId, ctx.x, ctx.y);
      animate(tiles.get(ctx.tileId).el, "shake");
    }
    if (tiles.has(ctx.targetId)) animate(tiles.get(ctx.targetId).el, "shake");
    toast("Nothing happens…");
    return;
  }
  res.removed.forEach(removeTile);
  res.tiles.forEach((t) => addTile(t, true));
}

// ---- dragging a tile on the workspace ---------------------------------------------------

function tileSpot(d, clientX, clientY) {
  const r = wsRect();
  return {
    x: clamp01((clientX - d.offX - r.left) / r.width),
    y: clamp01((clientY - d.offY - r.top) / r.height),
  };
}

function onTilePointerDown(e) {
  if (e.button !== 0 || drag || itemDrag) return;
  if (genieArmed) {
    e.preventDefault();
    const id = e.currentTarget.dataset.element;
    setTimeout(() => useGenie(id), 0);
    return;
  }
  const el = e.currentTarget;
  const id = el.dataset.id;
  const t = tiles.get(id);
  if (!t) return;
  if (t.data.held_by && t.data.held_by !== me.pid) {
    toast("Someone else is moving that tile");
    return;
  }
  e.preventDefault();
  const box = el.getBoundingClientRect();
  const d = {
    id,
    pointerId: e.pointerId,
    offX: e.clientX - (box.left + box.width / 2),
    offY: e.clientY - (box.top + box.height / 2),
    origX: t.data.x,
    origY: t.data.y,
    started: false, // becomes true once the pointer has moved far enough to count as a drag
    startX: e.clientX,
    startY: e.clientY,
    ready: false,
    failed: false,
    last: null,
    lastX: e.clientX,
    lastY: e.clientY,
  };
  drag = d;
  el.setPointerCapture(e.pointerId);
}

/** The pointer moved: now it is a drag, so take hold of the tile on the server (a plain click or double-click never does). */
function startTileDrag(d) {
  const t = tiles.get(d.id);
  if (!t) return;
  d.started = true;
  t.el.classList.add("dragging");
  tooltip.hidden = true;
  t.data.held_by = me.pid;
  d.grab = api("/tile/grab", { tile: d.id })
    .then(() => {
      d.ready = true;
      if (d.last) moveSender.send(d.last);
    })
    .catch((err) => {
      d.failed = true;
      cancelDrag(d, err.message);
    });
}

function cancelDrag(d, message) {
  if (drag === d) drag = null;
  const t = tiles.get(d.id);
  if (t) {
    if (t.data.held_by === me.pid) t.data.held_by = null;
    t.data.x = d.origX;
    t.data.y = d.origY;
    t.el.classList.remove("dragging");
    positionTile(d.id);
    styleHeld(d.id);
  }
  setTarget(null);
  sidebar.classList.remove("trash");
  if (message) toast(message, "error");
}

function onTilePointerMove(e) {
  const d = drag;
  if (!d || e.pointerId !== d.pointerId) return;
  const t = tiles.get(d.id);
  if (!t) return;
  if (!d.started) {
    if (Math.hypot(e.clientX - d.startX, e.clientY - d.startY) < DRAG_THRESHOLD) return;
    startTileDrag(d);
  }
  d.lastX = e.clientX;
  d.lastY = e.clientY;
  const { x, y } = tileSpot(d, e.clientX, e.clientY);
  t.data.x = x;
  t.data.y = y;
  positionTile(d.id);
  const trash = overSidebar(e.clientX, e.clientY);
  sidebar.classList.toggle("trash", trash);
  setTarget(trash ? null : findTarget(e.clientX, e.clientY, d.id));
  const r = wsRect();
  d.last = {
    tile: d.id,
    x,
    y,
    cx: clamp01((e.clientX - r.left) / r.width),
    cy: clamp01((e.clientY - r.top) / r.height),
  };
  if (d.ready) moveSender.send(d.last);
}

function onTilePointerUp(e) {
  const d = drag;
  if (!d || e.pointerId !== d.pointerId) return;
  drag = null;
  if (!d.started) return; // just a click: nothing was grabbed, so there is nothing to put down
  void finishTileDrag(d, e.type === "pointercancel" ? d.lastX : e.clientX, e.type === "pointercancel" ? d.lastY : e.clientY);
}

async function finishTileDrag(d, clientX, clientY) {
  const t = tiles.get(d.id);
  setTarget(null);
  sidebar.classList.remove("trash");
  if (!t) return;
  t.el.classList.remove("dragging");

  const trash = overSidebar(clientX, clientY);
  const targetId = trash ? null : findTarget(clientX, clientY, d.id);
  const { x, y } = tileSpot(d, clientX, clientY);

  await d.grab;
  if (d.failed) return;
  await moveSender.idle();
  if (!tiles.has(d.id)) return; // someone cleared the workspace meanwhile

  try {
    if (trash) {
      await api("/tile/remove", { tile: d.id });
      removeTile(d.id);
    } else if (targetId) {
      const res = await api("/combine", { a: d.id, b: targetId, x, y });
      applyCombine(res, { tileId: d.id, x, y, targetId });
    } else {
      await api("/tile/drop", { tile: d.id, x, y });
      settle(d.id, x, y);
    }
  } catch (err) {
    toast(err.message, "error");
    if (err.offline) { // nothing more can be said to the server: put the tile back, so that it does not hide another
      cancelDrag(d);
      return;
    }
    if (tiles.has(d.id)) {
      try {
        await api("/tile/drop", { tile: d.id, x, y });
      } catch (_) { /* already released or gone */ }
      settle(d.id, x, y);
    }
  }
}

// ---- dragging an element out of the list ------------------------------------------------------

function dropItemDrag() {
  if (!itemDrag) return;
  if (itemDrag.ghost) itemDrag.ghost.remove();
  itemDrag = null;
  setTarget(null);
}

function onItemPointerDown(e) {
  if (e.button !== 0 || drag || itemDrag) return;
  e.preventDefault();
  const item = e.currentTarget;
  if (genieArmed) {
    const id = item.dataset.element;
    setTimeout(() => useGenie(id), 0);
    return;
  }
  item.setPointerCapture(e.pointerId);
  itemDrag = { id: item.dataset.element, pointerId: e.pointerId, startX: e.clientX, startY: e.clientY, ghost: null };
}

function onItemPointerMove(e) {
  const d = itemDrag;
  if (!d || e.pointerId !== d.pointerId) return;
  if (e.pointerType === "touch" && !d.lifted) return; // a finger on the list scrolls it or taps; it drags only once a long press has lifted the element
  if (!d.ghost) {
    if (Math.hypot(e.clientX - d.startX, e.clientY - d.startY) < DRAG_THRESHOLD) return;
    d.ghost = makeFace(elements.get(d.id), "div");
    d.ghost.className = "tile ghost";
    document.body.appendChild(d.ghost);
    tooltip.hidden = true;
  }
  d.ghost.style.left = e.clientX + "px";
  d.ghost.style.top = e.clientY + "px";
  setTarget(inside(wsRect(), e.clientX, e.clientY) ? findTarget(e.clientX, e.clientY, null) : null);
}

function onItemPointerUp(e) {
  const d = itemDrag;
  if (!d || e.pointerId !== d.pointerId) return;
  itemDrag = null;
  setTarget(null);
  if (d.ghost) d.ghost.remove();
  e.currentTarget.classList.remove("lifted");
  if (e.type === "pointercancel") return;
  if (d.lifted && !d.ghost) { // held, then let go without dragging: show this element's page
    peekElement(d.id);
    return;
  }
  if (e.pointerType === "touch" && !d.lifted && Math.hypot(e.clientX - d.startX, e.clientY - d.startY) > 12) return; // a swipe, not a tap

  if (!d.ghost) { // a plain click or tap: drop a new tile somewhere near the middle
    if (isSecondClick(lastItemClick, d.id, e)) { lastItemClick = null; return; }   // the second click of a double click adds nothing
    lastItemClick = { id: d.id, time: e.timeStamp, x: e.clientX, y: e.clientY };
    void addNewTile(d.id, 0.3 + Math.random() * 0.4, 0.3 + Math.random() * 0.4);
    return;
  }
  const r = wsRect();
  if (!inside(r, e.clientX, e.clientY)) return;
  const x = clamp01((e.clientX - r.left) / r.width);
  const y = clamp01((e.clientY - r.top) / r.height);
  const targetId = findTarget(e.clientX, e.clientY, null);
  if (!targetId) {
    void addNewTile(d.id, x, y);
    return;
  }
  api("/combine", { element: d.id, b: targetId, x, y })
    .then((res) => applyCombine(res, { tileId: null, x, y, targetId }))
    .catch((err) => toast(err.message, "error"));
}

// ---- pointer sharing and tooltip (document level) ---------------------------------------------------

document.addEventListener("pointermove", (e) => {
  updateTooltip(e);
  if (drag || !me.token) return; // tile moves already carry the pointer position
  const r = wsRect();
  if (inside(r, e.clientX, e.clientY)) {
    shareCursor({ x: clamp01((e.clientX - r.left) / r.width), y: clamp01((e.clientY - r.top) / r.height) });
    cursorShown = true;
  } else if (cursorShown) {
    shareCursor({ x: null, y: null });
    cursorShown = false;
  }
});

// ---- reporting another player ----------------------------------------------------------------------

let reporting = null; // the player the dialog is about

function openReport(player) {
  reporting = player;
  $("report-who").textContent = player.name;
  $("report-note").value = "";
  $("report-error").textContent = "";
  $("report-dialog").showModal();
}

$("report-cancel").addEventListener("click", () => $("report-dialog").close());

$("report-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!reporting) return;
  $("report-error").textContent = "";
  try {
    await api("/report", { target: reporting.pid, reason: $("report-reason").value, note: $("report-note").value });
    $("report-dialog").close();
    toast("Thanks: the administrators have been told.");
  } catch (err) {
    $("report-error").textContent = err.message;
  }
});

// A finger has no "leaving the page": when it lifts, stop showing a cursor for it to the other players.
for (const type of ["pointerup", "pointercancel"]) {
  document.addEventListener(type, (e) => {
    if (e.pointerType === "touch" && cursorShown) {
      shareCursor({ x: null, y: null });
      cursorShown = false;
    }
  });
}

// ---- an element's page: long press on a phone, right-click on a laptop -----------------------------------
//
// Both open the journal on that element. On a phone, holding a tile for a moment opens it. Holding an element in the list
// "lifts" it: let go and its page opens, or keep going and drag it onto the board (the list scrolls only while you swipe).

let press = null;          // the long press being timed: {timer, id, item, holder, x, y, pointerId, ready}
let lastTouchAt = -Infinity;

function peekElement(id) {
  if (genieArmed || !id || !me.token) return;
  tooltip.hidden = true;
  void openJournalFor(id);
}

function cancelPress() {
  if (press && press.timer) clearTimeout(press.timer);
  press?.holder.classList.remove("lifted");
  press = null;
}

function onLongPress() {
  const p = press;
  if (!p) return;
  p.timer = null;
  if (p.item) {
    if (!itemDrag || itemDrag.pointerId !== p.pointerId) { press = null; return; }
    itemDrag.lifted = true;           // from here the finger drags the element instead of scrolling the list
    p.holder.classList.add("lifted");
    navigator.vibrate?.(15);
    return;
  }
  if (drag && drag.pointerId === p.pointerId && !drag.started) drag = null;   // nothing was grabbed: just stop treating it as a click
  else if (drag) { press = null; return; }                                    // a tile is already being dragged
  p.ready = true;                    // the page opens when the finger lifts (opening it under a held finger would click through)
  p.holder.classList.add("lifted");
  navigator.vibrate?.(15);
}

document.addEventListener("pointerdown", (e) => {
  if (e.pointerType !== "touch") return;
  lastTouchAt = performance.now();
  cancelPress();
  const holder = e.target.closest?.(".tile, .item");
  if (!holder || genieArmed) return;
  press = {
    id: holder.dataset.element, item: holder.classList.contains("item"), holder,
    x: e.clientX, y: e.clientY, pointerId: e.pointerId, timer: setTimeout(onLongPress, LONG_PRESS_MS),
  };
});

document.addEventListener("pointermove", (e) => {
  if (!press || e.pointerId !== press.pointerId) return;
  if (itemDrag?.lifted) return;       // already lifted: this movement is the drag
  if (Math.hypot(e.clientX - press.x, e.clientY - press.y) > LONG_PRESS_SLOP) cancelPress();
});

for (const type of ["pointerup", "pointercancel"]) {
  document.addEventListener(type, (e) => {
    if (!press || e.pointerId !== press.pointerId) return;
    const open = press.ready && type === "pointerup" ? press.id : null;
    cancelPress();
    if (open) peekElement(open);
  });
}

// Once an element is lifted the page must not scroll under the finger.
document.addEventListener("touchmove", (e) => {
  if (itemDrag?.lifted && e.cancelable) e.preventDefault();
}, { passive: false });

document.addEventListener("contextmenu", (e) => {
  const holder = e.target.closest?.(".tile, .item");
  if (!holder) return;
  e.preventDefault();   // never the browser's own menu here
  if (performance.now() - lastTouchAt < 1500) return;   // a touch long press is handled above; Android also sends this event
  if (itemDrag || drag) return;
  peekElement(holder.dataset.element);
});

// On a touch screen the board says how to play with fingers.
if (matchMedia("(pointer: coarse)").matches) {
  $("hint").textContent = "Tap an element below to add it, then drag one tile onto another to combine them.";
}

document.documentElement.addEventListener("mouseleave", () => {
  tooltip.hidden = true;
  if (cursorShown) {
    shareCursor({ x: null, y: null });
    cursorShown = false;
  }
});

// ---- server events ------------------------------------------------------------------------------

// ---- hints ---------------------------------------------------------------------------------

const hintResult = $("hint-result");

function chip(el, unknown = false) {
  const node = document.createElement("span");
  node.className = "chip" + (unknown ? " unknown" : "");
  node.textContent = `${el.emoji} ${el.label}`.trim();
  return node;
}

function say(...parts) {
  hintResult.className = "";
  hintResult.replaceChildren(...parts.map((p) => (typeof p === "string" ? document.createTextNode(p) : p)));
}

function note(text) {
  const node = document.createElement("span");
  node.className = "note";
  node.textContent = text;
  return node;
}

function showHint(h) {
  if (h.kind === "can_make") {
    if (!h.result) return say("Nothing new can be made from the elements you have.");
    return say("You can make ", chip(h.result), " with what you have.");
  }
  if (h.kind === "try") {
    if (!h.pair) return say("No combination of your current elements makes anything new.");
    return say("Try ", chip(h.pair[0]), " + ", chip(h.pair[1]));
  }
  if (h.starter) return say(chip(h.target), " is a starting element.");
  if (!h.recipe) return say("No recipe makes ", chip(h.target), ".");
  const [a, b] = h.recipe;
  const parts = [chip(a, !a.known), " + ", chip(b, !b.known), " → ", chip(h.target)];
  const missing = [a, b].filter((e, i, all) => !e.known && all.findIndex((o) => o.id === e.id) === i);
  if (missing.length) {
    parts.push(note(`You haven't discovered ${missing.map((e) => e.label).join(" or ")} yet.`));
  }
  return say(...parts);
}

async function askHint(kind, target) {
  const buttons = $("hints").querySelectorAll("button");
  buttons.forEach((b) => { b.disabled = true; });
  try {
    const answer = await api("/hint", { kind, target });
    if (typeof answer.hints_left === "number") hintsLeft = answer.hints_left;
    showHint(answer);
  } catch (err) {
    hintResult.className = "error";
    hintResult.textContent = err.message;
    if (/out of hints/.test(err.message)) hintsLeft = 0;
  } finally {
    buttons.forEach((b) => { b.disabled = false; });
    paintHintsLeft();
  }
}

document.querySelectorAll("[data-hint]").forEach((button) => {
  button.addEventListener("click", () => askHint(button.dataset.hint));
});

$("hint-find").addEventListener("submit", (e) => {
  e.preventDefault();
  void askHint("find", $("hint-target").value);
});

// ---- the genie ------------------------------------------------------------------------------

let genie = { available: false, unlocked: false, left: 0, total: 0 };
let genieArmed = false;

/** Shows the Djinn panel. It stays hidden until the Djinn is unlocked, then slides in (`reveal`) when that happens live. */
function setGenie(status, reveal = false) {
  genie = status;
  const wasHidden = $("genie").hidden;
  $("genie").hidden = !status.available;
  if (!status.available) return;
  if (wasHidden && reveal) {
    const panel = $("genie");
    panel.classList.remove("reveal");
    void panel.offsetWidth; // restart the animation if it ever plays twice
    panel.classList.add("reveal");
  }
  const use = $("genie-use");
  $("genie-status").textContent = `${status.left} wish${status.left === 1 ? "" : "es"} left`;
  $("genie-note").textContent = `Another wish after ${status.next_in} more discoveries.`;
  use.disabled = status.left <= 0;
  if (use.disabled) disarmGenie();
  else if (genieArmed) $("genie-note").textContent = "Click an element in the list, or a tile, to use the wish on it.";
}

function armGenie() {
  genieArmed = true;
  document.body.classList.add("genie-armed");
  $("genie-use").textContent = "Cancel";
  $("genie-note").textContent = "Click an element in the list, or a tile, to use the wish on it.";
}

function disarmGenie() {
  if (!genieArmed && $("genie-use").textContent === "Use a wish") return;
  genieArmed = false;
  document.body.classList.remove("genie-armed");
  $("genie-use").textContent = "Use a wish";
  if (genie.unlocked) $("genie-note").textContent = `Another wish after ${genie.next_in} more discoveries.`;
}

async function useGenie(elementId) {
  disarmGenie();
  const el = elements.get(elementId);
  if (!el) return;
  const message = `Use a Djinn wish on ${`${el.emoji} ${el.label}`.trim()}?\n\n` +
    "It is combined with every element discovered so far, and every result appears on the workspace. " +
    `${genie.left - 1} wish${genie.left - 1 === 1 ? "" : "es"} will be left.`;
  if (!window.confirm(message)) return;
  try {
    const res = await api("/genie", { element: elementId });
    res.results.forEach(upsertElement);
    res.tiles.forEach((t) => addTile(t, true));
    if (!res.results.length) toast("Nothing happens. That wish wasn't used.");
  } catch (err) {
    toast(err.message, "error");
  }
}

$("genie-use").addEventListener("click", () => (genieArmed ? disarmGenie() : armGenie()));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") disarmGenie();
});

// ---- the cat that clears the workspace ---------------------------------------------------

const SMOKE_PEAK_MS = 1000;  // smoke fully covers the workspace: the tiles vanish now
const SMOKE_LIFT_MS = 2000;  // smoke starts to clear
const SMOKE_END_MS = 2900;
let catBusy = false;

function div(className, style = {}) {
  const node = document.createElement("div");
  node.className = className;
  for (const [key, value] of Object.entries(style)) node.style.setProperty(key, value);
  return node;
}

const rand = (min, max) => min + Math.random() * (max - min);

function buildSmoke() {
  const smoke = div("smoke");
  const body = div("smoke-body");
  body.appendChild(div("smoke-fill"));
  for (let row = 0; row < 5; row++) {
    for (let col = 0; col < 6; col++) {
      body.appendChild(div("puff", {
        left: `${(col / 5) * 100 + rand(-6, 6)}%`,
        top: `${(row / 4) * 108 + rand(-5, 5)}%`,
        width: `${rand(30, 42)}%`,
        "animation-delay": `${rand(0, 900).toFixed(0)}ms`,
      }));
    }
  }
  smoke.appendChild(body);

  // Something is scuffling in the smoke: a darker blob with flickering motion lines around it...
  const brawl = div("brawl");
  for (let i = 0; i < 9; i++) {
    brawl.appendChild(div("ray", {
      "--a": `${i * 40 + rand(-12, 12)}deg`,
      "animation-delay": `${rand(0, 160).toFixed(0)}ms`,
    }));
  }
  smoke.appendChild(brawl);

  // ...and a few streaks that dart across the cloud.
  for (let i = 0; i < 12; i++) {
    smoke.appendChild(div("streak", {
      left: `${rand(8, 92)}%`,
      top: `${rand(10, 90)}%`,
      width: `${rand(50, 120)}px`,
      "--a": `${rand(0, 360)}deg`,
      "animation-delay": `${(SMOKE_PEAK_MS - 100 + rand(0, 800)).toFixed(0)}ms`,
      "animation-duration": `${rand(300, 550).toFixed(0)}ms`,
    }));
  }
  return smoke;
}

/** Smoke descends, `onPeak` clears the tiles while they are hidden, then the smoke lifts. */
function catSweep(onPeak, message = "") {
  if (message) toast(message);
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches || catBusy) {
    onPeak();
    if (!catBusy && !message) toast("🐈 The cat tidied up");
    return;
  }
  catBusy = true;
  const smoke = buildSmoke();
  workspace.appendChild(smoke);
  $("cat").classList.add("busy");
  setTimeout(onPeak, SMOKE_PEAK_MS);
  setTimeout(() => smoke.classList.add("lift"), SMOKE_LIFT_MS);
  setTimeout(() => {
    smoke.remove();
    $("cat").classList.remove("busy");
    catBusy = false;
  }, SMOKE_END_MS);
}

// ---- discovery moments: a sound and a flourish that grow with how rare the find is ---------------------------------

let soundOn = true;
try { soundOn = localStorage.getItem("alchemy-sound") !== "off"; } catch (_) { /* private window: sound stays on */ }
let audioContext = null;

/** A few quick notes (frequencies in Hz) from a synthesizer, so there are no sound files to download. */
function playNotes(notes, volume = 0.07) {
  if (!soundOn) return;
  try {
    audioContext = audioContext || new (window.AudioContext || window.webkitAudioContext)();
    if (audioContext.state === "suspended") audioContext.resume();
    const start = audioContext.currentTime + 0.01;
    notes.forEach((hz, i) => {
      const osc = audioContext.createOscillator();
      const amp = audioContext.createGain();
      const at = start + i * 0.085;
      osc.type = "triangle";
      osc.frequency.value = hz;
      amp.gain.setValueAtTime(0.0001, at);
      amp.gain.exponentialRampToValueAtTime(volume, at + 0.02);
      amp.gain.exponentialRampToValueAtTime(0.0001, at + 0.28);
      osc.connect(amp).connect(audioContext.destination);
      osc.start(at);
      osc.stop(at + 0.3);
    });
  } catch (_) { /* no audio on this device: the flourish is silent */ }
}

const RARITY_NOTES = {
  common: [660],
  uncommon: [660, 880],
  rare: [523, 659, 784],
  epic: [523, 659, 784, 1047, 1319],
};
const RARITY_NAME = { uncommon: "Uncommon find", rare: "Rare find!", epic: "Epic find!!" };
const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** A banner over the board and a burst of sparks. `mine` is whether this player made the find. */
function flourish(text, sub, rarity) {
  if (reducedMotion()) return;
  const box = document.createElement("div");
  box.className = `moment ${rarity}`;
  const title = document.createElement("div");
  title.className = "moment-title";
  title.textContent = text;
  const small = document.createElement("div");
  small.className = "moment-sub";
  small.textContent = sub;
  box.append(title, small);
  const sparks = rarity === "epic" ? 22 : rarity === "rare" ? 14 : 8;
  for (let i = 0; i < sparks; i++) {
    const spark = document.createElement("span");
    spark.className = "spark";
    spark.style.setProperty("--a", `${(360 / sparks) * i}deg`);
    spark.style.setProperty("--d", `${60 + Math.random() * 70}px`);
    box.appendChild(spark);
  }
  workspace.appendChild(box);
  setTimeout(() => box.remove(), 2600);
}

/** The sound and flourish for a find. You get the full treatment for your own; others' finds only when rare. */
function discoveryMoment(el, rarity, mine) {
  const big = rarity === "rare" || rarity === "epic";
  if (!mine && !big) return;
  playNotes(RARITY_NOTES[rarity] || RARITY_NOTES.common, mine ? 0.07 : 0.03);
  if (rarity !== "common") flourish(`${el.emoji} ${el.label}`.trim(), RARITY_NAME[rarity], rarity);
}

$("sound").addEventListener("click", () => {
  soundOn = !soundOn;
  try { localStorage.setItem("alchemy-sound", soundOn ? "on" : "off"); } catch (_) { /* not remembered */ }
  paintSound();
  playNotes([880]);
});
function paintSound() {
  $("sound").textContent = soundOn ? "🔊" : "🔇";
  $("sound").setAttribute("aria-pressed", String(soundOn));
}
paintSound();

// ---- emotes ------------------------------------------------------------------------------------------------------

let emoteList = [];
const shownEmotes = new Map();   // pid -> glyph currently shown next to that player's name

async function loadEmotes() {
  try {
    emoteList = (await Auth.fetch("/emotes")).emotes;
  } catch (_) { emoteList = []; }
  const picker = $("emote-picker");
  picker.replaceChildren(...emoteList.map((e) => {
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("role", "menuitem");
    button.title = e.label;
    button.setAttribute("aria-label", e.label);
    button.textContent = e.glyph;
    button.addEventListener("click", () => sendEmote(e.id));
    return button;
  }));
}

function closeEmotePicker() {
  $("emote-picker").hidden = true;
  $("emote-open").setAttribute("aria-expanded", "false");
}

async function sendEmote(id) {
  closeEmotePicker();
  try {
    await api("/emote", { emote: id });
  } catch (err) {
    if (!/a second/.test(err.message)) toast(err.message, "error");   // too fast: just ignore the extra tap
  }
}

$("emote-open").addEventListener("click", (e) => {
  e.stopPropagation();
  const picker = $("emote-picker");
  picker.hidden = !picker.hidden;
  $("emote-open").setAttribute("aria-expanded", String(!picker.hidden));
});
document.addEventListener("click", (e) => {
  if (!$("emote-picker").hidden && !e.target.closest("#emote-picker")) closeEmotePicker();
});

function paintEmote(pid) {
  const row = $("key").querySelector(`li[data-pid="${CSS.escape(pid)}"]`);
  if (!row) return;
  row.querySelector(".emote")?.remove();
  const glyph = shownEmotes.get(pid);
  if (!glyph) return;
  const bubble = document.createElement("span");
  bubble.className = "emote";
  bubble.textContent = glyph;
  row.appendChild(bubble);
}

// ---- solo hints: a balance of hints, with a short guide the first time -------------------------------------------------

let hintsLeft = null;   // null: unlimited hints (a shared game); a number in a solo game

function paintHintsLeft() {
  const note = $("hints-left");
  note.hidden = hintsLeft === null;
  $("hint-help").hidden = hintsLeft === null;
  $("hints").querySelector("summary").textContent = hintsLeft === null ? "💡 Hints" : `💡 Hints (${hintsLeft} left)`;
  if (hintsLeft !== null) {
    note.textContent = hintsLeft > 0
      ? `You have ${hintsLeft} hint${hintsLeft === 1 ? "" : "s"} left. A hint that finds nothing is free.`
      : "You are out of hints. Each new Almanac level gives you one more.";
  }
  $("hints").querySelectorAll("button[data-hint], #hint-find button").forEach((b) => { b.disabled = hintsLeft === 0; });
}

const TUTORIAL_PAGES = document.querySelectorAll("#hint-tutorial .tutorial-page");
let tutorialPage = 0;

function showTutorialPage(n) {
  tutorialPage = Math.max(0, Math.min(TUTORIAL_PAGES.length - 1, n));
  TUTORIAL_PAGES.forEach((page, i) => page.classList.toggle("off", i !== tutorialPage));
  $("hint-tutorial-step").textContent = `${tutorialPage + 1} of ${TUTORIAL_PAGES.length}`;
  $("hint-tutorial-back").classList.toggle("invisible", tutorialPage === 0);   // keeps its place, so Next never moves
  $("hint-tutorial-back").disabled = tutorialPage === 0;                       // and cannot be tabbed to while unseen
  const last = tutorialPage === TUTORIAL_PAGES.length - 1;
  $("hint-tutorial-next").hidden = last;
  $("hint-tutorial-done").hidden = !last;
}

function tutorialKey() {
  return `alchemy-hint-guide:${Auth.user().toLowerCase()}`;
}

function openHintTutorial() {
  showTutorialPage(0);
  if (!$("hint-tutorial").open) $("hint-tutorial").showModal();
}

function closeHintTutorial() {
  $("hint-tutorial").close();
  try { localStorage.setItem(tutorialKey(), "1"); } catch (_) { /* private window: the guide shows again next time */ }
  $("hints").open = true;   // point at the panel the guide just described
  $("hints").querySelector("summary").focus();   // a closed dialog hands focus back to nothing: put it on the panel instead
}

/** The first time an account opens a solo game, the hint guide appears by itself. */
function maybeShowHintTutorial() {
  if (takeGuide("hints")) { openHintTutorial(); return; }   // asked for on the Guides page
  if (hintsLeft === null || $("hint-tutorial").open) return;
  let seen = false;
  try { seen = localStorage.getItem(tutorialKey()) === "1"; } catch (_) { /* treat as not seen */ }
  if (!seen) openHintTutorial();
}

$("hint-help").addEventListener("click", openHintTutorial);
$("hint-tutorial-next").addEventListener("click", () => showTutorialPage(tutorialPage + 1));
$("hint-tutorial-back").addEventListener("click", () => showTutorialPage(tutorialPage - 1));
$("hint-tutorial-done").addEventListener("click", closeHintTutorial);
$("hint-tutorial").addEventListener("cancel", (e) => { e.preventDefault(); closeHintTutorial(); });   // Escape ends the guide too
$("hint-tutorial").addEventListener("keydown", (e) => {   // the arrow keys turn its pages, as in the other guides
  if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
  e.preventDefault();
  showTutorialPage(tutorialPage + (e.key === "ArrowRight" ? 1 : -1));
  $(tutorialPage === TUTORIAL_PAGES.length - 1 ? "hint-tutorial-done" : "hint-tutorial-next").focus();   // the button that was focused may now be hidden
});

// ---- Mr Alchemy -----------------------------------------------------------------------------------------------------
//
// A once-per-game visitor: the server unlocks 5 to 10 elements for the room at once and sends them in one "visitor" event; this plays
// the cutscene and lets the elements appear one at a time. Skippable, and a plain card for anyone who has asked for reduced motion.

const MR_ALCHEMY = { name: "Mr Alchemy", glyph: "🎩" };   // the look is a placeholder until he is designed
let visitorScene = null;                                   // the cutscene playing now: {skip()}

function playVisitor(d) {
  visitorScene?.skip();
  const overlay = $("visitor");
  const timers = [];
  const later = (ms, fn) => timers.push(setTimeout(fn, ms));
  const revealed = new Set();
  const reveal = (el) => {
    if (revealed.has(el.id)) return;
    revealed.add(el.id);
    upsertElement(el);
    const item = itemEls.get(el.id);
    if (item) {
      item.classList.add("new");
      setTimeout(() => item.classList.remove("new"), 3000);
    }
  };
  const finish = () => {
    timers.forEach(clearTimeout);
    d.elements.forEach(reveal);
    overlay.hidden = true;
    overlay.replaceChildren();
    overlay.className = "";
    visitorScene = null;
    updateCounter();
    if (typeof refreshJournal === "function") refreshJournal();
  };
  visitorScene = { skip: finish };

  const node = (tag, className, text = "") => {
    const n = document.createElement(tag);
    n.className = className;
    n.textContent = text;
    return n;
  };
  const title = node("div", "visitor-title", `You've been struck by ${MR_ALCHEMY.name}`);
  const sub = node("div", "visitor-sub", `${d.elements.length} new elements`);
  const chips = node("div", "visitor-chips");
  const skip = node("button", "visitor-skip", "Skip");
  skip.type = "button";
  skip.addEventListener("click", finish);

  if (reducedMotion()) {   // no flashing or movement: just say what happened, with the elements listed, until it is closed
    d.elements.forEach((el) => chips.appendChild(node("span", "visitor-chip", `${el.emoji} ${el.label}`.trim())));
    skip.textContent = "Close";
    overlay.className = "calm";
    overlay.replaceChildren(node("div", "visitor-hat", MR_ALCHEMY.glyph), title, sub, chips, skip);
    overlay.hidden = false;
    d.elements.forEach(reveal);
    return;
  }

  overlay.className = "";
  overlay.replaceChildren(node("div", "visitor-vignette"), node("div", "visitor-flash"), node("div", "visitor-hat", MR_ALCHEMY.glyph),
    title, sub, chips, skip);
  overlay.hidden = false;
  playNotes([98, 147, 196], 0.09);                       // a low rumble
  later(900, () => overlay.classList.add("struck"));     // the title lands
  later(900, () => playNotes([392, 494, 587, 784], 0.08));
  d.elements.forEach((el, i) => later(2600 + i * 430, () => {
    chips.appendChild(node("span", "visitor-chip", `${el.emoji} ${el.label}`.trim()));
    reveal(el);
    playNotes([523 + (i % 5) * 60], 0.04);
  }));
  const done = 2600 + d.elements.length * 430 + 1700;
  later(done, () => overlay.classList.add("leaving"));   // he vanishes
  later(done + 900, () => {
    finish();
    toast(`🎩 ${MR_ALCHEMY.name} left you ${d.elements.length} elements`);
  });
}

const handlers = {
  ping(d) {
    setClock(d.now);
  },

  visitor(d) {
    playVisitor(d);
  },

  ended({ by, saved, awards }) {
    gameEnded = true;
    if (source) source.close();
    hideOffline();
    forget();
    $("ended-title").textContent = "This game has ended";
    $("ended-text").textContent = `${by} ended the game. ` + (saved
      ? "It was saved: you can bring it back from the home page for 3 days."
      : "It was not saved.");
    $("end-dialog").open && $("end-dialog").close();
    const list = $("awards-list");
    list.replaceChildren(...(awards || []).map((a) => {
      const row = document.createElement("li");
      const head = document.createElement("strong");
      head.textContent = `${a.icon} ${a.title}: ${a.player}`;
      const detail = document.createElement("span");
      detail.className = "muted";
      detail.textContent = ` ${a.detail}`;
      row.append(head, detail);
      return row;
    }));
    $("awards").hidden = !(awards && awards.length);
    $("ended").hidden = false;
  },

  emote(d) {
    shownEmotes.set(d.pid, (emoteList.find((e) => e.id === d.emote) || {}).glyph || "");
    paintEmote(d.pid);
    setTimeout(() => {
      shownEmotes.delete(d.pid);
      paintEmote(d.pid);
    }, 4000);
  },

  achievement(d) {
    toast(`🏆 Achievement unlocked: ${d.icon} ${d.title}`);
    playNotes([523, 659, 784, 1047], 0.08);
    flourish(`${d.icon} ${d.title}`, "Achievement unlocked", "epic");
  },
  snapshot(s) {
    setClock(s.now);
    me.pid = s.you;
    gameCreator = s.game.creator || "";
    total = s.total;
    $("game-name").textContent = s.game.name;
    document.title = `${s.game.name} · Co-op Alchemy`;
    setGenie(s.genie);
    setChallenge(s.challenge);
    setDaily(s.daily);
    setRace(s.race);
    setSolo(s.game.solo === true);
    hintsLeft = typeof s.game.hints_left === "number" ? s.game.hints_left : null;
    paintHintsLeft();
    maybeShowHintTutorial();
    $("emote-open").hidden = !!(s.challenge || s.daily || s.puzzle || s.race || s.game.solo);   // emotes are for shared games
    if (!$("emote-open").hidden && !emoteList.length) void loadEmotes();
    clearAllTiles();
    elements.clear();
    itemEls.clear();
    itemsBox.replaceChildren();
    s.elements.forEach(upsertElement);
    for (const node of cursors.values()) node.remove();
    cursors.clear();
    cursorMotion.clear();
    setPlayers(s.players);
    s.tiles.forEach((t) => addTile(t));
    updateCounter();
    if (challenge && challenge.done) showChallengeDone(0);
    if (daily && daily.done !== null) showDailyDone(daily.done, daily.reference);
    updatePuzzle(s.puzzle);   // after the elements are in, so its goal can mark what is found
    if (typeof refreshJournal === "function") refreshJournal();
  },

  players(s) {
    setPlayers(s.players);
  },

  almanac(d) {
    const names = d.elements.map((e) => `${e.emoji || ""} ${e.label}`.trim()).join(", ");
    toast(`📖 Added to your Almanac: ${names}`);
  },

  discovered(d) {
    const el = upsertElement(d);
    if (d.unlocked) { // given to the whole room for reaching a milestone, not made by anyone
      toast(`🔓 ${d.unlocked} elements found: ${el.emoji} ${el.label} is unlocked!`.replace("  ", " "));
      const item = itemEls.get(el.id);
      if (item) {
        item.classList.add("new");
        setTimeout(() => item.classList.remove("new"), 3000);
      }
      if (typeof refreshJournal === "function") refreshJournal();
      return;
    }
    const who = d.pid === me.pid ? "You" : players.get(d.pid)?.name ?? el.by ?? "Someone";
    toast(`${who} discovered ${el.emoji} ${el.label}!`.replace("  ", " "));
    discoveryMoment(el, el.rarity, d.pid === me.pid);
    const item = itemEls.get(el.id);
    if (item) {
      item.classList.add("new");
      setTimeout(() => item.classList.remove("new"), 3000);
      if (d.pid === me.pid) item.scrollIntoView({ block: "nearest" });
    }
    if (total && elements.size >= total) toast("🎉 Every element has been discovered!");
    if (typeof refreshJournal === "function") refreshJournal();
  },

  cursor(d) {
    moveCursor(d.pid, d.x, d.y);
  },

  tile_added(d) {
    addTile(d.tile, true);
  },

  tile_grabbed(d) {
    const t = tiles.get(d.id);
    if (!t) return;
    t.data.held_by = d.pid;
    styleHeld(d.id);
  },

  tile_moved(d) {
    const t = tiles.get(d.id);
    if (!t) return;
    t.data.x = d.x;
    t.data.y = d.y;
    t.data.held_by = d.pid;
    positionTile(d.id);
    styleHeld(d.id);
    if (d.cx !== null && d.cx !== undefined) moveCursor(d.pid, d.cx, d.cy);
  },

  tile_dropped(d) {
    settle(d.id, d.x, d.y);
  },

  tile_removed(d) {
    removeTile(d.id);
  },

  genie(d) {
    const before = genie;
    setGenie(d.status, true);
    if (d.used_by) {
      const el = d.used_by.element;
      const who = d.used_by.name === me.name ? "You" : d.used_by.name;
      toast(`🧞 ${who} used a wish on ${el.emoji} ${el.label}`.replace("  ", " "));
    }
    if (d.status.unlocked && !before.unlocked) {
      toast(`🧞 The Djinn is unlocked: ${d.status.left} wishes!`);
    } else if (d.status.total > before.total) {
      toast("🧞 The Djinn earned another wish");
    }
  },

  race_won() {
    void pollRace();
  },

  puzzle(d) {
    updatePuzzle(d);
  },

  daily_done(d) {
    if (daily) showDailyDone(d.score, d.reference);
  },

  challenge_done(d) {
    if (challenge) showChallengeDone(d.streak);
  },

  tiles_cleared(d) {
    const who = d.name || players.get(d.pid)?.name || "Someone";
    catSweep(clearAllTiles, `🐈 ${who} sent the cat to clear the workspace`);
  },
};

let reconnectTimer = null;
let reconnectFailures = 0;   // in a row; reset when a stream sends its first message

/** Show the lost state and pause the board: whatever is half done is put back, and nothing more is sent. */
function linkDown() {
  if (linkLost || gameEnded) return;
  linkLost = true;
  $("offline").hidden = false;
  $("app").classList.add("paused");
  $("status").classList.remove("on");
  if (drag) cancelDrag(drag);
  dropItemDrag();
  wantedCursor = null;
  lastSentCursor = null;
}

function hideOffline() {
  linkLost = false;
  $("offline").hidden = true;
  $("app").classList.remove("paused");
}

/** The first message of a new stream arrived: the board it carries is the true one. */
function linkUp() {
  const wasLost = linkLost;
  streaming = true;
  reconnectFailures = 0;
  hideOffline();
  $("status").classList.add("on");
  letGo();
  if (wasLost) toast("Back online");
}

/** A page starting afresh has nothing in its hand: put down any tile the server still thinks it holds (the drop may have been
 *  lost with the old connection), so that others can move it. */
function letGo() {
  for (const [id, t] of tiles) {
    if (t.data.held_by !== me.pid || drag?.id === id) continue;
    const { x, y } = t.data;
    api("/tile/drop", { tile: id, x, y }).then(() => settle(id, x, y)).catch(() => { /* gone, or already free */ });
  }
}

/** Try connect() again: 1 to 2 s after the first failure, then every 3 to 4.5 s, and never before a wait the server itself
 *  asked for (a busy server), so a network that comes back is used within seconds. */
function reconnectLater() {
  clearTimeout(reconnectTimer);
  reconnectFailures += 1;
  const cap = RETRY_MS[0] + Math.random() * (RETRY_MS[1] - RETRY_MS[0]);
  reconnectTimer = setTimeout(connect, Math.max(Math.min(Net.backoff(reconnectFailures), cap), Net.serverWait()));
}

/** The open stream failed or went silent. */
function dropStream() {
  if (source) source.close();
  source = null;
  if (gameEnded) return;
  linkDown();
  reconnectLater();
}

setInterval(() => {   // a connection can die without a word: silence is the sign
  if (source && !gameEnded && !document.hidden && performance.now() - heardAt > (streaming ? SILENCE_MS : OPENING_MS)) dropStream();
}, 1000);

/** Try now if the board is waiting to reconnect (and the server did not ask us to wait). */
function retryNow() {
  if (!gameEnded && me.token && linkLost && !Net.serverWait()) void connect();
}

// Back in view (a laptop opened again, a tab switched to): look at once whether the stream is still alive.
document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  if (source && performance.now() - heardAt > SILENCE_MS) dropStream();
  retryNow();
});
window.addEventListener("online", () => { reconnectFailures = 0; retryNow(); });
window.addEventListener("offline", () => { if (source) dropStream(); });

/** Opens the event stream with a one-time ticket, so the player token never appears in a URL. */
async function connect() {
  clearTimeout(reconnectTimer);
  attempt += 1;
  const mine = attempt;
  if (source) source.close();
  source = null;
  let ticket;
  try {
    ticket = (await api("/ticket")).ticket;
  } catch (err) {
    if (gameEnded || mine !== attempt) return;
    if (err.status === 403 || err.status === 404) {
      void rejoin();         // the server no longer knows us (e.g. it restarted)
    } else {
      linkDown();            // busy or unreachable: keep trying
      reconnectLater();
    }
    return;
  }
  if (gameEnded || mine !== attempt) return;
  const stream = new EventSource(`${BASE}/events?ticket=${encodeURIComponent(ticket)}`);
  source = stream;
  streaming = false;
  heardAt = performance.now();
  for (const [name, handler] of Object.entries(handlers)) {
    stream.addEventListener(name, (e) => {
      if (stream !== source && name !== "ended") return;
      heardAt = performance.now();
      handler(JSON.parse(e.data));
      if (name === "snapshot") linkUp();
    });
  }
  // A ticket works once, so the browser's own retry cannot reuse it: close and ask for a fresh one.
  stream.onerror = () => { if (stream === source) dropStream(); };
}

// ---- joining ---------------------------------------------------------------------------------------

function remember() {
  try {
    sessionStorage.setItem(STORE_PREFIX + "token", me.token);
    sessionStorage.setItem(STORE_PREFIX + "name", me.name);
  } catch (_) { /* storage may be unavailable */ }
}

function forget() {
  try {
    sessionStorage.removeItem(STORE_PREFIX + "token");
  } catch (_) { /* ignore */ }
}

async function loadGameInfo() {
  try {
    const data = await Auth.fetch("/games");
    const game = data.games.find((g) => g.id === GAME_ID);
    if (game) {
      $("join-game").textContent = `${game.name}: ${game.players}/${game.max_players} players in`;
      document.title = `${game.name} · Co-op Alchemy`;
    } else {
      $("join-game").textContent = "This game isn't running.";
      $("join-form").querySelector("button[type=submit]").disabled = true;
    }
  } catch (_) { /* the form still works without this */ }
}

async function join() {
  const r = await api("/join"); // the server uses the logged-in username as the player's name
  me.token = r.token;
  me.pid = r.pid;
  me.name = r.name;
  remember();
}

function showApp() {
  $("join").hidden = true;
  $("app").hidden = false; // visible before connecting, so the layout has a real size
}

function showJoin(message = "") {
  if (source) source.close();
  source = null;
  hideOffline();
  me.token = null;
  cursorShown = false;
  wantedCursor = null;
  lastSentCursor = null;
  $("app").hidden = true;
  $("join").hidden = false;
  $("join-error").textContent = message;
}

async function rejoin() {
  if (rejoining) return;
  rejoining = true;
  try {
    await join();
    if (!linkLost) toast("Reconnected");   // otherwise "Back online" says so once the board is back
    void connect();
  } catch (err) {
    if (err.offline || err.status === 429 || err.status === 503) { // not a refusal: we cannot get through yet
      linkDown();
      reconnectLater();
      return;
    }
    forget();
    showJoin(`Lost connection to the server and could not rejoin (${err.message}).`);
  } finally {
    rejoining = false;
  }
}

$("join-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("join-error").textContent = "";
  try {
    await join();
    showApp();
    void connect();
  } catch (err) {
    $("join-error").textContent = err.message;
  }
});

$("invite").addEventListener("click", async () => {
  let base = location.origin;
  if (["localhost", "127.0.0.1", "[::1]"].includes(location.hostname)) {
    // "localhost" only works on this computer, so use the address other computers can reach.
    try { base = (await Auth.fetch("/lan")).base || base; } catch (_) { /* keep what we have */ }
  }
  const link = `${base}/g/${encodeURIComponent(GAME_ID)}`;
  if (await copyText(link)) toast("Invite link copied: " + link);
  else toast("Send this link to your friends: " + link);
});

async function endGame(save) {
  $("end-dialog").close();
  try {
    await api("/end", { save });
    // The "ended" event shows the same message (and the awards) to everyone, including us; this is only a fallback for it
    // not arriving.
    setTimeout(() => { if (!gameEnded) handlers.ended({ by: me.name, saved: save }); }, 1200);
  } catch (err) {
    toast(err.message, "error");
  }
}

$("end").addEventListener("click", () => {
  const maySave = !gameCreator || gameCreator.toLowerCase() === me.name.toLowerCase();
  $("end-save").hidden = solo || !maySave;
  $("end-note").textContent = solo ? "" : maySave ? "" : `Only ${gameCreator}, who started this game, can save it.`;
  $("end-dialog").showModal();
});
$("end-save").addEventListener("click", () => endGame(true));
$("end-nosave").addEventListener("click", () => endGame(false));
$("end-cancel").addEventListener("click", () => $("end-dialog").close());

$("cat").addEventListener("click", () => {
  if (catBusy) return;
  if (tiles.size && !window.confirm("Let the cat clear the shared workspace for everyone?")) return;
  catSweep(async () => {
    try {
      if (tiles.size) await api("/tiles/clear"); // the other players' cats sweep when they hear about it
      clearAllTiles();
    } catch (err) {
      toast(err.message, "error");
    }
  });
});

(function start() {
  if (!Auth.loggedIn()) {
    Auth.toLogin();
    return;
  }
  $("name").textContent = Auth.user();
  $("logout").addEventListener("click", () => Auth.logout());
  let token = null;
  let name = null;
  try {
    token = sessionStorage.getItem(STORE_PREFIX + "token");
    name = sessionStorage.getItem(STORE_PREFIX + "name");
  } catch (_) { /* ignore */ }
  const loaded = loadGameInfo();
  if (token && name === Auth.user()) { // page refresh: keep the same identity if the server still knows us
    me.token = token;
    me.name = name;
    showApp();
    void connect();
  } else if (["race-", "solo-", "daily-", "prize-", "custom-"].some((prefix) => GAME_ID.startsWith(prefix))) {
    // A racer's, solo player's or challenger's world is theirs alone and already open: no "Join" step.
    void loaded.then(() => $("join-form").requestSubmit());
  }
})();

// ---- new-version notice ------------------------------------------------------------------------
// The server's page files can change while a game is running; offer a reload instead of forcing one.

let pageVersion = null;

async function checkVersion() {
  try {
    const res = await fetch("/version", { cache: "no-store" });
    const { version } = await res.json();
    if (pageVersion === null) pageVersion = version;
    else if (version !== pageVersion) $("update").hidden = false;
  } catch (_) { /* offline or reloading: try again later */ }
}

$("update-reload").addEventListener("click", () => location.reload());
$("update-later").addEventListener("click", () => { $("update").hidden = true; pageVersion = null; void checkVersion(); });
void checkVersion();
Net.poll(checkVersion, 20000);

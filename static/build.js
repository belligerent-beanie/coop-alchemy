"use strict";
// The Build page: make a custom challenge, and keep the ones you made.

const $ = (id) => document.getElementById(id);

if (!Auth.loggedIn()) Auth.toLogin();

let known = new Map();   // what the player has found: id -> {id, label, emoji}
let starters = [];
let inventions = 0;

const shown = (el) => `${el.emoji} ${el.label}`.trim();

function make(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

/** The invented elements as they are in the form now: [{id, label, emoji}], only those with a name. */
function invented() {
  return [...document.querySelectorAll(".invention")].map((row) => ({
    id: `custom:${row.dataset.number}`,
    label: row.querySelector(".invention-name").value.trim(),
    emoji: row.querySelector(".invention-emoji").value.trim(),
  })).filter((e) => e.label);
}

/** Fills a <select> with what the player has found, and their inventions, keeping the choice if it is still there. */
function fill(select) {
  const chosen = select.value;
  const own = select.dataset.own === "no" ? [] : invented();
  const options = [new Option("Choose…", "")];
  for (const e of own) options.push(new Option(`${shown(e)} (yours)`, e.id));
  for (const e of known.values()) options.push(new Option(shown(e), e.id));
  select.replaceChildren(...options);
  select.value = options.some((o) => o.value === chosen) ? chosen : "";
}

function refill() {
  document.querySelectorAll("select.element").forEach(fill);
}

function picker(label, { own = true, value = "" } = {}) {
  const select = make("select", "element");
  select.setAttribute("aria-label", label);
  if (!own) select.dataset.own = "no";
  fill(select);
  select.value = value;
  return select;
}

function removable(node) {
  const remove = make("button", "link", "Remove");
  remove.type = "button";
  remove.addEventListener("click", () => { node.remove(); refill(); });
  node.append(remove);
  return node;
}

function addTarget() {
  if ($("targets").children.length >= 3) return;
  const row = make("div", "pick-row");
  row.append(picker("Element to make"));
  $("targets").append($("targets").children.length ? removable(row) : row);
}

function addStart(value = "") {
  const row = make("div", "pick-row");
  row.append(picker("Starting element", { value }));
  $("starting").append($("starting").children.length ? removable(row) : row);
}

function addInvention() {
  if (document.querySelectorAll(".invention").length >= 10) return;
  inventions += 1;
  const row = make("div", "invention pick-row");
  row.dataset.number = String(inventions);
  const emoji = make("input", "invention-emoji");
  emoji.maxLength = 8;
  emoji.size = 3;
  emoji.placeholder = "🔥";
  emoji.setAttribute("aria-label", "Its emoji");
  const name = make("input", "invention-name");
  name.maxLength = 64;
  name.placeholder = "Name";
  name.setAttribute("aria-label", "Its name");
  name.addEventListener("change", refill);
  const a = picker("First ingredient");
  a.classList.add("invention-a");
  const b = picker("Second ingredient");
  b.classList.add("invention-b");
  row.append(emoji, name, make("span", "muted", "made from"), a, make("span", "", "+"), b);
  $("inventions").append(removable(row));
}

function addProof() {
  const row = make("div", "pick-row proof-row");
  row.append(picker("First ingredient"), make("span", "", "+"), picker("Second ingredient"));
  $("proof").append(removable(row));
}

const values = (box) => [...box.querySelectorAll("select.element")].map((s) => s.value).filter(Boolean);
const choice = (name) => document.querySelector(`input[name="${name}"]:checked`).value;
const positive = (id) => ($(id).value.trim() === "" ? null : Math.round(Number($(id).value)));

/** What the server is sent. */
function challengeFields() {
  const counting = choice("goal") === "count";
  const playbook = choice("start") === "playbook";
  const elements = invented();
  const recipes = [...document.querySelectorAll(".invention")].map((row) => ({
    a: row.querySelector(".invention-a").value, b: row.querySelector(".invention-b").value, result: `custom:${row.dataset.number}`,
  })).filter((r) => r.a && r.b && elements.some((e) => e.id === r.result));
  const minutes = positive("limit-minutes");
  return {
    targets: counting ? [] : values($("targets")),
    goal_count: counting ? positive("goal-count") : null,
    enable_solo_playbook: playbook,
    starting_elements: playbook ? null : values($("starting")),
    custom_elements: elements,
    custom_recipes: recipes,
    limits: { combines: positive("limit-combines"), seconds: minutes === null ? null : minutes * 60 },
    proof_route: [...document.querySelectorAll(".proof-row")].map((row) => values(row)).filter((pair) => pair.length === 2),
    allow_retry: $("retry").checked,
  };
}

async function copyLink(entry) {
  const link = new URL(entry.url, location.origin).href;
  const ok = await copyText(link);
  $("mine-message").textContent = ok ? `Link copied: ${link}` : `Send this link to your friends: ${link}`;
  try { await Auth.fetch("/build/shared", { id: entry.id }); } catch (_) { /* the link is copied; only the count is missed */ }
}

function mineRow(entry) {
  const item = make("li", "game");
  const open = make("a", "", entry.summary);
  open.href = entry.url;
  const copy = make("button", "btn", "Copy link");
  copy.type = "button";
  copy.addEventListener("click", () => copyLink(entry));
  const remove = make("button", "link", "Delete");
  remove.type = "button";
  remove.addEventListener("click", async () => {
    if (!window.confirm("Delete this challenge? Its link stops working and saved play of it is removed.")) return;
    try { await Auth.fetch("/build/delete", { id: entry.id }); } catch (err) { $("mine-message").textContent = err.message; }
    void load();
  });
  item.append(open, " ", copy, " ", remove);
  return item;
}

async function load() {
  const data = await Auth.fetch("/build/data");
  $("locked").hidden = data.unlocked;
  $("builder").hidden = !data.unlocked;
  $("locked-needed").textContent = String(data.needed);
  $("locked-size").textContent = String(data.almanac_size);
  known = new Map(data.elements.map((e) => [e.id, e]));
  starters = data.starters;
  $("mine-section").hidden = !data.unlocked && !data.mine.length;
  $("mine").replaceChildren(...data.mine.map(mineRow));
  $("mine-empty").hidden = data.mine.length > 0;
  $("mine-count").textContent = `${data.mine.length} / ${data.max}`;
  if (!$("targets").children.length) {
    addTarget();
    for (const id of starters) addStart(id);
  }
  refill();
}

$("add-target").addEventListener("click", addTarget);
$("add-start").addEventListener("click", () => addStart());
$("add-invention").addEventListener("click", addInvention);
$("add-proof").addEventListener("click", addProof);
document.querySelectorAll('input[name="goal"]').forEach((radio) => radio.addEventListener("change", () => {
  const counting = choice("goal") === "count";
  $("start-playbook").disabled = counting;   // a count needs fixed starting elements
  if (counting) document.querySelector('input[name="start"][value="chosen"]').checked = true;
}));

$("builder").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("build-error").textContent = "";
  try {
    const made = await Auth.fetch("/build/create", challengeFields());
    $("proof").replaceChildren();
    $("proof-box").hidden = true;
    await load();
    await copyLink(made);
    $("mine-section").scrollIntoView({ behavior: "smooth" });
  } catch (err) {
    $("build-error").textContent = err.message;
    if (/proof/.test(err.message)) {
      $("proof-box").hidden = false;
      if (!$("proof").children.length) addProof();
    }
  }
});

load().catch((err) => { $("build-error").textContent = err.message; });

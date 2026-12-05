"use strict";
// The Tent: the Nerd Council, the Ancient Table, the pages you hold and your record. See DESIGN_nerd_council.md.

const $ = (id) => document.getElementById(id);

if (!Auth.loggedIn()) Auth.toLogin();

const SLOTS = ["left", "right", "bottom"];
let tent = null;

const shown = (el) => `${el.emoji} ${el.label}`.trim();

function make(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

/** A nerd's figure. A designer's picture for one nerd goes in static/nerds/<id>.svg; every other nerd uses figure.svg. */
function figure(nerd) {
  const img = make("img", "nerd-figure");
  img.alt = "";
  img.width = 60;
  img.height = 100;
  img.src = `/static/nerds/${encodeURIComponent(nerd.id)}.svg`;
  img.addEventListener("error", () => {
    if (!img.src.endsWith("/figure.svg")) img.src = "/static/nerds/figure.svg";
  }, { once: true });
  return img;
}

function renderNerds() {
  const list = $("nerds");
  list.replaceChildren();
  for (const nerd of tent.nerds) {
    const item = make("li", "nerd");
    item.append(figure(nerd));
    const body = make("div", "nerd-body");
    body.append(make("strong", "", nerd.name), make("p", "nerd-speech", `“${nerd.greeting}”`));
    const articles = make("div", "nerd-articles");
    for (const a of nerd.articles) {
      const button = make("button", "btn", a.submitted ? `${shown(a.element)} ✓` : `Show them ${shown(a.element)}`);
      button.type = "button";
      button.disabled = a.submitted;
      button.addEventListener("click", () => submit(nerd, a.element));
      articles.append(button);
    }
    if (!nerd.articles.length) articles.append(make("span", "muted", "Bring them something they love."));
    body.append(articles);
    item.append(body);
    list.append(item);
  }
  const seats = tent.nerds.length;
  if (seats < 5) $("council-message").textContent ||= `${seats} of 5 seats taken.`;
}

function fillPickers() {
  for (const slot of SLOTS) {
    const select = $(`pick-${slot}`);
    const chosen = select.value;
    const options = [new Option("Choose…", "")];
    for (const e of tent.owned) options.push(new Option(shown(e), e.id));
    select.replaceChildren(...options);
    select.value = options.some((o) => o.value === chosen) ? chosen : "";
  }
  drawSlots();
}

function drawSlots() {
  const label = new Map(tent.owned.map((e) => [e.id, e]));
  for (const slot of SLOTS) {
    const e = label.get($(`pick-${slot}`).value);
    $(`text-${slot}`).textContent = e ? e.emoji || e.label.slice(0, 2) : "";
  }
}

function renderPages() {
  const list = $("pages");
  list.replaceChildren();
  $("pages-count").textContent = tent.pages.length ? `(${tent.pages.length})` : "";
  if (!tent.pages.length) list.append(make("li", "muted", "None yet. Show a nerd something they love."));
  for (const page of tent.pages) {
    const item = make("li", "tent-page");
    const result = page.made ? shown(page.result) : "❔ a combination you have not made yet";
    item.append(make("strong", "", result), make("span", "muted", ` · from ${shown(page.article)}`));
    const hint = make("div", "tent-page-hint", `One of the three: ${shown(page.shown)} `);
    const use = make("button", "btn", "Put it on the table");
    use.type = "button";
    use.addEventListener("click", () => {
      const free = SLOTS.find((s) => !$(`pick-${s}`).value) || SLOTS[0];
      $(`pick-${free}`).value = page.shown.id;
      drawSlots();
    });
    hint.append(use);
    item.append(hint);
    list.append(item);
  }
}

function renderRecord() {
  const t = tent.totals;
  const rows = [`Nerds met: ${t.nerds} of 5`, `Articles shown: ${t.submitted}`, `Pages held: ${t.pages}`, `Triple combinations made: ${t.made}`];
  const made = tent.pages.filter((p) => p.made).map((p) => shown(p.result));
  $("record").replaceChildren(...rows.map((r) => make("li", "", r)),
    ...(made.length ? [make("li", "", `Made: ${made.join(", ")}`)] : []));
}

function render(next) {
  tent = next;
  $("locked").hidden = tent.unlocked;
  $("open").hidden = !tent.unlocked;
  if (!tent.unlocked) return;
  renderNerds();
  fillPickers();
  renderPages();
  renderRecord();
}

async function submit(nerd, article) {
  $("tent-error").textContent = "";
  try {
    const reply = await Auth.fetch("/tent/submit", { nerd: nerd.id, article: article.id });
    $("council-message").textContent = reply.page
      ? "They murmur among themselves, then hand you a page from the Ancient Book of Triple Combos."
      : "They murmur among themselves... and ask you to come back later. The council is still discussing it.";
    render(reply.tent);
  } catch (err) {
    $("tent-error").textContent = err.message;
  }
}

async function tryTable() {
  $("tent-error").textContent = "";
  $("text-result").textContent = "";
  const ingredients = SLOTS.map((s) => $(`pick-${s}`).value);
  if (ingredients.some((x) => !x)) {
    $("table-message").textContent = "Put something in all three squares.";
    return;
  }
  try {
    const reply = await Auth.fetch("/tent/table", { ingredients });
    if (!reply.made) {
      $("table-message").textContent = "Nothing happens.";
    } else {
      $("text-result").textContent = reply.made.emoji || reply.made.label.slice(0, 2);
      $("table-message").textContent = reply.new
        ? `The gilded square glows: ${shown(reply.made)}! It joins your Almanac.`
        : `${shown(reply.made)}, again. You already have it.`;
    }
    const made = reply.made;
    render(reply.tent);
    if (made) $("text-result").textContent = made.emoji || made.label.slice(0, 2);
  } catch (err) {
    $("table-message").textContent = "";
    $("tent-error").textContent = err.message;
  }
}

SLOTS.forEach((s) => $(`pick-${s}`).addEventListener("change", drawSlots));
$("try").addEventListener("click", tryTable);

Auth.fetch("/tent/data").then(render).catch((err) => { $("tent-error").textContent = err.message; });

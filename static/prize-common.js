"use strict";

// Small helpers shared by the home page and the game page for the prize challenges.

// How hard a prize is for the player, as the server colours it. The mouth alone tells the four apart.
const PRIZE_FACES = {
  green: { label: "Easy", mouth: "M7 14q5 6 10 0" },
  yellow: { label: "Medium", mouth: "M8 15q4 3 8 0" },
  orange: { label: "Hard", mouth: "M8 17q4 -3 8 0" },
  red: { label: "Very hard", mouth: "M7 18q5 -7 10 0" },
};

/** The face and word for a difficulty colour, as a <span>. */
function difficultyFace(colour) {
  const info = PRIZE_FACES[colour] || PRIZE_FACES.red;
  const box = document.createElement("span");
  box.className = `mood mood-${colour}`;
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  for (const [tag, attributes] of [["circle", { cx: 12, cy: 12, r: 10.5 }], ["path", { d: "M8.5 9h0.01M15.5 9h0.01" }], ["path", { d: info.mouth }]]) {
    const node = document.createElementNS(ns, tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value));
    svg.append(node);
  }
  const word = document.createElement("span");
  word.textContent = info.label;
  box.title = `Difficulty for you: ${info.label}`;
  box.append(svg, word);
  return box;
}

/** "5 h 12 min", "12 min" or "less than a minute". */
function timeLeft(seconds) {
  const minutes = Math.floor(seconds / 60);
  if (minutes < 1) return "less than a minute";
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

/** "1 combination", "3 combinations". */
function counted(number, word) {
  return `${number} ${word}${number === 1 ? "" : "s"}`;
}

/** Copies text; browsers only allow the clipboard API on secure pages, so fall back to the old way. */
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (_) { /* not allowed here: try the fallback */ }
  const box = document.createElement("textarea");
  box.value = text;
  box.setAttribute("readonly", "");
  box.style.cssText = "position:fixed;left:-1000px;top:0";
  document.body.appendChild(box);
  box.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (_) { /* ignore */ }
  box.remove();
  return ok;
}

/** "💧 Water + 🔥 Fire → ♨️ Steam" as an <li>, from a route step ({a, b, makes}). */
function routeItem(step) {
  const name = (el) => `${el.emoji} ${el.label}`.trim();
  const li = document.createElement("li");
  li.textContent = `${name(step.a)} + ${name(step.b)} → ${step.makes.map(name).join(", ")}`;
  return li;
}

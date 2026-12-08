"use strict";

// The daily challenge's card on the home page (el comes from home.js, routeItem from prize-common.js).
// Only the player's own numbers are shown: no boards.

const TIERS_SHOWN = { easy: "🟢 Easy", medium: "🟡 Medium", hard: "🔴 Hard" };

function dailyButton(label, onClick) {
  const button = el("button", "", label);
  button.type = "button";
  button.addEventListener("click", onClick);
  return button;
}

function dailyRoute(route) {
  const box = el("details");
  const list = el("ol");
  list.append(...route.map(routeItem));
  box.append(el("summary", "", "A good route"), list);
  return box;
}

function tierBlock(d, t) {
  const box = el("div", "tier");
  const head = el("div", "tier-head");
  head.append(el("strong", "", TIERS_SHOWN[t.tier]), el("span", "tier-target", `${t.target.emoji} ${t.target.label}`.trim()));
  const best = t.best === null ? "Not finished yet" : `Your best: ${t.best}`;
  const left = d.attempts_max - t.attempts_used;
  const meta = el("p", "muted", `Reference ${t.reference} · ${best} · ${left} attempt${left === 1 ? "" : "s"} left`);
  const row = el("p", "home-links");
  if (t.running) row.append(dailyButton("Carry on", () => startDaily(t.tier, false)));
  else if (left > 0) row.append(dailyButton("Play", () => startDaily(t.tier, false)));
  if (t.running && left > 0) row.append(dailyButton("Start again", () => startDaily(t.tier, true)));
  if (!t.route) row.append(dailyButton("Give up and show a route", () => revealRoute(t.tier)));
  box.append(head, meta, row);
  if (t.route) box.append(dailyRoute(t.route));
  return box;
}

async function loadDaily() {
  try {
    const d = await Auth.fetch("/daily");
    $("daily").hidden = false;
    $("daily-date").textContent = d.date;
    const streak = $("daily-streak");
    streak.hidden = d.streak.current < 1;
    streak.textContent = `🔥 ${d.streak.current}`;
    $("daily-tiers").replaceChildren(...d.tiers.map((t) => tierBlock(d, t)));
  } catch (err) {
    $("daily-error").textContent = err.message;
  }
}

async function startDaily(tier, fresh) {
  $("daily-error").textContent = "";
  try {
    location.href = (await Auth.fetch("/daily/start", { tier, fresh })).url;
  } catch (err) {
    $("daily-error").textContent = err.message;
    void loadDaily();
  }
}

let armedReveal = null;   // showing a route uses up today's attempts, so it takes a second press

async function revealRoute(tier) {
  if (armedReveal !== tier) {
    armedReveal = tier;
    $("daily-error").textContent = "This uses up today's attempts at this difficulty. Press again to show the route.";
    return;
  }
  armedReveal = null;
  $("daily-error").textContent = "";
  try {
    await Auth.fetch("/daily/reveal", { tier });
  } catch (err) {
    $("daily-error").textContent = err.message;
  }
  void loadDaily();
}

$("daily-history").addEventListener("toggle", async () => {
  if (!$("daily-history").open) return;
  try {
    const data = await Auth.fetch("/daily/history");
    const days = data.days.map((day) => {
      const box = el("div");
      box.append(el("strong", "", day.date));
      for (const [tier, t] of Object.entries(day.tiers)) {
        const mine = t.best === null ? "not finished" : t.best;
        box.append(el("p", "hist-line", `${TIERS_SHOWN[tier]}: ${t.target.emoji} ${t.target.label}. Reference ${t.reference}. You: ${mine}.`));
        if (t.route.length) box.append(dailyRoute(t.route));
      }
      return box;
    });
    $("daily-history-body").replaceChildren(...(days.length ? days : [el("p", "muted", "No past days yet.")]));
  } catch (err) {
    $("daily-history-body").textContent = err.message;
  }
});

void loadDaily();
Net.poll(loadDaily, 30000);
window.addEventListener("pageshow", loadDaily);

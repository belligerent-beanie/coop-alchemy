"use strict";
// The page a challenge link opens: where you stand with it, and a way in.

const $ = (id) => document.getElementById(id);
const CODE = location.pathname.split("/")[2] || "";

if (!Auth.loggedIn()) Auth.toLogin();

const shown = (el) => `${el.emoji} ${el.label}`.trim();

function rules(c) {
  const parts = [c.playbook ? "You start with your own Almanac, without the targets." : "Everyone starts with the same elements."];
  if (c.limits.combines) parts.push(`At most ${counted(c.limits.combines, "combination")}, misses included.`);
  if (c.limits.seconds) parts.push(`${timeLeft(c.limits.seconds)} from your first combination.`);
  if (c.limits.combines || c.limits.seconds) parts.push(c.allow_retry ? "You can try again." : "One try only.");
  parts.push("Nothing here changes your Almanac.");
  return parts.join(" ");
}

function stateText(c) {
  if (c.reason === "locked") return `🔒 Challenges open at ${c.unlock_at} elements in your Almanac. It holds ${c.almanac_size}.`;
  if (c.reason === "out_of_reach") return `Out of reach for now: your Almanac holds ${c.almanac_size}. Find more and come back.`;
  if (c.reason === "no_retry") return "You have had your try at this one.";
  if (c.won) return "You solved this one ✓";
  if (c.failed) return "You ran out last time. Try again?";
  if (c.combines) return `In progress: ${counted(c.combines, "combination")} so far.`;
  return "";
}

async function load() {
  try {
    const c = await Auth.fetch(`/c/${CODE}/info`);
    $("challenge-card").hidden = false;
    $("challenge-title").textContent = c.yours ? "Your challenge" : `A challenge from ${c.creator}`;
    $("challenge-goal").textContent = c.goal_count ? `Reach ${c.goal_count} elements`
      : c.targets.length ? `Make ${c.targets.map(shown).join(", ")}` : "";
    $("challenge-colour").replaceChildren(...(c.colour ? [difficultyFace(c.colour)] : []));
    $("challenge-rules").textContent = c.reason === "locked" ? "" : rules(c);
    $("challenge-state").textContent = stateText(c);
    $("challenge-progress").hidden = c.reason !== "locked";
    if (c.reason === "locked") {
      $("challenge-progress").setAttribute("aria-valuemax", String(c.unlock_at));
      $("challenge-progress").setAttribute("aria-valuenow", String(c.almanac_size));
      $("challenge-fill").style.width = `${Math.min(100, (c.almanac_size / c.unlock_at) * 100)}%`;
    }
    $("challenge-play").hidden = !c.is_completable || c.won;
    $("challenge-play").textContent = c.failed ? "Try again" : c.combines ? "Continue" : "Play";
    $("report").hidden = c.yours || c.reason === "locked";
  } catch (err) {
    $("challenge-card").hidden = true;
    $("challenge-error").textContent = err.message;
  }
}

$("challenge-play").addEventListener("click", async () => {
  $("challenge-play").disabled = true;
  $("challenge-error").textContent = "";
  try {
    location.href = (await Auth.fetch(`/c/${CODE}/play`, {})).url;
  } catch (err) {
    $("challenge-error").textContent = err.message;
    $("challenge-play").disabled = false;
    void load();
  }
});

$("report-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await Auth.fetch(`/c/${CODE}/report`, { reason: "name", note: $("report-note").value });
    $("report-message").textContent = "Thank you: an administrator will look.";
    $("report-form").hidden = true;
  } catch (err) {
    $("report-message").textContent = err.message;
  }
});

void load();
window.addEventListener("pageshow", load);

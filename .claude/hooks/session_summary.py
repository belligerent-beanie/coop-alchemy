"""SessionStart hook: tell Claude what was done last and what is open, so every session in this repo starts oriented.

Reads the newest HANDOFF*.md (its "State" section) and the unchecked items of HUMAN_TODO.md, and returns them as session context
with an instruction to open the first reply with a short summary. It never blocks a session: any problem prints nothing and exits 0.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])
ACTIVE_ITEMS = 12      # items listed from a section marked '(in progress)'
MAX_ITEM = 150
MAX_STATE_LINES = 12


def newest_handoff() -> Path | None:
    files = sorted(ROOT.glob("HANDOFF*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def last_done() -> list[str]:
    """The handoff's state paragraph (the section whose heading starts with 'State'), else its first lines."""
    handoff = newest_handoff()
    if handoff is None:
        return []
    lines = handoff.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    capture = False
    for line in lines:
        if line.startswith("## "):
            if capture:
                break
            capture = line.lower().startswith("## state")
            continue
        if capture and line.strip():
            out.append(line.strip())
    if not out:
        out = [x.strip() for x in lines[1:] if x.strip()][:MAX_STATE_LINES]
    text = " ".join(out).replace("**", "").replace("`", "")
    return [f"From {handoff.name}:", text if len(text) < 1500 else text[:1500] + " ..."]


def git_facts() -> str:
    """Last commit and how much is uncommitted, so 'done' work that was never committed is not mistaken for shipped."""
    git = shutil.which("git")
    if git is None:
        return ""
    try:
        log = subprocess.run([git, "log", "-1", "--format=%h %ad %s", "--date=short"], cwd=ROOT, capture_output=True, text=True, timeout=5)  # noqa: S603 (fixed git arguments, no input)
        status = subprocess.run([git, "status", "--short"], cwd=ROOT, capture_output=True, text=True, timeout=5)  # noqa: S603 (fixed git arguments, no input)
    except (OSError, subprocess.SubprocessError):
        return ""
    changed = len([x for x in status.stdout.splitlines() if x.strip()])
    return f"Last commit: {log.stdout.strip()}. Uncommitted changes in the working folder: {changed} file(s)."


def open_todos() -> tuple[int, list[str]]:
    """Unchecked top-level '- [ ]' items of HUMAN_TODO.md. Sections marked '(in progress)' are listed in full (first line of each item);
    the rest are one line each with a count, so a long launch checklist does not bury the live work."""
    path = ROOT / "HUMAN_TODO.md"
    if not path.is_file():
        return 0, []
    sections: list[tuple[str, list[str]]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif re.match(r"^- \[ \] ", line) and sections:
            item = line[6:].replace("**", "").replace("`", "").strip()
            if len(item) > MAX_ITEM:
                item = item[: MAX_ITEM - 1].rstrip() + "..."
            sections[-1][1].append(item)
    total = sum(len(items) for _, items in sections)
    active = [(t, i) for t, i in sections if i and "in progress" in t.lower()]
    others = [(t, i) for t, i in sections if i and "in progress" not in t.lower()]
    out: list[str] = []
    for title, items in active:
        out.append(f"{title}: {len(items)} open")
        out += [f"  - {item}" for item in items[:ACTIVE_ITEMS]]
        if len(items) > ACTIVE_ITEMS:
            out.append(f"  - ...and {len(items) - ACTIVE_ITEMS} more in HUMAN_TODO.md")
    if others:
        out.append("Other sections still open (details in HUMAN_TODO.md): " + "; ".join(f"{t} ({len(i)})" for t, i in others))
    return total, out


def build() -> str:
    parts = ["SESSION START BRIEFING for this repo (Co-op Alchemy).",
             "Before anything else in your first reply, give the user a short summary (about 6 to 10 lines) of: (1) what was done last, "
             "(2) what is open on HUMAN_TODO.md, most recent work first. Then carry on with whatever they asked. "
             "Do not repeat the briefing later in the session.", ""]
    done = last_done()
    facts = git_facts()
    if done or facts:
        parts.append("WHAT WAS DONE LAST")
        parts += done
        if facts:
            parts.append(facts)
        parts.append("")
    total, todos = open_todos()
    if todos:
        parts.append(f"OPEN ON HUMAN_TODO.md ({total} unchecked)")
        parts += todos
    return "\n".join(parts).strip()


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        context = build()
    except Exception:  # a briefing must never get in the way of starting a session
        return 0
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

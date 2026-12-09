"""A short daily summary of what happened on the live server, from its log files, for glancing at.

    python ops/daily_summary.py [--date YYYY-MM-DD] [--live-dir DIR]     (default: yesterday)

Reads <live folder>\\data\\live.log* and writes <live folder>\\summaries\\<date>.txt (and prints it). The summary has counts
only: no usernames and no addresses, so it can be kept longer than the log it comes from (which is deleted after 14 days).
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ops import backup as backup_tools  # noqa: E402
from safepaths import approved  # noqa: E402

# (label, texts that identify the log line; any one will do). Lines look like
# "2026-11-05 09:00:01,000 INFO    alchemy.auth     [r17 203.0.113.9] register ok, user sam"; older logs had no level or tag.
EVENTS = (
    ("sign-ups", " alchemy.auth register ok"),
    ("logins", " alchemy.auth login ok"),
    ("failed logins", " alchemy.auth login failed"),
    ("rate-limited requests", " throttled ", " refused: too many attempts"),
    ("emails confirmed", " alchemy.auth email verified"),
    ("passwords changed", " alchemy.auth password changed"),
    ("accounts deleted", " alchemy.auth account deleted"),
    ("administrator actions", " alchemy.auth admin "),
    ("server errors", " alchemy.server "),
    ("emails that could not be sent", " alchemy.mail could not send"),
    ("human-check problems", " alchemy.captcha "),
)
CLIENT = re.compile(r"\bclient=(\S+)|\[r\d+ ([^\]\s]+)\]")
TAG = re.compile(r"\[[^\]]*\]")


def summarise(log_files: list[Path], day: str) -> dict[str, int]:
    """Counts of each event on `day` (YYYY-MM-DD) across the given log files, plus how many different addresses were seen."""
    counts = {event[0]: 0 for event in EVENTS}
    clients: set[str] = set()
    for path in log_files:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if not line.startswith(day):
                continue
            plain = re.sub(r"\s+", " ", TAG.sub("", line, count=1))   # the padding and the request tag do not matter here
            for label, *markers in EVENTS:
                if any(marker in plain for marker in markers):
                    counts[label] += 1
            found = CLIENT.search(line)
            if found:
                clients.add(found.group(1) or found.group(2))
    counts["different network addresses"] = len(clients)
    return counts


def render(day: str, counts: dict[str, int], found_logs: bool) -> str:
    lines = [f"Co-op Alchemy summary for {day}", ""]
    if not found_logs:
        lines.append("(no log file found: logging to a file is not switched on, or the log is already deleted)")
    width = max(len(label) for label in counts)
    lines += [f"{label:<{width}}  {value}" for label, value in counts.items()]
    return "\n".join(lines) + "\n"


def calendar_day(text: str) -> str:
    """A date as YYYY-MM-DD and nothing else: it becomes part of a file name, so "../x" must not get through."""
    try:
        return datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError("a date looks like 2026-11-05") from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Summarise a day of the live server's log")
    parser.add_argument("--live-dir", default=str(backup_tools.default_live_dir()))
    parser.add_argument("--date", type=calendar_day, default=time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400)))
    args = parser.parse_args(argv)
    try:
        live = Path(approved(args.live_dir))
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 2
    logs = sorted((live / "data").glob("live.log*"))
    text = render(args.date, summarise(logs, args.date), bool(logs))
    (live / "summaries").mkdir(parents=True, exist_ok=True)
    (live / "summaries" / f"{args.date}.txt").write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())

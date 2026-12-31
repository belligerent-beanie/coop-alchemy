"""Which tests belong together, and which of them a changed file needs. Used by run_tests.py.

GROUPS puts every test_*.py in exactly one group. NARROW lists the files whose effect is limited to some groups; a file that is
not listed runs everything, so forgetting an entry costs time and never skips a test. test_testgroups.py checks both tables.
"""
from __future__ import annotations

import re
import subprocess
from fnmatch import fnmatch
from pathlib import Path

HERE = Path(__file__).parent

# name: (what it covers, the test files without "test_" and ".py")
GROUPS: dict[str, tuple[str, str]] = {
    "play": ("shared, solo and race games, Mr Alchemy, companions, moments, feats",
             "coop solo race moments visitor bots feats gate"),
    "connections": ("event streams, keep-alive, lost connections, cursors, load figures",
                    "network keepalive cursors metrics"),
    "challenges": ("prize, daily and built challenges, the Almanac",
                   "challenges custom prizes prize_pool daily almanac"),
    "book": ("the recipe book and its tools: models, routes, categories, pictures, icons, drafts, patches, aigen",
             "aigen categories pictures icons drafts routes models patches"),
    "accounts": ("accounts, invites, signup, profiles, stored records, inactive accounts, terms",
                 "accounts_cache account_cap account_tools profiles records invites signup_checks inactive_accounts terms "
                 "login_redirect"),
    "security": ("hardening, name filtering and reports, safe paths",
                 "security safety safepaths hand_parsers"),
    "ops": ("running the server: backups, deploys, the supervisor, reload, logs (the slow group)",
            "ops ops_restart supervise reload logging"),
    "repo": ("checks on the repository itself: API docs, container files, requirements, small tools",
             "api api_docs deploy_files requirements bench_load touch_check summary_date preview_args sonar_issues testgroups"),
}

# path pattern (first match wins) : the groups that use it; "" means no test does
NARROW: tuple[tuple[str, str], ...] = (
    ("README.md", "repo"),
    ("API.md", "repo"),
    ("*.md", ""),
    (".claude/skills/*", "security"),
    (".claude/*", ""),
    (".github/*", "repo"),
    (".gitignore", "repo challenges"),
    (".dockerignore", "repo accounts"),
    (".env.example", "repo accounts"),
    ("Dockerfile", "repo accounts"),
    ("docker-compose.yml", "repo accounts"),
    ("environment.yml", "repo"),
    ("static/*", "play accounts security book repo"),
    ("aigen/fake_lmstudio.py", "book security"),
    ("aigen/*", "book"),
    ("accounts_admin.py", "accounts play ops security"),
    ("bench_cursor.py", "ops repo"),
    ("bench_load.py", "repo"),
    ("bots.py", "play"),
    ("breach.py", "security"),
    ("captcha.py", "accounts"),
    ("cast.py", "play"),
    ("categories.json", "play book repo security connections"),
    ("categories.py", "play book repo security connections"),
    ("notes.json", "play book repo security connections"),
    ("notes.py", "play book repo security connections"),
    ("challenges.py", "challenges"),
    ("emotes.py", "play repo"),
    ("hotreload.py", "ops"),
    ("reload.py", "ops"),
    ("image_check.py", "security book"),
    ("inactive.py", "accounts"),
    ("mailer.py", "accounts"),
    ("net_check.py", "connections repo"),
    ("ops/preview.py", "ops repo"),
    ("ops/sonar_issues.py", "repo"),
    ("ops/*", "ops repo security"),
    ("patches.py", "book play ops repo accounts"),
    ("pictures.py", "book"),
    ("players.py", "accounts"),
    ("pool.py", "book challenges"),
    ("race.py", "play"),
    ("recipe_flowchart.py", "play security"),
    ("recipe_report.py", "play security"),
    ("routes.py", "challenges play book"),
    ("touch_check.py", "repo"),
    ("validate_recipes.py", "security"),
    ("wishlist.txt", "book"),
)


def tests_in(group: str) -> list[str]:
    """The test modules of one group."""
    return ["test_" + name for name in GROUPS[group][1].split()]


def group_of(module: str) -> str | None:
    """The group a test module is in."""
    return next((group for group in GROUPS if module in tests_in(group)), None)


def imports(module: str) -> set[str]:
    """The test modules that a test module imports (some borrow each other's helpers)."""
    text = (HERE / f"{module}.py").read_text(encoding="utf-8")
    return set(re.findall(r"^\s*(?:from|import)\s+(test_\w+)", text, re.MULTILINE))


def groups_for(path: str) -> set[str]:
    """The groups to run when this file (relative to the repository, with forward slashes) has changed."""
    if fnmatch(path, "test_*.py"):
        changed = path[:-len(".py")]
        users = [changed, *(f.stem for f in HERE.glob("test_*.py") if changed in imports(f.stem))]
        found = {group_of(user) for user in users}
        return set(GROUPS) if None in found else found
    for pattern, groups in NARROW:
        if fnmatch(path, pattern):
            return set(groups.split())
    return set(GROUPS)


def changed_files(base: str = "origin/main") -> list[str] | None:
    """Files that differ from where this branch left `base`, including uncommitted and new ones; None if git cannot say."""
    def git(*args: str) -> list[str]:
        out = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=HERE, capture_output=True, text=True,
                             encoding="utf-8", check=True, timeout=60)
        return out.stdout.splitlines()
    try:
        start = git("merge-base", base, "HEAD")[0]
        return sorted({*git("diff", "--name-only", "--no-renames", start), *git("ls-files", "--others", "--exclude-standard")})
    except (OSError, subprocess.SubprocessError, IndexError):
        return None

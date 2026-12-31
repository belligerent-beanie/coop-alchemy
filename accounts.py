"""Accounts: unique usernames with passwords, and login sessions.

Accounts live in one JSON file (accounts.json). Passwords are never stored, only a
salted PBKDF2-SHA256 hash. A username is also the player's name in games, and names
are unique ignoring capitals. A login gives the browser a random session token,
which it sends with every request; sessions are kept in memory, so restarting the
server logs everyone out. Resetting a password or deleting an account (see
accounts_admin.py) also ends that account's sessions.

Passwords travel over plain HTTP unless the server was started with --tls-cert.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable

import alchemylog  # also gives the "alchemy" loggers a quiet default handler
import records
from commonpasswords import is_common
from state import MAX_NAME_LEN, GameError

MIN_USERNAME_LEN = 3
MIN_PASSWORD_LEN = 10           # for new passwords and password changes; logging in still accepts older, shorter ones
MAX_PASSWORD_LEN = 128
MAX_ACCOUNTS = 5000             # the default for --max-accounts; every signup and login rewrites the whole file, fine to low thousands
PBKDF2_ITERATIONS = 600_000
SESSION_SECONDS = 24 * 3600.0   # a session ends after this long without being used ...
SESSION_MAX_SECONDS = 14 * 24 * 3600.0   # ... and, however often it is used, this long after it was made (log in again)
MAX_FAILURES = 5                # wrong passwords in a row before the account is locked for a while
LOCKOUT_SECONDS = 60.0
ACCOUNT_MAX_FAILURES = 50       # wrong passwords for one account, from anywhere, within ACCOUNT_WINDOW_SECONDS ...
ACCOUNT_WINDOW_SECONDS = 3600.0
ACCOUNT_PAUSE_SECONDS = 900.0   # ... and then logging in to that account is paused this long after the latest failure
MAX_TRACKED_FAILURES = 5000
KNOWN_CLIENT_SECONDS = 30 * 24 * 3600.0   # a client address that logged in to an account stays "known" to it this long
MAX_KNOWN_CLIENTS = 20          # per account
BREACH_RECHECK_SECONDS = 7 * 24 * 3600.0   # a password is looked up in the breach list at login, then not again for this long
MAX_SESSIONS = 2000
LAST_LOGIN_RESOLUTION = 24 * 3600.0   # last_login is rewritten at most this often, so a login does not rewrite the file every time
VERIFY_SECONDS = 24 * 3600.0    # an emailed link works this long; an account still unverified then is deleted
MAX_EMAIL_LEN = 254
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{3,}$")   # the domain must also have a dot inside it: see has_inner_dot


def has_inner_dot(domain: str) -> bool:
    """True if the domain has a dot that is neither its first nor its last character (checked here, not in EMAIL_RE, to keep the regex linear)."""
    return "." in domain[1:-1]


def account_limit(requested: int) -> int:
    """The account limit to use for a --max-accounts value: never below 1, so a 0 or a negative number cannot lock everybody out."""
    return max(1, requested)


def clean_username(raw: object) -> str:
    """Validate and tidy a username: letters, digits, spaces and _ - . only."""
    if not isinstance(raw, str):
        raise GameError(400, "the username must be text")
    name = " ".join(raw.split())
    if not MIN_USERNAME_LEN <= len(name) <= MAX_NAME_LEN:
        raise GameError(400, f"the username must be {MIN_USERNAME_LEN} to {MAX_NAME_LEN} characters")
    if not all(ch.isalnum() or ch in "_-. " for ch in name):
        raise GameError(400, "the username may only use letters, digits, spaces and _ - .")
    return name


def check_password(password: object, username: str = "") -> str:
    if not isinstance(password, str):
        raise GameError(400, "the password must be text")
    if not MIN_PASSWORD_LEN <= len(password) <= MAX_PASSWORD_LEN:
        raise GameError(400, f"the password must be {MIN_PASSWORD_LEN} to {MAX_PASSWORD_LEN} characters")
    if username and password.casefold() == username.casefold():
        raise GameError(400, "the password must not be the same as the username")
    if is_common(password):
        raise GameError(400, "that password is one many people use, so it is easy to guess: please choose another")
    return password


def refuse_if_breached(password: str, breach_count: Callable[[str], int | None] | None) -> None:
    """400 if the password is known from a data breach; does nothing if the check is off or could not be made."""
    if breach_count is not None and (breach_count(password) or 0) > 0:
        raise GameError(400, "that password has appeared in a data breach, so attackers already try it: please choose another")


def clean_email(raw: object) -> tuple[str, str]:
    """Validate an email address; returns (the address as typed, a key that treats aliases as the same mailbox).

    The key lower-cases everything and drops a "+tag" from the name part, and for Gmail also ignores dots, so
    a.b+x@gmail.com and ab@googlemail.com cannot be used to open several accounts on one mailbox.
    """
    if not isinstance(raw, str):
        raise GameError(400, "the email address must be text")
    email = raw.strip()
    if not email.isascii() or len(email) > MAX_EMAIL_LEN or not EMAIL_RE.match(email) or not has_inner_dot(email.rsplit("@", 1)[1]):
        raise GameError(400, "please enter a valid email address")
    local, domain = email.rsplit("@", 1)
    local, domain = local.lower().split("+")[0], domain.lower()
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.replace(".", ""), "gmail.com"
    if not local:
        raise GameError(400, "please enter a valid email address")
    return email, f"{local}@{domain}"


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "ignore")).hexdigest()


def key_of(username: str) -> str:
    return " ".join(username.split()).casefold()


class AccountActive(GameError):
    """The account was used recently (or never counts as idle), so it must not be deleted for inactivity."""


def _last_login(record: dict[str, Any]) -> float | None:
    """The time of the account's last login, or None if the record has none or it is not a number (a hand-edited file)."""
    value = record.get("last_login")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _keeps_forever(record: dict[str, Any]) -> bool:
    """Accounts that inactivity never deletes: administrators, bots, disabled accounts and ones still waiting for email confirmation."""
    return record.get("admin") is True or record.get("bot") is True or record.get("disabled") is True or record.get("verified") is False


log = logging.getLogger("alchemy.accounts")


class AccountStore:
    def __init__(self, path: str | Path, *, clock: Callable[[], float] = time.time,
                 iterations: int = PBKDF2_ITERATIONS, max_accounts: int = MAX_ACCOUNTS) -> None:
        self.path = Path(path)
        self.max_accounts = max_accounts
        self._clock = clock
        self._iterations = iterations
        self._lock = threading.Lock()
        self._sessions: dict[str, tuple[str, str, float, float]] = {}   # token -> (key, salt, last used, made)
        self._failures: dict[str, tuple[int, float]] = {}        # key|client -> (count, locked until); oldest first
        self._account_failures: dict[str, list[float]] = {}      # key -> times of recent wrong passwords, from any client
        self._known_clients: dict[str, dict[str, float]] = {}     # key -> {client: when it last logged in}; oldest first, memory only
        self._cache: tuple[tuple[int, int] | None, dict[str, dict[str, Any]]] | None = None  # see _peek()
        # How many known data breaches a password appears in (None if unknown); set by the server (breach.py). Off when None.
        self.breach_count: Callable[[str], int | None] | None = None

    # ---- file ----------------------------------------------------------

    def _load(self) -> records.Checked:
        """The accounts that fit records.Account; damaged ones ride along in `.damaged` and are written back untouched."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return records.Checked()
        except (OSError, ValueError) as exc:
            # Refuse to carry on rather than overwrite a damaged file and lose every account.
            raise GameError(500, f"the accounts file ({self.path.name}) cannot be read; "
                                 "fix or move it and try again") from exc
        accounts = data.get("accounts") if isinstance(data, dict) else None
        if not isinstance(accounts, dict):
            raise GameError(500, f"the accounts file ({self.path.name}) is not in the expected format")
        return records.split(records.Account, accounts, "account")

    def _stamp(self) -> tuple[int, int] | None:
        """Changes whenever the file is rewritten (by us, or by accounts_admin.py); None if there is no file."""
        try:
            info = self.path.stat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise GameError(500, f"the accounts file ({self.path.name}) cannot be read") from exc
        return info.st_mtime_ns, info.st_size

    def _peek(self) -> records.Checked:
        """A READ-ONLY view of the accounts, for the lookups made on every request (call with the lock held).

        The file is parsed only when it has changed since the last time, which is what makes a logged-in request cheap
        (parsing took about 1.4 ms with 500 accounts and 15 ms with 5000, on every request, one at a time). Never change
        what this returns: writers use _load(), which always gives them a private copy, so a failed or half-done
        change can never leak into what other requests see.
        """
        stamp = self._stamp()
        cached = self._cache
        if cached is not None and cached[0] == stamp:
            return cached[1]
        accounts = self._load()
        self._cache = (stamp, accounts)
        return accounts

    def _save(self, accounts: records.Checked) -> None:
        self._cache = None  # whatever happens next, readers must look at the file again
        for key, record in accounts.items():
            why = records.problem(records.Account, record)
            if why is not None:   # a fault in this program: writing it would lock the account out
                log.error("refusing to write a malformed account record %r: %s", key.replace("\n", " "), why)
                raise GameError(500, "the account could not be saved (see the server console)")
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"version": 1, "accounts": accounts.everything()}, handle, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError as exc:
            raise GameError(500, "the account could not be saved (see the server console)") from exc

    def _hash(self, password: str, salt: str, iterations: int) -> str:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), iterations).hex()

    # ---- sign up and log in --------------------------------------------

    def register(self, raw_username: object, raw_password: object, raw_email: object = None) -> str:
        """Create an account; returns its username. 409 if the name is taken (ignoring case).

        With an email address the account starts unverified: it cannot log in until verify_email() succeeds, and it is
        deleted after VERIFY_SECONDS if that never happens (so nobody can hold a name or an address for long).
        """
        username = clean_username(raw_username)
        password = check_password(raw_password, username)
        began = time.monotonic()
        try:
            refuse_if_breached(password, self.breach_count)   # asks the network, so before any lock is taken
        finally:
            breach_ms = (time.monotonic() - began) * 1000
        key = key_of(username)
        email, email_key = clean_email(raw_email) if raw_email is not None else ("", "")
        with self._lock:
            accounts = self._load()
            self._claim_free(accounts, key, email_key)
        salt = secrets.token_hex(16)
        hashing = time.monotonic()
        digest = self._hash(password, salt, self._iterations)  # slow, so done outside the lock
        hash_ms = (time.monotonic() - hashing) * 1000
        with self._lock:
            accounts = self._load()
            self._claim_free(accounts, key, email_key)
            accounts[key] = {"name": username, "salt": salt, "hash": digest,
                             "iterations": self._iterations, "created": self._clock(), "last_login": int(self._clock())}
            if email:
                accounts[key].update(email=email, email_key=email_key, verified=False)
            saving = time.monotonic()
            self._save(accounts)
        log.info("register timing: breach check %.0f ms, password hash %.0f ms, save %.0f ms",
                 breach_ms, hash_ms, (time.monotonic() - saving) * 1000)
        return username

    def _claim_free(self, accounts: dict[str, dict[str, Any]], key: str, email_key: str) -> None:
        """Make sure a new account may use this username and email (call with the lock held; may drop stale pending ones).

        A pending (unverified) account holding the same email is replaced, so someone cannot lock a victim out of
        signing up by registering the victim's address first. A verified account is never replaced.
        """
        now = self._clock()
        stale = [k for k, r in accounts.items() if r.get("verified") is False and now - r.get("created", 0) >= VERIFY_SECONDS]
        if email_key:
            stale += [k for k, r in accounts.items()
                      if r.get("email_key") == email_key and r.get("verified") is False and k not in stale]
        if stale:
            for k in stale:
                del accounts[k]
            self._save(accounts)
        if key in accounts or key in accounts.damaged:
            raise GameError(409, "that username is taken")
        if email_key and any(isinstance(r, dict) and r.get("email_key") == email_key for r in accounts.everything().values()):
            raise GameError(409, "that email address already has an account")
        if len(accounts) >= self.max_accounts:
            raise GameError(409, "this server has reached its limit on accounts")

    # ---- email verification --------------------------------------------

    def begin_verification(self, username: str) -> tuple[str, str] | None:
        """A fresh single-use link token for a pending account: (email address, token); None if nothing is pending."""
        return self._issue_token(lambda key, record: key == key_of(username))

    def begin_verification_for_email(self, raw_email: object) -> tuple[str, str] | None:
        """The same, found by address (for 'resend the email'); None if no pending account uses it."""
        try:
            _, email_key = clean_email(raw_email)
        except GameError:
            return None
        return self._issue_token(lambda key, record: record.get("email_key") == email_key)

    def _issue_token(self, wanted: Callable[[str, dict[str, Any]], bool]) -> tuple[str, str] | None:
        with self._lock:
            accounts = self._load()
            now = self._clock()
            for key, record in accounts.items():
                if record.get("verified") is False and wanted(key, record) and now - record.get("created", 0) < VERIFY_SECONDS:
                    token = secrets.token_urlsafe(24)
                    record["verify"] = {"hash": token_digest(token), "expires": now + VERIFY_SECONDS}
                    self._save(accounts)
                    return str(record["email"]), token
        return None

    def verify_email(self, token: object) -> str:
        """Activate the account a link token belongs to; returns its username, or raises 400 if it is wrong or too old."""
        invalid = GameError(400, "this link is not valid any more; log in to ask for a new one")
        if not isinstance(token, str) or not 16 <= len(token) <= 200:
            raise invalid
        digest = token_digest(token)
        with self._lock:
            accounts = self._load()
            now = self._clock()
            for record in accounts.values():
                pending = record.get("verify")
                if record.get("verified") is False and isinstance(pending, dict) \
                        and hmac.compare_digest(str(pending.get("hash")), digest):
                    if pending.get("expires", 0) <= now:
                        raise invalid
                    record["verified"] = True
                    del record["verify"]
                    self._save(accounts)
                    return str(record["name"])
        raise invalid

    def set_verified(self, username: str) -> None:
        """Mark an account's email as confirmed without a link (accounts_admin.py verify)."""
        key = key_of(username)
        with self._lock:
            accounts = self._load()
            if key not in accounts:
                raise GameError(404, f"there is no account called {username!r}")
            accounts[key]["verified"] = True
            accounts[key].pop("verify", None)
            self._save(accounts)

    def unverified(self) -> list[str]:
        with self._lock:
            return sorted((r["name"] for r in self._peek().values() if r.get("verified") is False), key=str.casefold)

    def login(self, raw_username: object, raw_password: object, client: str = "") -> tuple[str, str]:
        """Check a username and password; returns (session token, username).

        Wrong-password lockouts are per (account, client address), so a stranger cannot lock you out."""
        if not isinstance(raw_username, str) or not isinstance(raw_password, str) \
                or len(raw_password) > MAX_PASSWORD_LEN or len(raw_username) > 200:
            raise GameError(401, "wrong username or password")
        key = key_of(raw_username)
        fail_key = f"{key}|{client}"
        now = self._clock()
        with self._lock:
            self._drop_stale_pending()
            count, until = self._failures.get(fail_key, (0, 0.0))
            if until > now:
                raise GameError(429, f"too many wrong passwords; try again in {int(until - now) + 1} seconds")
            paused = self._account_paused_until(key, now)
            if paused > now and not self._is_known_client(key, client, now):
                raise GameError(429, f"too many wrong passwords for this account; try again in {int(paused - now) + 1} seconds")
            peeked = self._peek()
            if key in peeked.damaged:
                raise GameError(403, "this account cannot be used right now (its record is damaged): ask the administrator")
            record = peeked.get(key)
        salt = record["salt"] if record else "00" * 16
        iterations = record.get("iterations", self._iterations) if record else self._iterations
        hashing = time.monotonic()
        digest = self._hash(raw_password, salt, iterations)  # unknown names cost the same time as wrong passwords
        log.info("login timing: password hash %.0f ms (%d iterations)", (time.monotonic() - hashing) * 1000, iterations)
        good = record is not None and hmac.compare_digest(digest, record["hash"])
        with self._lock:
            if not good:
                count = self._failures.pop(fail_key, (0, 0.0))[0] + 1   # popped and put back last, so the dict stays oldest first
                locked = now + LOCKOUT_SECONDS if count >= MAX_FAILURES else 0.0
                self._failures[fail_key] = (0 if locked else count, locked)
                self._note_account_failure(key, now)
                while len(self._failures) > MAX_TRACKED_FAILURES:   # forget the oldest that is not locked, never everybody's at once
                    stale = next((k for k, v in self._failures.items() if v[1] <= now), next(iter(self._failures)))
                    del self._failures[stale]
                raise GameError(401, "wrong username or password")
            self._failures.pop(fail_key, None)
            if paused <= now:   # a known address getting in during a pause must not wipe the count of guesses being made
                self._account_failures.pop(key, None)
            self._remember_client(key, client, now)
            if record.get("verified") is False:  # told only once the password is right
                raise GameError(403, "please confirm your email address first: open the link we sent you, "
                                     "or ask for a new one below")
            if record.get("disabled") is True:
                raise GameError(403, "this account has been disabled by an administrator")
            self._maybe_check_breach(key, record, raw_password)
            self._touch_last_login(key, now)
            return self._new_session(key, record["salt"]), record["name"]

    def _touch_last_login(self, key: str, now: float) -> None:
        """Record that the account was just logged in to, at most once a day (call with the lock held). Never stops a login."""
        peeked = self._peek().get(key)
        last = _last_login(peeked) if peeked is not None else None
        if peeked is None or (last is not None and now - last < LAST_LOGIN_RESOLUTION):
            return   # the usual case: nothing to write
        accounts = self._load()
        record = accounts[key]
        record["last_login"] = int(now)
        try:
            self._save(accounts)
        except GameError:
            log.warning("could not record the last login of an account (the login goes ahead)")

    def inactive_accounts(self, max_idle_seconds: float) -> list[str]:
        """Usernames of accounts nobody has logged in to for longer than `max_idle_seconds`.

        Never listed: administrators, bot accounts, disabled accounts (the record of a ban) and unverified ones (they have
        their own, shorter expiry). An account from before last logins were recorded is stamped with the present, so it gets
        the whole period before it can be listed.
        """
        with self._lock:
            accounts = self._load()
            now = self._clock()
            idle: list[str] = []
            stamped = False
            for record in accounts.values():
                if _keeps_forever(record):
                    continue
                last = _last_login(record)
                if last is None:   # missing, or not a number: start the period now rather than treat it as ancient
                    record["last_login"] = int(now)
                    stamped = True
                elif now - last > max_idle_seconds:
                    idle.append(str(record["name"]))
            if stamped:
                self._save(accounts)
            return sorted(idle, key=str.casefold)

    def delete_if_inactive(self, username: str, max_idle_seconds: float) -> None:
        """Delete the account record only if it is still idle, checking and deleting under one lock.

        A login that finishes first makes the account active, so it is refused (AccountActive, 409) and nothing is deleted;
        one that comes later finds no account. 404 if there is no such account. Everything else stored under the name is
        removed by erasure.erase_account, which calls this first.
        """
        key = key_of(username)
        with self._lock:
            accounts = self._load()
            record = accounts.get(key)
            if record is None:
                raise GameError(404, f"there is no account called {username!r}")
            last = _last_login(record)
            if _keeps_forever(record) or last is None or self._clock() - last <= max_idle_seconds:
                raise AccountActive(409, f"the account {username!r} is in use, or is one that is never deleted for inactivity")
            del accounts[key]
            self._save(accounts)

    def _maybe_check_breach(self, key: str, record: dict[str, Any], password: str) -> None:
        """After a right password: if it has not been looked up lately, do so in the background (the login does not wait).

        Call with the lock held; the thread takes it itself later."""
        if self.breach_count is None or self._clock() - float(record.get("breach_checked", 0)) < BREACH_RECHECK_SECONDS:
            return
        threading.Thread(target=alchemylog.in_context(self._check_breach), args=(key, record["salt"], password), daemon=True).start()

    def _check_breach(self, key: str, salt: str, password: str) -> None:
        count = self.breach_count(password) if self.breach_count else None
        if count is None:
            log.info("background breach check after login: no answer from the service, will try again at the next login")
            return   # unknown: try again at the next login
        with self._lock:
            accounts = self._load()
            record = accounts.get(key)
            if record is None or record.get("salt") != salt:   # deleted, or the password changed meanwhile
                return
            record["breach_checked"] = int(self._clock())
            log.info("background breach check after login: password %s", "is in known breaches (the account is flagged)" if count > 0 else "not found in known breaches")
            if count > 0:
                record["breached"] = True
            else:
                record.pop("breached", None)
            self._save(accounts)

    def password_breached(self, username: str) -> bool:
        """True if the account's password was found in a known data breach when last checked (at login)."""
        with self._lock:
            record = self._peek().get(key_of(username))
            return bool(record and record.get("breached") is True)

    def _is_known_client(self, key: str, client: str, now: float) -> bool:
        """True if this address has logged in to the account lately: it is not held up by the account-wide pause (call with the lock held)."""
        return bool(client) and now - self._known_clients.get(key, {}).get(client, -KNOWN_CLIENT_SECONDS) < KNOWN_CLIENT_SECONDS

    def _remember_client(self, key: str, client: str, now: float) -> None:
        if not client:
            return
        known = {c: t for c, t in self._known_clients.pop(key, {}).items() if now - t < KNOWN_CLIENT_SECONDS and c != client}
        known[client] = now
        while len(known) > MAX_KNOWN_CLIENTS:
            del known[next(iter(known))]
        self._known_clients[key] = known
        while len(self._known_clients) > MAX_TRACKED_FAILURES:
            del self._known_clients[next(iter(self._known_clients))]

    def _account_paused_until(self, key: str, now: float) -> float:
        """When logging in to this account may resume after too many wrong passwords from any clients (0 if it is not paused).

        This is what stops guessing spread over many addresses, which the per-client limits cannot see. The limit is high, and
        addresses that have logged in to the account before are not held up by it (see _is_known_client), so a stranger cannot
        lock the owner out from their usual connection; it does pause the right password from a new address.
        Call with the lock held.
        """
        recent = [t for t in self._account_failures.get(key, ()) if now - t < ACCOUNT_WINDOW_SECONDS]
        if not recent:
            self._account_failures.pop(key, None)
            return 0.0
        self._account_failures[key] = recent
        return recent[-1] + ACCOUNT_PAUSE_SECONDS if len(recent) >= ACCOUNT_MAX_FAILURES else 0.0

    def _note_account_failure(self, key: str, now: float) -> None:
        """Count one wrong password against the account (call with the lock held)."""
        recent = [t for t in self._account_failures.pop(key, ()) if now - t < ACCOUNT_WINDOW_SECONDS]
        recent.append(now)
        self._account_failures[key] = recent[-ACCOUNT_MAX_FAILURES:]
        while len(self._account_failures) > MAX_TRACKED_FAILURES:   # forget the oldest account that is not near its limit
            quiet = next((k for k, v in self._account_failures.items() if len(v) < ACCOUNT_MAX_FAILURES),
                         next(iter(self._account_failures)))
            del self._account_failures[quiet]

    def _drop_stale_pending(self) -> None:
        """Delete accounts that never confirmed their email within VERIFY_SECONDS (call with the lock held)."""
        now = self._clock()
        if not any(r.get("verified") is False and now - r.get("created", 0) >= VERIFY_SECONDS
                   for r in self._peek().values()):
            return  # nothing to do: the common case costs no file read
        accounts = self._load()
        stale = [k for k, r in accounts.items() if r.get("verified") is False and now - r.get("created", 0) >= VERIFY_SECONDS]
        if stale:
            for k in stale:
                del accounts[k]
            self._save(accounts)

    def _new_session(self, key: str, salt: str) -> str:
        now = self._clock()
        if len(self._sessions) >= MAX_SESSIONS:
            self._sessions = {t: s for t, s in self._sessions.items() if now - s[2] < SESSION_SECONDS and now - s[3] < SESSION_MAX_SECONDS}
            while len(self._sessions) >= MAX_SESSIONS:  # still full: drop the least recently used
                del self._sessions[min(self._sessions, key=lambda t: self._sessions[t][2])]
        token = secrets.token_urlsafe(24)
        self._sessions[token] = (key, salt, now, now)
        return token

    def session_for(self, username: str) -> str:
        """A new session for an account that was just created."""
        with self._lock:
            record = self._peek().get(key_of(username))
            if record is None:
                raise GameError(404, "no such account")
            return self._new_session(key_of(username), record["salt"])

    def username(self, token: object) -> str | None:
        """The username a session belongs to, or None if it is unknown, expired or no longer valid."""
        if not isinstance(token, str) or not token:
            return None
        with self._lock:
            entry = self._sessions.get(token)
            if entry is None:
                return None
            key, salt, last, made = entry
            now = self._clock()
            record = self._peek().get(key)
            expired = now - last >= SESSION_SECONDS or now - made >= SESSION_MAX_SECONDS
            if not expired and self._is_gone(key):
                return None   # kept until it expires, so account_gone() gives the same answer every time it is asked
            if not expired and record is not None and record.get("disabled") is True and salt in (record["salt"], "!" + record["salt"]):
                # Kept so disabled_session() can go on answering. The "!" (never part of a salt) stops it from
                # logging anyone in again, even after the account is enabled.
                self._sessions[token] = (key, "!" + record["salt"], last, made)
                return None
            if expired or record is None or record["salt"] != salt:
                del self._sessions[token]  # expired, too old, damaged account, password reset, or disabled and enabled again
                return None
            self._sessions[token] = (key, salt, now, made)
            return str(record["name"])

    def _is_gone(self, key: str) -> bool:
        """True if there is no account under this key; a damaged record still counts as one (call with the lock held)."""
        accounts = self._peek()
        return key not in accounts and key not in accounts.damaged

    def account_gone(self, token: object) -> bool:
        """True if this is an unexpired session of an account that has since been deleted."""
        if not isinstance(token, str):
            return False
        with self._lock:
            entry = self._sessions.get(token)
            if entry is None:
                return False
            key, _, last, made = entry
            now = self._clock()
            return now - last < SESSION_SECONDS and now - made < SESSION_MAX_SECONDS and self._is_gone(key)

    def disabled_session(self, token: object) -> str | None:
        """The username, if this is an unexpired session of an account that is disabled now; else None."""
        if not isinstance(token, str):
            return None
        with self._lock:
            entry = self._sessions.get(token)
            if entry is None:
                return None
            key, salt, last, made = entry
            now = self._clock()
            record = self._peek().get(key)
            if now - last >= SESSION_SECONDS or now - made >= SESSION_MAX_SECONDS or record is None \
                    or record.get("disabled") is not True or salt not in (record["salt"], "!" + record["salt"]):
                return None
            self._sessions[token] = (key, "!" + record["salt"], last, made)
            return str(record["name"])

    def export_sessions(self) -> list[dict[str, Any]]:
        """Logged-in sessions as ages, so a restarted server (see hotreload.py) can keep everyone logged in."""
        with self._lock:
            now = self._clock()
            return [{"token": t, "key": key, "salt": salt, "age": max(0.0, now - last), "made": max(0.0, now - made)}
                    for t, (key, salt, last, made) in self._sessions.items() if now - last < SESSION_SECONDS and now - made < SESSION_MAX_SECONDS]

    def import_sessions(self, items: object) -> int:
        """Load export_sessions() output; returns how many were kept. Each is still checked against the account's salt."""
        if not isinstance(items, list):
            return 0
        kept = 0
        with self._lock:
            now = self._clock()
            for item in items[:MAX_SESSIONS]:
                try:
                    token, key, salt, age = item["token"], item["key"], item["salt"], float(item["age"])
                except (KeyError, TypeError, ValueError):
                    continue
                try:
                    made_ago = float(item.get("made", age))   # a snapshot from before this existed: treat it as made when last used
                except (TypeError, ValueError):
                    continue
                if isinstance(token, str) and isinstance(key, str) and isinstance(salt, str) \
                        and 0 <= age < SESSION_SECONDS and age <= made_ago < SESSION_MAX_SECONDS:
                    self._sessions[token] = (key, salt, now - age, now - made_ago)
                    kept += 1
        return kept

    def logout(self, token: object) -> None:
        if isinstance(token, str):
            with self._lock:
                self._sessions.pop(token, None)

    # ---- administration (accounts_admin.py) ----------------------------

    def stored(self, username: str) -> records.Account | None:
        """A copy of the account's record as an object (None if there is none, or it is damaged)."""
        with self._lock:
            record = self._peek().get(key_of(username))
            return None if record is None else records.Account.model_validate(record)

    def usernames(self) -> list[str]:
        with self._lock:
            return sorted((r["name"] for r in self._peek().values()), key=str.casefold)

    def listing(self) -> list[dict[str, object]]:
        """Every account as {"name", "admin", "designer", "bot", "pending", "disabled", "created"} (created is a date), by name.

        Nothing private: no password hashes, and no email addresses.
        """
        with self._lock:
            rows = [{"name": r["name"], "admin": r.get("admin") is True, "designer": r.get("designer") is True, "bot": r.get("bot") is True,
                     "pending": r.get("verified") is False, "disabled": r.get("disabled") is True,
                     "created": time.strftime("%Y-%m-%d", time.localtime(r["created"])) if isinstance(r.get("created"), (int, float)) else ""}
                    for r in self._peek().values()]
        return sorted(rows, key=lambda row: str(row["name"]).casefold())

    def counts(self) -> dict[str, int]:
        rows = self.listing()
        return {"total": len(rows), "pending": sum(1 for r in rows if r["pending"]),
                "disabled": sum(1 for r in rows if r["disabled"]), "admins": sum(1 for r in rows if r["admin"])}

    def session_count(self) -> int:
        """How many logins are active right now."""
        with self._lock:
            now = self._clock()
            return sum(1 for _, _, last, made in self._sessions.values() if now - last < SESSION_SECONDS and now - made < SESSION_MAX_SECONDS)

    def set_password(self, username: str, password: str, must_change: bool = False) -> None:
        """Replace an account's password (this ends all its sessions). With must_change the owner has to pick their own
        at next login: used for the temporary password an administrator hands out."""
        key = key_of(username)
        with self._lock:
            if key not in self._peek():
                raise GameError(404, f"there is no account called {username!r}")
        password = check_password(password, username)
        salt = secrets.token_hex(16)
        digest = self._hash(password, salt, self._iterations)
        with self._lock:
            accounts = self._load()
            if key not in accounts:
                raise GameError(404, f"there is no account called {username!r}")
            accounts[key].update(salt=salt, hash=digest, iterations=self._iterations)
            accounts[key].pop("breached", None)   # the new password gets checked at its first login
            accounts[key].pop("breach_checked", None)
            if must_change:
                accounts[key]["must_change"] = True
            else:
                accounts[key].pop("must_change", None)
            self._save(accounts)
            self._failures = {k: v for k, v in self._failures.items() if not k.startswith(f"{key}|")}  # unlock it for everyone

    def change_password(self, username: str, current: object, new: object, client: str = "") -> str:
        """Check the current password (with the same lockout as logging in), set the new one, and return a fresh session.

        Every other session of the account ends, because the password's salt changes.
        """
        token, name = self.login(username, current, client)  # 401/403/429 exactly as at login
        self.logout(token)
        refuse_if_breached(check_password(new, name), self.breach_count)
        self.set_password(name, str(new))
        return self.session_for(name)

    def must_change_password(self, username: str) -> bool:
        """True if an administrator reset this password and the owner has not chosen a new one yet."""
        with self._lock:
            record = self._peek().get(key_of(username))
            return bool(record and record.get("must_change") is True)

    def set_disabled(self, username: str, disabled: bool) -> str:
        """Lock an account out (its sessions stop working at once) or let it back in. Nothing is deleted. Returns the name as registered."""
        key = key_of(username)
        with self._lock:
            accounts = self._load()
            if key not in accounts:
                raise GameError(404, f"there is no account called {username!r}")
            if disabled:
                accounts[key]["disabled"] = True
            else:
                accounts[key].pop("disabled", None)
            self._save(accounts)
            return str(accounts[key]["name"])

    def is_disabled(self, username: str) -> bool:
        with self._lock:
            record = self._peek().get(key_of(username))
            return bool(record and record.get("disabled") is True)

    def is_active(self, username: str) -> bool:
        """True if the account exists and is not disabled (what a running game checks before it obeys one of its players)."""
        with self._lock:
            record = self._peek().get(key_of(username))
            return record is not None and record.get("disabled") is not True

    def is_admin(self, username: str) -> bool:
        """True for accounts an administrator has marked as admins (see accounts_admin.py make-admin)."""
        with self._lock:
            record = self._peek().get(key_of(username))
            return bool(record and record.get("admin") is True)

    def set_admin(self, username: str, admin: bool) -> None:
        key = key_of(username)
        with self._lock:
            accounts = self._load()
            if key not in accounts:
                raise GameError(404, f"there is no account called {username!r}")
            if admin:
                accounts[key]["admin"] = True
            else:
                accounts[key].pop("admin", None)
            self._save(accounts)

    def is_designer(self, username: str) -> bool:
        """True for accounts marked as designers (accounts_admin.py make-designer): they get the Icon studio and see design patches in preview."""
        with self._lock:
            record = self._peek().get(key_of(username))
            return bool(record and record.get("designer") is True)

    def set_designer(self, username: str, designer: bool) -> None:
        key = key_of(username)
        with self._lock:
            accounts = self._load()
            if key not in accounts:
                raise GameError(404, f"there is no account called {username!r}")
            if designer:
                accounts[key]["designer"] = True
            else:
                accounts[key].pop("designer", None)
            self._save(accounts)

    def designers(self) -> list[str]:
        with self._lock:
            return sorted((r["name"] for r in self._peek().values() if r.get("designer") is True), key=str.casefold)

    def admins(self) -> list[str]:
        with self._lock:
            return sorted((r["name"] for r in self._peek().values() if r.get("admin") is True), key=str.casefold)

    def created_at(self, username: str) -> int | None:
        """When the account was created (a unix time), or None for an account from before that was recorded."""
        with self._lock:
            record = self._peek().get(key_of(username))
            created = record.get("created") if record else None
            return int(created) if isinstance(created, (int, float)) and not isinstance(created, bool) else None

    def is_bot(self, username: str) -> bool:
        """True for accounts marked as bots (see accounts_admin.py make-bot): automated proposers with no draft or proposal limits."""
        with self._lock:
            record = self._peek().get(key_of(username))
            return bool(record and record.get("bot") is True)

    def set_bot(self, username: str, bot: bool) -> None:
        key = key_of(username)
        with self._lock:
            accounts = self._load()
            if key not in accounts:
                raise GameError(404, f"there is no account called {username!r}")
            if bot:
                accounts[key]["bot"] = True
            else:
                accounts[key].pop("bot", None)
            self._save(accounts)

    def bots(self) -> list[str]:
        with self._lock:
            return sorted((r["name"] for r in self._peek().values() if r.get("bot") is True), key=str.casefold)

    def delete(self, username: str) -> None:
        key = key_of(username)
        with self._lock:
            accounts = self._load()
            found = accounts.pop(key, None), accounts.damaged.pop(key, None)   # deleting removes a damaged record too
            if found == (None, None):
                raise GameError(404, f"there is no account called {username!r}")
            self._save(accounts)

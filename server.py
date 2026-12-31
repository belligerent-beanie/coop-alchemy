"""Co-op Alchemy server.

Run:
    python3 server.py [--host 0.0.0.0] [--port 8000]
                      [--recipes recipes.json] [--idle-minutes 10] [--saves-dir saves]
                      [--accounts-file accounts.json] [--tls-cert cert.pem --tls-key key.pem]

Players open http://<this-machine's-LAN-ip>:8000 and log in (or register: a unique
username, which is also their name in games, and a password). Then they can start a new game
(at most 3 run at once) or join a running one. Each game has its own address,
http://<ip>:8000/g/<game-id>, which can be shared directly.

HTTP API
    Everything except the pages, /register and /login needs the session from /register or /login (401 otherwise):
    the header X-Session: <token>, or the HttpOnly cookie alchemy_session that those calls also set (the web pages use the cookie).
    POST /register {"username", "password"}  -> {"session", "username"}   (409 if the name is taken)
    POST /login    {"username", "password"}  -> {"session", "username"}   (401 wrong; 429 after 5 wrong in a row)
    POST /logout   {}                        -> {}
    GET  /me                                 -> {"username"}
    GET  /lan                                -> {"base"}   the address other players use (for invite links)
    GET  /games                         -> {"games": [...], "max_games"}   (a game has "recent": true if the
                                           caller left it within the last 30 minutes and it is still running;
                                           the caller's own prize run is listed with "private": true)
    POST /games         {"name"}        -> {"id", "name", "url"}      (409 if 3 games are running)
    GET  /saved                         -> {"games": [...]}  saved games this account played in
    GET  /solo                          -> {"found", "total", "complete", "may_create", "achievements"}   the caller's solo
                                           progress; "may_create" is whether Create Recipes is open to them (see solo.py)
    GET  /images                        -> {"pictures": {element id: address}}   administrators only (every other page gets
                                           a picture's address with the element it belongs to, see pictures.py)
    GET  /pic/<token>.png               -> an element picture at its secret address
    GET  /terms                         -> the terms of use page, with the --contact line filled in (also on /privacy)
    GET  /profile                       -> the caller's own numbers for the home page: {"username", "member_since", "solo", "stats", "achievements"}
    GET  /achievements                  -> {"solo": [...], "multiplayer": [...], "challenges": [...]}   every achievement for the caller, with when
                                           it was earned (see achievements.py and profiles.py)
    GET  /emotes                        -> {"emotes": [{"id", "label", "glyph"}]}   what players can send (see emotes.py)
    GET  /icons/elements                -> {"elements": [{"id", "label", "emoji", "file", "pic"?}]}   every element with its
                                           picture's file name and current address, for the icon studio (/icons): administrators
                                           and designers only
    GET  /icons/mine                    -> {"designs": [{"element", "status", "updated", "reply", "changed", "png"}]}   the caller's icon designs
    GET  /icons/design?element=ID       -> {"design": {..., "doc"} | null}   one saved design (null if none)
    GET  /icons/file/<name>.png         -> a stored icon PNG (a design, a proposal or a replaced picture)
    POST /icons/save    {"element", "doc", "png"} -> {"design"}   save the studio's design (up to MAX_ICON_BODY bytes)
    POST /icons/propose {"element", "note"?} -> {"design"}   send the saved design to the administrators
    POST /icons/delete  {"element"}     -> {"deleted"}   throw a design away
                                           (all of /icons/*: administrators and designers only)
    GET  /icons/previews                -> {"previews": {element id: address}}   proposed icons previewed in the game; {} for
                                           anyone but administrators and designers
    POST /icons/preview {"id", "on"}    -> {"preview"}   preview a waiting proposal in the game (its designer or an admin)
    GET  /icons/queue                   -> {"waiting": [...], "recent": [...]}   icon proposals, for the review page (admins)
    POST /icons/handle  {"id", "action", "reply"?} -> approve (the icon goes into the pictures folder at once) or reject (admins)
    POST /icons/undo    {"id"}          -> {"restored"}   take back the latest approval of an element (admins)
    GET  /patches.css                   -> the design patches that apply to the caller: those switched on, plus those in
                                           preview for administrators and designers (patches.py; linked from every page)
    GET  /patches/text                  -> {"changes": [{"page", "selector", "text", "patch"}]}   the same patches' text changes
    GET  /patches/list                  -> {"patches": [{"name", "title", "state", "text_changes", "problem"}]}   administrators
                                           and designers only
    POST /patches/set   {"name", "state"} -> {"patches": [...]}   switch a patch to off, preview or on (administrators and designers)
    POST /solo/start                    -> {"id", "url"}   the caller's private solo game: the one running, or a new one
                                           that carries on from what they found before (saved after every discovery)
    GET  /prize                         -> this window's prize: {"available", "unlocked", "almanac_size", "needed", "streak",
                                           "window", "closes_in"}, and once unlocked "target", "colour", "won", "running"
    GET  /prize/history                 -> {"windows": [...]}   closed windows: the prize, whether you won it, a way to make it
    POST /prize/start   {}              -> {"id", "url"}   your run at the prize: the one in progress, or a new one from your
                                           Almanac without the target (403 below 100 elements)
    GET  /races                         -> {"races": [open lobbies], "mine": id or null, "max_races"}
    POST /races         {"goal"}        -> a new race room (goal "target": first to discover a named element;
                                           goal "count": first to have 100 elements); the caller is its host
    GET  /races/<id>                    -> the room: state (lobby, countdown, running, finished), racers and their
                                           counts, the target, winner, and "game" (the caller's own world)
    POST /races/<id>/join | /leave | /start     (only the host can start, with at least 2 racers)
    GET  /race/<id>                     -> the lobby / results page
    POST /games/resume  {"id"}          -> {"id", "name", "url"}      (works even with 3 games running)

Per game, under /g/<game-id> (every POST except /join also carries {"player": <token>}):
    GET  /g/<id>                                          the game page
    POST /g/<id>/join          {}                         -> {"token", "pid", "name"}   (name = the username)
                        (409 if 5 players are already in, or this account is already in the game)
    POST /g/<id>/cursor        {"x", "y"}  (null/null hides)  -> {}
    POST /g/<id>/tile/add      {"element", "x", "y"}      -> tile
    POST /g/<id>/tile/grab     {"tile"}                   -> {}   (409 if someone else holds it)
    POST /g/<id>/tile/move     {"tile", "x", "y", "cx", "cy"} -> {}
    POST /g/<id>/tile/drop     {"tile", "x", "y"}         -> {}
    POST /g/<id>/tile/remove   {"tile"}                   -> {}
    POST /g/<id>/tiles/clear   {}                         -> {"cleared"}
    POST /g/<id>/end           {"save": true | false}     -> {"saved"}   ends the game for everyone
                        (saving: 403 unless the caller is the account that created the game)
    POST /g/<id>/combine       {"b": target tile, and "a": held tile or "element",
                                "x", "y"}                 -> {"results", "new", "tiles", "removed"}
    POST /g/<id>/hint          {"kind": "can_make" | "try" | "find", "target"}  -> a private hint
    POST /g/<id>/journal       {}                         -> {"elements": [...]}   every discovered element with the
                                           recipes that make it and use it (only fully discovered ones)
    POST /g/<id>/genie         {"element"}                -> {"results", "new", "tiles", "genie"}
    GET  /g/<id>/events?player=<token>                    -> server-sent events:
        snapshot, players, discovered, genie, cursor, tile_added, tile_grabbed,
        tile_moved, tile_dropped, tile_removed, tiles_cleared ({"pid", "name"} of whoever sent the cat), ended
Positions are fractions (0..1) of the workspace size.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import html
import ipaddress
import json
import logging
import logging.handlers
import mimetypes
import os
import queue
import re
import secrets
import signal
import socket
import ssl
import sys
import threading
import time
from collections import Counter
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qs, unquote, urlsplit

import alchemylog
import api
from accounts import MAX_ACCOUNTS, SESSION_MAX_SECONDS, AccountStore, account_limit, clean_email, key_of
from achievements import ACHIEVEMENTS, BADGES, MULTIPLAYER_UNLOCK_AT, describe_badges
from achievements import describe as describe_achievements
from achievements import one as achievement_json
from bots import BotPolicy, BotRunner, bot_loop
from breach import BreachChecker
from captcha import ORIGIN as TURNSTILE_ORIGIN
from captcha import Turnstile
from cast import CAST
from custom import BUILDER_FIELDS, CustomStore
from daily import DailyStore
from drafts import DraftStore
from emotes import emote_list
from erasure import erase_account
from games import IDLE_CLOSE_SECONDS, MAX_GAMES, GameRegistry
from hints import find_element
from hotreload import restore_snapshot, write_snapshot
from iconstore import IconStore
from inactive import inactive_loop
from invites import InviteStore
from mailer import MailConfigError, Mailer, verification_message
from metrics import Metrics, metrics_loop
from namefilter import NameFilter
from notify import account_changed
from patches import PatchError, PatchStore
from pictures import PictureIndex, slugify
from pool import PoolError, load_pool
from prizes import PrizeStore
from profiles import ProfileStore, profile_loop
from ratelimit import ACTION_BURST, ACTION_RATE, MOTION_BURST, MOTION_RATE, TokenBuckets
from recipes import RecipeError, load_recipes
from reports import REASONS, ReportStore, clean_note
from safepaths import approved
from saves import SaveStore
from solo import SoloStore
from state import GameError, GameState, heartbeat, stamp
from throttle import Throttle, TicketStore, client_ip, parse_networks, throttle_key
from visitor import VisitorPolicy, is_reserved

BASE_DIR = Path(__file__).resolve().parent
MAX_BODY = 4096
MAX_ICON_BODY = 800_000   # an icon design with its pixel layers and PNG (iconstore.py bounds each part); /icons/save only
MAX_DRAIN = 65536  # an unread request body up to this size is read and thrown away before the connection closes
KEEPALIVE_SECONDS = 3  # a heartbeat this often: a closed browser is noticed on the second failed write, a silent one by the page
ACTION_MAX_AGE_MS = 10_000   # an action older than this is not carried out: it was stuck behind a broken connection
TOO_LATE = "that arrived too late (your connection was interrupted), so nothing was changed"
SESSION_COOKIE = "alchemy_session"   # HttpOnly, so scripts on the page cannot read it; also accepted: an X-Session header (API clients)
MAX_CONNECTIONS_PER_PEER = 60   # open connections from one directly connected address (not a trusted proxy, which carries everybody)
MAX_STREAMS_PER_CLIENT = 12     # open event streams for one client address, found through the proxy headers (several players may share one)
MAX_CONNECTIONS = 600  # open connections at once (each takes a thread; the event streams stay open); more are turned away
REFUSAL_LOG_SECONDS = 30  # a refused address is logged at most this often (with what its open connections were doing)
CURSOR_BATCH_SECONDS = 0.03  # after a cursor update, the stream waits this long to send the room's pointer moves together

ACTIONS = ("/end", "/combine", "/cursor", "/emote", "/genie", "/hint", "/journal", "/tile/add", "/tile/grab", "/tile/move",
           "/tile/drop", "/tile/remove", "/tiles/clear")
GAME_PATH = re.compile(r"^/g/([a-z0-9-]+)(/[a-z/]*)?$")
RACE_PATH = re.compile(r"^/races/([a-z0-9-]+)(/(?:join|leave|start))?$")
CHALLENGE_PATH = re.compile(r"^/c/([A-Za-z0-9_-]{1,32})(/info|/play|/report)?$")   # a challenge somebody built, by its link

# Some systems (notably Windows registries) map .js to text/plain; be explicit.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("font/woff2", ".woff2")


def run_action(state: GameState, path: str, token: str, body: dict[str, Any]) -> dict[str, Any]:
    if path == "/combine":
        return state.combine(token, body.get("b"), tile=body.get("a"), element=body.get("element"),
                             x=body.get("x"), y=body.get("y"))
    if path == "/cursor":
        return state.set_cursor(token, body.get("x"), body.get("y"))
    if path == "/tile/add":
        return state.add_tile(token, body.get("element"), body.get("x"), body.get("y"))
    if path == "/tile/grab":
        return state.grab_tile(token, body.get("tile"))
    if path == "/tile/move":
        return state.move_tile(token, body.get("tile"), body.get("x"), body.get("y"),
                               body.get("cx"), body.get("cy"))
    if path == "/tile/drop":
        return state.drop_tile(token, body.get("tile"), body.get("x"), body.get("y"))
    if path == "/tile/remove":
        return state.remove_tile(token, body.get("tile"))
    if path == "/tiles/clear":
        return state.clear_tiles(token)
    if path == "/emote":
        return state.emote(token, body.get("emote"))
    if path == "/hint":
        return state.hint(token, body.get("kind"), body.get("target"))
    if path == "/journal":
        return state.journal(token)
    if path == "/genie":
        return state.genie_use(token, body.get("element"))
    raise GameError(404, "not found")


log = logging.getLogger("alchemy.auth")
SLOW_REQUEST_SECONDS = 1.0   # a request slower than this is logged as a warning, whatever it was


def too_late(body: Mapping[str, Any]) -> bool:
    """True if the page stamped this action (`sent`, in the server's own time) more than ACTION_MAX_AGE_MS ago. A request
    without a stamp (an older page, a bot) is never late."""
    sent = body.get("sent")
    return isinstance(sent, (int, float)) and not isinstance(sent, bool) and stamp() - sent > ACTION_MAX_AGE_MS


def default_pool(recipes: str, named: str | None) -> Path | None:
    """The pool file to load. The private pool belongs to the private book: a made-up recipe file gets none unless one is named."""
    if named:
        return Path(named)
    book = Path(recipes)
    return book.with_name("challenge_pool.json") if book.name == "recipes.json" else None


def log_safe(value: object, limit: int = 40) -> str:
    """Text from a request made safe for a log line: printable ASCII only (anything else becomes '?'), cut to `limit` characters.

    Without this a username containing a line break could write a line of its own, such as a forged "login ok".
    """
    return re.sub(r"[^\x20-\x7e]", "?", str(value)).replace("\r", "?").replace("\n", "?")[:limit]


def looks_like_email(text: str) -> bool:
    """name@host.tld: exactly one "@", a dot inside the host, no spaces and none of < > " '. (By hand: a regex here can run slowly.)"""
    name, at, host = text.partition("@")
    if not at or not name or "@" in host:
        return False
    if any(c.isspace() or c in "<>\"'" for c in name + host):
        return False
    return "." in host[1:-1]


def cursor_pid(message: str) -> str | None:
    """The player a cursor event is about, or None if `message` is any other kind of event."""
    if not message.startswith("event: cursor\n"):
        return None
    try:
        return str(json.loads(message.split("data: ", 1)[1])["pid"])
    except (IndexError, KeyError, ValueError, TypeError):
        return None


def coalesce_cursors(messages: list[str]) -> list[str]:
    """Keep only each player's newest cursor event in a batch; every other event stays, in order.

    A pointer position is out of date the moment the next one exists, so a stream that is behind should send the latest
    one, not all of them. Hiding a cursor is a cursor event too, so the newest of "moved" and "hidden" always wins.
    """
    pids = [cursor_pid(message) for message in messages]
    newest = {pid: i for i, pid in enumerate(pids) if pid is not None}
    return [message for i, (message, pid) in enumerate(zip(messages, pids)) if pid is None or newest[pid] == i]


def configure_logging(log_file: str | None, days: int = 14) -> logging.Handler:
    """Send the server's messages to a file that starts afresh each midnight and keeps `days` old files (default: stderr).

    The messages include client addresses and usernames (logins, sign-ups, failures), so they are not kept for long: see /privacy.
    Returns the handler that was installed.
    """
    handler: logging.Handler
    if log_file:
        handler = logging.handlers.TimedRotatingFileHandler(log_file, when="midnight", backupCount=max(1, days),
                                                            encoding="utf-8", delay=True)
    else:
        handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter(alchemylog.LOG_FORMAT))
    handler.addFilter(alchemylog.RequestFilter())
    root = logging.getLogger()
    for old in list(root.handlers):
        root.removeHandler(old)
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    return handler


def build_csp(turnstile: bool) -> str:
    """The Content-Security-Policy: our own files only, plus Cloudflare's origin when the Turnstile widget is on."""
    extra = f" {TURNSTILE_ORIGIN}" if turnstile else ""
    return (f"default-src 'self'; script-src 'self'{extra}; style-src 'self'; "
            f"img-src 'self' data:; connect-src 'self'{extra}; frame-src 'self'{extra}; object-src 'none'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


class AlchemyServer(ThreadingHTTPServer):
    daemon_threads = True      # SSE handler threads must not block shutdown
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], registry: GameRegistry, static_dir: str | Path,
                 accounts: AccountStore, listen_fd: int | None = None, drafts: DraftStore | None = None) -> None:
        if listen_fd is None:
            super().__init__(address, Handler)
        else:
            # A reload (see hotreload.py): carry on with the socket the previous copy was listening on.
            super().__init__(address, Handler, bind_and_activate=False)
            self.socket.close()
            self.socket = socket.socket(fileno=listen_fd)
            self.server_address = self.socket.getsockname()
        self.registry = registry
        self.accounts = accounts
        self.drafts = drafts or DraftStore(None)  # draft recipes and promotion requests (memory only if no file)
        self.contact = ""      # how to reach the person who runs this server, shown on /terms and /privacy (--contact)
        self.public_base = ""  # how other players reach this server, e.g. http://192.168.1.20:8000 (set by main)
        self.static_dir = Path(static_dir).resolve()
        self.login_throttle = Throttle(20, 60.0)    # password guesses per client address
        self.register_throttle = Throttle(5, 600.0)  # new accounts per client address
        self.invites: InviteStore | None = None      # set by --require-invite: signup then needs a single-use code
        self.captcha: Turnstile | None = None        # set by --turnstile-site-key: signup needs a Turnstile answer
        self.mailer: Mailer | None = None            # set by --require-email-verification: signup needs a confirmed email
        self.public_url = ""                         # how links in emails reach us, e.g. https://alchemy.example.com
        self.resend_throttle = Throttle(10, 3600.0)  # "send the email again" requests per client address
        self.email_throttle = Throttle(3, 3600.0)    # verification emails per mailbox
        self.csp = build_csp(False)
        self.started = time.time()
        self.metrics = Metrics()   # players, rooms and CPU over the last 24 hours, for the operations page (metrics.py)
        self.stats: Counter[str] = Counter()  # things that happened since the server started, for the operations page
        self._stats_lock = threading.Lock()
        self.names = NameFilter.load()               # blocked words in usernames, game names and recipe names (--blocklist-file adds more)
        self.reports = ReportStore(None)             # player reports for the administrators (--reports-file keeps them on disk)
        self.icons = IconStore(None, None)            # icon designs and proposals (iconstore.py; --icons-file keeps them on disk)
        self.patches = PatchStore(BASE_DIR / "patches", None)   # design patches (patches.py; --patches-state-file keeps their state)
        self.games_throttle = Throttle(10, 3600.0)   # games one account may start per hour
        self.reports_throttle = Throttle(5, 3600.0)  # reports one account may send per hour
        self.builds_throttle = Throttle(30, 3600.0)  # challenges one account may try to build per hour (each is searched for a way)
        self.challenge_throttle = Throttle(30, 60.0)  # times a minute one account may open or start built challenges
        self.tickets = TicketStore()                 # one-time passes for event streams
        self.motion_limit = TokenBuckets(MOTION_RATE, MOTION_BURST)   # cursor and tile moves per player (ratelimit.py)
        self.action_limit = TokenBuckets(ACTION_RATE, ACTION_BURST)   # every other game request per player
        self.ticket_throttle = Throttle(30, 60.0)    # tickets one player token may ask for per minute (a reconnect needs one)
        self.max_connections = MAX_CONNECTIONS       # see --max-connections
        self.open_connections = 0
        self.per_peer: dict[str, int] = {}           # open connections by directly connected address (never counts trusted proxies)
        self.client_streams: dict[str, int] = {}     # open event streams by client address bucket
        self.activity: dict[int, list] = {}          # id(connection) -> [address, what it is doing, since]: for the refusal log line
        self.refusal_log: dict[str, tuple[float, int]] = {}   # address -> (when its last refusal was logged, refusals not logged since)
        self.max_per_peer = MAX_CONNECTIONS_PER_PEER
        self.max_streams_per_client = MAX_STREAMS_PER_CLIENT
        self.trusted_proxies: list = []              # addresses whose X-Forwarded-* headers are believed (--trusted-proxy)
        self.client_ip_header = ""                   # a header holding the client's address, set by the proxy (--client-ip-header)

    def bump(self, counter: str) -> None:
        with self._stats_lock:
            self.stats[counter] += 1

    def _peer_key(self, client_address: Any) -> str | None:
        """The directly connected address as a counting key, or None for a trusted proxy (all players arrive through it)."""
        try:
            peer = ipaddress.ip_address(str(client_address[0]))
        except (ValueError, IndexError, TypeError):
            return None
        if any(peer in net for net in self.trusted_proxies):
            return None
        return throttle_key(str(peer))

    def process_request(self, request: Any, client_address: Any) -> None:
        """Start a thread for the connection, unless too many are already open (then it is closed at once)."""
        peer = self._peer_key(client_address)
        with self._stats_lock:
            full = (self.open_connections >= self.max_connections
                    or (peer is not None and self.per_peer.get(peer, 0) >= self.max_per_peer))
            if not full:
                self.open_connections += 1
                if peer is not None:
                    self.per_peer[peer] = self.per_peer.get(peer, 0) + 1
        if full:
            self.bump("connections_refused")
            self._log_refusal(peer, client_address)
            if not isinstance(request, ssl.SSLSocket):   # a TLS socket would start a handshake here, in the accept loop
                try:
                    request.settimeout(1.0)
                    request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nRetry-After: 5\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    # Closing a socket with the client's request still unread makes Windows (and sometimes Linux) reset the
                    # connection, and the reset can destroy the 503 before the client reads it: finish sending, then take what
                    # has already arrived (briefly: this runs in the accept loop) before closing.
                    request.shutdown(socket.SHUT_WR)
                    request.settimeout(0.05)
                    request.recv(65536)
                except OSError:
                    pass
            self.shutdown_request(request)
            return
        self.note_activity(request, "connected, no request yet", peer=peer if peer is not None else str(client_address[0]))
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.forget_activity(request)
            self._connection_closed(peer)
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.forget_activity(request)
            self._connection_closed(self._peer_key(client_address))

    # ---- what each open connection is doing, so a refusal can say what filled the address's share ----

    def note_activity(self, request: Any, what: str, peer: str | None = None) -> None:
        """Record what this connection is doing now ("GET /static/app.js", "idle keep-alive", …); peer only on the first call."""
        with self._stats_lock:
            entry = self.activity.get(id(request))
            if entry is None:
                self.activity[id(request)] = [peer or "?", what, time.monotonic()]
            else:
                entry[1], entry[2] = what, time.monotonic()

    def forget_activity(self, request: Any) -> None:
        with self._stats_lock:
            self.activity.pop(id(request), None)

    def _log_refusal(self, peer: str | None, client_address: Any) -> None:
        """One warning per address at most every REFUSAL_LOG_SECONDS, saying how full things were and what the address's open
        connections were doing (grouped, oldest first within each group), plus how many refusals the quiet period hid.
        Runs in the accept loop, so it only counts: no lookups, no I/O beyond the log line."""
        who = peer if peer is not None else str(client_address[0])
        now = time.monotonic()
        with self._stats_lock:
            last, hidden = self.refusal_log.get(who, (0.0, 0))
            if now - last < REFUSAL_LOG_SECONDS:
                self.refusal_log[who] = (last, hidden + 1)
                return
            self.refusal_log[who] = (now, 0)
            if len(self.refusal_log) > 1000:   # many addresses refused over time: forget the quiet ones
                self.refusal_log = {k: v for k, v in self.refusal_log.items() if now - v[0] < REFUSAL_LOG_SECONDS}
            mine =[(what, now - since) for (owner, what, since) in self.activity.values() if owner == who]
            from_peer = self.per_peer.get(peer, 0) if peer is not None else len(mine)
            overall = self.open_connections
        groups: dict[str, list[float]] = {}
        for what, age in mine:
            groups.setdefault(what, []).append(age)
        summary = "; ".join(f"{len(ages)} × {what} (longest {max(ages):.0f}s)"
                            for what, ages in sorted(groups.items(), key=lambda item: -len(item[1]))) or "none tracked"
        logging.getLogger("alchemy.server").warning(
            "refused a connection from %s with 503: %d open from that address (limit %d), %d overall (limit %d); "
            "its open connections: %s%s",
            who, from_peer, self.max_per_peer, overall, self.max_connections, summary,
            f"; {hidden} more refused from it since the last such line" if hidden else "")

    def _connection_closed(self, peer: str | None = None) -> None:
        with self._stats_lock:
            self.open_connections -= 1
            if peer is not None and peer in self.per_peer:
                self.per_peer[peer] -= 1
                if self.per_peer[peer] <= 0:
                    del self.per_peer[peer]

    def claim_stream(self, bucket: str) -> bool:
        """Count one more open event stream for this client; False if it already has its share."""
        with self._stats_lock:
            if self.client_streams.get(bucket, 0) >= self.max_streams_per_client:
                return False
            self.client_streams[bucket] = self.client_streams.get(bucket, 0) + 1
            return True

    def release_stream(self, bucket: str) -> None:
        with self._stats_lock:
            left = self.client_streams.get(bucket, 0) - 1
            if left > 0:
                self.client_streams[bucket] = left
            else:
                self.client_streams.pop(bucket, None)

    def handle_error(self, request: Any, client_address: Any) -> None:
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError, ssl.SSLError)):
            return  # a browser closing a tab is not worth a traceback
        self.bump("server_errors")
        # Logged with its traceback but not with the client's address (the default handler prints it), so addresses
        # appear only in the activity log, which is deleted by age.
        logging.getLogger("alchemy.server").exception("unexpected error while handling a request")


class Handler(BaseHTTPRequestHandler):
    server_version = "CoopAlchemy/1.0"
    protocol_version = "HTTP/1.1"  # keep-alive: a browser reuses one connection for its many small requests (cursors!)
    server: AlchemyServer
    # Seconds a client may stall while sending a request, and also how long an idle kept-alive connection is held open
    # (the event stream only writes, so it is not affected).
    timeout = 30

    SECURITY_HEADERS = (
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
        ("Referrer-Policy", "no-referrer"),
        ("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"),
        ("Cross-Origin-Opener-Policy", "same-origin"),
    )

    def handle_one_request(self) -> None:
        self._cookies_out: list[str] = []   # Set-Cookie lines for this request's response only (a connection serves many)
        self._status = 0
        self._began = 0.0
        try:
            super().handle_one_request()
            if self._began:   # a request was read (an idle keep-alive connection closing has nothing to report)
                self.server.note_activity(self.request, "idle keep-alive (between requests)")
                took = time.monotonic() - self._began
                accounty = self.path in ("/register", "/login") and self.command == "POST"
                stream = self.path.split("?")[0].endswith("/events")   # an event stream stays open on purpose
                if accounty or (took >= SLOW_REQUEST_SECONDS and not stream):
                    (log.warning if took >= SLOW_REQUEST_SECONDS else log.info)(
                        "%s %s -> %s in %.0f ms", self.command, self.path.split("?")[0], self._status, took * 1000)
        finally:
            alchemylog.end_request()

    def parse_request(self) -> bool:
        ok = super().parse_request()
        if ok:
            self._began = time.monotonic()   # the request line and headers are in: from here on the time is ours, not the client's
            self.server.note_activity(self.request, f"{self.command} {self.path.split('?')[0][:80]}")   # never the query: tickets
            try:
                alchemylog.begin_request(self._client())   # every log line this request causes carries its id and address
            except Exception:   # a malformed forwarding header must not stop the request being served
                alchemylog.begin_request(str(self.client_address[0]))
        return ok

    def log_request(self, code: Any = "-", size: Any = "-") -> None:   # the base class calls this when it answers
        self._status = code

    def _session_token(self) -> tuple[str, bool]:
        """(the session token the caller sent, whether it came in the cookie). The X-Session header wins if both are present."""
        header = self.headers.get("X-Session", "")
        if header:
            return header, False
        raw = self.headers.get("Cookie", "")
        if SESSION_COOKIE in raw:
            try:
                jar: SimpleCookie = SimpleCookie()
                jar.load(raw)
                if SESSION_COOKIE in jar:
                    return jar[SESSION_COOKIE].value, True
            except CookieError:
                pass
        return "", False

    def _set_session_cookie(self, token: str) -> None:
        """Hand the browser its session as an HttpOnly cookie (SameSite=Lax: other sites' requests do not carry it)."""
        self._cookies_out.append(self._cookie_line(token, int(SESSION_MAX_SECONDS)))

    def _clear_session_cookie(self) -> None:
        self._cookies_out.append(self._cookie_line("", 0))

    def _cookie_line(self, value: str, max_age: int) -> str:
        line = f"{SESSION_COOKIE}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax"
        return line + "; Secure" if self._https() else line   # Secure cookies are refused over plain http, e.g. on a LAN

    def end_headers(self) -> None:
        for line in getattr(self, "_cookies_out", ()):
            self.send_header("Set-Cookie", line)
        self._cookies_out = []
        self.send_header("Content-Security-Policy", self.server.csp)
        for name, value in self.SECURITY_HEADERS:
            self.send_header(name, value)
        if self._https():
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        if self.close_connection:
            self.send_header("Connection", "close")  # so the browser does not try to reuse a connection we are about to drop
        super().end_headers()

    def _plan_for_request_body(self) -> None:
        """Decide, before replying, whether this connection may carry another request.

        Keep-alive treats whatever follows a request as the next request, so a body we never read (or cannot read, such
        as a chunked one) would be misread as one. Bodies we do not expect, or that are too big to throw away, end the
        connection instead; small unread POST bodies are discarded after the reply (see _discard_unread_body).
        """
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.close_connection = True
            return
        if length < 0 or (length > 0 and self.command != "POST") or length > MAX_DRAIN:
            self.close_connection = True

    def _same_origin(self) -> bool:
        """False if a browser says this request comes from a page on another site."""
        origin = self.headers.get("Origin")
        return origin is None or urlsplit(origin).netloc == self.headers.get("Host", "")

    def _client(self) -> str:
        """The caller's address, looking through a trusted reverse proxy (see --trusted-proxy)."""
        peer = str(self.client_address[0])
        header = self.server.client_ip_header
        return client_ip(peer, self.headers.get("X-Forwarded-For"), self.server.trusted_proxies,
                         self.headers.get(header) if header else None)

    def _https(self) -> bool:
        """True if the browser reached us over HTTPS: directly, or via a trusted proxy that says so."""
        if self.server.public_base.startswith("https://"):
            return True
        peer = ipaddress.ip_address(self.client_address[0])
        return (any(peer in net for net in self.server.trusted_proxies)
                and self.headers.get("X-Forwarded-Proto", "").lower() == "https")

    def log_message(self, format: str, *args: Any) -> None:  # keep the console quiet
        pass

    # ---- routing ------------------------------------------------------

    # What a login made with an administrator's temporary password may do before the owner chooses their own password.
    PASSWORD_CHANGE_PATHS = ("/me", "/account/change-password")

    def _user(self) -> str:
        """The username of the logged-in caller (401 if there is no valid session).

        The 401 says why in "reason": "no_account" if the session's account has been deleted, else "not_logged_in".

        An account whose password an administrator reset (a temporary one) can do nothing else until its owner has chosen a new
        password (403), so the temporary password is not a working login for anyone who learned it.
        """
        accounts = self.server.accounts
        token, from_cookie = self._session_token()
        name = accounts.username(token)
        if name is None:
            if from_cookie and accounts.disabled_session(token) is None:   # a disabled one is still needed by GET /me
                self._clear_session_cookie()   # the server forgot this session: stop sending it
            if accounts.account_gone(token):
                raise GameError(401, "that account no longer exists", reason="no_account")
            raise GameError(401, "please log in", reason="not_logged_in")
        if (not from_cookie and token and self.headers.get("Sec-Fetch-Site") == "same-origin"
                and SESSION_COOKIE not in self.headers.get("Cookie", "")):
            self._set_session_cookie(token)    # a browser still holding the old localStorage token moves over to the cookie
        if urlsplit(self.path).path not in self.PASSWORD_CHANGE_PATHS and accounts.must_change_password(name):
            raise GameError(403, "an administrator gave you a temporary password: choose your own on the home page first")
        return name

    def do_GET(self) -> None:
        self._plan_for_request_body()
        parts = urlsplit(self.path)
        path = parts.path
        try:
            if path == "/login":
                self._static("login.html")
            elif path == "/privacy":
                self._page("privacy.html")
            elif path == "/terms":
                self._page("terms.html")
            elif path == "/ops":
                self._static("ops.html")
            elif path == "/ops/status":
                self._admin()
                self._json(200, self._ops_status())
            elif path == "/ops/accounts":
                self._admin()
                self._json(200, {"accounts": self.server.accounts.listing()})
            elif path == "/ops/games":
                self._admin()
                runner = self.server.registry.bots
                self._json(200, {"games": self.server.registry.overview(), "max_games": self.server.registry.max_games,
                                 "companions": runner.listing() if runner is not None else [],
                                 "companions_on": bool(runner is not None and runner.policy.enabled)})
            elif path == "/ops/reports":
                self._admin()
                self._json(200, {"reports": self.server.reports.listing()})
            elif path == "/ops/invites":
                self._admin()
                invites = self.server.invites
                self._json(200, {"enabled": invites is not None, "codes": invites.listing() if invites else []})
            elif path == "/patches.css":   # linked from every page's <head>: the design patches that apply to this visitor
                self._send_text(200, self.server.patches.css(self._sees_previews()), "text/css; charset=utf-8")
            elif path == "/patches/text":
                self._json(200, {"changes": self.server.patches.text(self._sees_previews())})
            elif path == "/patches/list":
                self._admin_or_designer()
                self._json(200, {"patches": self.server.patches.listing()})
            elif path == "/favicon.ico":   # browsers ask for it by this name whatever the pages say
                self._static("favicon.svg")
            elif path == "/icons":
                self._static("icons.html")
            elif path == "/guides":
                self._static("guides.html")
            elif path == "/icons/set":
                self._static("icons-set.html")
            elif path == "/icons/elements":
                self._json(200, self._icon_elements())
            elif path == "/icons/mine":
                self._json(200, {"designs": self.server.icons.mine(self._admin_or_designer())})
            elif path == "/icons/design":
                who, element = self._admin_or_designer(), self._icon_element(parse_qs(parts.query).get("element", [""])[0])
                design = self.server.icons.design(who, element)
                self._json(200, {"design": design})   # None when nothing is saved yet (not a 404: the studio asks every time)
            elif path.startswith("/icons/file/") and path.endswith(".png"):
                self._admin_or_designer()
                data = self.server.icons.file(path[len("/icons/file/"):-len(".png")])
                if data is None:
                    raise GameError(404, "no such picture")
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "private, max-age=86400")   # a stored file never changes: new work gets a new name
                self.end_headers()
                self.wfile.write(data)   # NOSONAR (PNG bytes from the icon store, sent as image/png with nosniff, not HTML)
            elif path == "/icons/previews":   # every page that shows pictures asks; only admins and designers get any
                self._json(200, {"previews": self._icon_previews()})
            elif path == "/icons/queue":
                self._admin()
                pictures = self.server.registry.pictures
                self._json(200, self.server.icons.queue(lambda eid: pictures.url_for(eid) if pictures is not None else None))
            elif path == "/healthz":  # for the supervisor and deploy checks: answers only if the server is really working
                self._json(200, {"ok": True})
            elif path == "/auth-config":
                server = self.server
                self._json(200, {"invite_required": server.invites is not None,
                                 "email_required": server.mailer is not None,
                                 "turnstile_site_key": server.captcha.site_key if server.captcha else None})
            elif path == "/verify":
                self._static("verify.html")
            elif path == "/me":
                accounts = self.server.accounts
                disabled = accounts.disabled_session(self._session_token()[0])
                if disabled is not None:   # only /me says this: Fairy Chess has to tell a ban from a sign-out
                    self._json(403, {"error": "this account has been disabled by an administrator", "reason": "disabled",
                                     "disabled": True, "username": disabled})
                    return
                username = self._user()
                self._json(200, {"username": username, "admin": accounts.is_admin(username),
                                 "designer": accounts.is_designer(username),
                                 "must_change_password": accounts.must_change_password(username),
                                 "password_breached": accounts.password_breached(username)})
            elif path == "/create":
                self._static("create.html")
            elif path == "/create/data":
                self._json(200, self._create_data())
            elif path == "/admin":
                self._static("admin.html")
            elif path == "/admin/queue":
                self._admin()
                self._json(200, {"proposals": self.server.drafts.queue(self.server.registry.book)})
            elif path == "/admin/approved":
                self._admin()
                self._json(200, self.server.drafts.approved(self.server.registry.book))
            elif path == "/lan":
                self._user()
                self._json(200, {"base": self.server.public_base})
            elif path in ("/", "/index.html"):
                self._static("home.html")
            elif path == "/games":
                self._user()
                self._json(200, self._game_list())
            elif path == "/saved":
                self._json(200, {"games": self.server.registry.find_saved(self._user())})
            elif path == "/solo":
                self._json(200, self._solo_status())
            elif path == "/profile":
                self._json(200, self._profile_view(self._user()))
            elif path == "/achievements":
                username = self._user()
                registry = self.server.registry
                self._json(200, {"solo": describe_achievements(registry.solo.achievements(username)),
                                 **describe_badges(registry.profiles.achievements(username))})
            elif path == "/emotes":
                self._user()
                self._json(200, {"emotes": emote_list()})
            elif path == "/daily":
                self._json(200, self.server.registry.daily_status(self._user()))
            elif path == "/daily/history":
                self._json(200, self.server.registry.daily_history(self._user()))
            elif path == "/prize":
                self._json(200, self.server.registry.prize_status(self._user()))
            elif path == "/prize/history":
                self._json(200, self.server.registry.prize_history(self._user()))
            elif path == "/build":
                self._static("build.html")
            elif path == "/build/data":
                self._json(200, self.server.registry.build_data(self._user()))
            elif path.startswith("/c/"):
                match = CHALLENGE_PATH.match(path)
                if match and not match.group(2):
                    self._static("challenge.html")
                elif match and match.group(2) == "/info":
                    user = self._user()
                    self._limit_challenge_opens(user)
                    self._json(200, self.server.registry.custom_info(user, match.group(1)))
                else:
                    raise GameError(404, "not found")
            elif path == "/ops/challenges":
                self._admin()
                self._json(200, {"challenges": self.server.registry.custom.listing()})
            elif path == "/races":
                self._json(200, self.server.registry.list_races(self._user()))
            elif path.startswith("/races/"):
                match = RACE_PATH.match(path)
                if not match or match.group(2):
                    raise GameError(404, "not found")
                self._json(200, self.server.registry.race_status(match.group(1), self._user()))
            elif path.startswith("/race/") and re.fullmatch(r"/race/[a-z0-9-]+", path):
                self._static("race.html")
            elif path == "/version":
                self._json(200, {"version": self._static_version()})
            elif path == "/images":
                self._admin()
                pictures = self.server.registry.pictures
                self._json(200, {"pictures": pictures.all_urls() if pictures is not None else {}})
            elif path.startswith("/pic/") and path.endswith(".png"):
                self._picture(path[len("/pic/"):-len(".png")])
            elif path.startswith("/static/"):
                self._static(unquote(path[len("/static/"):]))
            else:
                match = GAME_PATH.match(path)
                if not match:
                    raise GameError(404, "not found")
                slug, rest = match.group(1), (match.group(2) or "").rstrip("/")
                game = self.server.registry.get(slug)
                if rest == "":
                    if game is None:
                        self._missing_game_page()
                    else:
                        self._static("index.html")
                elif rest == "/events":
                    if game is None:
                        raise GameError(404, "that game does not exist (it may have ended)")
                    self._events(game, slug, parse_qs(parts.query))
                else:
                    raise GameError(404, "not found")
        except GameError as exc:
            self._json(exc.status, exc.reply())

    def do_POST(self) -> None:
        self._body_read = False
        self._plan_for_request_body()
        try:
            self._handle_post()
        finally:
            self._discard_unread_body()

    def _discard_unread_body(self) -> None:
        """Read a request body nobody looked at (e.g. we answered 403 or 404 first) so closing does not reset the connection.

        Closing a socket that still holds unread incoming data makes Windows (and sometimes other systems) send a
        reset, which can destroy the reply we just wrote: the browser sees "connection aborted" instead of the error.
        """
        if self._body_read:
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if 0 < length <= MAX_DRAIN:
                self.rfile.read(length)
        except (ValueError, OSError):
            pass  # a bad header or a client that went away: nothing to tidy up

    def _handle_post(self) -> None:
        try:
            path = urlsplit(self.path).path
            if not self._same_origin():
                raise GameError(403, "cross-site request refused")
            if path in ("/register", "/login", "/logout", "/verify-email", "/resend-verification"):
                self._account_action(path, self._read_json())
                return
            if path == "/games":
                raw_name = self._read_json().get("name")
                user = self._user()
                self._require_multiplayer(user)
                if isinstance(raw_name, str) and raw_name.strip():
                    self.server.names.check(raw_name, "game name")
                self._limit_game_starts(user)
                try:
                    game = self.server.registry.create(raw_name, user)
                except GameError as exc:
                    if exc.status == 409 and "are already running" in exc.message:
                        self.server.bump("lobby_full")   # someone wanted to play and the server said the lobby is full: demand
                    raise
                self._json(200, {"id": game.slug, "name": game.name, "url": f"/g/{game.slug}"})
                return
            if path == "/solo/start":
                game = self.server.registry.start_solo(self._user())
                self._json(200, {"id": game.slug, "url": f"/g/{game.slug}"})
                return
            if path == "/daily/start":
                body = self._read_json()
                game = self.server.registry.start_daily(self._user(), body.get("tier"), body.get("fresh") is True)
                self._json(200, {"id": game.slug, "url": f"/g/{game.slug}"})
                return
            if path == "/daily/reveal":
                self._json(200, self.server.registry.reveal_daily(self._user(), self._read_json().get("tier")))
                return
            if path == "/prize/start":
                self._read_json()
                game = self.server.registry.start_prize(self._user())
                self._json(200, {"id": game.slug, "url": f"/g/{game.slug}"})
                return
            if path.startswith(("/build/", "/c/")):
                self._json(200, self._challenge_action(path, self._read_json()))
                return
            if path == "/races":
                body = self._read_json()
                self._json(200, self.server.registry.create_race(self._user(), body.get("goal")))
                return
            race = RACE_PATH.match(path)
            if race and race.group(2):
                registry, user = self.server.registry, self._user()
                self._read_json()
                action = {"/join": registry.join_race, "/leave": registry.leave_race,
                          "/start": registry.start_race}[race.group(2)]
                self._json(200, action(race.group(1), user))
                return
            if path == "/games/resume":
                saved_id, user = self._read_json().get("id"), self._user()
                self._require_multiplayer(user)
                self._limit_game_starts(user)
                game = self.server.registry.resume(saved_id, user)
                self._json(200, {"id": game.slug, "name": game.name, "url": f"/g/{game.slug}"})
                return
            if path.startswith("/ops/"):
                self._json(200, self._ops_action(path, self._read_json()))
                return
            if path.startswith("/icons/"):
                self._json(200, self._icons_action(path))
                return
            if path == "/patches/set":
                who, body = self._admin_or_designer(), self._read_json()
                name, state = body.get("name"), body.get("state")
                try:
                    self.server.patches.set_state(name, state)
                except PatchError as exc:
                    raise GameError(400, str(exc)) from None
                log.info("%s switched design patch %s to %s", who, log_safe(str(name)), log_safe(str(state)))
                self._json(200, {"patches": self.server.patches.listing()})
                return
            if path in ("/account/change-password", "/account/delete"):
                self._account_self_service(path, self._read_json())
                return
            if path.startswith(("/create/", "/admin/")):
                self._json(200, self._drafts_action(path, self._read_json()))
                return
            match = GAME_PATH.match(path)
            rest = match.group(2) if match else None
            if not match or (rest not in ("/join", "/ticket", "/report") and rest not in ACTIONS):
                raise GameError(404, "not found")
            body = self._read_json()
            if rest == "/ticket":
                self._json(200, {"ticket": self._event_ticket(match.group(1), body.get("player"))})
                return
            if rest == "/report":
                self._report_player(match.group(1), body)
                self._json(200, {})
                return
            username = self._user() if rest == "/join" else ""
            if rest == "/end":
                save = body.get("save")
                if not isinstance(save, bool):
                    raise GameError(400, "say whether to save the game")
                if too_late(body):
                    raise GameError(409, TOO_LATE)
                ending = self.server.registry.get(match.group(1))
                if ending is not None:
                    self._check_account(ending, ending.authorize(body.get("player")))
                self._json(200, self.server.registry.end(match.group(1), body.get("player"), save))
                return
            game = self.server.registry.get(match.group(1))
            if game is None:
                raise GameError(404, "that game does not exist (it may have ended)")
            if rest == "/join":
                if not game.private:   # solo, prize and race worlds are not shared games
                    self._require_multiplayer(username)
                player = game.join(username)
                self._json(200, {"token": player.token, "pid": player.pid, "name": player.name})
            else:
                token = body.get("player")
                if not isinstance(token, str):
                    raise GameError(400, "missing player token")
                self._check_account(game, game.authorize(token))
                if rest != "/journal" and too_late(body):   # reading the journal late does no harm
                    if rest == "/cursor":
                        self._json(200, {})
                        return
                    raise GameError(409, TOO_LATE)
                limit = self.server.motion_limit if rest in ("/cursor", "/tile/move") else self.server.action_limit
                if not limit.allow(token):
                    self.server.bump("actions_limited")
                    if rest == "/cursor":   # a pointer position is out of date a moment later: drop it quietly
                        self._json(200, {})
                        return
                    raise GameError(429, "slow down: too many requests")
                self._json(200, run_action(game, rest, token, body))
        except GameError as exc:
            self._json(exc.status, exc.reply())

    # ---- helpers ------------------------------------------------------

    def _limit_game_starts(self, user: str) -> None:
        wait = self.server.games_throttle.allow(key_of(user))
        if wait:
            raise GameError(429, f"you have started a lot of games: try again in {int(wait) // 60 + 1} minutes")

    def _limit_challenge_opens(self, user: str) -> None:
        wait = self.server.challenge_throttle.allow(key_of(user))
        if wait:
            raise GameError(429, f"slow down: try again in {int(wait) + 1} seconds")

    def _check_invented(self, elements: object) -> None:
        """The words a builder chose for invented elements pass the same check as other names."""
        if not isinstance(elements, list):
            return   # the challenge's own checks refuse it
        for element in elements:
            if isinstance(element, dict):
                for value in (element.get("label"), element.get("emoji"), str(element.get("id", "")).removeprefix("custom:")):
                    self.server.names.check(value, "element name")

    def _challenge_action(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """Building, sharing, deleting, playing and reporting the challenges players make (custom.py)."""
        user = self._user()
        registry = self.server.registry
        if path == "/build/create":
            fields = {name: body[name] for name in BUILDER_FIELDS if name in body}
            self._check_invented(fields.get("custom_elements"))
            if self.server.builds_throttle.allow(key_of(user)):
                raise GameError(429, "you have made many challenges in the last hour: try again later")
            return registry.create_custom(user, fields)
        if path == "/build/delete":
            return registry.delete_custom(user, body.get("id"))
        if path == "/build/shared":
            return registry.shared_custom(user, body.get("id"))
        match = CHALLENGE_PATH.match(path)
        if match and match.group(2) == "/play":
            self._limit_challenge_opens(user)
            game = registry.start_custom(user, match.group(1))
            return {"id": game.slug, "url": f"/g/{game.slug}"}
        if match and match.group(2) == "/report":
            self._report_challenge(user, match.group(1), body)
            return {}
        raise GameError(404, "not found")

    def _report_challenge(self, user: str, code: str, body: dict[str, Any]) -> None:
        """Tell the administrators about a challenge: it is a report about its maker, naming the challenge."""
        maker = str(self.server.registry.custom.get(code).creator)
        if key_of(maker) == key_of(user):
            raise GameError(400, "you cannot report yourself")
        reason = body.get("reason")
        if reason not in REASONS:
            raise GameError(400, "say what is wrong: name, behaviour or other")
        note = clean_note(body.get("note"))
        if self.server.reports_throttle.allow(key_of(user)):
            raise GameError(429, "you have sent several reports already: the administrators will look at them")
        if self.server.reports.add(maker, reason, note, f"challenge {code}", user):
            self.server.bump("reports")
            log.info("report: %s about a built challenge (%s)", log_safe(reason), "with a note" if note else "no note")

    def _report_player(self, slug: str, body: dict[str, Any]) -> None:
        """A player tells the administrators about another player in the same game. Nothing records who sent it."""
        game = self.server.registry.get(slug)
        if game is None:
            raise GameError(404, "that game does not exist (it may have ended)")
        token = body.get("player")
        if not isinstance(token, str):
            raise GameError(400, "missing player token")
        reporter = game.authorize(token)
        self._check_account(game, reporter)
        target = game.name_of(body.get("target"))
        if target is None:
            raise GameError(404, "that player is not in this game")
        if key_of(target) == key_of(reporter.name):
            raise GameError(400, "you cannot report yourself")
        reason = body.get("reason")
        if reason not in REASONS:
            raise GameError(400, "say what is wrong: name, behaviour or other")
        note = clean_note(body.get("note"))
        wait = self.server.reports_throttle.allow(key_of(reporter.name))
        if wait:
            raise GameError(429, "you have sent several reports already: the administrators will look at them")
        if self.server.reports.add(target, reason, note, game.name, reporter.name):
            self.server.bump("reports")
            log.info("report: %s about a player (%s)", log_safe(reason), "with a note" if note else "no note")  # no names in the log

    def _check_account(self, game: GameState, player: Any) -> None:
        """A player whose account was disabled or deleted after they joined is taken out of the game and refused (403).

        Game requests carry the player's token, not the login session, so ending the session is not enough. People only:
        computer-controlled players never come through here.
        """
        if not self.server.accounts.is_active(player.name):
            game.kick(player.name)
            raise GameError(403, "this account can no longer play")

    def _event_ticket(self, slug: str, token: object) -> str:
        """A one-time pass for GET /g/<id>/events, so the player token itself never appears in a URL."""
        game = self.server.registry.get(slug)
        if game is None:
            raise GameError(404, "that game does not exist (it may have ended)")
        player = game.authorize(token)
        self._check_account(game, player)
        wait = self.server.ticket_throttle.allow(player.token)
        if wait:
            raise GameError(429, f"too many reconnects: try again in {int(wait) + 1} seconds")
        return self.server.tickets.issue(slug, player.token)

    def _register(self, body: dict[str, Any]) -> str:
        """Create an account, spending an invite code first if signup requires one."""
        accounts, invites = self.server.accounts, self.server.invites
        self.server.names.check(body.get("username"), "username")
        if is_reserved(str(body.get("username") or ""), CAST):
            raise GameError(409, "that username is taken")
        email = None
        if self.server.mailer is not None:
            if body.get("email") is None:
                raise GameError(400, "an email address is needed to create an account")
            email = body.get("email")
        if invites is None:
            return accounts.register(body.get("username"), body.get("password"), email)
        handle = invites.claim(body.get("invite"))  # 403 unless it is a valid, unused code
        try:
            username = accounts.register(body.get("username"), body.get("password"), email)
        except GameError:
            invites.release(handle)  # a typo or a taken name should not burn the code
            raise
        invites.finish(handle, username)
        return username

    def _account_action(self, path: str, body: dict[str, Any]) -> None:
        accounts = self.server.accounts
        if path == "/logout":
            accounts.logout(self._session_token()[0])
            self._clear_session_cookie()
            self._json(200, {})
            return
        client = self._client()      # the full address: for logs and for Cloudflare's check
        bucket = throttle_key(client)  # what limits and lockouts count by (an IPv6 /64 counts as one visitor)
        if path == "/resend-verification":
            self._resend_verification(body, bucket)
            return
        if path == "/verify-email":
            if self.server.login_throttle.allow(bucket):
                raise GameError(429, "too many attempts from this address; try again in a minute")
            username = accounts.verify_email(body.get("token"))
            log.info("email verified for user %s", log_safe(username))
            self._json(200, {"username": username})
            return
        if path in ("/register", "/login"):
            throttle = self.server.register_throttle if path == "/register" else self.server.login_throttle
            wait = throttle.allow(bucket)
            if wait:
                self.server.bump("throttled")
                log.warning("%s refused: too many attempts from this address, asked to wait %d s", path[1:], int(wait) + 1)
                raise GameError(429, f"too many attempts from this address; try again in {int(wait) + 1} seconds")
        if path == "/register" and self.server.captcha is not None:
            self.server.captcha.verify(body.get("captcha"), client)  # before anything else: bots learn nothing
        log.info("%s start", path[1:])   # so a request that never finishes still leaves a trace
        try:
            if path == "/register" and self.server.mailer is not None:
                username = self._register(body)
                self._send_verification(username)
                self.server.bump("registrations")
                self._json(200, {"verify_email": True, "username": username})
            elif path == "/register":
                username = self._register(body)
                self.server.bump("registrations")
                session = accounts.session_for(username)
                self._set_session_cookie(session)
                self._json(200, {"session": session, "username": username})
            else:
                session, username = accounts.login(body.get("username"), body.get("password"), bucket)
                self.server.bump("logins")
                self._set_session_cookie(session)
                reply: dict[str, Any] = {"session": session, "username": username}
                if accounts.must_change_password(username):  # an administrator reset it: the page asks for a new one
                    reply["must_change_password"] = True
                self._json(200, reply)
        except GameError as exc:
            if path == "/login":
                self.server.bump("login_failures")
            log.warning("%s failed (%s): %s; user %s", path[1:], exc.status, log_safe(str(exc)), log_safe(body.get("username")))
            raise
        log.info("%s ok, user %s", path[1:], username)

    def _ops_status(self) -> dict[str, Any]:
        """What the administrator's overview shows: counts only, nothing about individual players."""
        server = self.server
        games = server.registry.overview()
        public = [g for g in games if not g["private"]]
        return {
            "uptime_seconds": int(time.time() - server.started),
            "accounts": server.accounts.counts(),
            "sessions": server.accounts.session_count(),
            "games": {"running": len(public), "max": server.registry.max_games, "private": len(games) - len(public),
                      "players": sum(int(g["players"]) for g in games)},
            "since_start": dict(server.stats),
            "load": server.metrics.summary(),
            "reports": {"open": server.reports.count()},
            "signup": {"invite_required": server.invites is not None, "email_required": server.mailer is not None,
                       "human_check": server.captcha is not None, "behind_proxy": bool(server.trusted_proxies)},
        }

    def _ops_action(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """The administrator's actions. Administrators themselves can only be changed with accounts_admin.py."""
        admin = self._admin()
        server, accounts = self.server, self.server.accounts
        if path in ("/ops/invites/create", "/ops/invites/revoke"):
            if server.invites is None:
                raise GameError(409, "invite codes are not switched on (start the server with --require-invite)")
            if path == "/ops/invites/create":
                count, note = body.get("count", 1), body.get("note", "")
                if not isinstance(count, int) or isinstance(count, bool) or not isinstance(note, str):
                    raise GameError(400, "count must be a whole number and note must be text")
                log.info("admin %s made %s invite code(s)", log_safe(admin), log_safe(count))
                return {"codes": server.invites.create(count, note)}
            handle = body.get("id")
            if not isinstance(handle, str):
                raise GameError(400, "missing invite id")
            return {"revoked": server.invites.revoke(handle)}
        if path == "/ops/reports/dismiss":
            report_id = body.get("id")
            if not isinstance(report_id, str):
                raise GameError(400, "missing report id")
            return {"dismissed": server.reports.dismiss(report_id)}
        if path == "/ops/challenges/delete":
            code = body.get("id")
            if not isinstance(code, str):
                raise GameError(400, "missing challenge id")
            server.registry.delete_custom(None, code)
            log.info("admin %s deleted challenge %s", admin, log_safe(code))
            return {}
        if path == "/ops/bots/host":
            runner = server.registry.bots
            if runner is None:
                raise GameError(409, "companions are not set up on this server")
            bot = runner.host_now()
            log.info("admin %s had companion %s open room %s", admin, log_safe(bot.name), log_safe(bot.game.slug))
            return {"id": bot.game.slug, "name": bot.name}
        if path in ("/ops/bots/add", "/ops/bots/remove"):
            runner = server.registry.bots
            if runner is None:
                raise GameError(409, "companions are not set up on this server")
            if path == "/ops/bots/add":
                slug = body.get("id")
                if not isinstance(slug, str):
                    raise GameError(400, "missing game id")
                level = body.get("level")
                if level is not None and level not in (0, 1):
                    raise GameError(400, "level must be 0 or 1")
                name = runner.add(slug, level)
                log.info("admin %s added companion %s to game %s", admin, log_safe(name), log_safe(slug))
                return {"name": name}
            slug, name = body.get("id"), body.get("name")
            removed = runner.remove(slug if isinstance(slug, str) else None, name if isinstance(name, str) else None)
            log.info("admin %s removed %d companion(s)", admin, removed)
            return {"removed": removed}
        if path == "/ops/games/visit":
            slug = body.get("id")
            if not isinstance(slug, str):
                raise GameError(400, "missing game id")
            result = server.registry.admin_visit(slug)
            log.info("admin %s sent Mr Alchemy to game %s", admin, log_safe(slug))
            return result
        if path == "/ops/games/end":
            slug = body.get("id")
            if not isinstance(slug, str):
                raise GameError(400, "missing game id")
            server.registry.admin_end(slug)
            log.info("admin %s ended game %s", admin, log_safe(slug))
            return {}
        actions = ("verify", "enable", "disable", "reset-password", "delete")
        action = path[len("/ops/accounts/"):] if path.startswith("/ops/accounts/") else ""
        if action not in actions:
            raise GameError(404, "not found")
        username = body.get("username")
        if not isinstance(username, str):
            raise GameError(400, "missing username")
        if action != "verify" and action != "enable" and accounts.is_admin(username):
            raise GameError(403, "administrators cannot be changed here: take the admin role away with accounts_admin.py first")
        log.info("admin %s: %s %s", admin, action, log_safe(username))
        if action == "verify":
            accounts.set_verified(username)
            return {}
        if action in ("enable", "disable"):
            name = accounts.set_disabled(username, action == "disable")
            # On its own thread: a chess server that is down or slow must not hold up the ban.
            threading.Thread(target=account_changed, args=(name, action == "disable"), daemon=True).start()
            if action == "disable":
                server.registry.evict_account(username)   # their login stops at once; so does their seat in a running game
            return {}
        if action == "reset-password":
            temporary = secrets.token_urlsafe(9)
            accounts.set_password(username, temporary, must_change=True)
            return {"temporary_password": temporary}
        registry = server.registry
        summary = erase_account(username, accounts=accounts, saves=registry.saves, drafts=server.drafts,
                                prizes=registry.prizes, daily=registry.daily, invites=server.invites, reports=server.reports,
                                solo=registry.solo, profiles=registry.profiles, icons=server.icons, custom=registry.custom)
        server.bump("accounts_deleted")
        registry.evict_account(username)
        return {"deleted": summary.as_json()}

    def _account_self_service(self, path: str, body: dict[str, Any]) -> None:
        """A logged-in player changing their own password or deleting their own account (both ask for the password again)."""
        username = self._user()
        client = self._client()
        bucket = throttle_key(client)
        wait = self.server.login_throttle.allow(bucket)
        if wait:
            raise GameError(429, f"too many attempts from this address; try again in {int(wait) + 1} seconds")
        accounts = self.server.accounts
        try:
            if path == "/account/change-password":
                session = accounts.change_password(username, body.get("current"), body.get("new"), bucket)
                log.info("password changed for user %s", username)
                self._set_session_cookie(session)
                self._json(200, {"session": session})
                return
            accounts.login(username, body.get("password"), bucket)  # 403 or 429 unless the password is right
        except GameError as exc:
            if exc.status == 401:
                # 401 must keep meaning "you are not logged in": the pages sign a person out when they see it, and a typo
                # in a password box is not that.
                raise GameError(403, "that password is not right") from None
            raise
        registry = self.server.registry
        summary = erase_account(username, accounts=accounts, saves=registry.saves, drafts=self.server.drafts,
                                prizes=registry.prizes, daily=registry.daily, invites=self.server.invites, reports=self.server.reports,
                                solo=registry.solo, profiles=registry.profiles, icons=self.server.icons, custom=registry.custom)
        self.server.bump("accounts_deleted")
        registry.evict_account(username)
        log.info("account deleted: user %s", username)
        self._clear_session_cookie()
        self._json(200, {"deleted": summary.as_json()})

    def _send_verification(self, username: str) -> None:
        """Email a fresh confirmation link to a pending account (limited per mailbox)."""
        found = self.server.accounts.begin_verification(username)
        self._mail_link(found)

    def _mail_link(self, found: tuple[str, str] | None) -> None:
        if found is None:
            return
        email, token = found
        if self.server.email_throttle.allow(clean_email(email)[1]):
            return  # this mailbox already got its quota; stay quiet rather than reveal anything
        # The token sits after the # so it is never sent to a server, logged by a proxy or leaked in a Referer header.
        subject, text = verification_message(f"{self.server.public_url}/verify#{token}")
        assert self.server.mailer is not None
        self.server.mailer.send(email, subject, text)

    def _resend_verification(self, body: dict[str, Any], client: str) -> None:
        """'Send me the email again'. Always answers the same, so it cannot be used to find out who has an account."""
        if self.server.mailer is None:
            raise GameError(404, "email verification is not switched on")
        wait = self.server.resend_throttle.allow(client)
        if wait:
            raise GameError(429, f"too many requests from this address; try again in {int(wait) + 1} seconds")
        self._mail_link(self.server.accounts.begin_verification_for_email(body.get("email")))
        self._json(200, {"ok": True})

    def _admin(self) -> str:
        """The username of the logged-in caller, who must be an admin (403 otherwise)."""
        name = self._user()
        if not self.server.accounts.is_admin(name):
            raise GameError(403, "only admins can do that")
        return name

    def _may_create(self, username: str) -> bool:
        """Creating and proposing recipes is for accounts that found every element in Solo mode, and for administrators
        and bot accounts (who never play it). Everyone else would learn the whole recipe book from the playground."""
        accounts = self.server.accounts
        return accounts.is_admin(username) or accounts.is_bot(username) or self.server.registry.solo.is_complete(username)

    def _profile_view(self, username: str) -> dict[str, Any]:
        """The caller's own numbers for the home page: what is already kept (counters, solo progress, achievements), nothing new, and
        nothing comparing them with anybody."""
        registry = self.server.registry
        counters = registry.profiles.counters(username)
        earned = {**registry.solo.achievements(username), **registry.profiles.achievements(username)}
        recent = sorted(earned.items(), key=lambda item: (-item[1], item[0]))[:3]
        return {
            "username": username,
            "member_since": self.server.accounts.created_at(username),
            "solo": registry.solo.status(username),
            "stats": {
                "shared_finds": counters.get("finds", 0), "shared_games": counters.get("games", 0), "epic_finds": counters.get("epic_finds", 0),
                "daily_done": counters.get("daily_done", 0), "best_streak": counters.get("daily_streak", 0),
                "races_done": counters.get("race_done", 0), "race_wins": counters.get("race_wins", 0),
                "struck": counters.get("struck", 0), "emotes": counters.get("emotes", 0),
            },
            "achievements": {"earned": len(earned), "total": len(ACHIEVEMENTS) + len(BADGES),
                             "recent": [{**achievement_json(a), "earned_at": at} for a, at in recent]},
        }

    def _solo_status(self) -> dict[str, Any]:
        username = self._user()
        return {**self.server.registry.solo_status(username), "may_create": self._may_create(username),
                "multiplayer": self._multiplayer(username),
                "achievements": describe_achievements(self.server.registry.solo.achievements(username))}

    def _create_data(self) -> dict[str, Any]:
        """Everything the Create Recipes page needs: every real element, plus this account's drafts.

        Until the account may create, it gets only its solo progress: not one element or recipe leaves the server.
        """
        username = self._user()
        if not self._may_create(username):
            return {"username": username, "locked": True, "solo": self.server.registry.solo_status(username)}
        book = self.server.registry.book
        mine = self.server.drafts.view(username, book)
        pictures = self.server.registry.pictures
        return {
            "username": username,
            "elements": [{"id": e.id, "label": e.label, "emoji": e.emoji, "draft": False,
                          **({"pic": url} if pictures is not None and (url := pictures.url_for(e.id)) else {})}
                         for e in book.elements.values()],
            "drafts": mine,
        }

    def _drafts_action(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        drafts, book = self.server.drafts, self.server.registry.book
        if path == "/admin/handle":
            admin = self._admin()
            return drafts.handle(admin, body.get("id"), body.get("action"), body.get("reply"))
        if path == "/admin/reopen":
            return drafts.reopen(self._admin(), body.get("id"))
        username = self._user()
        if not self._may_create(username):
            raise GameError(403, "Create Recipes opens once you have found every element in Solo mode")
        if path == "/create/combine":
            return {"results": drafts.combine(username, book, body.get("a"), body.get("b"))}
        if path == "/create/recipe":
            self.server.names.check(body.get("name"), "recipe name")
            return drafts.create(username, book, body.get("a"), body.get("b"), body.get("name"))
        if path == "/create/delete":
            return drafts.delete(username, book, body.get("id"))
        if path == "/create/promote":
            return drafts.promote(username, book, body.get("id"), body.get("note"))
        raise GameError(404, "not found")

    def _multiplayer(self, username: str) -> dict[str, Any]:
        return self.server.registry.multiplayer_status(username, self.server.accounts.is_admin(username))

    def _require_multiplayer(self, username: str) -> None:
        """403 until the account has unlocked shared games (its Almanac size; see achievements.py)."""
        status = self._multiplayer(username)
        if not status["unlocked"]:
            raise GameError(403, f"Multiplayer unlocks at {status['needed']} elements in your Almanac: you have {status['earned']}. "
                                 "Play Solo to find more.")

    def _game_list(self) -> dict[str, Any]:
        registry = self.server.registry
        user = self._user()
        return {"games": registry.list(user), "max_games": registry.max_games, "multiplayer": self._multiplayer(user)}

    def _read_json(self, limit: int = MAX_BODY) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise GameError(400, "bad Content-Length") from None
        if length <= 0 or length > limit:
            raise GameError(400, "request body missing or too large")
        self._body_read = True
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise GameError(400, "body must be valid JSON") from None
        if not isinstance(data, dict):
            raise GameError(400, "body must be a JSON object")
        api.check_request(urlsplit(self.path).path, data)
        return data

    def _send_text(self, status: int, text: str, ctype: str) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")   # what it holds depends on who asks and changes when a patch is switched
        self.end_headers()
        self.wfile.write(body)   # NOSONAR (only called with server-held CSS as text/css, never request input; nosniff is set on every response)

    def _sees_previews(self) -> bool:
        """Whether this visitor gets design patches in preview: logged-in administrators and designers. Anyone else (logged out,
        or any problem with the session) just gets the patches that are on."""
        token, _ = self._session_token()
        name = self.server.accounts.username(token) if token else None
        return bool(name) and (self.server.accounts.is_admin(name) or self.server.accounts.is_designer(name))

    def _admin_or_designer(self) -> str:
        """The logged-in caller, who must be an administrator or a designer (403 otherwise): design patches and the icon studio."""
        name = self._user()
        accounts = self.server.accounts
        if not (accounts.is_admin(name) or accounts.is_designer(name)):
            raise GameError(403, "only administrators and designers can do that")
        return name

    def _icon_element(self, element: object) -> str:
        """An element id the icon routes were given, checked against the recipe book (404 otherwise)."""
        if not isinstance(element, str) or element not in self.server.registry.book.elements:
            raise GameError(404, "no such element")
        return element

    def _icons_action(self, path: str) -> dict[str, Any]:
        """The icon studio's changes (designers and administrators) and the review page's decisions (administrators)."""
        icons, pictures = self.server.icons, self.server.registry.pictures
        if path in ("/icons/handle", "/icons/undo"):
            admin, body = self._admin(), self._read_json()
            if pictures is None:
                raise GameError(409, "this server has no element pictures folder")
            if path == "/icons/undo":
                result = icons.undo(admin, body.get("id"), pictures.folder)
                log.info("admin %s undid icon proposal %s", admin, log_safe(str(body.get("id"))))
            elif body.get("action") == "approve":
                proposal = next((p for p in icons.queue(lambda _e: None)["waiting"] if p["id"] == body.get("id")), None)
                if proposal is None:
                    raise GameError(404, "no such icon proposal waiting")
                eid = self._icon_element(proposal["element"])
                target = pictures.file_for(eid) or pictures.folder / f"{slugify(eid)}.png"
                result = icons.approve(admin, body.get("id"), body.get("reply"), target)
                log.info("admin %s approved the icon for %s by %s", admin, log_safe(eid), log_safe(proposal["author"]))
            elif body.get("action") == "reject":
                result = icons.reject(admin, body.get("id"), body.get("reply"))
            else:
                raise GameError(400, "action must be approve or reject")
            pictures.refresh()   # players get the new picture now, not at the next look at the folder
            return result
        if path == "/icons/preview":
            who, body = self._admin_or_designer(), self._read_json()
            result = icons.set_preview(who, self.server.accounts.is_admin(who), body.get("id"), body.get("on") is True)
            log.info("%s %s the preview of icon proposal %s", who, "started" if body.get("on") is True else "stopped",
                     log_safe(str(body.get("id"))))
            return result
        who = self._admin_or_designer()   # the role is checked before a large body is read
        body = self._read_json(MAX_ICON_BODY if path == "/icons/save" else MAX_BODY)
        element = self._icon_element(body.get("element"))
        if path == "/icons/save":
            icons.save_design(who, element, body.get("doc"), body.get("png"))
            return {"design": self._design_summary(who, element)}
        if path == "/icons/propose":
            icons.propose(who, element, body.get("note"))
            log.info("%s proposed an icon for %s", who, log_safe(element))
            return {"design": self._design_summary(who, element)}
        if path == "/icons/delete":
            return {"deleted": icons.delete_design(who, element)}
        raise GameError(404, "not found")

    def _design_summary(self, who: str, element: str) -> dict[str, Any]:
        """A design's state for the studio (as /icons/mine lists it), without the design itself."""
        design = self.server.icons.design(who, element) or {}
        design.pop("doc", None)
        return design

    def _icon_previews(self) -> dict[str, str]:
        """element id -> address of the proposed icon previewed for it, for a logged-in administrator or designer; {} for anyone
        else (not an error: every page asks). The page only uses it for elements it already shows."""
        token, _ = self._session_token()
        name = self.server.accounts.username(token) if token else None
        if not name or not (self.server.accounts.is_admin(name) or self.server.accounts.is_designer(name)):
            return {}
        return {eid: f"/icons/file/{png}.png" for eid, png in self.server.icons.previews().items()}

    def _icon_elements(self) -> dict[str, Any]:
        """For the icon studio: every element, with the file name its picture has (or would have) and its current picture's
        address. This reveals every element, found or not, which is why only administrators and designers get it."""
        self._admin_or_designer()
        pictures = self.server.registry.pictures
        return {"elements": [{"id": e.id, "label": e.label, "emoji": e.emoji, "file": slugify(e.id) + ".png",
                              **({"pic": url} if pictures is not None and (url := pictures.url_for(e.id)) else {})}
                             for e in self.server.registry.book.elements.values()]}

    def _json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)   # NOSONAR (json.dumps output sent as application/json with nosniff, not HTML)

    def _missing_game_page(self) -> None:
        body = (
            "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>Game not found</title>"
            "<link rel=stylesheet href='/static/style.css'>"
            "<body class=notfound>"
            "<h1>That game isn't running</h1>"
            "<p>It may have been ended, or it closed after sitting empty for a while. "
            "If it was saved, you can bring it back from the home page.</p>"
            f"<p><a href='/'>{html.escape('← Back to all games')}</a></p>"
        ).encode("utf-8")
        self.send_response(404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _static_version(self) -> str:
        """Changes whenever a page, script or stylesheet in static/ changes (pictures are not counted)."""
        digest = hashlib.sha1(usedforsecurity=False)   # a cache-busting fingerprint of the static files, not a secret
        try:
            for path in sorted(self.server.static_dir.iterdir()):
                if path.is_file():
                    info = path.stat()
                    digest.update(f"{path.name}:{info.st_mtime_ns}:{info.st_size};".encode())
        except OSError:
            pass
        return digest.hexdigest()[:12]

    def _picture(self, token: str) -> None:
        """An element picture by its secret address (see pictures.py). Anything else is the same 404."""
        pictures = self.server.registry.pictures
        target = pictures.path_for(token) if pictures is not None else None
        try:
            data = target.read_bytes() if target is not None else None
        except OSError:
            data = None
        if data is None:
            raise GameError(404, "no such picture")
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, max-age=3600")
        self.end_headers()
        self.wfile.write(data)   # NOSONAR (PNG bytes from the picture store, sent as image/png with nosniff, not HTML)

    def _contact_html(self) -> str:
        """The administrator's contact line for the terms and privacy pages: an email or web address becomes a link."""
        contact = self.server.contact
        if not contact:
            return "ask the person who gave you the address of this game."
        shown = html.escape(contact)
        if looks_like_email(contact):
            return f'<a href="mailto:{shown}">{shown}</a>.'
        if re.fullmatch(r"https?://[^\s<>\"']+", contact):
            return f'<a href="{shown}" rel="noopener">{shown}</a>.'
        return f"<strong>{shown}</strong>."

    def _page(self, name: str) -> None:
        """A page with the administrator's contact line filled in where it says {{contact}}."""
        try:
            text = (self.server.static_dir / name).read_text(encoding="utf-8")
        except OSError:
            raise GameError(404, "not found") from None
        data = text.replace("{{contact}}", self._contact_html()).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _static(self, relative: str) -> None:
        root = self.server.static_dir
        try:
            target = (root / relative).resolve()
            # pictures are served only at their secret addresses (pictures.py), never by file name
            ok = target.is_relative_to(root) and not target.is_relative_to(root / "elements") and target.is_file()
        except (OSError, ValueError):
            ok = False
        if not ok:
            raise GameError(404, "not found")
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/"):
            ctype += "; charset=utf-8"
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        # Element pictures rarely change; everything else is always re-checked.
        self.send_header("Cache-Control", "max-age=3600" if relative.startswith("elements/") else "no-cache")
        self.end_headers()
        self.wfile.write(data)   # NOSONAR (file under static/ chosen by a checked path, content type from its extension, nosniff is set)

    def _events(self, game: GameState, slug: str, query: dict[str, list[str]]) -> None:
        token = self.server.tickets.redeem(query.get("ticket", [""])[0], slug)
        bucket = throttle_key(self._client())
        if not self.server.claim_stream(bucket):
            self.server.bump("streams_refused")
            raise GameError(429, "too many open connections from your address; close some tabs and try again")
        try:
            sub = game.subscribe(token) if token else None
        except BaseException:
            self.server.release_stream(bucket)
            raise
        if sub is None:
            self.server.release_stream(bucket)
            raise GameError(403, "unknown player")
        self.close_connection = True
        tune_socket(self.connection)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")  # no Content-Length: the stream ends when the connection does
            self.end_headers()
            self.wfile.write(b"retry: 3000\n\n")
            beat_at = time.monotonic()
            while not sub.dead:
                try:
                    message = sub.messages.get(timeout=KEEPALIVE_SECONDS)
                except queue.Empty:
                    message = ""   # nothing to say but the heartbeat
                if message is None:  # the game was ended; the "ended" event has already gone out
                    break
                batch = [message]
                if cursor_pid(message) is not None:
                    time.sleep(CURSOR_BATCH_SECONDS)  # pointer moves are frequent: gather the room's moves into one write
                ended = False
                while True:  # whatever else is already waiting goes out in the same write
                    try:
                        more = sub.messages.get_nowait()
                    except queue.Empty:
                        break
                    if more is None:
                        ended = True
                        break
                    batch.append(more)
                # in a busy room too: the page also reads the server's time from it
                if not ended and (not message or time.monotonic() - beat_at >= KEEPALIVE_SECONDS):
                    batch.append(heartbeat())
                    beat_at = time.monotonic()
                self.wfile.write("".join(coalesce_cursors(batch)).encode("utf-8"))
                self.wfile.flush()
                if ended:
                    break
        except OSError:
            pass  # client went away
        finally:
            game.unsubscribe(sub)
            self.server.release_stream(bucket)


def broad_proxy_trust(networks: list) -> bool:
    """True if the trusted proxies include a whole range of addresses rather than single machines (loopback excepted)."""
    return any(net.num_addresses > 1 and not net.is_loopback for net in networks)


def tune_socket(sock: socket.socket) -> None:
    """Make the OS notice vanished clients (Wi-Fi dropped, laptop closed) within ~20 s.

    Without this, writes to a dead connection just sit in a buffer and the player
    would look connected for many minutes. Options a platform lacks are skipped.
    """
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        idle = getattr(socket, "TCP_KEEPIDLE", None) or getattr(socket, "TCP_KEEPALIVE", None)  # macOS name
        for option, value in ((idle, 8), (getattr(socket, "TCP_KEEPINTVL", None), 4),
                              (getattr(socket, "TCP_KEEPCNT", None), 3),
                              (getattr(socket, "TCP_USER_TIMEOUT", None), 15000)):
            if option is not None:
                sock.setsockopt(socket.IPPROTO_TCP, option, value)
    except OSError:
        pass


def lan_ip() -> str:
    """Best-effort LAN address (no packets are actually sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Co-op Alchemy server")
    parser.add_argument("--host", default="0.0.0.0")  # noqa: S104  (listens on every interface on purpose: a tunnel/proxy fronts it)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--recipes", default=str(BASE_DIR / "recipes.json"))
    parser.add_argument("--pool-file",
                        help="the private pool of challenge prizes (default: challenge_pool.json next to a recipe file called "
                             "recipes.json; without the file there are no prizes)")
    parser.add_argument("--elements-dir", default=str(BASE_DIR / "static" / "elements"),
                        help="where the element pictures are kept, one <name>.png each (default: static/elements); like the recipe file, "
                             "they are not part of the git repository")
    parser.add_argument("--saves-dir", default=str(BASE_DIR / "saves"),
                        help="where saved games are kept for 3 days (default: ./saves)")
    parser.add_argument("--accounts-file", default=str(BASE_DIR / "accounts.json"),
                        help="where usernames and password hashes are kept (default: ./accounts.json)")
    parser.add_argument("--inactive-days", type=int, default=90,
                        help="delete an account nobody has logged in to for this many days, with everything stored under its name "
                             "(default 90; 0 never deletes; administrators and bots are never deleted)")
    parser.add_argument("--max-accounts", type=int, default=MAX_ACCOUNTS,
                        help=f"the most accounts this server will hold; signup is refused beyond it (default {MAX_ACCOUNTS})")
    parser.add_argument("--trusted-proxy", action="append", default=[], metavar="IP_OR_CIDR",
                        help="a reverse proxy in front of this server (repeatable, e.g. 127.0.0.1): its "
                             "X-Forwarded-For / X-Forwarded-Proto headers are believed, so rate limits see real client addresses")
    parser.add_argument("--contact", default=os.environ.get("ALCHEMY_CONTACT", ""),
                        help="an email or web address players can reach you at, shown on the terms and privacy pages "
                             "(or set ALCHEMY_CONTACT)")
    parser.add_argument("--mr-alchemy", choices=("on", "off"), default="on",
                        help="Mr Alchemy, the once-per-game visitor who unlocks 5 to 10 elements in public games (default on)")
    parser.add_argument("--mr-alchemy-chance", type=float, default=1.0,
                        help="the chance that a game gets his visit at all, 0 to 1 (default 1)")
    parser.add_argument("--mr-alchemy-min", type=float, default=4.0,
                        help="at the earliest, minutes of two or more players together before he comes (default 4)")
    parser.add_argument("--mr-alchemy-max", type=float, default=15.0,
                        help="at the latest, minutes of two or more players together before he comes (default 15)")
    parser.add_argument("--bots", choices=("on", "off"), default="off",
                        help="companions: computer-controlled players that keep a lone player company in a public game (default off)")
    parser.add_argument("--bots-host", choices=("on", "off"), default="on",
                        help="with --bots on: a companion opens a room when a person is looking at a lobby with nothing in it to join (default on)")
    parser.add_argument("--bots-max", type=int, default=3,
                        help="the most companions playing at once, across all games (default 3)")
    parser.add_argument("--require-invite", action="store_true",
                        help="signup needs a single-use invite code (make them with accounts_admin.py invite create)")
    parser.add_argument("--invites-file", default=str(BASE_DIR / "invites.json"),
                        help="where invite codes are kept, hashed (default: ./invites.json)")
    parser.add_argument("--turnstile-site-key", default=os.environ.get("TURNSTILE_SITE_KEY", ""),
                        help="Cloudflare Turnstile site key: signup then needs the human check "
                             "(the secret key goes in the TURNSTILE_SECRET_KEY environment variable)")
    parser.add_argument("--client-ip-header", default="", metavar="NAME",
                        help="behind a trusted proxy, take the client's address from this header when it holds one valid address "
                             "(Cloudflare: CF-Connecting-IP); otherwise X-Forwarded-For is used")
    parser.add_argument("--require-email-verification", action="store_true",
                        help="signup asks for an email address and the account works only after its link is opened "
                             "(needs --public-url and the SMTP_* environment variables; see mailer.py)")
    parser.add_argument("--public-url", default="",
                        help="the site's public address, used in emailed links (e.g. https://alchemy.example.com)")
    parser.add_argument("--tls-cert", help="certificate file (PEM): serve over HTTPS so passwords are encrypted")
    parser.add_argument("--tls-key", help="private key file (PEM) for --tls-cert")
    parser.add_argument("--drafts-file", default=str(BASE_DIR / "drafts.json"),
                        help="where draft recipes and promotion requests are kept (default: ./drafts.json)")
    parser.add_argument("--solo-file", default=str(BASE_DIR / "solo.json"),
                        help="where each account's solo-mode progress is kept (default: ./solo.json)")
    parser.add_argument("--profile-file", default=str(BASE_DIR / "profiles.json"),
                        help="where each account's achievement counters are kept (default: ./profiles.json)")
    parser.add_argument("--prizes-file", default=str(BASE_DIR / "prizes.json"),
                        help="where each window's prize, wins and streaks are kept (default: ./prizes.json)")
    parser.add_argument("--daily-file", default=str(BASE_DIR / "daily.json"),
                        help="where the daily challenge's targets, attempts and scores are kept (default: ./daily.json)")
    parser.add_argument("--challenges-file", default=str(BASE_DIR / "challenges.json"),
                        help="the challenges players built and each player's saved play of them (default: ./challenges.json)")
    parser.add_argument("--snapshot-file", default=str(BASE_DIR / "reload_snapshot.json"),
                        help="where running games are parked during a reload (default: ./reload_snapshot.json)")
    parser.add_argument("--pid-file", default=str(BASE_DIR / "alchemy.pid"),
                        help="records this server's process id so reload.py can find it (default: ./alchemy.pid)")
    parser.add_argument("--blocklist-file", metavar="FILE",
                        help="extra blocked words for usernames, game names and recipe names (one per line; see blocklist.txt)")
    parser.add_argument("--icons-file", default=str(BASE_DIR / "icons.json"),
                        help="icon designs and proposals from the icon studio (default: ./icons.json)")
    parser.add_argument("--icon-files-dir", default=str(BASE_DIR / "icon_files"),
                        help="the icon studio's PNGs: designs, proposals and replaced pictures (default: ./icon_files)")
    parser.add_argument("--patches-dir", default=str(BASE_DIR / "patches"),
                        help="where the design patches are (default: ./patches; see patches.py)")
    parser.add_argument("--patches-state-file", default=str(BASE_DIR / "patches_state.json"),
                        help="which design patches are on, in preview or off (default: ./patches_state.json)")
    parser.add_argument("--reports-file", default=str(BASE_DIR / "reports.json"),
                        help="where player reports wait for the administrators, for 14 days at most (default: ./reports.json)")
    parser.add_argument("--max-games-per-account", type=int, default=1,
                        help="running games one account may have started at once (default 1; 0 for no limit)")
    parser.add_argument("--max-games", type=int, default=MAX_GAMES,
                        help=f"how many games may run at once (default {MAX_GAMES}); prize challenges and races do not count")
    parser.add_argument("--multiplayer-unlock", type=int, default=MULTIPLAYER_UNLOCK_AT,
                        help=f"Almanac size an account needs before it can create or join shared games; 0 opens them to everyone (default {MULTIPLAYER_UNLOCK_AT})")
    parser.add_argument("--no-breach-check", action="store_true",
                        help="do not ask haveibeenpwned.com whether a password is known from a data breach (only 5 characters of its hash are ever sent)")
    parser.add_argument("--max-connections-per-address", type=int, default=MAX_CONNECTIONS_PER_PEER,
                        help=f"the most connections one directly connected address may hold open; a trusted proxy is exempt (default {MAX_CONNECTIONS_PER_PEER})")
    parser.add_argument("--max-streams-per-client", type=int, default=MAX_STREAMS_PER_CLIENT,
                        help=f"the most event streams one client address (seen through the proxy) may hold open (default {MAX_STREAMS_PER_CLIENT})")
    parser.add_argument("--max-connections", type=int, default=MAX_CONNECTIONS,
                        help=f"the most connections open at once, event streams included; others are turned away (default {MAX_CONNECTIONS})")
    parser.add_argument("--log-file", help="write the server's messages (logins, failures, admin actions) to this file, "
                                           "starting a new one each midnight, instead of to the console")
    parser.add_argument("--log-days", type=int, default=14, help="how many days of log files to keep (default 14)")
    parser.add_argument("--idle-minutes", type=float, default=IDLE_CLOSE_SECONDS / 60,
                        help="close a game this long after its last player leaves (default 10)")
    args = parser.parse_args()

    try:
        book = load_recipes(args.recipes)
    except RecipeError as exc:
        print(exc, file=sys.stderr)
        if not Path(args.recipes).exists():
            print("The recipe book is private and is not part of the git repository: put your recipes.json next to server.py "
                  "(or pass --recipes FILE). test_recipes.json is a small made-up set that is enough to try the game.", file=sys.stderr)
        return 1

    try:
        # Like the recipe book, the prize pool is private and written by hand: a broken one stops the start; without one there are no prizes.
        pool_file = default_pool(args.recipes, args.pool_file)
        pool = load_pool(pool_file, book) if pool_file is not None and pool_file.is_file() else {}
    except PoolError as exc:
        print(exc, file=sys.stderr)
        return 1
    saves = SaveStore(args.saves_dir)
    registry = GameRegistry(book, pool=pool, max_games=max(1, args.max_games), idle_seconds=args.idle_minutes * 60, saves=saves,
                            pictures=PictureIndex(Path(args.elements_dir), book),
                            visitors=VisitorPolicy(enabled=args.mr_alchemy == "on", chance=min(1.0, max(0.0, args.mr_alchemy_chance)),
                                                   min_seconds=max(0.0, args.mr_alchemy_min) * 60,
                                                   max_seconds=max(0.0, args.mr_alchemy_max) * 60),
                            prizes=PrizeStore(args.prizes_file, pool), daily=DailyStore(args.daily_file, book), solo=SoloStore(args.solo_file),
                            profiles=ProfileStore(args.profile_file), custom=CustomStore(args.challenges_file, book, pool),
                            max_per_account=max(0, args.max_games_per_account))
    accounts = AccountStore(args.accounts_file, max_accounts=account_limit(args.max_accounts))
    if not args.no_breach_check:
        accounts.breach_count = BreachChecker().count
    listen_fd = int(os.environ.pop("ALCHEMY_LISTEN_FD")) if "ALCHEMY_LISTEN_FD" in os.environ else None
    try:
        server = AlchemyServer((args.host, args.port), registry, BASE_DIR / "static", accounts, listen_fd,
                               DraftStore(args.drafts_file, is_bot=accounts.is_bot))
    except OSError as exc:
        print(f"cannot listen on {args.host}:{args.port}: {exc}", file=sys.stderr)
        return 1
    registry.multiplayer_unlock_at = max(0, args.multiplayer_unlock)
    server.max_connections = max(10, args.max_connections)
    server.max_per_peer = max(2, args.max_connections_per_address)
    server.max_streams_per_client = max(1, args.max_streams_per_client)
    if args.require_invite:
        server.invites = InviteStore(args.invites_file)
    if args.turnstile_site_key:
        secret = os.environ.get("TURNSTILE_SECRET_KEY", "")
        if not secret:
            print("--turnstile-site-key needs the secret key in the TURNSTILE_SECRET_KEY environment variable",
                  file=sys.stderr)
            return 1
        server.captcha = Turnstile(args.turnstile_site_key, secret)
        server.csp = build_csp(True)
    if args.require_email_verification:
        if not args.public_url.startswith(("http://", "https://")):
            print("--require-email-verification needs --public-url (e.g. https://alchemy.example.com)", file=sys.stderr)
            return 1
        try:
            server.mailer = Mailer.from_env(os.environ)
        except MailConfigError as exc:
            print(f"--require-email-verification: {exc}", file=sys.stderr)
            return 1
        server.public_url = args.public_url.rstrip("/")
    try:
        server.trusted_proxies = parse_networks(args.trusted_proxy)
        server.client_ip_header = args.client_ip_header.strip()
    except ValueError as exc:
        print(f"--trusted-proxy: {exc}", file=sys.stderr)
        return 1
    if broad_proxy_trust(server.trusted_proxies):
        print("note: --trusted-proxy covers whole address ranges, so anyone who can reach this port from inside them can choose the "
              "client address that limits and logs use. Make sure only the proxy (the tunnel) can connect to this port.")
    configure_logging(args.log_file, args.log_days)
    try:
        server.names = NameFilter.load(args.blocklist_file)
    except OSError as exc:
        print(f"--blocklist-file: {exc}", file=sys.stderr)
        return 1
    server.reports = ReportStore(args.reports_file)
    server.patches = PatchStore(args.patches_dir, args.patches_state_file)
    server.icons = IconStore(args.icons_file, args.icon_files_dir)
    scheme = "http"
    if bool(args.tls_cert) != bool(args.tls_key):
        print("--tls-cert and --tls-key must be given together", file=sys.stderr)
        return 1
    if args.tls_cert:
        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(args.tls_cert, args.tls_key)
            # The handshake then happens in each connection's own thread, not in the accept loop.
            server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        except (OSError, ssl.SSLError) as exc:
            print(f"cannot use the TLS certificate: {exc}", file=sys.stderr)
            return 1
        scheme = "https"
    elif not server.trusted_proxies:
        print("note: passwords are sent unencrypted over this network (use --tls-cert/--tls-key for HTTPS).")

    if server.captcha is not None:
        print("Signup needs the Turnstile human check.")
    if server.mailer is not None:
        print(f"Signup needs a confirmed email address (links point to {server.public_url}).")
    if server.invites is not None:
        print("Signup needs an invite code. Make some with: python3 accounts_admin.py invite create --count 5")
    print(f"{len(book.elements)} elements, {len(book.lookup)} recipes loaded.")
    playable = sum(1 for entry in pool.values() if entry.made_by)
    print(f"{playable} challenge prizes loaded." if pool else "No challenge pool: there are no prizes.")
    if book.notes:
        print(f"{len(book.notes)} repeated recipe(s) were merged or ignored "
              "(run validate_recipes.py to see which).")
    if find_element(book, "djinn") is None:
        print("note: the recipe file has no 'Djinn' element, so the Djinn feature is switched off.")
    print(f"{saves.purge()} saved game(s) in {args.saves_dir} (kept for 3 days).")
    server.public_base = f"{scheme}://{lan_ip()}:{args.port}"
    server.contact = " ".join(args.contact.split())[:200]
    registry.bots = BotRunner(registry, BotPolicy(enabled=args.bots == "on", max_total=max(0, args.bots_max),
                                                                   host=args.bots_host == "on"))
    restored = restore_snapshot(args.snapshot_file, registry, accounts)
    if restored is not None:
        print(f"Reloaded: {restored[0]} running game(s) and {restored[1]} login(s) carried over.")
    print(f"This machine:  {scheme}://localhost:{args.port}")
    print(f"Other players: {server.public_base}   (same network)")
    print("Press Ctrl+C to stop." + ("  To patch without stopping games: python3 reload.py"
                                      if hasattr(signal, "SIGUSR1") else ""))
    write_pid_file(args.pid_file, args)
    return run(server, registry, accounts, args)


def write_pid_file(path: str, args: argparse.Namespace) -> None:
    """Tell reload.py which process to signal and which files it will need to check."""
    info = {"pid": os.getpid(), "python": sys.executable, "recipes": args.recipes,
            "snapshot": args.snapshot_file}
    try:
        Path(approved(path)).write_text(json.dumps(info), encoding="utf-8")
    except OSError as exc:
        print(f"warning: could not write {path}: {exc} (reload.py will not work)", file=sys.stderr)


def park_games(server: AlchemyServer, thread: threading.Thread | None, registry: GameRegistry, accounts: AccountStore,
               args: argparse.Namespace) -> None:
    """Stop serving and save every running game (and login) to the snapshot file, for a polite stop: the next server started
    within MAX_SNAPSHOT_AGE picks them up, so a restart by the supervisor (ops/supervise.py) keeps games, like a reload."""
    server.shutdown()
    if thread is not None:
        thread.join()
    time.sleep(0.3)   # let requests already under way finish
    registry.flush()
    try:
        write_snapshot(args.snapshot_file, registry, accounts)
        print("Running games saved; a server started in the next few minutes carries them on.")
    except Exception as exc:
        print(f"could not save the running games: {exc}", file=sys.stderr)


def run(server: AlchemyServer, registry: GameRegistry, accounts: AccountStore, args: argparse.Namespace) -> int:
    """Serve until asked to stop. On SIGUSR1 (sent by reload.py), restart in place with the games intact.

    A polite stop saves the running games first (park_games): Ctrl+C, SIGTERM, Ctrl+Break on Windows, or a file named
    <pid file>.stop appearing next to the pid file (how ops/supervise.py asks, the same on every system)."""
    wanted = threading.Event()
    stopping = threading.Event()
    if hasattr(signal, "SIGUSR1"):
        signal.signal(signal.SIGUSR1, lambda *_: wanted.set())
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            with contextlib.suppress(ValueError, OSError):
                signal.signal(getattr(signal, name), lambda *_: stopping.set())
    stop_file = Path(args.pid_file).with_suffix(".stop")
    with contextlib.suppress(OSError):
        stop_file.unlink()   # one left from before must not stop this server at once
    thread: threading.Thread | None = None
    threading.Thread(target=visitor_loop, args=(registry,), daemon=True, name="mr-alchemy").start()   # a reload re-runs main, so this restarts
    threading.Thread(target=metrics_loop, args=(server.metrics, registry), daemon=True, name="load-samples").start()
    threading.Thread(target=profile_loop, args=(registry,), daemon=True, name="profile-saves").start()
    if registry.bots is not None:
        threading.Thread(target=bot_loop, args=(registry.bots,), daemon=True, name="companions").start()
    if args.inactive_days > 0:
        idle_seconds = args.inactive_days * 86400.0
        threading.Thread(target=inactive_loop, args=(accounts, lambda name: erase_inactive(server, name, idle_seconds), idle_seconds),
                         daemon=True, name="inactive-accounts").start()
    try:
        while True:
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
            thread.start()
            while not wanted.wait(1.0):
                if stopping.is_set() or stop_file.exists():
                    break
            if not wanted.is_set():   # a polite stop
                print("Stopping.")
                park_games(server, thread, registry, accounts, args)
                with contextlib.suppress(OSError):
                    stop_file.unlink()
                break
            wanted.clear()
            server.shutdown()  # stop accepting; new connections wait in the system's queue
            thread.join()
            time.sleep(0.3)    # let requests already under way finish
            try:
                reload_in_place(server, registry, accounts, args)
            except Exception as exc:  # the old code keeps running, nothing is lost
                print(f"reload failed, carrying on with the current code: {exc}", file=sys.stderr)
    except KeyboardInterrupt:
        print("\nStopping.")
        park_games(server, thread, registry, accounts, args)
    finally:
        registry.flush()
        server.server_close()
        try:
            info = json.loads(Path(approved(args.pid_file)).read_text(encoding="utf-8"))
            if info.get("pid") == os.getpid():
                Path(approved(args.pid_file)).unlink()
        except (OSError, ValueError):
            pass
    return 0


VISITOR_CHECK_SECONDS = 5.0   # how often games are looked at to see whether Mr Alchemy is due


def erase_inactive(server: AlchemyServer, username: str, idle_seconds: float) -> None:
    """Delete an account that has been idle for `idle_seconds`, everywhere, as "delete my account" would (inactive.py decides which).

    AccountActive if its owner has come back since (nothing is deleted)."""
    registry = server.registry
    erase_account(username, accounts=server.accounts, saves=registry.saves, drafts=server.drafts,
                  prizes=registry.prizes, daily=registry.daily, invites=server.invites, reports=server.reports,
                  solo=registry.solo, profiles=registry.profiles, icons=server.icons, custom=registry.custom,
                  idle_seconds=idle_seconds)
    server.bump("accounts_purged")
    registry.evict_account(username)


def visitor_loop(registry: GameRegistry) -> None:
    """Every few seconds, let Mr Alchemy visit any public game that is due. A failure here must never stop the loop."""
    while True:
        time.sleep(VISITOR_CHECK_SECONDS)
        try:
            for name in registry.visitor_tick():
                log.info("Mr Alchemy visited game %s", log_safe(name))
        except Exception as exc:
            print(f"warning: Mr Alchemy's rounds failed: {exc}", file=sys.stderr)


def reload_in_place(server: AlchemyServer, registry: GameRegistry, accounts: AccountStore,
                    args: argparse.Namespace) -> None:
    """Park the running games in a snapshot file, then become a fresh copy of this program.

    Same process id and same listening socket; the new copy restores the snapshot at startup.
    Only returns (by raising) if the snapshot could not be written.
    """
    registry.flush()   # counters and Almanac finds are written every few seconds; do not lose the latest to the reload
    write_snapshot(args.snapshot_file, registry, accounts)
    fd = server.socket.fileno()
    os.set_inheritable(fd, True)
    os.environ["ALCHEMY_LISTEN_FD"] = str(fd)
    print("Reloading...")
    os.execv(sys.executable, [sys.executable, str(Path(sys.argv[0]).resolve()), *sys.argv[1:]])  # noqa: S606  (re-runs this same script in place)


if __name__ == "__main__":
    sys.exit(main())

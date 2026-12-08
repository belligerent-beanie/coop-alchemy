"""Bad-network check: a headless Chrome plays through a relay that can go silent or refuse, as failing Wi-Fi does.

    python net_check.py                 run every check (about 3 minutes)
    python net_check.py --report        only measure and print what happens, without judging

Needs Chrome or Edge, and recipes.json or test_recipes.json. Everything runs on this computer with throwaway data.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent / "ops"))
from bench_cursor import free_port, server_command, wait_up  # noqa: E402
from touch_check import Api, Chrome, Report, find_chrome  # noqa: E402

ROOT = Path(__file__).resolve().parent
HEALTHY_SECONDS = 25     # long enough for a page that wrongly gives up on a quiet connection to show it
LOST_WITHIN = 12         # the player must be told within this
BACK_WITHIN = 12         # ... and be back within this of the network returning
OUTAGE_SECONDS = 45      # long enough for retry waits to have grown to their longest


class Relay:
    """Forwards TCP to the server. mode "pass" forwards; "hang" keeps connections open and moves nothing (Wi-Fi gone,
    nobody told); "cut" closes every connection and refuses new ones. `delay` slows each forwarded chunk."""

    def __init__(self, target: int) -> None:
        self.target = target
        self.mode = "pass"
        self.delay = 0.0
        self.sockets: list[socket.socket] = []
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(100)
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def set(self, mode: str) -> None:
        self.mode = mode
        if mode == "cut":
            for sock in list(self.sockets):
                self._close(sock)

    def _close(self, sock: socket.socket) -> None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            if self.mode == "cut":
                client.close()
                continue
            upstream = socket.create_connection(("127.0.0.1", self.target))
            self.sockets += [client, upstream]
            for source, sink in ((client, upstream), (upstream, client)):
                threading.Thread(target=self._pipe, args=(source, sink), daemon=True).start()

    def _pipe(self, source: socket.socket, sink: socket.socket) -> None:
        source.settimeout(0.1)
        try:
            while True:
                if self.mode == "cut":
                    break
                if self.mode == "hang":
                    time.sleep(0.05)
                    continue
                try:
                    data = source.recv(65536)
                except socket.timeout:
                    continue
                if not data:
                    break
                while self.mode == "hang":   # what was in the air when the link died arrives when it returns
                    time.sleep(0.05)
                if self.delay:
                    time.sleep(self.delay)
                sink.sendall(data)
        except OSError:
            pass
        self._close(source)
        self._close(sink)


def until(condition: Callable[[], bool], seconds: float) -> float | None:
    """How long it took for `condition` to hold, or None if it did not within `seconds`."""
    start = time.time()
    while time.time() - start < seconds:
        if condition():
            return time.time() - start
        time.sleep(0.25)
    return None


class Watcher:
    """A second player, connected straight to the server, who keeps the list of tiles the server has."""

    def __init__(self, api: Api, session: str, slug: str) -> None:
        status, joined = api.call("POST", f"/g/{slug}/join", {}, session)
        assert status == 200, joined
        status, ticket = api.call("POST", f"/g/{slug}/ticket", {"player": joined["token"]}, session)
        assert status == 200, ticket
        self.tiles: dict[str, str] = {}
        self.held: set[str] = set()
        self.ready = threading.Event()
        self.conn = http.client.HTTPConnection("127.0.0.1", api.port, timeout=900)
        self.conn.request("GET", f"/g/{slug}/events?ticket={ticket['ticket']}")
        self.reply = self.conn.getresponse()
        threading.Thread(target=self._read, daemon=True).start()
        assert self.ready.wait(10), "the watching player got no snapshot"

    def _read(self) -> None:
        kind = ""
        try:
            for raw in self.reply:
                line = raw.decode()
                if line.startswith("event: "):
                    kind = line[7:].strip()
                elif line.startswith("data: "):
                    data = json.loads(line[6:])
                    if kind == "snapshot":
                        self.tiles = {tile["id"]: tile["element"] for tile in data["tiles"]}
                        self.held = {tile["id"] for tile in data["tiles"] if tile["held_by"]}
                        self.ready.set()
                    elif kind == "tile_added":
                        self.tiles[data["tile"]["id"]] = data["tile"]["element"]
                    elif kind == "tile_grabbed":
                        self.held.add(data["id"])
                    elif kind == "tile_dropped":
                        self.held.discard(data["id"])
                    elif kind == "tile_removed":
                        self.tiles.pop(data["id"], None)
                    elif kind == "tiles_cleared":
                        self.tiles = {}
        except (OSError, ValueError):
            pass   # the server was stopped at the end of the check


class Scene:
    def __init__(self, browser: Chrome, relay: Relay, api: Api) -> None:
        self.browser, self.relay, self.api = browser, relay, api

    def js(self, expression: str) -> Any:
        return self.browser.evaluate(expression)

    def connected(self) -> bool:
        return bool(self.js("document.getElementById('status').classList.contains('on')"))

    def banner(self) -> str:
        return str(self.js("(() => { const b = document.getElementById('offline'); return b && !b.hidden ? b.textContent.trim() : ''; })()"))

    def toasts(self) -> list[str]:
        return list(self.js("window.__toasts || []"))

    def watch_toasts(self) -> None:
        self.js("""(() => { window.__toasts = []; new MutationObserver((changes) => changes.forEach((c) => c.addedNodes.forEach((n) => {
          if (n.classList && n.classList.contains('toast')) window.__toasts.push(n.textContent); })))
          .observe(document.body, {childList: true, subtree: true}); })()""")

def inside_cwd(path: str) -> Path:
    """The real path of an output folder, refused unless it is inside the folder the tool was run from."""
    resolved = os.path.realpath(path)
    if not resolved.startswith(os.path.join(os.path.realpath(os.getcwd()), "")):
        raise SystemExit(f"--out must be a folder inside {os.getcwd()}")
    return Path(resolved)


def run(out: Path, chrome_path: str, judge: bool) -> int:
    out.mkdir(parents=True, exist_ok=True)
    report = Report()

    def check(ok: bool, what: str, detail: str = "") -> None:
        if judge:
            report.check(ok, what, detail)
        else:
            print(f"  {'yes ' if ok else 'no  '}  {what}   [{detail}]")

    tmp = tempfile.TemporaryDirectory()
    port = free_port()
    command = server_command(ROOT, port, Path(tmp.name), None)
    command.extend(["--multiplayer-unlock", "0"])
    server = subprocess.Popen(command, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    browser: Chrome | None = None
    try:
        wait_up(port)
        relay, api = Relay(port), Api(port)
        status, data = api.call("POST", "/register", {"username": "neta", "password": "net-check-pass-1"})
        assert status == 200, data
        session = data["session"]
        status, game = api.call("POST", "/games", {"name": "net check"}, session)
        slug = game["id"]
        status, data = api.call("POST", "/register", {"username": "netb", "password": "net-check-pass-1"})
        assert status == 200, data
        watcher = Watcher(api, data["session"], slug)

        def tiles_now() -> list[str]:
            time.sleep(0.5)
            return [element for _, element in sorted(watcher.tiles.items(), key=lambda item: int(item[0][1:]))]

        browser = Chrome(chrome_path)
        scene = Scene(browser, relay, api)
        base = f"http://127.0.0.1:{relay.port}"
        browser.navigate(base + "/login")
        browser.evaluate(f"localStorage.setItem('alchemy-session', {json.dumps(session)}); localStorage.setItem('alchemy-user', 'neta');"
                         "localStorage.setItem('alchemy-sound', 'off');")
        browser.navigate(f"{base}/g/{slug}")
        browser.evaluate("document.getElementById('join-form').requestSubmit()")
        assert until(scene.connected, 15) is not None, "the page never connected"
        time.sleep(1)
        scene.watch_toasts()

        def add(element: str, x: float) -> None:
            scene.js(f"void api('/tile/add', {{element: '{element}', x: {x}, y: 0.5}}).catch((e) => toast(e.message))")

        print("\na healthy, quiet connection")
        dropped = until(lambda: not scene.connected() or bool(scene.banner()), HEALTHY_SECONDS)
        check(dropped is None, f"stays connected through {HEALTHY_SECONDS} s with nothing happening", f"gave up after {dropped}")

        print("\na slow connection")
        relay.delay = 0.7
        browser.navigate(f"{base}/g/{slug}")
        back = until(scene.connected, 40)
        time.sleep(1)
        drops = 0
        end = time.time() + 15
        while time.time() < end:
            drops += not scene.connected()
            time.sleep(0.5)
        check(back is not None and drops == 0, "connects and stays connected", f"connected after {back}, seen down {drops} times")
        relay.delay = 0.0
        scene.watch_toasts()

        print("\nsilent loss: connections stay open and nothing moves")
        add("water", 0.3)
        time.sleep(1.5)
        before = len(tiles_now())
        scene.js("void api('/tile/grab', {tile: [...tiles.keys()][0] || '%s'}).catch(() => {})" % next(iter(watcher.tiles), ""))
        time.sleep(1)
        check(len(watcher.held) == 1, "a tile is in the player's hand as the connection goes", str(watcher.held))
        relay.set("hang")
        add("fire", 0.6)                       # sent before the page can know
        told = until(lambda: not scene.connected(), LOST_WITHIN)
        check(told is not None, f"the dot goes off within {LOST_WITHIN} s", f"after {told}")
        words = scene.banner()
        check(bool(words), "a banner says the connection is lost", "no banner")
        add("earth", 0.8)                      # tried after the page knows
        time.sleep(max(0.0, OUTAGE_SECONDS - LOST_WITHIN))
        relay.set("pass")
        back = until(scene.connected, BACK_WITHIN)
        check(back is not None, f"reconnects within {BACK_WITHIN} s of the network returning", f"after {back}")
        time.sleep(4)
        tiles = tiles_now()
        late = tiles[before:]
        check(not late, "no action from the outage is carried out late", f"appeared: {late}")
        shown = scene.js("[...document.querySelectorAll('#workspace .tile')].length")
        check(shown == len(tiles), "the board matches the server's afterwards", f"shows {shown}, server has {len(tiles)}")
        check(not scene.banner(), "the banner is gone", scene.banner())
        check(not watcher.held, "the tile held during the outage is free again", str(watcher.held))

        print("\nrefused connection")
        scene.js("window.__toasts = []")
        relay.set("cut")
        told = until(lambda: not scene.connected() and bool(scene.banner()), 5)
        check(told is not None, "the page says so within 5 s", f"dot on: {scene.connected()}, banner: {scene.banner()!r}")
        add("air", 0.4)
        time.sleep(3)
        said = scene.toasts()
        check(not any("Failed to fetch" in text for text in said), "no browser error text reaches the player", str(said))
        browser.screenshot(out / "offline.png")
        time.sleep(OUTAGE_SECONDS)
        relay.set("pass")
        back = until(scene.connected, BACK_WITHIN)
        check(back is not None, f"reconnects within {BACK_WITHIN} s after a long refusal", f"after {back}")
        time.sleep(1)
        browser.screenshot(out / "recovered.png")

        print("\nthe browser saying it is online again")
        relay.set("cut")
        time.sleep(OUTAGE_SECONDS)
        relay.set("pass")
        scene.js("window.dispatchEvent(new Event('online'))")
        back = until(scene.connected, 4)
        check(back is not None, "an online event brings it back at once", f"after {back}")
    finally:
        if browser is not None:
            browser.close()
        server.terminate()
        try:
            server.wait(5)
        except subprocess.TimeoutExpired:
            server.kill()
        try:
            tmp.cleanup()
        except OSError:
            pass
    if not judge:
        return 0
    print(f"\n{report.count - len(report.failures)} of {report.count} checks passed; screenshots are in {out}")
    for failure in report.failures:
        print(f"  FAILED: {failure}")
    return 1 if report.failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the game page on a failing network")
    parser.add_argument("--out", default="net-check-out")
    parser.add_argument("--chrome", help="path to chrome or msedge (found automatically if it is installed)")
    parser.add_argument("--report", action="store_true", help="only report what happens, without judging it")
    args = parser.parse_args()
    chrome = find_chrome(args.chrome)
    if chrome is None:
        print("no Chrome or Edge found: pass --chrome", file=sys.stderr)
        return 2
    return run(inside_cwd(args.out), chrome, not args.report)


if __name__ == "__main__":
    sys.exit(main())

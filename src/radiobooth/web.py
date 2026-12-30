"""The Booth app: Booth running in the background, with a page in the browser to set it up and see how it's
doing. No terminal window.

The page is served only to this computer: the server listens on 127.0.0.1, which nothing on the network can
reach, and needs no router or firewall change. Other websites open in the same browser can't use it either:
- every request needs the page key (a long random secret in Booth's config file), which the app hands to
  the browser in the link it opens, and the browser keeps as a cookie only this page gets;
- requests must name this page's own address as Host, which defeats DNS rebinding;
- changes must come from this page (Origin) as JSON, which another site's page can't send without asking
  first, and Booth never answers such a question with a yes (no CORS headers).
"""

from __future__ import annotations

import base64
import contextlib
import functools
import hmac
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from radiobooth import (
    __version__,
    archive,
    autostart,
    config,
    engine,
    history,
    onboard,
    page,
    plexshare,
    qr,
    update,
)
from radiobooth.link import Link, LinkError, shared_name
from radiobooth.link import sending as link_sending
from radiobooth.onboard import SetupError
from radiobooth.sources.plex import PlexClient, PlexError
from radiobooth.targets import playlist as playlist_target
from radiobooth.targets import plex as plex_target
from radiobooth.websetup import WebSetup, default_music_folder, default_shows_folder, music_ready, plex_ready

HOST = "127.0.0.1"
PORT = 48231  # the same address each time when it's free, so a page left open finds Booth again
COOKIE = "booth_key"
LATEST = 6  # shows in the Your shows list, until Show all
EVERY_SHOW = 500  # Show all lists up to this many; "more" says when there are older ones still
SHOW_ID = re.compile(r"show_[0-9a-z]{1,40}")  # Booth DJ's ids, checked before they go into a path
PAIR_ASK_S = 600  # how long the page's question about another account's pairing code stays open
NAME_S = 600  # how often the shows list also asks Radio Booth for the account's name (renamed on the phone)


def page_file() -> Path:
    """Where the running app says where its page is, for the next copy that's opened."""
    return config.path().parent / "page.json"


def page_key() -> str:
    key = config.load().get("page_key")
    return key or config.update({"page_key": secrets.token_urlsafe(32)})["page_key"]


def bind(port: int = PORT) -> socket.socket:
    """A listening socket on 127.0.0.1: the usual port, or any free one."""
    for p in (port, 0):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows: never share the port with another program
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:  # rebind straight after a restart; still only one listener at a time
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((HOST, p))
        except OSError:
            s.close()
            continue
        s.listen(16)
        return s
    raise OSError("Radio Booth couldn't start its page on this computer")


def page_link(path: Path | None = None) -> str | None:
    """The page of the Booth running now, with its key, or None."""
    try:
        data = json.loads((path or page_file()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    url = data.get("url") if isinstance(data, dict) else None
    return url if isinstance(url, str) and url.startswith(f"http://{HOST}:") else None


_direct = urllib.request.build_opener(
    urllib.request.ProxyHandler({})
)  # never via a proxy: it's this computer


def answering(link: str, timeout: float = 2) -> bool:
    base = link.split("/?", 1)[0]
    try:
        with _direct.open(f"{base}/ping", timeout=timeout) as resp:
            return resp.read() == b"booth"
    except OSError:
        return False


def phone_qr(server: str) -> str | None:
    """The phone page's address as a QR code (an SVG data URL), for the page to show next to its link."""
    if not server.startswith(("https://", "http://")):
        return None
    try:
        return (
            "data:image/svg+xml;base64,"
            + base64.b64encode(qr.svg(server.rstrip("/") + "/").encode()).decode()
        )
    except ValueError:  # an address too long for the small QR maker: the link alone is fine
        return None


def open_folder(path: Path, platform: str = sys.platform, popen=subprocess.Popen) -> None:
    """Show a folder in the computer's file manager, where there is one (not in a container, say)."""
    with contextlib.suppress(OSError):
        if platform == "win32":
            os.startfile(path)  # type: ignore[attr-defined]
        elif platform == "darwin":
            popen(["open", str(path)], close_fds=True)
        else:
            cmd, env = ["xdg-open", str(path)], {}
            if autostart.in_service():  # out of the service, whose end would close the file manager too
                cmd = ["systemd-run", "--user", "--scope", "--quiet", *cmd]
                env = autostart.desktop_env()
            popen(cmd, close_fds=True, env={**os.environ, **env})


# What App's messages tell the person to do next, on the page or (`booth` commands) in a terminal.
HINTS = {
    "page": {
        "reload": "Reload this page.",
        "plex_users": "Reload this page.",
        "add_again": "Add them again in Settings with a new code from their phone.",
        "pair_again": "Pair it again in Settings.",
        "connect": "",
    },
    "terminal": {
        "reload": "Run `booth people` to see who's on it now.",
        "plex_users": "Run `booth people plex` with their name to see your Plex users now.",
        "add_again": "Add them again with `booth people add` and a new code from their phone.",
        "pair_again": "Pair it again with `booth pair`.",
        "connect": " Run `booth pair` with a code from your phone.",
    },
}


class App:
    """Everything the page shows and does. The `booth` commands that do the same (`booth shows`, `booth
    people`) use it too, with `terminal` set and an engine that doesn't run: the `booth run` or app already
    running here notices their changes to the settings by itself."""

    def __init__(
        self,
        name: str | None,
        platform: str = sys.platform,
        *,
        terminal: bool = False,
        engine_: engine.Engine | None = None,
    ):
        self.platform = platform
        self.hints = HINTS["terminal" if terminal else "page"]
        self.engine = engine_ or engine.Engine()
        self.setup = WebSetup(self.server, name, on_saved=self._saved)
        self.updater = update.Updater(
            busy=lambda: self.engine.busy,
            restart=self.restart,
            auto=lambda: config.load().get("auto_update", True),
            log=self.engine.log,
        )
        self.quit = threading.Event()
        self.restarting: bool | str = False  # "background": the Linux service is taking over
        self.hand_over: object | None = None  # the Linux service takes over once nothing is under way here
        self._leaving = threading.Lock()
        settings = config.load()
        self._was_ready = music_ready(settings) and bool(settings.get("device_token"))
        self._named = -float("inf")  # when the shows list last asked for the account's name (monotonic)
        self._paired = 0  # counts pairings, so a name asked for before the latest one isn't kept
        self.copy: dict | None = None  # the latest show copied to a folder: how it's going, or how it went
        # Plex shows removed from this page, so the list can say so (kept in the config across restarts)
        self._removed: set[str] = set(config.load().get("plex_removed") or [])
        self._copy_lock = threading.Lock()
        self._pending: dict | None = None  # a pairing code from another account, waiting on `pair_choice`
        self._pair_lock = threading.Lock()
        self.open_folder = lambda path: open_folder(path, self.platform)

    def server(self) -> str:
        from radiobooth.cli import DEFAULT_SERVER

        return os.environ.get("BOOTH_SERVER") or config.load().get("server") or DEFAULT_SERVER

    def _saved(self) -> None:
        self._named = -float("inf")  # paired again, maybe with another account: ask for its name
        self._paired += 1
        settings = config.load()
        self.engine.scan_music(again=True)  # a folder of music: read it now, while pairing is still to do
        if music_ready(settings) and settings.get("device_token"):
            if not settings.get("set_up_once"):
                config.update({"set_up_once": True})
                # On Linux, not where Booth was set up before this: `booth setup` asked about it there.
                asked = self._was_ready and self.platform not in ("win32", "darwin")
                if (
                    autostart.available(self.platform)
                    and not autostart.installed(self.platform)
                    and not asked
                ):
                    # Recommended, and what testers expect: shows arrive without opening anything.
                    try:
                        self.engine.log(self.start_at_sign_in())
                    except OSError as e:
                        self.engine.log(
                            f"Couldn't set Radio Booth to start when you sign in ({e}). Leave it "
                            "open: it stops when it's closed."
                        )
            self.engine.start()

    def start_at_sign_in(self) -> str:
        """Set Booth to start at sign-in. On Linux that's a service, which also takes over from this Booth
        (unless this is it): one started in a terminal would stop when that's closed."""
        if self.platform in ("win32", "darwin"):
            return autostart.install(self.platform)
        in_service = autostart.in_service()
        if not in_service and (names := engine.only_in_env(config.load())):
            raise OSError(f"it's set up with {', '.join(names)}, which only this terminal has")
        said = autostart.install(self.platform, start=False)
        if in_service:
            return said
        if not self.hand_over:
            self.hand_over = asked = object()
            threading.Thread(target=self._leave, args=(asked,), name="booth-hand-over", daemon=True).start()
        return (
            "Radio Booth will start each time you sign in. It moves to the background as soon as nothing is "
            "under way here: leave the terminal open until it says so."
        )

    def _leave(self, asked: object, pause: float = 1) -> None:
        """Hand over to the service once nothing is under way: a first read of a big music folder, a show on
        its way or being copied. Until then Booth carries on here. Off again meanwhile: it just stays."""
        with self._leaving:  # one at a time: off and on again asks anew
            time.sleep(pause)  # answer the page first
            while self.hand_over is asked and (
                self.engine.busy or (self.copy and not self.copy.get("finished"))
            ):
                time.sleep(pause)
            if self.hand_over is not asked or self.quit.is_set():
                return
            self.restarting = "background"
            self.engine.stop(wait=None)
            if self.hand_over is asked:
                self.quit.set()
            else:  # changed their mind at the last moment
                self.restarting = False
                self.engine.start()

    def restart(self) -> None:
        """After an update: start the new version and stop this one, once any show in hand is delivered."""
        self.restarting = True
        self.engine.stop(wait=None)
        update.relaunch(self.platform)
        self.quit.set()

    def state(self) -> dict:
        settings = config.load()
        unpaired = self.engine.unpaired
        # The phone page of the Radio Booth this computer is paired with (as `_link` talks to), for the card.
        phone = (settings.get("device_token") and settings.get("server")) or self.server()
        return {
            "version": __version__,
            "platform": self.platform,
            "music": self.music(settings),
            "plex": {
                "ready": plex_ready(settings),
                "music": engine.setting(settings, "BOOTH_MUSIC_LIBRARY", "music_library"),
                "url": settings.get("plex_url"),
                "breaks_dir": settings.get("breaks_dir"),
            },
            "account": {
                "paired": bool(settings.get("device_token")),
                "name": settings.get("name"),
                "shared_name": shared_name(settings["name"])
                if isinstance(settings.get("name"), str)
                else None,
                "account_name": settings.get("account_name"),
                "people": [
                    {
                        "id": p["id"],
                        "name": p["name"],
                        "unpaired": p["id"] in unpaired,
                        "plex_user": p.get("plex_user"),
                    }
                    for p in config.people(settings)
                ],
            },
            "server": phone,
            "phone_qr": phone_qr(phone),
            "setup": self.setup.state(),
            "engine": self.engine.status(),
            "update": self.updater.status() | {"auto": settings.get("auto_update", True)},
            "autostart": {
                "available": autostart.available(self.platform),
                "on": autostart.installed(self.platform),
                "moving": bool(self.hand_over),
            },
            "restarting": self.restarting,
            "copy": self.copy,
        }

    def music(self, settings: dict) -> dict:
        """Where the music is and where shows go, for the page."""
        folders = engine.folder_mode(settings)
        found, _ = engine.folder_settings(settings)
        music = default_music_folder()
        out = {
            "kind": "folder"
            if folders
            else "subsonic"
            if engine.subsonic_mode(settings)
            else "applemusic"
            if engine.applemusic_mode(settings)
            else "plex",
            "mac": self.platform == "darwin",  # Apple Music is offered only on a Mac
            "ready": music_ready(settings),
            "folder": found["music"] if folders else None,
            "shows_folder": found["shows"] if folders else None,
            "server_name": None if folders else engine.server_name(settings),
            "suggest": {"music": str(music) if music else "", "shows": str(default_shows_folder())},
        }
        if out["kind"] == "subsonic":  # never its password
            sub, _ = engine.subsonic_settings(settings)
            out["subsonic"] = {k: sub[k] for k in ("url", "user", "music", "library", "dest")}
        if out["kind"] == "applemusic":
            out["applemusic"] = {"dest": engine.applemusic_settings(settings)[0]["dest"]}
        return out

    def _plex_shows(self, settings: dict) -> tuple[engine.Server, Path] | None:
        """For a music server's setup (Plex, Navidrome...): the server, and where copies go."""
        server = engine.music_server(settings)  # set in the config or the environment
        if server is None:
            return None
        shows = engine.setting(settings, "BOOTH_SHOWS_FOLDER", "shows_folder") or default_shows_folder()
        return server, Path(shows).expanduser() / playlist_target.COPIES

    def remove_show(self, show_id: str, title: str = "") -> None:
        """Delete a show (never any music): its playlist file and breaks from the Booth shows folder, or its
        playlist and breaks from Plex. Any copy Booth made of it goes too."""
        settings = config.load()
        plex = self._plex_shows(settings)
        if not SHOW_ID.fullmatch(show_id) or (not engine.folder_mode(settings) and plex is None):
            raise SetupError("Radio Booth can't remove that show here.")
        found = None
        if plex is not None:  # looking for an older show's playlist can take a while: not under the lock
            server, copies = plex
            client, dest, library, target = server.client, server.dest, server.library, server.target
            folder = target.show_folder(dest, show_id, title)
            if folder is None:
                raise SetupError("That show's breaks aren't in Radio Booth's breaks folder any more.")
            try:
                found = target.find_show(client, dest, show_id, title, folder)
            except PlexError as e:
                raise SetupError(f"Couldn't remove that show from {server.name} ({e}).") from None
        # Under the copy lock, so a copy of this show can't start while it's being removed.
        with self._copy_lock:
            copying = self.copy
            if copying and not copying.get("finished") and copying.get("show_id") == show_id:
                raise SetupError(
                    "Radio Booth is copying, archiving or making that show into one file. Wait for that to"
                    " finish, then remove it."
                )
            # And holding MIXING, so a file for a phone can't be made or sent from it meanwhile.
            if not playlist_target.MIXING.acquire(blocking=False):
                what = (
                    "sending that show to a phone"
                    if link_sending(show_id)
                    else "busy with a show (copying, archiving or making it into one file, maybe for a phone)"
                )
                raise SetupError(f"Radio Booth is {what}. Wait for that to finish, then remove it.")
            try:
                if plex is None:
                    shows = engine.folder_settings(settings)[0]["shows"]
                    gone = playlist_target.remove(Path(shows).expanduser(), show_id)
                elif not found.folder.exists():  # removed meanwhile, from another tab
                    gone = False
                else:
                    # A file an archive made before it failed would stay in the breaks library: gone before
                    # the refresh that drops the breaks.
                    playlist_target.drop_copies(dest / archive.ARCHIVE, show_id)
                    target.remove_found(client, dest, library, found)
                    gone = True
                    playlist_target.drop_copies(copies, show_id)
                    self._removed.add(show_id)
                    with contextlib.suppress(OSError):  # so the page still says so after a restart
                        removed = [i for i in (config.load().get("plex_removed") or []) if i != show_id]
                        config.update({"plex_removed": (removed + [show_id])[-archive.KEPT :]})
            except PlexError as e:
                raise SetupError(f"Couldn't remove that show from {server.name} ({e}).") from None
            except OSError as e:
                raise SetupError(f"Couldn't remove that show ({e.strerror or e}).") from None
            finally:
                playlist_target.MIXING.release()
        if not gone:
            raise SetupError(
                "That show isn't in your shows folder any more."
                if plex is None
                else "That show's breaks aren't in Radio Booth's breaks folder any more."
            )

    def copy_job(self, show_id: str, kind: str = "folder", title: str = "") -> Callable:
        """What copies a show whole into a folder of its own (songs and breaks as numbered files, ready to
        drag onto a phone, a USB stick or a car's drive) or, `kind` "file", mixes it into one MP3 with
        chapters: call it with `progress(done, total)`. SetupError when that can't be done here."""
        settings = config.load()
        plex = self._plex_shows(settings)
        if (
            (not engine.folder_mode(settings) and plex is None)
            or not SHOW_ID.fullmatch(show_id)
            or kind not in ("folder", "file", "archive")
        ):
            what = "archive" if kind == "archive" else "copy"
            raise SetupError(f"Radio Booth can't {what} that show here.")
        if engine.playlist_only(settings):
            raise SetupError(engine.PLAYLIST_ONLY)
        if kind == "archive":  # into the Archive folder beside the breaks (or in the shows folder)
            found = archive.where(settings)
            if found is None:
                raise SetupError("Radio Booth can't archive that show here.")
            return functools.partial(found, archive.Old(show_id, title))
        target = plex[0].target if plex else playlist_target
        make = target.one_file if kind == "file" else target.copy_out
        if plex:
            server, copies = plex
            client, dest = server.client, server.dest
            if onboard.in_container() and not engine.setting(settings, "BOOTH_SHOWS_FOLDER", "shows_folder"):
                raise SetupError(
                    "Radio Booth is running in a container, so a copy would stay inside it. Mount a folder "
                    "and set BOOTH_SHOWS_FOLDER to it, and copies go there."
                )
            return functools.partial(make, client, dest, copies, show_id, title)
        shows = Path(engine.folder_settings(settings)[0]["shows"]).expanduser()
        return functools.partial(make, shows, show_id)

    def copy_show(self, show_id: str, kind: str = "folder", title: str = "") -> None:
        """In the background, `copy_job`'s copy or one file. Then open the folder it's in. One at a time."""
        run = self.copy_job(show_id, kind, title)
        with self._copy_lock:
            if self.copy and not self.copy.get("finished"):
                raise SetupError(
                    "Radio Booth is copying, archiving or making a show into one file already. Wait for that"
                    " one to finish."
                )
            if not playlist_target.MIXING.acquire(blocking=False):
                raise SetupError(
                    "Radio Booth is busy with a show (copying, archiving or making it into one file, maybe"
                    " for a phone). Try again when that's done."
                )
            try:
                self.copy = {"show_id": show_id, "kind": kind, "done": 0, "total": 0, "finished": False}
                threading.Thread(target=self._copy, args=(run, kind), name="booth-copy", daemon=True).start()
            except BaseException:
                playlist_target.MIXING.release()
                raise

    def _copy(self, run: Callable, kind: str) -> None:
        """`run(progress)` copies the show (`kind` "folder") or makes it into one file. Holds MIXING, taken
        by copy_show, and lets it go when done."""
        try:
            outcome, folder = self._copy_holding(run, kind)
        finally:
            playlist_target.MIXING.release()  # before it says finished, so a click then finds it free
        self.copy = self.copy | outcome | {"finished": True}
        if folder is not None:
            self.open_folder(folder)

    def _copy_holding(self, run: Callable, kind: str) -> tuple[dict, Path | None]:
        """How the copy went, for `self.copy`, and the folder to open."""

        def progress(done: int, total: int) -> None:
            self.copy = self.copy | {"done": done, "total": total}

        try:
            made = run(progress)
            if kind == "archive":  # nothing to open: it's in Plex, or beside the shows
                return {
                    "file": str(made.path),
                    "minutes": round(made.seconds / 60),
                    "missing": made.missing,
                }, None
            if kind == "file":
                folder, done = made.path.parent, {"file": str(made.path), "minutes": round(made.seconds / 60)}
            else:
                folder, done = made.folder, {}
        except (playlist_target.PlaylistError, PlexError, archive.ArchiveError) as e:
            return {"error": str(e)}, None
        except Exception as e:  # noqa: BLE001  # a show that can't be copied must never stop the app
            what = {"file": "make that show into one file", "archive": "archive that show"}.get(
                kind, "copy that show"
            )
            return {"error": f"Couldn't {what} ({getattr(e, 'strerror', None) or e})."}, None
        return done | {"folder": str(folder), "missing": made.missing}, folder

    def _link(self, settings: dict | None = None, who: str | None = None) -> Link:
        """The link for this computer's own account, or (`who`) for another person sharing it."""
        settings = settings or config.load()
        token = settings.get("device_token")
        if not token:
            raise SetupError(f"Connect Radio Booth to your account first.{self.hints['connect']}")
        if who:
            person = next((p for p in config.people(settings) if p["id"] == who), None)
            if person is None:
                raise SetupError(
                    f"Radio Booth doesn't make shows for that person any more. {self.hints['reload']}"
                )
            token = person["device_token"]
        try:
            # The server it paired with and checks in with, never another one the token would mean nothing to.
            return Link(settings.get("server") or self.server(), token, timeout=30)
        except LinkError as e:
            raise SetupError(str(e)) from None

    def _said(self, e: LinkError, who: str | None = None) -> SetupError:
        """What the page says when Booth DJ couldn't answer (`who`: for another person sharing this Booth)."""
        said = str(e).removeprefix("Radio Booth: ")
        if who and e.status == 401:
            name = next((p["name"] for p in config.people(config.load()) if p["id"] == who), "Their")
            return SetupError(
                f"This computer was removed from {name}'s Radio Booth. {self.hints['add_again']}"
            )
        if e.network:
            return SetupError("Radio Booth can't reach Radio Booth right now. Is this computer online?")
        if e.status is None:
            return SetupError(
                "Radio Booth sent an answer Radio Booth didn't understand. Try again in a moment."
            )
        if e.status == 401:
            return SetupError(f"This computer was removed from your Radio Booth. {self.hints['pair_again']}")
        if said.startswith("HTTP "):  # no message of its own (a 502 from in front of it, say)
            return SetupError("Radio Booth is having trouble right now. Try again in a moment.")
        return SetupError(said)

    def shows(self, who: str | None = None, every: bool = False) -> dict:
        """For the page's Your shows list: the latest shows, to copy or remove the ones here, for this
        computer's own account or (`who`) another person sharing it. Shows are asked for on the phone.
        `every`: all the shows the account keeps, not just the latest (Show all, `booth shows --all`).
        "more": whether there are older shows than those listed (past the latest, or past EVERY_SHOW)."""
        paired = self._paired  # before the settings: a pairing saved after this makes the name stale
        settings = config.load()
        link = self._link(settings, who)
        try:
            listed = link.get(f"/v0/shows?limit={EVERY_SHOW + 1}" if every else "/v0/shows")
        except LinkError as e:
            raise self._said(e, who=who) from None
        if not who and time.monotonic() - self._named > NAME_S:  # whose Booth this is, for People
            # Only a nicety: asked for after the list, and no more often when it fails.
            name = self._account_name(link)
            if paired == self._paired:
                self._named = time.monotonic()
                if name and name != settings.get("account_name"):
                    with contextlib.suppress(OSError):
                        config.update({"account_name": name})
        shows = listed.get("shows")
        shows = [s for s in shows if isinstance(s, dict)] if isinstance(shows, list) else []
        keep = EVERY_SHOW if every else LATEST
        more, shows = len(shows) > keep, shows[:keep]
        if (
            every and "limit" not in listed and len(shows) >= 20
        ):  # a Radio Booth that sends its latest 20 only
            more = True
        archived = archive.listed(settings, "archived_shows")
        if engine.folder_mode(settings):  # which shows are still in the shows folder, to remove
            folder = engine.folder_settings(settings)[0]["shows"]
            here = {s.show_id for s in playlist_target.shows(Path(folder).expanduser())} if folder else set()
            for s in shows:
                s["on_disk"] = s.get("show_id") in here
                if not s["on_disk"] and s.get("show_id") in archived:
                    s["archived"] = True
        elif (
            plex := self._plex_shows(settings)
        ) is not None:  # which shows' breaks are still here, to copy or remove
            ids = {
                str(s["show_id"]): str(s.get("title") or "")
                for s in shows
                if SHOW_ID.fullmatch(str(s.get("show_id")))
            }
            here = plex_target.shows_here(plex[0].dest, ids)
            for s in shows:
                if s.get("show_id") in here:
                    s["on_disk"] = True
                elif s.get("show_id") in archived:
                    s["on_disk"], s["archived"] = False, True
                elif s.get("show_id") in self._removed | set(settings.get("plex_removed") or []):
                    # (the saved list too: `booth shows remove` in another window adds to it)
                    s["on_disk"] = False
        return {"shows": shows, "more": more}

    def _account_name(self, link: Link) -> str | None:
        try:
            name = link.get("/v0/me").get("name")
        except LinkError:
            return None
        return (name.strip()[:60] or None) if isinstance(name, str) else None

    def add_person(self, code: str) -> dict:
        """Connect another person's Booth account to this computer too, with a pairing code from their phone.
        Their shows are made from the same music and go into the same Plex, with their name before each
        playlist's title."""
        code = code.strip()
        if not code:
            raise SetupError("Type the code from their phone first.")
        settings = config.load()
        main = self._link(settings)
        try:
            # Under a name of its own, so a code from this computer's own account by mistake can't take this
            # computer's unfinished shows over (Radio Booth hands those to a computer paired again under the
            # same name), while the same person added again does get theirs back.
            computer = settings.get("name") or self.setup._name
            token = Link(main.server).redeem(code, shared_name(computer))
        except LinkError as e:
            if e.status == 404:
                raise SetupError(
                    "That code didn't work. Codes last 10 minutes and work once; get a new one and try again."
                ) from None
            raise self._said(e) from None
        name = self._account_name(Link(main.server, token, timeout=30))
        if not name:
            raise SetupError(
                "Radio Booth took the code but didn't say whose account it is. Get a new code and try again."
            )
        own = self._account_name(main)
        if own and own != settings.get("account_name"):
            config.update({"account_name": own})
        if name == (own or settings.get("account_name")):
            # Most likely a code from the account Booth already makes shows for. Radio Booth has no account id
            # to tell, so nothing changes rather than risk mixing two accounts up.
            raise SetupError(
                f"That code is from an account named {name}, like the one Radio Booth already makes shows "
                "for. To add someone else, get the code on their phone while they're signed in to their own"
                " account. (Radio Booth tells accounts apart by name, so two with the same name can't share"
                " it.)"
            )
        self._add(token, name, main.server)
        return {"name": name}

    def _add(self, token: str, name: str, server: str) -> None:
        """Make shows for `name` too, with the device token their pairing code was traded for."""

        def change(people: list[dict]) -> list[dict]:
            again = next((p for p in people if p["name"] == name), None)
            if again:  # them again (their account forgot this computer, say): their history carries on
                return [p | {"device_token": token} if p is again else p for p in people]
            person = {
                "id": config.new_person_id(),
                "device_token": token,
                "name": name,
                "server": server,
            }
            return [*people, person]

        config.change_people(change)
        self.engine.start()

    def pair(self, code: str) -> dict:
        """The pairing code typed in Booth's own setup. Usually this computer's own account again; but when
        it's still connected to an account and the code is from someone else's, the page asks first (`ask`)
        whether to add them as another person or switch the computer over, rather than quietly dropping the
        account that's there (whose shows would then have nowhere to go)."""
        settings = config.load()
        server, token = self.setup.redeem(code)
        old, old_server = settings.get("device_token"), settings.get("server")
        if old and old_server and Link(old_server).server == Link(server).server:
            own = self._account_name(Link(server, old, timeout=30))  # None: forgotten, so nothing to keep
            theirs = self._account_name(Link(server, token, timeout=30))
            if own and theirs and own != theirs:
                with self._pair_lock:
                    self._pending = {"server": server, "token": token, "name": theirs, "at": time.monotonic()}
                return {"ask": {"own": own, "theirs": theirs}}
        return {"name": self.setup.save_pairing(server, token)}

    def pair_choice(self, choice: str) -> dict:
        """The answer to `pair`'s question: "add" them as another person, or "switch" this computer to their
        account."""
        if choice not in ("add", "switch"):
            raise SetupError("Pick one of the two.")
        with self._pair_lock:
            pending, self._pending = self._pending, None
        if not pending or time.monotonic() - pending["at"] > PAIR_ASK_S:
            raise SetupError("That took a while. Get a new code on the phone and try again.")
        name = pending["name"]
        if choice == "add":
            # Traded under this computer's own name: "NAME (shared)" on their phone, as add_person pairs it.
            with contextlib.suppress(LinkError):
                computer = config.load().get("name") or self.setup._name
                Link(pending["server"], pending["token"], timeout=30).rename(shared_name(computer))
            self._add(pending["token"], name, pending["server"])
            return {"added": name}
        # Their account becomes this computer's own: not also another person on it.
        for p in config.people(config.load()):
            if p["name"] == name:
                config.change_people(lambda people, gone=p["id"]: [q for q in people if q["id"] != gone])
                with contextlib.suppress(OSError):
                    history.path(p["id"]).unlink(missing_ok=True)
        config.update({"account_name": name})
        return {"name": self.setup.save_pairing(pending["server"], pending["token"])}

    def _plex(self) -> tuple[str, str]:
        """The owner's Plex sign-in and the breaks library's name."""
        settings = config.load()
        if not engine.plex_mode(settings):
            raise SetupError("Sharing playlists with someone's own user is only for Plex.")
        found, missing = engine.delivery_settings(settings)
        if missing:
            raise SetupError("Set up Plex first.")
        return found["token"], found["library"]

    def plex_users(self) -> dict:
        """The Plex users a person's playlists can be shared with (plex.tv only: the server can be asleep)."""
        token, _ = self._plex()
        try:
            return {"users": plexshare.users(token, config.plex_client_id())}
        except PlexError as e:
            raise SetupError(f"Radio Booth couldn't get your Plex users ({e}).") from None

    def person_plex(self, who: str, user_id) -> dict:
        """Share this person's playlists with a Plex user from now on (None: nobody; they stay in yours)."""
        if not any(p["id"] == who for p in config.people(config.load())):
            raise SetupError("Radio Booth doesn't make shows for that person any more.")
        user, said = None, ""
        if user_id not in (None, ""):
            token, library = self._plex()
            found, _ = engine.delivery_settings(config.load())
            client_id = config.plex_client_id()
            try:
                identity = PlexClient(found["url"], token, timeout=15).get("/identity")
                machine = identity["MediaContainer"]["machineIdentifier"]
                user = next(
                    (u for u in plexshare.users(token, client_id) if str(u["id"]) == str(user_id)), None
                )
                if user is None:
                    raise SetupError(
                        f"That Plex user isn't one of yours any more. {self.hints['plex_users']}"
                    )
                sees = plexshare.sees_library(token, client_id, machine, user["id"], library)
            except (PlexError, KeyError, TypeError) as e:
                raise SetupError(f"Radio Booth couldn't check that Plex user ({e}).") from None
            if sees is False:
                said = (
                    f"Your Plex server doesn't share the {library!r} library with {user['title']}, so the"
                    " DJ's breaks won't play for them. In Plex, add it to the libraries they can see."
                )
            user = {"id": user["id"], "title": user["title"]}

        def change(people: list[dict]) -> list[dict]:
            return [p | {"plex_user": user} if p["id"] == who else p for p in people]

        config.change_people(change)
        self.engine.start()
        return {"said": said}

    def rename(self, name: str) -> dict:
        """Call this computer something else on Radio Booth (moved to new hardware, say): on its own account,
        as the phone page lists it, then on each other person's, as "NAME (shared)" (as `add_person` pairs
        them). {"name": the name kept, "shared": what the people sharing it will see, or None: nobody}."""
        name = " ".join(name.split())
        if not name:
            raise SetupError("Type a name for this computer.")
        if len(name) > 60 or not config.one_line(name):
            raise SetupError("Keep the name to one line of up to 60 characters.")
        settings = config.load()
        try:
            name = self._link(settings).rename(name)
        except LinkError as e:
            if e.status == 404:  # a Booth DJ from before renaming
                raise SetupError("Radio Booth can't rename computers yet. Try again later.") from None
            raise self._said(e) from None
        # The people sharing it are told by the Radio Booth running here as it checks in (engine.renamed).
        people = [p["id"] for p in config.people(settings)]
        changes: dict = {"name": name, "renamed_at": time.time()}
        if name != settings.get(
            "name"
        ):  # the same name again (as it was, maybe not on the phone) tells nobody
            changes["people_to_tell"] = people
        config.update(changes)
        return {"name": name, "shared": shared_name(name) if changes.get("people_to_tell") else None}

    def remove_person(self, who: str) -> None:
        if not any(p["id"] == who for p in config.people(config.load())):
            raise SetupError("Radio Booth doesn't make shows for that person any more.")
        config.change_people(lambda people: [p for p in people if p["id"] != who])
        with contextlib.suppress(OSError):  # their show history goes with them
            history.path(who).unlink(missing_ok=True)
        self.engine.start()

    def act(self, action: str, body: dict) -> dict:
        """What a button on the page asks for. SetupError: something to tell the person."""
        if action == "plex":
            return {"url": self.setup.start_plex()}
        if action == "subsonic":
            self.setup.start_subsonic(
                str(body.get("url") or ""), str(body.get("user") or ""), str(body.get("password") or "")
            )
            return {}
        if action == "applemusic":
            self.setup.start_apple_music()
            return {}
        if action == "library":
            self.setup.change_library()
            return {}
        if action == "cancel":
            self.setup.cancel()
        elif action == "choose":
            self.setup.choose(int(body.get("index", -1)))
        elif action == "folder":
            self.setup.use_folder(str(body.get("path", "")))
        elif action == "music_folder":
            self.setup.use_music_folder(str(body.get("music", "")), str(body.get("shows", "")))
        elif action == "rescan":
            if not self.engine.scan_music():
                raise SetupError("Radio Booth is reading your music already.")
        elif action == "remove_show":
            self.remove_show(str(body.get("show_id", "")), str(body.get("title") or "")[:200])
        elif action == "copy_show":
            self.copy_show(
                str(body.get("show_id", "")),
                str(body.get("kind", "folder")),
                str(body.get("title") or "")[:200],
            )
        elif action == "add_person":
            return self.add_person(str(body.get("code", "")))
        elif action == "person_plex":
            return self.person_plex(str(body.get("id", "")), body.get("user"))
        elif action == "rename":
            return self.rename(str(body.get("name") or ""))
        elif action == "remove_person":
            self.remove_person(str(body.get("id", "")))
        elif action == "pair":
            return self.pair(str(body.get("code", "")))
        elif action == "pair_choice":
            return self.pair_choice(str(body.get("choice", "")))
        elif action == "autostart":
            try:
                if body.get("on"):
                    said = self.start_at_sign_in()
                    if self.hand_over:
                        self.engine.log(said)
                else:
                    said = autostart.remove(self.platform)
                    self.hand_over = None
            except OSError as e:
                raise SetupError(f"Couldn't change that ({e}).") from None
            return {"said": said}
        elif action == "auto_update":
            config.update({"auto_update": bool(body.get("on"))})
        elif action == "check_update":
            self.updater.check_now()
        elif action == "install_update":
            self.updater.install_now()
        elif action == "restart_engine":
            self.engine.start()
        elif action == "quit":
            self.hand_over = None
            threading.Timer(0.5, self.quit.set).start()  # answer the page first
        else:
            raise SetupError("Radio Booth doesn't know that button.")
        return {}


def person(who) -> str | None:
    """Whom the page asks for: another person sharing this Booth (their id), or None for its own account."""
    return who if isinstance(who, str) and who else None


def handler(app: App, key: str, origins: set[str]) -> type[BaseHTTPRequestHandler]:
    hosts = {o.removeprefix("http://") for o in origins}

    class Handler(BaseHTTPRequestHandler):
        server_version = "Booth"
        sys_version = ""

        def log_message(self, format, *args):  # noqa: A002 - the page's requests aren't worth a log line
            pass

        def _send(self, status: int, body: bytes, kind: str, headers: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; img-src 'self' data:;"
                " connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            )
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: dict) -> None:
            self._send(status, json.dumps(data).encode(), "application/json")

        def _host_ok(self) -> bool:
            return self.headers.get("Host", "") in hosts

        def _key_ok(self) -> bool:
            for part in (self.headers.get("Cookie") or "").split(";"):
                name, _, value = part.strip().partition("=")
                if name == COOKIE and hmac.compare_digest(value.encode(), key.encode()):
                    return True
            return False

        def do_GET(self):  # noqa: N802
            if not self._host_ok():
                return self._send(HTTPStatus.MISDIRECTED_REQUEST, b"", "text/plain")
            path, _, query = self.path.partition("?")
            if path == "/ping":  # lets a second copy of the app know this one is here; says nothing else
                return self._send(200, b"booth", "text/plain")
            if path == "/" and query.startswith("k="):
                given = query[2:].split("&", 1)[0]
                if hmac.compare_digest(given.encode(), key.encode()):
                    cookie = f"{COOKIE}={key}; HttpOnly; SameSite=Strict; Path=/"
                    return self._send(303, b"", "text/plain", {"Location": "/", "Set-Cookie": cookie})
            if not self._key_ok():
                return self._send(403, page.LOCKED.encode(), "text/html; charset=utf-8")
            if path == "/":
                return self._send(200, page.HTML.encode(), "text/html; charset=utf-8")
            if path == "/licenses":  # Radio Booth's license and the notices for what the app bundles
                from radiobooth.cli import license_text

                return self._send(200, license_text().encode(), "text/plain; charset=utf-8")
            if path == "/page.js":
                return self._send(200, page.SCRIPT.encode(), "text/javascript; charset=utf-8")
            if path == "/api/state":
                return self._json(200, app.state())
            if path == "/api/plex_users":
                try:
                    return self._json(200, app.plex_users())
                except SetupError as e:
                    return self._json(422, {"error": str(e)})
                except Exception as e:  # noqa: BLE001 - say what on the page
                    return self._json(500, {"error": f"Something went wrong: {e}"})
            if path == "/api/shows":
                asked = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
                try:
                    return self._json(200, app.shows(person(asked.get("who")), asked.get("all") == "1"))
                except SetupError as e:
                    return self._json(422, {"error": str(e)})
                except Exception as e:  # noqa: BLE001 - say what on the page
                    return self._json(500, {"error": f"Something went wrong: {e}"})
            return self._send(404, b"", "text/plain")

        def do_POST(self):  # noqa: N802
            if not self._host_ok() or self.headers.get("Origin") not in origins or not self._key_ok():
                return self._json(403, {"error": "Not from Radio Booth's page."})
            if self.headers.get_content_type() != "application/json" or not self.path.startswith("/api/"):
                return self._json(400, {"error": "Not a Radio Booth request."})
            try:
                length = min(int(self.headers.get("Content-Length") or 0), 64 * 1024)
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json(400, {"error": "Not a Radio Booth request."})
            try:
                return self._json(200, app.act(self.path.removeprefix("/api/"), body))
            except SetupError as e:
                return self._json(422, {"error": str(e)})
            except Exception as e:  # noqa: BLE001 - say what on the page
                return self._json(500, {"error": f"Something went wrong: {e}"})

    return Handler


class PageServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # The page gave up on a slow answer (say, while the computer is offline): nothing to report.
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)


def serve(app: App, sock: socket.socket, key: str) -> tuple[ThreadingHTTPServer, str]:
    """Start the page on `sock`; returns the server and the link (with the key) that opens it."""
    port = sock.getsockname()[1]
    origins = {f"http://{HOST}:{port}", f"http://localhost:{port}"}
    httpd = PageServer((HOST, port), handler(app, key, origins), bind_and_activate=False)
    httpd.socket.close()
    httpd.socket = sock
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, name="booth-page", daemon=True).start()
    return httpd, f"http://{HOST}:{port}/?k={key}"


def write_page_file(link: str) -> None:
    p = page_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # it holds the key: yours only
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"url": link, "pid": os.getpid()}, f)


def notice(text: str, platform: str = sys.platform) -> None:
    """Tell the person something when there's no page to show it on. The Windows app has no console, so a
    message box; elsewhere, the terminal (or the log)."""
    print(text, file=sys.stderr)
    if platform == "win32" and getattr(sys, "frozen", False):
        with contextlib.suppress(AttributeError, OSError):
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, "Radio Booth", 0x40)  # MB_ICONINFORMATION
    elif platform.startswith("linux") and not sys.stderr.isatty():  # opened from the applications menu
        with contextlib.suppress(OSError):
            subprocess.Popen(["notify-send", "--app-name=Radio Booth", "Radio Booth", text], close_fds=True)


def open_running(open_browser: Callable[[str], bool], wait_s: float = 15) -> bool:
    """Open the page of the Booth already running here, waiting a little for it to come up."""
    deadline = time.monotonic() + wait_s
    while True:
        link = page_link()
        if link and answering(link):
            open_browser(link)
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.5)


def desktop(platform: str = sys.platform) -> bool:
    """Whether there's a screen to open a browser on: on Linux, not over SSH or on a server."""
    return not platform.startswith("linux") or any(
        os.environ.get(k) for k in ("DISPLAY", "WAYLAND_DISPLAY", "BROWSER")
    )


def open_service(open_browser: Callable[[str], bool]) -> bool:
    """Linux: open the page of the service that starts Booth at sign-in, starting it if it's off, so Booth
    keeps running once the terminal is closed. False when there's no such service, or it won't start."""
    if autostart.in_service() or not autostart.service_here():
        return False
    try:
        if autostart.outdated():  # it runs without the page, as older versions set it up
            autostart.update_service()
        if not autostart.service_has_page() or config.is_locked(config.path().parent / "run.lock"):
            # Running already: the usual way finds its page. An older version has none until it's started
            # again, which is for the person to do: it may be in the middle of a show.
            return False
        autostart.start_service()
    except OSError:
        return False
    return open_running(open_browser)


def main(
    name: str | None,
    background: bool = False,
    wait: bool = False,
    open_browser: Callable[[str], bool] = webbrowser.open,
    lock_path: Path | None = None,
) -> int:
    """`booth app`: be the one Booth on this computer, with its page; or open the page of the one running."""
    from radiobooth.cli import single_instance

    linux = sys.platform.startswith("linux")
    if not background and not desktop():
        print(
            "There's no desktop here to open Radio Booth's page on. In a terminal, `booth setup` sets Radio "
            "Booth up, and `booth status`, `booth shows` and `booth --help` do the rest."
        )
        return 1
    if linux and not background and open_service(open_browser):
        return 0

    lock_path = lock_path or config.path().parent / "run.lock"
    lock = single_instance(lock_path, tries=3)  # `booth status` may be looking at it for a moment
    deadline = time.monotonic() + (30 if wait else 0)
    while lock is None and time.monotonic() < deadline:  # an update: the old version is on its way out
        time.sleep(0.5)
        lock = single_instance(lock_path)
    if lock is None:
        if background:
            # The service tries again in a while (Restart=on-failure), for when that other Booth ends.
            return 5 if autostart.in_service() else 0
        if open_running(open_browser):
            return 0
        if linux and autostart.service_here() and autostart.service_running():
            first = (
                "When"
                if autostart.service_has_page()
                else "Its service was changed by hand: run `systemctl --user edit --full radiobooth` and "
                "make ExecStart end in `app --background` instead of `run`. Then, when"
            )
            notice(
                f"Radio Booth is running, but without its page. {first} no show is on its way, run "
                "`systemctl --user restart radiobooth` in a terminal, and open Radio Booth again."
            )
            return 5
        notice(
            "Radio Booth is already running on this computer, in an older version or as `booth run`, so it "
            "has no page to show. Close that Radio Booth (its window, or `booth run`), then open Radio Booth"
            " again."
        )
        return 5

    if getattr(sys, "frozen", False) and autostart.outdated():
        with contextlib.suppress(OSError):  # an older version's sign-in item: start as the app from now on
            autostart.install()
    if getattr(sys, "frozen", False) and sys.platform == "win32":

        def start_menu():
            with contextlib.suppress(OSError):
                autostart.start_menu()

        threading.Thread(target=start_menu, name="booth-start-menu", daemon=True).start()
    if linux and not onboard.in_container() and not autostart.other_settings():
        with contextlib.suppress(OSError):
            autostart.menu_entry()
    app = App(name)
    key = page_key()
    httpd, link = serve(app, bind(), key)
    write_page_file(link)
    app.engine.scan_music()  # anything added or changed while Booth was off is read now, not at the next show
    # Started even before setup: it waits for setup and pairing, done on the page or in another window
    # (`booth setup`, `booth pair`), and starts checking in once they are.
    app.engine.start()
    app.updater.start()  # the apps install what's new; the `booth` command only says it's out
    if not background:
        open_browser(link)
        if linux:
            print("Radio Booth's page is open in your browser. Leave this terminal open for now.", flush=True)
    try:
        while not app.quit.wait(1):
            pass
    except KeyboardInterrupt:
        pass
    app.engine.stop()
    httpd.shutdown()
    httpd.server_close()
    with contextlib.suppress(OSError):
        page_file().unlink()
    config.unlock_close(lock)
    if app.hand_over and app.restarting == "background":
        try:
            autostart.start_service()
        except OSError as e:
            print(
                f"Radio Booth couldn't start in the background ({e}), so it carries on here. Leave this "
                "terminal open.",
                file=sys.stderr,
            )
            with contextlib.suppress(OSError):
                autostart.remove()
            return main(name, background=True, lock_path=lock_path)  # the page left open finds it again
        print(
            "Radio Booth now runs in the background, and starts when you sign in. You can close this "
            "terminal. To see its page again, open Radio Booth from your applications menu, or run "
            "`booth app`."
        )
    return 0

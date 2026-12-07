"""Setup on Booth's page: the same steps as `booth setup` (see setup_flow), as buttons and lists.

Each step runs in the background and the page asks for `state()` every second or two. Music first: either
sign in on Plex's own page, pick the server and music library if there's a choice, and the breaks library is
found or made; or name a folder of music files and the folder for Booth's shows. Then the pairing code from
the phone. What's done is saved straight away, like `booth setup`.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from pathlib import Path

from radiobooth import config, engine, onboard
from radiobooth.link import Link, LinkError
from radiobooth.onboard import SetupError
from radiobooth.sources.plex import PlexAuthError, PlexClient, PlexError, music_sections
from radiobooth.targets.plex import watched_folder


class _Superseded(Exception):
    """This setup run was cancelled or replaced by a newer one: stop quietly, change nothing."""


PLEX_KEYS = ("plex_url", "plex_token", "music_library", "breaks_library", "breaks_dir")


def plex_ready(settings: dict) -> bool:
    return all(settings.get(k) for k in PLEX_KEYS)


def music_ready(settings: dict) -> bool:
    """Booth knows where the music is and where shows go: in Plex, or in folders."""
    if engine.folder_mode(settings):
        return not engine.folder_settings(settings)[1]
    return plex_ready(settings)


SHOWS_FOLDER = "Radio Booth shows"
OLD_SHOWS_FOLDER = "Booth shows"  # the name before 0.5.8


def default_shows_folder(home: Path | None = None) -> Path:
    """Where shows go unless the person says otherwise: beside their music, not in it, so a music player
    watching the music folder doesn't list the DJ's breaks as songs. A "Booth shows" folder made before
    0.5.8 stays in use (Plex copies are found there by this default), so nothing already made moves."""
    home = home or Path.home()
    old, new = home / OLD_SHOWS_FOLDER, home / SHOWS_FOLDER
    return old if old.is_dir() and not new.exists() else new


def default_music_folder(home: Path | None = None) -> Path | None:
    music = (home or Path.home()) / "Music"
    return music if music.is_dir() else None


class WebSetup:
    """One person setting up at a time; a new start replaces whatever was half done."""

    def __init__(
        self,
        server: Callable[[], str],
        name: str | None,
        on_saved: Callable[[], None],
    ):
        """`name`: what to call this computer when pairing (`booth app --name`); None: as it's called now."""
        self._booth, self._given, self._on_saved, self._ob = server, name, on_saved, onboard
        self._paired_as: str | None = None  # the name the last code was traded under (redeem)
        self._lock = threading.Lock()
        self._here_run = threading.local()  # which run a background step belongs to
        self._run_id = 0
        self.reset()

    @property
    def _name(self) -> str:
        """What to call this computer when pairing: as it was asked to be, else as Radio Booth calls it now
        (renamed on the phone, say), else its host name. Pairing again under the name it has keeps its
        unfinished shows (Radio Booth hands them over by name)."""
        return self._given or config.saved_name()

    def reset(self) -> None:
        """Cancel whatever was half done (a step still running in the background stops at its next check)."""
        self._run_id += 1
        self.step = "idle"  # idle | plex_wait | working | server | library | folder | done
        self.error = ""
        self.sign_in_url = ""
        self.choices: list[str] = []
        self.folder_hint = ""
        self._token = self._client_id = ""
        self._servers: list[dict] = []
        self._server: dict | None = None
        self._url, self._here, self._plex = "", False, None
        self._sections: list[dict] = []
        self._breaks: dict | None = None
        self._chosen: dict | None = None
        self._only_library = False  # picking another music library with the Plex sign-in already saved
        self.current = ""  # the music library in use, marked among the choices

    def cancel(self) -> None:
        with self._lock:
            self.reset()

    def state(self) -> dict:
        return {
            "step": self.step,
            "error": self.error,
            "sign_in_url": self.sign_in_url,
            "choices": self.choices,
            "folder_hint": self.folder_hint,
            "current": self.current,
        }

    def _check(self) -> None:
        """Called between steps: a run that's been cancelled or replaced goes no further."""
        if getattr(self._here_run, "id", None) != self._run_id:
            raise _Superseded

    def _background(self, work: Callable[[], None]) -> None:
        run_id = self._run_id

        def go():
            self._here_run.id = run_id
            try:
                work()
            except _Superseded:
                pass
            except SetupError as e:
                if run_id == self._run_id:
                    self.step, self.error = "idle", str(e)
            except Exception as e:  # noqa: BLE001 - say what, so the page doesn't hang
                if run_id == self._run_id:
                    self.step, self.error = "idle", f"Something went wrong: {e}"

        threading.Thread(target=go, name="booth-setup", daemon=True).start()

    # Plex

    def start_plex(self) -> str:
        """Start a Plex sign-in; returns the Plex page for the person to sign in on."""
        with self._lock:
            self.reset()
            client_id = config.plex_client_id()
            self._client_id = client_id
            pin, url = self._ob.start_sign_in(client_id)
            self.step, self.sign_in_url = "plex_wait", url
            run_id = self._run_id

            def wait():
                token = self._ob.wait_sign_in(client_id, pin, cancelled=lambda: run_id != self._run_id)
                self._signed_in(token)

            self._background(wait)
            return url

    def change_library(self) -> None:
        """Pick another music library on the Plex server already set up, with its saved sign-in: no new Plex
        sign-in, and the breaks library and folder stay as they are."""
        with self._lock:
            self.reset()
            settings = config.load()
            found, _ = engine.delivery_settings(settings)  # the environment wins, as it does for shows
            url, token = found["url"], found["token"]
            if engine.folder_mode(settings) or not url or not token:
                raise SetupError("Radio Booth isn't set up with Plex yet: choose It's in Plex.")
            if os.environ.get("BOOTH_MUSIC_LIBRARY"):
                raise SetupError(
                    "BOOTH_MUSIC_LIBRARY is set where Radio Booth runs, and wins over this page: change the"
                    " library there."
                )
            breaks = found["library"] or self._ob.BREAKS_LIBRARY
            self.step = "working"
            self._background(lambda: self._list_libraries(url, token, breaks, settings.get("music_library")))

    def _list_libraries(self, url: str, token: str, breaks: str, current: str | None) -> None:
        self._check()
        try:
            sections = music_sections(PlexClient(url, token))
        except PlexAuthError:
            raise SetupError(
                "Plex no longer accepts Radio Booth's sign-in. Choose Sign in to Plex again."
            ) from None
        except PlexError as e:
            raise SetupError(f"Couldn't read the libraries on your Plex server ({e}).") from None
        self._check()
        self._music = [s for s in sections if s.get("title") != breaks]
        if not self._music:
            raise SetupError("Your Plex server has no music library. Add your music to Plex, then try again.")
        self._only_library, self.current = True, current or ""
        self.choices = [s.get("title", "?") for s in self._music]
        self.step = "library"

    def _save_library(self, chosen: dict) -> None:
        with self._lock:  # a cancel or a new sign-in can't slip in between the check and the save
            self._check()
            config.update({"music_library": chosen.get("title")})
            self.step, self.error, self.choices, self.current = "done", "", [], ""
        self._on_saved()

    def _signed_in(self, token: str) -> None:
        self._check()
        self.step = "working"
        self._token = token
        servers = self._ob.owned_servers(token, self._client_id)
        self._check()
        if not servers:
            raise SetupError(
                "That Plex account has no server of its own. Sign in with the account that owns your Plex"
                " server."
            )
        self._servers = servers
        if len(servers) == 1:
            self._use_server(servers[0])
        else:
            self.choices = [s.get("name", "?") for s in servers]
            self.step = "server"

    def choose(self, index: int) -> None:
        """Pick from `choices` at the server or library step."""
        if not 0 <= index < len(self.choices):
            raise SetupError("That isn't one of the choices.")
        step, self.choices, self.error = self.step, [], ""
        if step == "server":
            self.step = "working"
            self._background(lambda: self._use_server(self._servers[index]))
        elif step == "library" and self._only_library:
            self.step = "working"
            self._background(lambda: self._save_library(self._music[index]))
        elif step == "library":
            self.step = "working"
            self._background(lambda: self._use_library(self._music[index]))
        else:
            raise SetupError("There's nothing to choose right now.")

    def _use_server(self, server: dict) -> None:
        self._check()
        self._server = server
        url, here = self._ob.reach(server, self._token)
        self._check()
        token = server.get("accessToken") or self._token
        self._url, self._here, self._token = url, here, token
        self._plex = PlexClient(url, token)
        try:
            sections = music_sections(self._plex)
        except PlexError as e:
            raise SetupError(f"Couldn't read the libraries on that Plex server ({e}).") from None
        self._check()
        self._breaks = next((s for s in sections if s.get("title") == self._ob.BREAKS_LIBRARY), None)
        self._music = [s for s in sections if s is not self._breaks]
        if not self._music:
            raise SetupError("That Plex server has no music library. Add your music to Plex, then try again.")
        if len(self._music) == 1:
            self._use_library(self._music[0])
        else:
            self.choices = [s.get("title", "?") for s in self._music]
            self.step = "library"

    def _use_library(self, chosen: dict) -> None:
        self._check()
        self._chosen = chosen
        ob, breaks = self._ob, self._breaks
        if breaks is None and self._here:
            folder = ob.default_breaks_dir(ob.library_folders(self._plex), ob.plex_user_id())
            ob.make_breaks_library(self._plex, folder)
            self._save_plex(str(folder))
        elif self._here and breaks is not None and (path := ob.section_path(breaks)):
            try:  # its folder may have been tidied away; Plex on this computer sees it again once it's back
                Path(path).mkdir(parents=True, exist_ok=True)
            except OSError as e:
                raise SetupError(
                    f"Your {ob.BREAKS_LIBRARY!r} Plex library uses {path}, and Radio Booth can't make that "
                    f"folder ({e.strerror or e}). In Plex, point the library at a folder that exists, then"
                    " try again."
                ) from None
            self._save_plex(path)
        elif breaks is None:
            raise SetupError(
                f"Your Plex server {self._server.get('name')!r} runs on another computer, so Radio Booth "
                "needs a folder for the DJ's breaks that both can reach. Make a folder on the Plex computer,"
                f" add a Music library named {ob.BREAKS_LIBRARY!r} for it in Plex, share the folder so this"
                " computer can open it, then try again."
            )
        else:
            self.folder_hint = (
                f"Your Plex server {self._server.get('name')!r} runs on another computer, and its"
                f" {ob.BREAKS_LIBRARY!r} library uses the folder {ob.section_path(breaks)!r} there. Where is"
                " that same folder from this computer?"
            )
            self.step = "folder"

    def use_folder(self, path: str) -> None:
        if self.step != "folder":
            raise SetupError("Radio Booth isn't asking for a folder right now.")
        path = path.strip().strip('"')
        if not path or not Path(path).is_dir():
            raise SetupError(
                "That folder isn't reachable from here. Check it's shared and connected, then try again."
            )
        self._here_run.id = self._run_id  # asked for on the page, for the run that's showing
        self._save_plex(str(watched_folder(Path(path), [self._ob.section_path(self._breaks) or ""])))

    def _save_plex(self, breaks_dir: str) -> None:
        with self._lock:  # a cancel or a new sign-in can't slip in between the check and the save
            self._check()
            config.update(
                {
                    "plex_url": self._url,
                    "plex_token": self._token,
                    "music_library": self._chosen.get("title"),
                    "breaks_library": self._ob.BREAKS_LIBRARY,
                    "breaks_dir": breaks_dir,
                    "music_source": "plex",
                }
            )
            self.step, self.error, self.choices = "done", "", []
        self._on_saved()

    # Music in a folder

    def use_music_folder(self, music: str, shows: str) -> None:
        """Music from a folder of files, shows into another folder (made if needed)."""
        music_path = Path(music.strip().strip('"')).expanduser()
        shows = shows.strip().strip('"')
        shows_path = Path(shows).expanduser() if shows else default_shows_folder()
        if not music.strip():
            raise SetupError("Type the folder your music is in.")
        if not music_path.is_absolute() or not music_path.is_dir():
            raise SetupError(
                "Radio Booth can't find that music folder. Copy its full path (e.g. from the address bar of"
                " File Explorer or Finder) and try again."
            )
        if not shows_path.is_absolute():
            raise SetupError("Type the full path of the folder for your shows.")
        music_path, shows_path = music_path.resolve(), shows_path.resolve()
        if music_path == shows_path or music_path.is_relative_to(shows_path):
            raise SetupError("Your shows need a folder of their own, not your music folder.")
        try:
            shows_path.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise SetupError(f"Radio Booth can't make the folder {shows_path} ({e.strerror or e}).") from None
        with self._lock:
            self.reset()
            config.update(
                {"music_source": "folder", "music_folder": str(music_path), "shows_folder": str(shows_path)}
            )
            self.step = "done"
        self._on_saved()

    # Booth account

    def pair(self, code: str) -> str:
        """Connect this computer to the Booth account with the code from the phone; returns its name."""
        return self.save_pairing(*self.redeem(code))

    def redeem(self, code: str) -> tuple[str, str]:
        """Trade the code from the phone for a device token (saving nothing yet): (server, token)."""
        code = code.strip()
        if not code:
            raise SetupError("Type the code from your phone first.")
        server = self._booth()
        self._paired_as = self._name  # saved as it was sent, whatever happens to the settings meanwhile
        try:
            return server, Link(server).redeem(code, self._paired_as)
        except LinkError as e:
            if e.status == 404:
                raise SetupError(
                    "That code didn't work. Codes last 10 minutes and work once; get a new one and try again."
                ) from None
            raise SetupError(str(e)) from None

    def save_pairing(self, server: str, token: str) -> str:
        """Make `token` (from `redeem`) this computer's own Booth account; returns the computer's name."""
        name = self._paired_as or self._name
        config.update({"server": server, "device_token": token, "name": name})
        self._on_saved()
        return name

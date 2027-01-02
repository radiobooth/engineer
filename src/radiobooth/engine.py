"""Booth Engineer's work, the same for `booth run` and the app: check in with Booth DJ, read the library
when a show asks for it, deliver finished shows into Plex, Navidrome (or another Subsonic server), the Music
app on a Mac (Apple Music) or a folder.

`station` builds what the link loop needs from the saved settings. `Engine` runs that loop in the background
for the app, and keeps what its Booth page shows: whether Booth is connected, what it did lately, and what
only setup can fix.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from radiobooth import config, history, lookup, plexshare
from radiobooth.link import Link, LinkError, Station, shared_name
from radiobooth.link import run_all as run_desks
from radiobooth.link import sending as link_sending
from radiobooth.sources import applemusic as applemusic_source
from radiobooth.sources import folder as folder_source
from radiobooth.sources import plex as plex_source
from radiobooth.sources import plexworks
from radiobooth.sources import subsonic as subsonic_source
from radiobooth.sources.plex import PlexAuthError, PlexClient
from radiobooth.sources.subsonic import SubsonicClient
from radiobooth.targets import applemusic as applemusic_target
from radiobooth.targets import playlist as playlist_target
from radiobooth.targets import plex as plex_target
from radiobooth.targets import subsonic as subsonic_target


def setting(settings: dict, env: str, key: str) -> str | None:
    """The environment wins over the config file."""
    return os.environ.get(env) or settings.get(key) or None


# Settings the environment can give, and the name each is saved under.
FROM_ENV = {
    "BOOTH_SOURCE": "music_source",
    "BOOTH_MUSIC_LIBRARY": "music_library",
    "BOOTH_BREAKS_LIBRARY": "breaks_library",
    "BOOTH_BREAKS_DIR": "breaks_dir",
    "BOOTH_MUSIC_FOLDER": "music_folder",
    "BOOTH_SHOWS_FOLDER": "shows_folder",
    "PLEX_URL": "plex_url",
    "PLEX_TOKEN": "plex_token",
    "SUBSONIC_URL": "subsonic_url",
    "SUBSONIC_USER": "subsonic_user",
    "SUBSONIC_PASSWORD": "subsonic_password",
}


def only_in_env(settings: dict) -> list[str]:
    """The variables this Booth's settings come from that aren't saved: a service wouldn't have them. Only
    those its kind of setup reads: a $PLEX_TOKEN there for something else doesn't matter to a folder."""
    if folder_mode(settings):
        used = ("BOOTH_SOURCE", "BOOTH_MUSIC_FOLDER", "BOOTH_SHOWS_FOLDER")
    else:
        server = "SUBSONIC_" if subsonic_mode(settings) else "PLEX_"
        names = ("BOOTH_SOURCE", "BOOTH_MUSIC_LIBRARY", "BOOTH_BREAKS_LIBRARY", "BOOTH_BREAKS_DIR")
        used = (*names, *(v for v in FROM_ENV if v.startswith(server)))
    return [v for v in used if os.environ.get(v) and os.environ[v] != settings.get(FROM_ENV[v])]


def delivery_settings(settings: dict) -> tuple[dict, list[str]]:
    """What delivering into Plex needs, and the names of what's missing."""
    found = {
        "url": setting(settings, "PLEX_URL", "plex_url"),
        "token": setting(settings, "PLEX_TOKEN", "plex_token"),
        "library": setting(settings, "BOOTH_BREAKS_LIBRARY", "breaks_library"),
        "dest": setting(settings, "BOOTH_BREAKS_DIR", "breaks_dir"),
    }
    names = {
        "url": "PLEX_URL",
        "token": "PLEX_TOKEN",
        "library": "BOOTH_BREAKS_LIBRARY",
        "dest": "BOOTH_BREAKS_DIR",
    }
    return found, [names[k] for k, v in found.items() if not v]


def folder_mode(settings: dict) -> bool:
    """Music from a plain folder, shows as playlist files (not Plex)."""
    return setting(settings, "BOOTH_SOURCE", "music_source") == "folder"


def folder_settings(settings: dict) -> tuple[dict, list[str]]:
    """What making shows from a music folder needs, and the names of what's missing."""
    found = {
        "music": setting(settings, "BOOTH_MUSIC_FOLDER", "music_folder"),
        "shows": setting(settings, "BOOTH_SHOWS_FOLDER", "shows_folder"),
    }
    names = {"music": "BOOTH_MUSIC_FOLDER", "shows": "BOOTH_SHOWS_FOLDER"}
    return found, [names[k] for k, v in found.items() if not v]


def subsonic_mode(settings: dict) -> bool:
    """Music in Navidrome or another Subsonic-API server, shows as playlists there."""
    return setting(settings, "BOOTH_SOURCE", "music_source") == "subsonic"


def subsonic_settings(settings: dict) -> tuple[dict, list[str]]:
    """What making shows from a Subsonic server needs, and the names of what's missing. The libraries are
    optional: `music` None reads every library but the breaks one; `library` (the breaks library) None when
    breaks and music share one."""
    found = {
        "url": setting(settings, "SUBSONIC_URL", "subsonic_url"),
        "user": setting(settings, "SUBSONIC_USER", "subsonic_user"),
        "password": setting(settings, "SUBSONIC_PASSWORD", "subsonic_password"),
        "dest": setting(settings, "BOOTH_BREAKS_DIR", "breaks_dir"),
    }
    names = {
        "url": "SUBSONIC_URL",
        "user": "SUBSONIC_USER",
        "password": "SUBSONIC_PASSWORD",
        "dest": "BOOTH_BREAKS_DIR",
    }
    missing = [names[k] for k, v in found.items() if not v]
    found["music"] = setting(settings, "BOOTH_MUSIC_LIBRARY", "music_library")
    found["library"] = setting(settings, "BOOTH_BREAKS_LIBRARY", "breaks_library")
    found["kind"] = settings.get("subsonic_kind")
    return found, missing


def applemusic_mode(settings: dict) -> bool:
    """Music in the Music app on this Mac (Apple Music), shows as playlists there."""
    return setting(settings, "BOOTH_SOURCE", "music_source") == "applemusic"


def applemusic_settings(settings: dict) -> tuple[dict, list[str]]:
    """What making shows from the Music app needs (only the folder for the breaks, on this Mac), and the
    names of what's missing."""
    found = {"dest": setting(settings, "BOOTH_BREAKS_DIR", "breaks_dir")}
    return found, [] if found["dest"] else ["BOOTH_BREAKS_DIR"]


# Shows in Apple Music play only as playlists there: songs added from an Apple Music subscription have no
# file Radio Booth may copy or mix, so copies, one files, phone downloads and archives aren't offered
# (Thomas, 12-19).
PLAYLIST_ONLY = (
    "Shows in Apple Music play there, as a playlist: Radio Booth doesn't copy, mix, download or archive them."
)


def playlist_only(settings: dict) -> bool:
    """Whether this setup's shows are only ever playlists (no copy, one file, phone download or archive)."""
    return applemusic_mode(settings)


def plex_mode(settings: dict) -> bool:
    """Music in Plex (the setup when no other is chosen)."""
    return not (folder_mode(settings) or subsonic_mode(settings) or applemusic_mode(settings))


def needs(settings: dict) -> tuple[dict, list[str], list[str]]:
    """For whichever kind of setup this is: its settings, what's missing, and the folders it needs."""
    if folder_mode(settings):
        found, missing = folder_settings(settings)
        return found, missing, [found["music"], found["shows"]]
    if subsonic_mode(settings):
        found, missing = subsonic_settings(settings)
        return found, missing, [found["dest"]]
    if applemusic_mode(settings):
        found, missing = applemusic_settings(settings)
        return found, missing, [found["dest"]]
    found, missing = delivery_settings(settings)
    return found, missing, [found["dest"]]


@dataclass
class Server:
    """The music server shows are delivered into (Plex, a Subsonic server such as Navidrome, or the Music app
    on this Mac): how to reach it, the target module that delivers to it (targets/plex.py, targets/subsonic.py
    or targets/applemusic.py, which work alike),
    the breaks folder as seen from here, and the breaks library's name (None for a Subsonic server whose
    breaks share the music's library)."""

    client: PlexClient | SubsonicClient | applemusic_source.MusicApp
    target: ModuleType
    dest: Path
    library: str | None
    name: str  # what the listener calls it: "Plex", "Navidrome"...


def music_server(settings: dict) -> Server | None:
    """This setup's music server, or None for music in a folder, or a setup missing something."""
    if folder_mode(settings):
        return None
    if subsonic_mode(settings):
        found, missing = subsonic_settings(settings)
        if missing:
            return None
        client = SubsonicClient(found["url"], found["user"], found["password"], kind=found["kind"])
        dest = Path(found["dest"]).expanduser()
        return Server(client, subsonic_target, dest, found["library"], client.name)
    if applemusic_mode(settings):
        found, missing = applemusic_settings(settings)
        if missing:
            return None
        dest = Path(found["dest"]).expanduser()
        return Server(applemusic_source.MusicApp(dest), applemusic_target, dest, None, applemusic_source.NAME)
    found, missing = delivery_settings(settings)
    if missing:
        return None
    client = PlexClient(found["url"], found["token"])
    return Server(client, plex_target, Path(found["dest"]).expanduser(), found["library"], "Plex")


def server_name(settings: dict) -> str:
    """What the listener calls where shows go, for messages: Plex, Navidrome (or "your music server")..."""
    if subsonic_mode(settings):
        return subsonic_source.server_name(settings.get("subsonic_kind"))
    if applemusic_mode(settings):
        return applemusic_source.NAME
    return "Plex"


def read_folder(settings: dict, on_scan: Callable | None = None, ids: list | None = None) -> dict:
    """The music folder's catalog (the index brought up to date). `on_scan(done, total)` hears how reading
    it goes, then `on_scan(report)` gets the tag report, or `on_scan(None)` if reading failed. `ids`, when
    given, gets every music file's id, used or not."""
    found, _ = folder_settings(settings)
    try:
        built, report = folder_source.build_catalog(
            found["music"],
            settings.get("library_name") or "Music",
            config.folder_key(),
            config.path().parent,
            skip=[Path(found["shows"]).expanduser()],
            progress=on_scan,
        )
    except BaseException:
        if on_scan:
            on_scan(None)
        raise
    if on_scan:
        on_scan(report)
    if ids is not None:
        ids.extend(report.ids)
    return built


def remember(show_dir: Path, log: Callable[[str], None], person: str | None = None) -> None:
    """Note a delivered show's tracks so later shows skip them. Never fails the delivery."""
    try:
        package = json.loads((show_dir / "show.json").read_text(encoding="utf-8"))
        history.record_package(package, person=person)
    except Exception as e:
        log(f"Couldn't update the show history ({e}); later shows may repeat these tracks.")


def station(
    settings: dict,
    log: Callable[[str], None],
    music: str | None = None,
    on_plex_refused: Callable[[], None] | None = None,
    busy: Callable[[bool], None] | None = None,
    on_delivered: Callable[[str], None] | None = None,
    person: dict | None = None,
    on_scan: Callable | None = None,
    reading: Callable[[], dict | None] | None = None,
) -> Station:
    """The link loop's view of this machine, from saved settings (and the environment, which wins).
    `person`: another person sharing this Booth (see config.people), with their own show history and their
    name before their playlists' titles; their shows go into the same Plex, with this computer's sign-in."""
    who = person["id"] if person else None
    prefix = f"{person['name']}: " if person else ""
    if folder_mode(settings):
        return folder_station(settings, log, busy, on_delivered, who, prefix, on_scan, reading)
    if subsonic_mode(settings):
        return subsonic_station(settings, log, on_plex_refused, busy, on_delivered, who, prefix, music)
    if applemusic_mode(settings):
        return applemusic_station(settings, log, on_plex_refused, busy, on_delivered, who, prefix)
    share_with = person.get("plex_user") if person else None
    found, _ = delivery_settings(settings)
    plex = PlexClient(found["url"], found["token"])
    library, dest = found["library"], Path(found["dest"])
    music = music or setting(settings, "BOOTH_MUSIC_LIBRARY", "music_library")
    mark = busy or (lambda on: None)

    def signed_in(step):
        """`step()`, and if Plex refuses the sign-in, once more with a newer one saved since Booth started
        (setup run again in another window). Without one, the refusal stands: only signing in fixes it."""
        try:
            return step()
        except PlexAuthError as e:
            # The saved sign-in, even when PLEX_URL/PLEX_TOKEN are set: a token exported in this shell
            # outlives the one setup just saved.
            saved = config.load()
            saved_url = saved.get("plex_url") or plex.base_url
            saved_token = saved.get("plex_token")
            if not saved_token or (saved_url.rstrip("/"), saved_token) == (plex.base_url, plex.token):
                if on_plex_refused:
                    on_plex_refused()
                if os.environ.get("PLEX_TOKEN"):
                    raise PlexAuthError(
                        f"{e} PLEX_TOKEN is set here and wins over setup's: unset it."
                    ) from None
                raise
            plex.base_url, plex.token = saved_url.rstrip("/"), saved_token
            log("Plex refused the sign-in Radio Booth started with; using the one saved by setup.")
            return step()

    def catalog(during_scan: bool = False, library_asked: str | None = None) -> dict:
        mark(True)
        try:
            state: dict = {}

            def read_from(name: str | None):
                return signed_in(
                    lambda: plex_source.build_catalog(
                        plex, name, exclude=library, during_scan=during_scan, state=state
                    )
                )

            # The library the show picked (never the breaks library). One renamed or removed since fails the
            # show with a sentence that says so (LibraryGone): a show made from another library than the one
            # picked would be a surprise. The usual one missing stays a problem that's retried, as before.
            asked = library_asked if library_asked and library_asked != library else None
            try:
                read = read_from(asked or music)
            except plex_source.NoSuchLibrary as e:
                if asked:  # picked, even when it's also the usual one
                    raise plex_source.LibraryGone(str(e)) from None
                raise
            # Work tags from the files themselves, for albums that look classical (Plex doesn't keep them).
            plexworks.annotate(read[0], state.get("files", {}), plex)
            # A library Plex is still reading isn't a whole read: its arrivals wait for the next one.
            return history.annotate(
                read[0],
                who,
                fresh=not state.get("scanning"),
                where=plex.base_url,
                also=state.get("unused", ()),
            )
        finally:
            mark(False)

    def look() -> dict:
        """The library for a collection check (lookup.py): no history noted, and no classical work tags
        read from files (Plex's own titles are enough to find a record)."""
        mark(True)
        try:
            found, _ = signed_in(lambda: plex_source.build_catalog(plex, music, exclude=library))
            return found
        finally:
            mark(False)

    def deliver_show(show_dir: Path) -> str:
        mark(True)
        try:
            nonlocal dest
            chosen = not os.environ.get("BOOTH_BREAKS_DIR")  # an environment setting is used as it is
            done = signed_in(
                lambda: plex_target.deliver(plex, show_dir, library, dest, prefix=prefix, find_watched=chosen)
            )
            title = done.title
            if done.folder.parent != dest:  # the saved folder was the share above the library's own
                log(f"Saving breaks in {done.folder.parent} from now on: that's the folder Plex watches.")
                dest = done.folder.parent
                config.update({"breaks_dir": str(dest)})
                OWN_WRITES["breaks_dir"] = str(dest)  # not a change to connect again for
            remember(show_dir, log, who)
            if share_with:
                share(done, share_with)
            if on_delivered:
                on_delivered(title)
            return title
        finally:
            mark(False)

    def share(done, user: dict) -> None:
        """Share a person's new playlist with their Plex user. The show is in Plex either way, so a problem
        here is logged, not a failed delivery."""
        try:
            client_id = config.plex_client_id()
            plexshare.share_playlist(
                plex.token, client_id, done.machine, done.playlist_key, done.title, user["id"]
            )
            log(f"Shared {done.title!r} with {user.get('title')!r} in Plex.")
        except Exception as e:
            log(
                f"Couldn't share {done.title!r} with {user.get('title')!r} in Plex ({e})."
                " Grant them access to it in Plex Web."
            )

    def one_file(show_id: str, title: str, into: Path) -> Path:
        """The show as one MP3 in `into`, for the listener's phone: the one made on Booth's page (Make one
        file), or mixed now as that does. The caller holds MIXING."""
        from radiobooth.archive import ARCHIVE

        # An archived show's playlist is gone: its one file in the archive is the show (and whole, where one
        # made on the page may be without a song Plex didn't send).
        made = playlist_target.made_file(copies_folder(settings), show_id)
        # Looked for only for an archived show: reading every file in a big archive (often on a NAS) for
        # each show sent to a phone would be slow.
        if (made is None or playlist_target.marked_missing(made)) and archived(show_id):
            made = playlist_target.made_file(dest.expanduser() / ARCHIVE, show_id) or made
        if made is not None:
            return playlist_target.phone_copy(made, into)
        return signed_in(lambda: plex_target.one_file(plex, dest.expanduser(), into, show_id, title)).path

    def libraries() -> dict | None:
        """The music libraries shows can be made from, and the usual one, for check-ins (see `Libraries`)."""
        # Said even when there's no choice (one library, or none), so Booth DJ forgets an earlier choice. Not
        # through signed_in: a refusal here (Plex restarting, say) is no reason to ask for a new sign-in.
        names = plex_source.library_names(plex, exclude=library)
        return {"libraries": names, "library": music}

    return Station(
        scratch=lambda: copies_folder(settings),
        catalog=catalog,
        look=look,
        deliver=deliver_show,
        log=log,
        one_file=one_file,
        busy=mark,
        mixing=playlist_target.MIXING,
        libraries=Libraries(libraries),
    )


class Libraries:
    """What a check-in says about the music libraries this computer can make shows from (protocol/api.md).
    Read from the music server now and then, on a thread of its own so a slow or switched-off server never
    holds a check-in up, and the last one read kept while the server can't be reached, so the phone page's
    choice doesn't come and go. A check-in before the first read says nothing about them."""

    EVERY_S = 600
    RETRY_S = 60  # after a read that failed

    def __init__(self, read: Callable[[], dict | None], clock: Callable[[], float] = time.monotonic):
        self.read, self.clock = read, clock
        self.said: dict | None = None
        self.at: float | None = None
        self._reading: threading.Thread | None = None

    def __call__(self) -> dict | None:
        now = self.clock()
        if (self.at is None or now - self.at >= self.EVERY_S) and not (
            self._reading and self._reading.is_alive()
        ):
            self.at = now
            self._reading = threading.Thread(target=self._read, name="booth-libraries", daemon=True)
            self._reading.start()
        return self.said

    def _read(self) -> None:
        try:
            self.said = self.read()
        except Exception:  # noqa: BLE001 - Plex off, say: check-ins go on with what was read before
            self.at = self.clock() - self.EVERY_S + self.RETRY_S  # and it's read again sooner


def archived(show_id: str) -> bool:
    """Whether the show was archived here (its one file in the Archive folder is the show)."""
    from radiobooth.archive import listed

    try:
        return show_id in listed(config.load(), "archived_shows")
    except (OSError, ValueError):  # the config being written, or damaged: look in the archive anyway
        return True


def copies_folder(settings: dict) -> Path:
    """Where copies and one-file shows of a music server's shows go: Copies/ in the Booth shows folder."""
    from radiobooth.websetup import default_shows_folder

    shows = setting(settings, "BOOTH_SHOWS_FOLDER", "shows_folder")
    return (Path(shows) if shows else default_shows_folder()).expanduser() / playlist_target.COPIES


def break_sizes(dest: Path) -> set[int]:
    """The sizes of the files in the breaks folder (a folder per show, and the archived shows), to tell
    them from music in a library that holds both."""
    from radiobooth.archive import ARCHIVE
    from radiobooth.sources.tags import EXTENSIONS

    sizes = set()
    try:
        shows = list(dest.iterdir())
    except OSError:
        return sizes  # the folder can't be read: its breaks, if any, stay in (as songs by the DJ)
    for show in shows:
        if show.name.startswith(".") or not (
            plex_target.SHOW_FOLDER.match(show.name) or show.name == ARCHIVE
        ):
            continue
        try:
            files = list(show.iterdir())
        except OSError:
            continue  # one folder that can't be read (or a file named like one) doesn't hide the others
        for f in files:
            if f.suffix.lower() in EXTENSIONS and not f.name.startswith("."):
                try:
                    sizes.add(f.stat().st_size)
                except OSError:
                    continue
    return sizes


def subsonic_station(
    settings: dict,
    log: Callable[[str], None],
    on_refused: Callable[[], None] | None,
    busy: Callable[[bool], None] | None,
    on_delivered: Callable[[str], None] | None,
    who: str | None,
    prefix: str,
    music: str | None = None,
) -> Station:
    """`station` for music in Navidrome or another Subsonic-API server, delivered as playlists there. Each
    other person sharing this Booth gets their playlists in the one account Radio Booth signs in as, their
    name before each title, made public so they see them in their own account."""
    found, _ = subsonic_settings(settings)
    client = SubsonicClient(found["url"], found["user"], found["password"], kind=found["kind"])
    dest = Path(found["dest"]).expanduser()
    mark = busy or (lambda on: None)

    def signed_in(step):
        """`step()`, and if the server refuses the sign-in, once more with a newer one saved since Booth
        started (setup run again in another window). Without one, the refusal stands."""
        try:
            return step()
        except PlexAuthError as e:
            saved = config.load()  # what setup saved: the environment, if set, stays as it was
            fresh = (saved.get("subsonic_url"), saved.get("subsonic_user"), saved.get("subsonic_password"))
            if not all(fresh) or (
                subsonic_source.base_url(fresh[0]),
                fresh[1],
                fresh[2],
            ) == (client.base_url, client.user, client.password):
                if on_refused:
                    on_refused()
                if os.environ.get("SUBSONIC_PASSWORD"):
                    raise PlexAuthError(
                        f"{e} SUBSONIC_PASSWORD is set here and wins over setup's: unset it."
                    ) from None
                raise
            client.base_url, client.user, client.password = subsonic_source.base_url(fresh[0]), *fresh[1:]
            client.tokens, client._about = True, None  # maybe another server, or user: ask afresh
            log(
                f"{subsonic_source.leading(client.name)} refused the sign-in Radio Booth started with;"
                " using the one saved by setup."
            )
            return step()

    def catalog(during_scan: bool = False, library_asked: str | None = None) -> dict:
        mark(True)
        try:
            state: dict = {}
            # The library the show picked (never the breaks library); one gone since fails the show, as on
            # Plex (LibraryGone), rather than making it from another.
            asked = library_asked if library_asked and library_asked != found["library"] else None
            try:
                read = signed_in(
                    lambda: subsonic_source.build_catalog(
                        client,
                        asked or music or found["music"],
                        found["library"],
                        lambda: break_sizes(dest),
                        state=state,
                        during_scan=during_scan,
                    )
                )
            except plex_source.NoSuchLibrary as e:
                if asked:
                    raise plex_source.LibraryGone(str(e)) from None
                raise
            return history.annotate(
                read[0],
                who,
                fresh=not state.get("scanning"),
                where=client.base_url,
                also=state.get("unused", ()),
            )
        finally:
            mark(False)

    def look() -> dict:
        """The library for a collection check (lookup.py): no history noted."""
        mark(True)
        try:
            return signed_in(
                lambda: subsonic_source.build_catalog(
                    client,
                    music or found["music"],
                    found["library"],
                    lambda: break_sizes(dest),
                    during_scan=True,
                )
            )[0]
        finally:
            mark(False)

    def deliver_show(show_dir: Path) -> str:
        mark(True)
        try:
            done = signed_in(
                lambda: subsonic_target.deliver(
                    client, show_dir, found["library"], dest, prefix=prefix, public=who is not None
                )
            )
            remember(show_dir, log, who)
            if on_delivered:
                on_delivered(done.title)
            return done.title
        finally:
            mark(False)

    def one_file(show_id: str, title: str, into: Path) -> Path:
        """The show as one MP3 in `into`, for the listener's phone (see `station`). The caller holds
        MIXING."""
        from radiobooth.archive import ARCHIVE

        made = playlist_target.made_file(copies_folder(settings), show_id)
        if (made is None or playlist_target.marked_missing(made)) and archived(show_id):
            made = playlist_target.made_file(dest / ARCHIVE, show_id) or made
        if made is not None:
            return playlist_target.phone_copy(made, into)
        return signed_in(lambda: subsonic_target.one_file(client, dest, into, show_id, title)).path

    def libraries() -> dict | None:
        """The libraries shows can be made from, and the usual one (None: all of them), for check-ins."""
        names = subsonic_source.library_names(client, found["library"])
        return {"libraries": names, "library": music or found["music"]}

    return Station(
        scratch=lambda: copies_folder(settings),
        catalog=catalog,
        deliver=deliver_show,
        log=log,
        one_file=one_file,
        busy=mark,
        mixing=playlist_target.MIXING,
        look=look,
        libraries=Libraries(libraries),
    )


UNSTICK_EVERY_S = 300  # seconds between looks for Apple Music playlists to get going


def applemusic_station(
    settings: dict,
    log: Callable[[str], None],
    on_refused: Callable[[], None] | None,
    busy: Callable[[bool], None] | None,
    on_delivered: Callable[[str], None] | None,
    who: str | None,
    prefix: str,
) -> Station:
    """`station` for music in the Music app on this Mac (Apple Music), delivered as playlists there. Each
    other person sharing this Booth gets their playlists in the same library, their name before each
    title."""
    found, _ = applemusic_settings(settings)
    dest = Path(found["dest"]).expanduser()
    app = applemusic_source.MusicApp(dest)
    mark = busy or (lambda on: None)

    def allowed(step):
        """`step()`; when macOS doesn't let Radio Booth control Music, the page says only the listener can
        fix that (as a refused sign-in)."""
        try:
            return step()
        except applemusic_source.MusicAuthError:
            if on_refused:
                on_refused()
            raise

    def catalog(during_scan: bool = False, library_asked: str | None = None) -> dict:
        mark(True)
        try:
            state: dict = {}
            try:
                read = allowed(
                    lambda: applemusic_source.build_catalog(
                        app, library_asked, lambda: applemusic_target.ours(dest), state=state
                    )
                )
            except applemusic_source.MusicNoSuchLibrary as e:
                raise plex_source.LibraryGone(str(e)) from None
            return history.annotate(read[0], who, where=app.base_url, also=state.get("unused", ()))
        finally:
            mark(False)

    def look() -> dict:
        """The library for a collection check (lookup.py): no history noted."""
        mark(True)
        try:
            return allowed(
                lambda: applemusic_source.build_catalog(app, None, lambda: applemusic_target.ours(dest))
            )[0]
        finally:
            mark(False)

    def deliver_show(show_dir: Path) -> str:
        mark(True)
        try:
            done = allowed(lambda: applemusic_target.deliver(app, show_dir, None, dest, prefix=prefix))
            if done.left_out:
                log(
                    f"Left {done.left_out} tracks out of {done.title!r}: they're no longer in the Music app's"
                    " library, or it wouldn't keep them in the playlist. Songs bought from the iTunes"
                    " Store stay in a playlist only on a Mac authorized for your Apple Account: in Music,"
                    " choose Account > Authorizations > Authorize This Computer."
                )
            remember(show_dir, log, who)
            if on_delivered:
                on_delivered(done.title)
            return done.title
        finally:
            mark(False)

    def libraries() -> dict | None:
        """The one library here, for check-ins (so Booth DJ forgets a choice from an earlier setup)."""
        return {"libraries": applemusic_source.library_names(), "library": applemusic_source.LIBRARY}

    looked: list[float] = []

    def upkeep() -> None:
        """Get playlists going whose breaks took long to upload (applemusic_target.unstick)."""
        if looked and time.monotonic() - looked[0] < UNSTICK_EVERY_S:
            return
        looked[:] = [time.monotonic()]
        if not playlist_target.MIXING.acquire(blocking=False):  # the page is removing a show, say
            return
        mark(True)
        try:
            for title in applemusic_target.unstick(app, dest):
                log(f"The breaks of {title!r} are in iCloud now: it's on its way to your other devices.")
        finally:
            mark(False)
            playlist_target.MIXING.release()

    return Station(  # no one_file: shows in Apple Music are playlists only (PLAYLIST_ONLY)
        catalog=catalog,
        deliver=deliver_show,
        log=log,
        busy=mark,
        look=look,
        libraries=Libraries(libraries),
        upkeep=upkeep,
    )


class FolderBusy(Exception):
    """The music folder is being read in the background: ask again later. The show waits for it (however
    long the first read of a big folder takes, until Booth DJ gives up), and the phone page says so."""

    waiting = "reading_folder"  # what Booth DJ hears at check-in (protocol/api.md)
    wait_s = None  # no limit of Booth's own


def folder_station(
    settings: dict,
    log: Callable[[str], None],
    busy: Callable[[bool], None] | None,
    on_delivered: Callable[[str], None] | None,
    who: str | None,
    prefix: str,
    on_scan: Callable | None = None,
    reading: Callable[[], dict | None] | None = None,
) -> Station:
    """`station` for music in a plain folder, delivered as playlist files (`on_scan`: see `read_folder`).
    `reading()`: how a read already under way in the background is going, or None."""
    found, _ = folder_settings(settings)
    shows = Path(found["shows"]).expanduser()
    home = config.path().parent
    mark = busy or (lambda on: None)

    def catalog(during_scan: bool = False) -> dict:
        # A first read of a big folder can take an hour. Waiting for it here would hold up every check-in
        # (and other shows' deliveries); this show is tried again at the next one instead.
        if reading and reading():  # the page shows how far it's got; the message stays the same, logged once
            raise FolderBusy("Radio Booth is still reading your music folder; the show starts after that.")
        mark(True)
        try:
            ids: list[str] = []
            built = read_folder(settings, on_scan, ids)
            where = str(Path(found["music"]).expanduser())
            return history.annotate(built, who, where=where, also=ids)
        finally:
            mark(False)

    def look() -> dict:
        """The library for a collection check (lookup.py), as the folder's index has it: no history noted,
        and no read of the folder (the app's own reads keep the index up to date)."""
        if reading and reading():
            raise FolderBusy("Radio Booth is still reading your music folder.")
        return folder_source.indexed_catalog(
            found["music"], settings.get("library_name") or "Music", config.folder_key(), home
        )

    def deliver_show(show_dir: Path) -> str:
        mark(True)
        try:
            music = folder_source.music_root(found["music"])
            index = folder_source.open_index(music, config.folder_key(), home)
            try:
                done = playlist_target.deliver(show_dir, shows, music, index.lookup, prefix=prefix)
            finally:
                index.close()
            if done.missing:
                log(f"Left {done.missing} tracks out of {done.title!r}: they're gone from the music folder.")
            remember(show_dir, log, who)
            if on_delivered:
                on_delivered(done.title)
            return done.title
        finally:
            mark(False)

    def one_file(show_id: str, title: str, into: Path) -> Path:
        """The show as one MP3 in `into`, for the listener's phone: the one made on Booth's page, or mixed
        now. The caller holds MIXING."""
        from radiobooth.archive import ARCHIVE

        # An archived show's playlist is gone: its one file in the archive is the show (and whole, where one
        # made on the page may be without a file that couldn't be read).
        root = shows.resolve()
        made = playlist_target.made_file(root / playlist_target.COPIES, show_id)
        if (made is None or playlist_target.marked_missing(made)) and archived(show_id):  # see station
            made = playlist_target.made_file(root / ARCHIVE, show_id) or made
        if made is not None:
            return playlist_target.phone_copy(made, into)
        return playlist_target.one_file(shows, show_id, into=into).path

    return Station(
        scratch=lambda: shows.resolve() / playlist_target.COPIES,
        catalog=catalog,
        look=look,
        deliver=deliver_show,
        log=log,
        one_file=one_file,
        busy=mark,
        mixing=playlist_target.MIXING,
    )


class Telling:
    """Telling the people sharing this computer its new name: a round at a time, each failure logged once."""

    def __init__(self):
        self.lock = threading.Lock()
        self.logged: set[tuple[str, str]] = set()


TELLING = Telling()  # one for the whole process, so a round outlives a restart of the check-ins


def telling_wait() -> None:
    """Wait for a round of telling the people sharing this computer its new name (`booth run --once` would
    otherwise exit in the middle of it). Each try has its Link's timeout, so it ends."""
    with TELLING.lock:
        pass


def renamed(
    people: list[dict],
    token: str,
    name: str,
    sent: float,
    link: Callable[[str], Link],
    log: Callable[[str], None],
    telling: Telling,
) -> None:
    """This computer's name as Booth DJ said it at a check-in sent at `sent` (time.time()). Renamed on the
    phone page: Booth's page and `booth status` say the new name. Either way, the people sharing it who
    haven't been told its name yet (`people_to_tell`: renamed here, or just now) are told on a thread of its
    own, so check-ins carry on; those whose Radio Booth didn't answer are tried again at later check-ins. The
    computer has one name, so a name one of them gave it on their own phone gives way to it."""
    name = name.strip()[:60]
    with config.changing():
        saved = config.load()
        if saved.get("device_token") != token:  # paired again since: that pairing's name is no news
            return
        before, at = saved.get("name"), saved.get("renamed_at")
        # Not when renamed here (`booth rename`, the page) since that check-in was sent: its name is older.
        changed = name != before and (at if isinstance(at, int | float) else 0) <= sent
        # Only as Booth DJ tidied it when pairing (or a config from before names were kept): not a rename.
        tidied = not isinstance(before, str) or before.strip()[:60].strip() == name
        if changed:
            told = (saved.get("people_to_tell") or []) if tidied else [p["id"] for p in people]
            saved = saved | {"name": name, "people_to_tell": told}
            config.save(saved)  # not in WIRING: check-ins carry on as they are
        elif name == before and "renamed_at" in saved:  # Booth DJ has it now: no more guarding
            saved = {k: v for k, v in saved.items() if k != "renamed_at"}  # (from a clock set back, too)
            config.save(saved)
    if changed and not tidied:
        log(f"This computer is called {name!r} on Radio Booth now.")
    left = set(saved.get("people_to_tell") or [])
    if any(p["id"] in left for p in people) and telling.lock.acquire(blocking=False):
        try:
            threading.Thread(
                target=tell_people, args=(people, link, log, telling), name="booth-rename", daemon=True
            ).start()
        except RuntimeError:  # no thread to be had: the next check-in tries again
            telling.lock.release()


def tell_people(
    people: list[dict],
    link: Callable[[str], Link],
    log: Callable[[str], None],
    telling: Telling,
) -> None:
    """Rename each person's pairing that's still to be told to "NAME (shared)" (see renamed; holds
    telling.lock, and lets it go)."""
    try:
        settings = config.load()
        name, left = settings.get("name"), set(settings.get("people_to_tell") or [])
        for p in people:
            if p["id"] not in left or not name:
                continue
            done = True
            try:
                link(p["device_token"]).rename(shared_name(name))
            except LinkError as e:  # Booth DJ busy (408, 429, 5xx) or out of reach: tried again later
                done = not (e.network or e.status is None or e.status >= 500 or e.status in (408, 429))
                if e.status != 401 and (p["id"], name) not in telling.logged:  # 401: they forgot it
                    telling.logged.add((p["id"], name))
                    why = (
                        f"they already have a computer called {shared_name(name)!r}"
                        if e.status == 409
                        else str(e).removeprefix("Radio Booth: ")
                    )
                    later = "; trying again later" if not done else ""
                    log(f"{p['name']}: couldn't rename this computer on their Radio Booth ({why}){later}")
            if done:
                with config.changing():
                    now = config.load()
                    if now.get("name") != name:
                        return  # renamed again meanwhile: the next check-in tells them that
                    rest = [i for i in now.get("people_to_tell") or [] if i != p["id"]]
                    config.save(now | {"people_to_tell": rest})
    except (OSError, ValueError, TimeoutError) as e:  # the settings couldn't be read or saved: next time
        log(f"Couldn't rename this computer for the people sharing it yet ({e}).")
    finally:
        telling.lock.release()


def desks(
    settings: dict,
    log: Callable[[str], None],
    link_for: Callable[[str, str], Link],
    skip: set[str] = frozenset(),
    **station_args,
) -> tuple[list[tuple[Link, Station]], list[dict]]:
    """What `run_desks` checks in for: this computer's own Booth account first, then each other person
    sharing it (and the list of those people, in the same order), less those in `skip` (already known to be
    forgotten by their Booth account)."""
    from radiobooth import archive

    # Shows archived by an earlier version, tagged for the one shelf all archived shows share now (once).
    try:
        archive.relabel_soon(settings, log)
    except Exception as e:  # noqa: BLE001 - never what stops check-ins
        log(f"Couldn't look at the archived shows ({e}).")
    people = [p for p in config.people(settings) if p["id"] not in skip]
    server = settings["server"]
    delivers_to = (
        "playlist"
        if folder_mode(settings)
        else "subsonic"
        if subsonic_mode(settings)
        else "applemusic"
        if applemusic_mode(settings)
        else "plex"
    )

    def link(token: str) -> Link:
        out = link_for(server, token)
        if isinstance(out, Link):  # so Booth DJ says where shows go: Plex, Navidrome..., or the shows folder
            out.delivers_to = delivers_to
        return out

    own = station(settings, log, **station_args)
    token = settings["device_token"]
    own.named = lambda name, sent: renamed(people, token, name, sent, link, log, TELLING)
    out = [(link(settings["device_token"]), own)]
    for p in people:

        def said(msg: str, name: str = p["name"]) -> None:
            log(f"{name}: {msg}")

        out.append((link(p["device_token"]), station(settings, said, person=p, **station_args)))
    archiving = None if playlist_only(settings) else archiver(settings)
    for _, st in out:
        st.archive = archiving
    return out, people


def archiver(settings: dict) -> Callable[[str, str], object]:  # settings: if the saved ones can't be read
    """For Station.archive: archive a show here, as the page's Archive button does (None when it was archived
    already). ArchiveError when this setup can't archive."""
    from radiobooth import archive

    def archive_it(show_id: str, title: str):
        try:
            done = show_id in archive.listed(config.load(), "archived_shows")
        except (OSError, ValueError):  # the config being written, or damaged: archiving finds out itself
            done = False
        if done:
            return None
        # The settings as they are now, as the page's Archive reads them: a delivery may have corrected the
        # breaks folder since these check-ins started. Only now: it makes a music server client.
        try:
            now = config.load()
        except (OSError, ValueError):
            now = settings
        found = archive.where(now)
        if found is None:
            raise archive.ArchiveError("Radio Booth can't archive shows here.")
        return found(archive.Old(show_id, title))

    return archive_it


# The saved settings `desks` builds from: when they change while Booth runs (`booth setup`, `booth people`
# or `booth pair` run in another window or a `docker exec`), Booth starts its check-ins again with them.
WIRING = (
    "server",
    "device_token",
    "music_source",
    "music_folder",
    "shows_folder",
    "library_name",
    "plex_url",
    "plex_token",
    "music_library",
    "breaks_library",
    "breaks_dir",
    "subsonic_url",
    "subsonic_user",
    "subsonic_password",
    "subsonic_kind",
)
WATCH_S = 5  # how often a waiting Booth looks at the config file for those changes
# Settings this Booth's own check-ins saved (breaks_dir, corrected after a delivery): already in use.
OWN_WRITES: dict[str, str] = {}


def wiring(settings: dict) -> tuple:
    """What of `settings` the check-ins are built from (see WIRING), to compare."""
    people = tuple(
        (p["id"], p["device_token"], p["name"], json.dumps(p.get("plex_user"), sort_keys=True))
        for p in config.people(settings)
    )
    return tuple(settings.get(k) for k in WIRING) + (people,)


def music_changed(before: dict, after: dict) -> bool:
    """Whether `after` reads music from somewhere else than `before` (another folder, or Plex instead)."""
    return (folder_mode(before), folder_settings(before)[0]["music"]) != (
        folder_mode(after),
        folder_settings(after)[0]["music"],
    )


def ready(settings: dict) -> bool:
    """Whether `settings` are complete enough to check in with (paired, nothing missing)."""
    return bool(settings.get("device_token") and settings.get("server")) and not needs(settings)[1]


class SettingsChanged(Exception):
    """Raised from a watched wait: the settings the check-ins were built from changed."""


def watched_sleep(
    built_from: dict,
    wait: Callable[[float], bool],
    load: Callable[[], dict] = config.load,
    every: float | None = None,
) -> Callable[[float], None]:
    """A sleep for `run_desks` that raises SettingsChanged once the saved settings differ from `built_from`
    in what matters (and are complete: a setup half done elsewhere changes nothing yet). `wait(seconds)`
    waits, returning True to stop waiting early (it raises nothing itself)."""
    before = wiring(built_from)
    OWN_WRITES.clear()  # check-ins built now are built from those, so they're no longer news

    def sleep(seconds: float) -> None:
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            if wait(min(left, every or WATCH_S)):
                return
            try:
                now = load()
            except (OSError, ValueError):  # being written, or damaged: look again next time
                continue
            ours = {k: built_from.get(k) for k, v in OWN_WRITES.items() if now.get(k) == v}
            if wiring(now | ours) != before and ready(now):
                raise SettingsChanged

    return sleep


# What the Booth page says about the engine.
NOT_SET_UP, STARTING, ON_AIR, OFFLINE, NEEDS_PAIRING, NEEDS_PLEX, NEEDS_FOLDER, STOPPED = (
    "not_set_up",
    "starting",
    "on_air",
    "offline",
    "needs_pairing",
    "needs_plex",
    "needs_folder",
    "stopped",
)


class _Stopped(Exception):
    pass


class _WatchedLink(Link):
    """A Link that tells the engine when Booth DJ answered a check-in."""

    def __init__(self, server: str, token: str, on_checkin: Callable[[], None]):
        super().__init__(server, token)
        self._on_checkin = on_checkin

    def checkin(self, waiting: dict[str, str] | None = None, libraries: dict | None = None) -> dict:
        reply = super().checkin(waiting, **({"libraries": libraries} if libraries else {}))
        self._on_checkin()
        return reply


class Engine:
    """`booth run` on a background thread, restartable after setup changes the settings."""

    def __init__(self, load: Callable[[], dict] = config.load, retry_s: float = 60, echo: bool = True):
        self._load = load
        self._retry_s = retry_s
        self._echo = echo
        self._lock = threading.Lock()
        self._control = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._busy = 0
        self.lines: deque[str] = deque(maxlen=200)
        self.state = NOT_SET_UP
        self.last_checkin: float | None = None
        self.last_show: dict | None = None
        self.unpaired: set[str] = set()  # people sharing this Booth whose accounts no longer know it
        self.scan: dict | None = None  # reading the music folder: {"done", "total", "started"}
        self._reading: str | None = None  # the folder scan_music is reading in the background
        self._read_again = False  # the folder changed during that read: read the new one after it
        self.report: dict | None = None  # the music folder's last tag report, for Booth's page

    # What the page reads

    @property
    def busy(self) -> bool:
        """Reading the library, delivering a show or sending one to a phone: not a moment to restart for an
        update."""
        return self._busy > 0 or link_sending()

    def log(self, msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        self.lines.append(line)
        if self._echo and sys.stderr is not None:
            print(line, file=sys.stderr, flush=True)

    def status(self) -> dict:
        return {
            "state": self.state,
            "busy": self.busy,
            "last_checkin": self.last_checkin,
            "last_show": self.last_show,
            "unpaired": sorted(self.unpaired),
            "scan": self.scan,
            "report": self.report,
            "log": list(self.lines)[-40:],
        }

    # Control

    def start(self) -> None:
        """Start (or restart, with the settings as they are now). Never two at once: a new start waits for
        the one before it to finish what it's doing (a delivery, say) before checking in itself."""
        with self._control:
            previous = self._thread
            self._stop.set()
            lookup.stop_all()  # listening for collection checks starts again with the new settings
            self.state = STARTING  # settings may have changed (signed in again, paired again): look afresh
            self.unpaired = set()
            self._stop = threading.Event()
            self._thread = threading.Thread(
                target=self._loop, args=(self._stop, previous), name="booth-engine", daemon=True
            )
            self._thread.start()

    def stop(self, wait: float | None = 5) -> None:
        """Stop; waits up to `wait` seconds (None: as long as it takes) for a show in hand to be finished."""
        with self._control:
            thread, self._thread = self._thread, None
            self._stop.set()
            lookup.stop_all()
        if thread is not None:  # each start waits for the one before it, so the newest is the last to end
            thread.join(wait)

    def _load_or(self, settings: dict) -> dict:
        """The saved settings, or `settings` while the file can't be read (being written, or damaged)."""
        try:
            return self._load()
        except (OSError, ValueError):
            return settings

    def _mark(self, on: bool) -> None:
        with self._lock:
            self._busy += 1 if on else -1

    def _checked_in(self) -> None:
        self.last_checkin = time.time()
        if self.state in (STARTING, OFFLINE):
            self.state = ON_AIR

    def _scanned(self, *what) -> None:
        """Progress reading the music folder: (files done, files in all), then the tag report."""
        if len(what) == 2:
            done, total = what
            now, scan = time.time(), self.scan
            if not scan or not scan["total"]:  # the folder's been looked through; reading starts now
                scan = {"started": now, "first": done}
            # Files already in the index count as done straight away, so the rate is of those read since.
            read, spent = done - scan["first"], now - scan["started"]
            rate = read / spent if read and spent >= 2 else None
            left = (total - done) / rate if rate else None
            self.scan = scan | {"done": done, "total": total, "rate": rate, "left_s": left}
            return
        report = what[0]
        self.scan = None
        if report is None:  # the scan failed; the log says why
            return
        self.report = {
            "at": time.time(),
            "folder": folder_settings(self._load())[0]["music"],
            "lines": report.lines(),
            "files": report.files,
            "used": report.used,
        }

    def reading(self) -> dict | None:
        """How the background read of the music folder is going, while one is under way."""
        return self.scan if self._reading else None

    def scan_music(self, again: bool = False) -> bool:
        """Read the music folder now, in the background (after setup, and when Booth starts, so the first
        long read happens before anyone asks for a show). False when there's no folder to read, or a read
        is under way; with `again`, that read is followed by another (the folder may have changed)."""
        try:
            settings = self._load()
        except (OSError, ValueError):  # being written, or damaged: the show reads it, or the next start
            return False
        if not folder_mode(settings) or folder_settings(settings)[1]:
            return False
        folder = folder_settings(settings)[0]["music"]
        with self._lock:
            if self._reading or self.scan is not None:
                self._read_again = self._read_again or (again and folder != self._reading)
                return False
            self._reading, self._read_again = folder, False
            self.scan = {"done": 0, "total": 0, "started": time.time(), "first": 0}
            if self.report and self.report.get("folder") != folder:  # another folder's: not this one's
                self.report = None

        def go() -> None:
            self._mark(True)
            try:
                read_folder(settings, self._scanned)
            except Exception as e:  # noqa: BLE001 - say what; the next show tries again
                self.log(f"Couldn't read your music folder: {e}")
            finally:
                self._mark(False)
                with self._lock:
                    self._reading, again = None, self._read_again
                if again:
                    self.scan_music()

        threading.Thread(target=go, name="booth-scan", daemon=True).start()
        return True

    def _plex_refused(self) -> None:
        self.state = NEEDS_PLEX

    def _delivered(self, title: str) -> None:
        self.last_show = {"at": time.time(), "playlist": title}
        if self.state == NEEDS_PLEX:  # signed in again since
            self.state = ON_AIR

    def _loop(self, stop: threading.Event, previous: threading.Thread | None = None) -> None:
        def wait(seconds: float) -> bool:
            if stop.wait(seconds):
                raise _Stopped
            return False

        if previous is not None:
            previous.join()
        if stop.is_set():
            return
        self.state = STARTING

        settings: dict = {}
        while not stop.is_set():
            settings = self._load_or(settings)
            _, missing, folders = needs(settings)
            if not settings.get("device_token") or not settings.get("server") or missing:
                self.state = NOT_SET_UP
                # Set up later in another window (`booth setup`, a `docker exec`): start then.
                if stop.wait(WATCH_S):
                    break
                continue
            absent = next((f for f in folders if not os.path.isdir(os.path.expanduser(f))), None)
            if absent:
                self.log(f"The folder {absent} isn't there (is the drive or share connected?).")
                self.state = NEEDS_FOLDER
                # Said again now and then; looked for (or for setup naming another) every few seconds.
                waited, before = 0.0, wiring(settings)
                while waited < self._retry_s and not stop.wait(WATCH_S):
                    waited += WATCH_S
                    now = self._load_or(settings)
                    if wiring(now) != before or os.path.isdir(os.path.expanduser(absent)):
                        break
                continue
            if self.state in (NOT_SET_UP, NEEDS_FOLDER):  # set up (or plugged in) meanwhile: read it now
                self.scan_music(again=True)
            if self.state != NEEDS_PLEX:
                self.state = STARTING
            sleep = watched_sleep(settings, wait, self._load)
            try:
                found_desks, people = desks(
                    settings,
                    self.log,
                    lambda server, token: _WatchedLink(server, token, self._checked_in),
                    skip=set(self.unpaired),
                    on_plex_refused=self._plex_refused,
                    busy=self._mark,
                    on_delivered=self._delivered,
                    on_scan=self._scanned,
                    reading=self.reading,
                )
                for _, st in found_desks:
                    original_log = st.log

                    def logged(msg: str, _log=original_log) -> None:
                        _log(msg)
                        if msg.startswith("Could not reach Radio Booth"):
                            self.state = OFFLINE

                    st.log = logged

                def unpaired(i: int, people: list[dict] = people) -> None:
                    person = people[i - 1]
                    self.unpaired.add(person["id"])
                    name = person["name"]
                    self.log(f"This computer was removed from {name}'s Radio Booth: add them again.")

                self.log(f"Connected to {settings['server']} as {settings.get('name', 'this machine')!r}.")
                if people:
                    names = ", ".join(p["name"] for p in people)
                    self.log(f"Also making shows for {names}.")
                lookup.stop_all()  # listening for collection checks from earlier desks ends: these take over
                run_desks(found_desks, sleep=sleep, unpaired=unpaired)
            except _Stopped:
                break
            except SettingsChanged:
                self.log("Radio Booth's settings changed: connecting again with them.")
                # Still forgotten by their account, unless they were added again with a new token.
                before = {p["id"]: p["device_token"] for p in config.people(settings)}
                now = {p["id"]: p["device_token"] for p in config.people(self._load_or(settings))}
                self.unpaired = {i for i in self.unpaired if i in now and now[i] == before.get(i)}
                if music_changed(
                    settings, self._load_or(settings)
                ):  # another folder: read it in the background
                    self.scan_music(again=True)
                continue
            except LinkError as e:
                if e.status == 401:
                    self.log("This computer was removed from your Radio Booth: pair it again.")
                    if not stop.is_set():
                        self.state = NEEDS_PAIRING
                    # Paired again in another window (`booth pair`, a `docker exec`): start then.
                    while not stop.wait(WATCH_S):
                        if self._load_or(settings).get("device_token") != settings.get("device_token"):
                            break
                    continue
                self.log(str(e))
            except Exception as e:  # noqa: BLE001 - say what, and try again in a minute
                self.log(f"Something went wrong: {e}")
            if stop.wait(self._retry_s):
                break
        if self._thread is None:  # stopped, not replaced by a newer start
            self.state = STOPPED


class Idle(Engine):
    """An engine that never runs, for the `booth` commands that change settings while `booth run` (or the
    app) runs elsewhere: that one notices the change by itself (see `watched_sleep`)."""

    def __init__(self):
        super().__init__(echo=False)

    def start(self) -> None:
        pass

    def scan_music(self, again: bool = False) -> bool:
        return False

"""Move old shows out of the listener's playlists without losing them.

With "Archive shows after N days" on (`archive_days` in the config; off unless the listener picks it), a show
older than that is mixed into one MP3, as Make one file does (a chapter for each song and break), and kept in
an Archive folder; then its playlist and breaks are removed, as Remove does. For Plex the Archive folder is
inside the folder the breaks library watches, so archived shows stay in that library, one file each under
the DJ's name; for a music folder it's in the shows folder. A show marked Keep stays a playlist. The listener
can also archive one show now, from Radio Booth's page or `booth shows archive`.

Everything stays on this computer and the listener's own music server: nothing is uploaded. One show at a
time, holding MIXING like a copy or a one-file mix, so a show is never archived while it's being copied,
mixed, sent to a phone or removed.
"""

from __future__ import annotations

import contextlib
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from radiobooth import config
from radiobooth.sources.plex import PlexAuthError, PlexClient, PlexError
from radiobooth.targets import playlist as playlist_target
from radiobooth.targets import plex as plex_target

ARCHIVE = "Archive"  # the folder archived shows go into
DAY = 86400
LONGEST = 3650  # days: the most `archive_days` can be
KEPT = 1000  # show ids kept in the config's lists, newest last
SETTLE_S = 120  # after Booth starts or a show is delivered, before looking for shows to archive
EVERY_S = 6 * 3600  # and again this often, as shows grow old


class ArchiveError(Exception):
    """Something to tell the listener: the show wasn't archived, and stays as it was."""


class Gone(ArchiveError):
    """Not a show to archive any more (its playlist or breaks were deleted another way): archiving by itself
    stops trying it."""


@dataclass
class Old:
    """A delivered show that could be archived."""

    show_id: str  # for a Plex show from before Booth noted its id beside the breaks: the folder's name
    title: str
    made_at: float  # seconds since the epoch
    folder: Path | None = None  # a Plex show's breaks folder
    noted: bool = True  # a Plex show whose id is noted beside its breaks


def days(settings: dict) -> int | None:
    """After how many days shows are archived, or None (off)."""
    n = settings.get("archive_days")
    return n if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= LONGEST else None


def listed(settings: dict, key: str) -> set[str]:
    found = settings.get(key)
    return {i for i in found if isinstance(i, str)} if isinstance(found, list) else set()


def _change_list(key: str, show_id: str, on: bool) -> None:
    with config.changing():
        settings = config.load()
        ids = [i for i in (settings.get(key) or []) if isinstance(i, str) and i != show_id]
        settings[key] = (ids + [show_id])[-KEPT:] if on else ids
        config.save(settings)


def keep(show_id: str, on: bool = True) -> None:
    """Keep a show as a playlist (never archive it by itself), or stop keeping it."""
    _change_list("kept_shows", show_id, on)


def plex_shows(dest_root: Path) -> list[Old]:
    """The shows delivered into Plex whose breaks are in `dest_root`."""
    found = []
    for d in plex_target._folders(dest_root):
        m = plex_target.SHOW_FOLDER.match(d.name)
        if not m or not d.is_dir():
            continue
        note = plex_target._read_note(d)
        show_id = note.get("show_id") if isinstance(note.get("show_id"), str) else None
        try:
            made = datetime.strptime(m.group(1), "%Y-%m-%d").replace(tzinfo=UTC).timestamp()
        except ValueError:  # "undated"
            try:
                made = d.stat().st_mtime
            except OSError:
                continue
        title = note.get("title") if isinstance(note.get("title"), str) else ""
        found.append(Old(show_id or d.name, title, made, d, noted=bool(show_id)))
    return found


def folder_shows(shows_root: Path) -> list[Old]:
    """The shows delivered as playlist files into the shows folder."""
    return [Old(s.show_id, s.title, s.made_at) for s in playlist_target.shows(shows_root)]


def due(shows: list[Old], settings: dict, now: float | None = None) -> list[Old]:
    """Which of `shows` to archive now, oldest first: none while archiving is off."""
    n = days(settings)
    if n is None:
        return []
    kept = listed(settings, "kept_shows") | listed(settings, "archive_skipped")
    cutoff = (time.time() if now is None else now) - n * DAY
    return sorted((s for s in shows if s.made_at < cutoff and s.show_id not in kept), key=lambda s: s.made_at)


def _archived(show_id: str) -> None:
    with contextlib.suppress(OSError):  # only so the page can say so
        _change_list("archived_shows", show_id, True)


def _place(made: Path | None, archive: Path, title: str, show_id: str) -> playlist_target.OneFile | None:
    """The show's one file made on Booth's page (Make one file), copied into the archive: no mixing again.
    The copy stays where it is, the listener's to keep or delete."""
    if made is None:
        return None
    archive.mkdir(parents=True, exist_ok=True)
    out = playlist_target.one_file_path(archive, title, show_id)
    partial = out.with_name(f".{out.name}.partial")
    shutil.copyfile(made, partial)
    partial.replace(out)
    cue = made.with_suffix(".cue")
    if cue.is_file():
        with contextlib.suppress(OSError):
            shutil.copyfile(cue, out.with_suffix(".cue"))
    from mutagen import MutagenError
    from mutagen.mp3 import MP3

    try:
        seconds = float(MP3(str(out)).info.length)
    except (OSError, MutagenError, ValueError):  # only for what the page says
        seconds = 0.0
    return playlist_target.OneFile(out, seconds, 0)


def _drop(made: playlist_target.OneFile) -> None:
    made.path.unlink(missing_ok=True)
    made.path.with_suffix(".cue").unlink(missing_ok=True)


def archive_plex(
    client: PlexClient,
    dest_root: Path,
    library: str,
    copies: Path,
    show: Old,
    progress: Callable[[int, int], None] | None = None,
) -> playlist_target.OneFile:
    """Archive a Plex show: one MP3 in `dest_root/Archive`, then its playlist and breaks removed. The caller
    holds MIXING. ArchiveError, and nothing removed, when the show can't be made whole."""
    folder = show.folder or plex_target.show_folder(dest_root, show.show_id, show.title)
    if folder is None or not folder.is_dir():
        raise Gone("That show's breaks aren't in Radio Booth's breaks folder any more.")
    found = plex_target.find_show(client, dest_root, show.show_id, show.title, folder, note_it=show.noted)
    if found.playlist_key is None:
        raise Gone("That show's playlist isn't in Plex any more, so there's nothing to archive.")
    archive = dest_root / ARCHIVE
    made = _place(playlist_target.made_file(copies, show.show_id), archive, found.title, show.show_id)
    if made is None:
        made = plex_target.mix(client, found, archive, progress)
    if made.missing:  # a song Plex didn't send this time: try again later rather than archive it without
        _drop(made)
        raise ArchiveError(
            f"{made.missing} of its songs couldn't be fetched from Plex, so it stays a playlist for now."
        )
    plex_target.remove_found(client, dest_root, library, found)  # its refresh picks up the archived file
    _archived(show.show_id)
    return made


def archive_folder(
    shows_root: Path, show: Old, progress: Callable[[int, int], None] | None = None
) -> playlist_target.OneFile:
    """Archive a show delivered as a playlist file: one MP3 in `Archive/` in the shows folder, then its
    playlist and breaks removed. Songs gone from the music folder are left out, as the playlist already
    does without them. The caller holds MIXING."""
    root = shows_root.resolve()
    archive = root / ARCHIVE
    title = next((s.title for s in playlist_target.shows(root) if s.show_id == show.show_id), show.title)
    made_here = playlist_target.made_file(root / playlist_target.COPIES, show.show_id)
    made = _place(made_here, archive, title, show.show_id)
    if made is None:
        try:
            made = playlist_target.one_file(root, show.show_id, progress, into=archive)
        except playlist_target.PlaylistError as e:
            raise ArchiveError(str(e)) from None
    playlist_target.remove(root, show.show_id, copies=False)
    _archived(show.show_id)
    return made


def where(settings: dict) -> tuple[Callable[[], list[Old]], Callable[..., playlist_target.OneFile]] | None:
    """For this setup: how to list its delivered shows, and how to archive one (`archive(show, progress)`).
    None when it isn't set up to deliver shows."""
    from radiobooth import engine

    if engine.folder_mode(settings):
        found, missing = engine.folder_settings(settings)
        if missing:
            return None
        shows = Path(found["shows"]).expanduser()

        def archive_here(show: Old, progress=None) -> playlist_target.OneFile:
            return archive_folder(shows, show, progress)

        return (lambda: folder_shows(shows)), archive_here
    found, missing = engine.delivery_settings(settings)
    if missing:
        return None
    client = PlexClient(found["url"], found["token"])
    dest, library, copies = Path(found["dest"]).expanduser(), found["library"], engine.copies_folder(settings)

    def archive(show: Old, progress=None) -> playlist_target.OneFile:
        return archive_plex(client, dest, library, copies, show, progress)

    return (lambda: plex_shows(dest)), archive


def run_pass(
    settings: dict,
    log: Callable[[str], None],
    busy: Callable[[bool], None] = lambda on: None,
    stopped: Callable[[], bool] = lambda: False,
    now: float | None = None,
) -> int:
    """Archive the shows that are due, one at a time. Returns how many were archived. A show that can't be
    archived now is said once a pass and tried again next time; one busy with something else waits too."""
    if days(settings) is None:
        return 0
    found = where(settings)
    if found is None:
        return 0
    list_shows, archive = found
    done = 0
    for show in due(list_shows(), settings, now):
        if stopped():
            break
        if not playlist_target.MIXING.acquire(blocking=False):  # a copy or a phone's file: next pass
            break
        busy(True)
        try:
            made = archive(show)
        except PlexAuthError:
            log("Couldn't archive old shows: Plex didn't accept Radio Booth's sign-in. Sign in again.")
            break
        except Gone as e:
            log(f"Not archiving {show.title or show.show_id!r}: {e}")
            with contextlib.suppress(OSError):
                _change_list("archive_skipped", show.show_id, True)
            continue
        except (ArchiveError, PlexError, playlist_target.PlaylistError) as e:
            log(f"Didn't archive {show.title or show.show_id!r} yet: {e}")
            continue
        except OSError as e:
            log(f"Didn't archive {show.title or show.show_id!r} yet ({e.strerror or e}).")
            if e.errno in playlist_target.FULL:  # a full disk: no use trying the next one
                break
            continue
        finally:
            busy(False)
            playlist_target.MIXING.release()
        done += 1
        log(f"Archived {show.title or show.show_id!r} as one file in {made.path.parent}.")
    return done


class Archiver:
    """Archives old shows in the background: a while after Booth starts, after each show is delivered, and
    every few hours. Settings are read each time, so turning archiving on or off takes effect by itself."""

    def __init__(
        self,
        log: Callable[[str], None],
        busy: Callable[[bool], None] = lambda on: None,
        load: Callable[[], dict] = config.load,
        settle_s: float = SETTLE_S,
        every_s: float = EVERY_S,
    ):
        self._log, self._busy, self._load = log, busy, load
        self._settle_s, self._every_s = settle_s, every_s
        self._wake = threading.Event()
        self._quit = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="booth-archive", daemon=True)
            self._thread.start()

    def poke(self, *_) -> None:
        """A show was delivered, or the setting changed: look again soon."""
        self._wake.set()

    def stop(self) -> None:
        self._quit.set()
        self._wake.set()

    def _loop(self) -> None:
        while not self._quit.wait(self._settle_s):
            try:
                run_pass(self._load(), self._log, self._busy, self._quit.is_set)
            except Exception as e:  # noqa: BLE001 - say what; the next pass tries again
                self._log(f"Couldn't archive old shows: {e}")
            self._wake.wait(self._every_s)
            self._wake.clear()

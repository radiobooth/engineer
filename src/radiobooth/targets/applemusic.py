"""Deliver a finished show into the Music app on this Mac (Apple Music).

The show's break files are copied into Radio Booth's breaks folder (a folder of its own, a show to a folder,
as for Plex), added to the Music app's library, and a playlist of the listener's songs and the breaks in
running order is made there. A small note beside the breaks names the show, its playlist and the breaks'
persistent IDs in the library, to find it again: to copy it whole into a folder, mix it into one file,
archive or remove it. Removing a show takes its playlist and its breaks out of the library (never the
listener's songs).

iCloud Music Library: a playlist that takes a file just added to the library can be cut short a few seconds
later, until iCloud has the new file. So the breaks go into the library first, the playlist is made a
little later, and it's checked once more after that and filled again if it came out short.

Archived shows (archive.py) sit in the breaks folder's Archive folder: `refresh` adds any new one to the
library, takes out any that's gone, and has the Music app read the others' tags again. A note in the Archive
folder keeps their persistent IDs.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from radiobooth.sources.applemusic import MusicApp, MusicError, MusicNotFound
from radiobooth.targets import plex as plex_target
from radiobooth.targets.playlist import ARCHIVE
from radiobooth.targets.plex import (
    NOTE,
    SHOW_FOLDER,
    Delivery,
    Song,
    _fetch,
    _read_note,
    copy_breaks,
    folder_name,
    load_package,
    show_folder,
    shows_here,
)

__all__ = ["show_folder", "shows_here"]  # shared with Plex: a show's breaks folder is found the same way

SETTLE_S = 20  # seconds between adding breaks and making the playlist, and again before checking it
FILLS = 2  # times a playlist that came out short is filled again
ARCHIVE_NOTE = ".booth-music.json"  # in the Archive folder: each archived show's file name -> persistent ID


@dataclass
class MusicDelivery(Delivery):
    left_out: int = 0  # songs no longer in the library, or that the Music app wouldn't keep in the playlist


def _note(folder: Path, show_id: str, playlist_id: str | None, title: str, breaks: dict[str, str]) -> None:
    """Note beside the breaks which show and playlist they are, and their persistent IDs (id -> file name)."""
    note = {"show_id": show_id, "playlist_key": playlist_id, "title": title, "breaks": breaks}
    (folder / NOTE).write_text(json.dumps(note), encoding="utf-8")


def deliver(
    app: MusicApp,
    show_dir: Path,
    library: str | None,
    dest_root: Path,
    *,
    settle: float = SETTLE_S,
    sleep=time.sleep,
    prefix: str = "",
    public: bool = False,
) -> MusicDelivery:
    """Copy the show's breaks into `dest_root`, add them to the Music app's library and make the show's
    playlist. `library` is only for the same call as other targets (the Music app has one library).
    `prefix` goes before the playlist's title: whose show it is, when people share this Booth. `public` has
    no meaning here: everyone using this Mac's Music library sees its playlists."""
    package = load_package(show_dir)
    title = f"{prefix}{package['title']}"
    folder = dest_root / folder_name(package)
    if not folder.resolve().is_relative_to(dest_root.resolve()):
        raise MusicError(f"Refusing to write outside {dest_root}.")
    names = copy_breaks(show_dir, package, folder)
    added = app.add([(folder / name).resolve() for name in names.values()])
    found = dict(zip(names, added, strict=True))
    if lost := sorted(bid for bid, pid in found.items() if not pid):
        raise MusicError(f"The Music app didn't add breaks {lost} from {folder} to its library.")
    breaks = {found[bid]: names[bid] for bid in names}
    # The note first: it's how the show is found again, and how its breaks are left out of the library
    # Radio Booth reads, so a folder that can't take it fails the delivery before anything else is made.
    try:
        _note(folder, package["show_id"], None, title, breaks)
    except OSError as e:
        raise MusicError(f"Couldn't write in {folder}: {e.strerror or e}") from None
    if settle:
        sleep(settle)  # iCloud Music Library takes the new files in before a playlist uses them
    wanted = [found[i["id"]] if i["type"] == "break" else str(i["track_id"]) for i in package["items"]]
    key, made_title, missing = app.make_playlist(title, wanted)
    if lost := sorted(set(breaks) & set(missing)):
        app.delete_playlist(key)
        raise MusicError(f"The Music app lost {len(lost)} of the show's breaks before the playlist was made.")
    expected = [pid for pid in wanted if pid not in set(missing)]
    with contextlib.suppress(OSError):  # without its id the playlist is found by name and breaks
        _note(folder, package["show_id"], key, made_title, breaks)
    have = expected
    for n in range(FILLS + 1):
        if settle:
            sleep(settle)
        got = app.playlist(key)
        if got is None:
            raise MusicError(f"The playlist {made_title!r} is gone from the Music app.")
        have = [t["id"] for t in got[1]]
        if have == expected:
            break
        if n < FILLS:
            app.fill_playlist(key, expected)
    left = len(missing) + max(0, len(expected) - len(have))
    return MusicDelivery(
        playlist_key=key,
        title=made_title,
        tracks=sum(1 for i in package["items"] if i["type"] == "track"),
        breaks=len(names),
        folder=folder,
        left_out=left,
    )


@dataclass
class MusicShow:
    show_id: str
    title: str
    folder: Path  # its breaks, on this Mac
    playlist_key: str | None  # the playlist's persistent ID; None once it's been deleted in the Music app
    items: list[dict] = field(default_factory=list)  # the playlist's tracks (MusicApp.playlist)
    breaks: dict[str, str] = field(default_factory=dict)  # a break's persistent ID -> its file name


def _playing(app: MusicApp, title: str, breaks: dict) -> tuple[str | None, list[dict] | None]:
    """The playlist called `title` that plays all of these breaks: for a show whose note never got its
    playlist's id."""
    for key in app.find_playlists(title):
        got = app.playlist(key)
        if got is not None and set(breaks) <= {t["id"] for t in got[1]}:
            return key, got[1]
    return None, None


def find_show(
    app: MusicApp, dest_root: Path, show_id: str, hint: str = "", folder: Path | None = None
) -> MusicShow:
    """A delivered show: its breaks folder and its playlist (from the note beside the breaks). The playlist
    is None when it's been deleted in the Music app, or no longer plays the show's breaks."""
    folder = folder or show_folder(dest_root, show_id, hint)
    if folder is None:
        raise MusicError("That show's breaks aren't in Radio Booth's breaks folder any more.")
    note = _read_note(folder)
    breaks = note.get("breaks") if isinstance(note.get("breaks"), dict) else {}
    key, items = note.get("playlist_key"), None
    if key:
        got = app.playlist(str(key))
        items = got[1] if got else None
    elif breaks and note.get("title"):
        key, items = _playing(app, str(note["title"]), breaks)
    played = {t["id"] for t in items or []}
    if items is None or not breaks or not set(breaks) <= played:
        # Deleted, or no longer the show (its breaks taken out): never looked for elsewhere, so a playlist of
        # the listener's own is never taken for it, and deleted on Remove.
        key, items = None, None
    title = note.get("title") or hint or folder.name
    return MusicShow(show_id, title, folder, str(key) if key else None, items or [], dict(breaks))


def songs(show: MusicShow) -> list[Song]:
    out = []
    for t in show.items:
        name = show.breaks.get(t["id"])
        where = Path(t["location"]) if t.get("location") else None
        ext = Path(name).suffix if name else (where.suffix if where and where.suffix else ".m4a")
        artist = str(t.get("artist") or "")
        title = str(t.get("title") or name or t["id"])
        album = None
        if t.get("album"):
            album = f"{t['album']}|{t.get('album_artist') or artist}|{t.get('disc') or 1}"
        seconds = t.get("seconds")
        out.append(
            Song(
                label=f"{artist} - {title}" if artist and not name else title,
                seconds=round(seconds) if isinstance(seconds, int | float) else 0,
                kind="break" if name else "song",
                ext=ext,
                local=show.folder / name if name else None,
                part_key=None if name else t["id"],
                album=None if name else album,
                track=(t.get("track") or None) if not name else None,
                artist=artist,
            )
        )
    return out


def _playlist_show(app, dest_root: Path, show_id: str, hint: str) -> tuple[MusicShow, list[Song]]:
    show = find_show(app, dest_root, show_id, hint)
    if show.playlist_key is None:
        raise MusicError("That show's playlist isn't in the Music app any more.")
    return show, songs(show)


def copy_out(app, dest_root: Path, copies: Path, show_id: str, hint: str = "", progress=None):
    """Copy a show whole into `copies/<title>/`: songs from their files on this Mac, breaks from their
    folder. A song that plays from iCloud or Apple Music has no file here: it's left out, and counted."""
    from radiobooth.targets import playlist

    show, items = _playlist_show(app, dest_root, show_id, hint)
    entries = [(f"{s.seconds or -1},{s.label}", s.ext, lambda dest, s=s: _fetch(app, s, dest)) for s in items]
    return playlist.write_copy(copies, show.title, show_id, entries, progress)


def one_file(app, dest_root: Path, copies: Path, show_id: str, hint: str = "", progress=None):
    """Mix a show into `copies/<title>.mp3` (see targets/plex.py's one_file)."""
    show, _items = _playlist_show(app, dest_root, show_id, hint)
    return mix(app, show, copies, progress)


def mix(app, show: MusicShow, copies: Path, progress=None):
    return plex_target.mix(app, show, copies, progress, items=songs(show))


# Archived shows


def _archive_ids(archive: Path) -> dict[str, str]:
    try:
        noted = json.loads((archive / ARCHIVE_NOTE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in noted.items()} if isinstance(noted, dict) else {}


def refresh(app: MusicApp, library: str | None = None) -> None:
    """Keep the archived shows in the library as they are in the Archive folder: new ones added, removed
    ones taken out, the others' tags read again (after they were tagged for the Radio Booth shelf, say)."""
    if app.dest is None:
        return
    archive = app.dest / ARCHIVE
    if not archive.is_dir():
        return
    noted = _archive_ids(archive)
    files = sorted(p.name for p in archive.glob("*.mp3") if not p.name.startswith(".") and p.is_file())
    gone = [pid for name, pid in noted.items() if name not in files]
    new = [name for name in files if name not in noted]
    kept = {name: pid for name, pid in noted.items() if name in files}
    if gone:
        app.delete_tracks(gone)
    if new:
        for name, pid in zip(new, app.add([(archive / n).resolve() for n in new]), strict=True):
            if pid:
                kept[name] = pid
    app.refresh([pid for name, pid in kept.items() if name not in new])
    (archive / ARCHIVE_NOTE).write_text(json.dumps(kept), encoding="utf-8")


def ours(dest_root: Path) -> set[str]:
    """The persistent IDs of Radio Booth's own tracks in the library: every show's breaks (from the notes
    beside them) and the archived shows. The catalog leaves them out."""
    out: set[str] = set()
    try:
        folders = list(dest_root.iterdir())
    except OSError:
        return out
    for f in folders:
        if SHOW_FOLDER.match(f.name):
            note = _read_note(f)
            if isinstance(note.get("breaks"), dict):
                out |= {str(k) for k in note["breaks"]}
    out |= set(_archive_ids(dest_root / ARCHIVE).values())
    return out


# Removing a show


def remove(app, dest_root: Path, library: str | None, show_id: str, hint: str = "") -> bool:
    """Delete a show from the Music app: its playlist and its breaks (never the listener's music). False when
    its breaks folder isn't here."""
    folder = show_folder(dest_root, show_id, hint)
    if folder is None:
        return False
    remove_found(app, dest_root, library, find_show(app, dest_root, show_id, hint, folder))
    return True


def remove_found(app, dest_root: Path, library: str | None, show: MusicShow) -> None:
    """Delete a show `find_show` found: its playlist, its breaks in the library, then its breaks folder."""
    if not show.folder.resolve().is_relative_to(dest_root.resolve()):
        raise MusicError(f"Refusing to delete outside {dest_root}.")
    if show.playlist_key:
        app.delete_playlist(show.playlist_key)  # gone already: its breaks still go
    with contextlib.suppress(MusicNotFound):
        app.delete_tracks(list(show.breaks))
    shutil.rmtree(show.folder)
    with contextlib.suppress(MusicError):  # an archive's new file, say: added at the next refresh otherwise
        refresh(app, library)

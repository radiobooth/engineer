"""Deliver a finished show into the Music app on this Mac (Apple Music).

The show's break files are copied into Radio Booth's breaks folder (a folder of its own, a show to a folder,
as for Plex), added to the Music app's library, and a playlist of the listener's songs and the breaks in
running order is made there. A small note beside the breaks names the show, its playlist and the breaks'
persistent IDs in the library, to find it again and remove it. Removing a show takes its playlist and its
breaks out of the library (never the listener's songs).

Shows in Apple Music are playlists only: songs added from an Apple Music subscription have no file Radio Booth
may copy or mix, so there's no copy, one file, phone download or archive (engine.PLAYLIST_ONLY).

iCloud Music Library: a playlist that takes a file just added to the library can be cut short a few seconds
later, until iCloud has the new file. And one made while a file in it is still uploading can take hours to
reach the listener's other devices, where one made after the upload takes minutes (a tester's Mac, macOS
27.3.1: an upload took about two minutes). So the breaks go into the library first, the playlist is made once
iCloud has them all, and it's checked once more after that and filled again if it came out short. When the
uploads take too long to wait for, the playlist is made anyway and noted, and `unstick` gets it going once
they're done: left alone, it might never reach the other devices.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from radiobooth.sources.applemusic import BREAK_MARK, MusicApp, MusicError, MusicNotFound
from radiobooth.targets.plex import (
    NOTE,
    SHOW_FOLDER,
    Delivery,
    _read_note,
    copy_breaks,
    folder_name,
    load_package,
    show_folder,
    shows_here,
)

__all__ = ["show_folder", "shows_here"]  # shared with Plex: a show's breaks folder is found the same way

log = logging.getLogger(__name__)

SETTLE_S = 20  # seconds between adding breaks and making the playlist, and again before checking it
UPLOAD_S = 600  # the longest to wait for iCloud to have a show's breaks before making its playlist anyway
POLL_S = 10  # seconds between looks at whether it has them
UNSTICK_S = 3 * 24 * 3600  # how long to keep looking for a slow upload to finish, for `unstick`
FILLS = 2  # times a playlist that came out short is filled again


@dataclass
class MusicDelivery(Delivery):
    left_out: int = 0  # songs no longer in the library, or that the Music app wouldn't keep in the playlist


def mark_break(path: Path) -> None:
    """Mark a break file as Radio Booth's (its comment), so the library Radio Booth reads leaves it out
    whatever happens to the notes. A file that can't take it relies on the notes alone."""
    from mutagen import MutagenError
    from mutagen.id3 import COMM, ID3, ID3NoHeaderError

    try:
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        tags.delall("COMM")
        tags.add(COMM(encoding=3, lang="eng", desc="", text=[BREAK_MARK]))
        tags.save(path)
    except (MutagenError, OSError) as e:
        log.warning("Couldn't mark %s as a break: %s", path, e)


def _note(
    folder: Path,
    show_id: str,
    playlist_id: str | None,
    title: str,
    breaks: dict[str, str],
    *,
    failed: bool = False,
    uploading: float | None = None,
) -> None:
    """Note beside the breaks which show and playlist they are, and their persistent IDs (id -> file name).
    `failed`: a try that failed and couldn't take out what it put in (the next delivery does, see _tidy).
    `uploading`: the playlist was made (at this time.time()) with breaks still uploading (see unstick)."""
    note = {"show_id": show_id, "playlist_key": playlist_id, "title": title, "breaks": breaks}
    if failed:
        note["failed"] = True
    if uploading is not None:
        note["uploading"] = uploading
    _save_note(folder, note)


def _save_note(folder: Path, note: dict) -> None:
    part = folder / f"{NOTE}.part"  # whole or not at all: a catalog read meanwhile never sees half of it
    part.write_text(json.dumps(note), encoding="utf-8")
    os.replace(part, folder / NOTE)


def _wait_for_icloud(app: MusicApp, breaks: list[str], settle: float, sleep) -> bool:
    """Wait until iCloud Music Library has these breaks, `settle` seconds at least and about UPLOAD_S at most
    (False when it still doesn't have them all then).
    With iCloud Music Library off there's nothing to wait for. Not being able to tell never fails a show."""
    sleep(settle)
    try:
        if not breaks or not app.in_cloud():
            return True
        waited = settle
        while left := app.uploading(breaks):
            if waited >= UPLOAD_S:
                log.warning(
                    "iCloud Music Library still doesn't have %d of the show's breaks after %d minutes: making"
                    " the playlist anyway. It reaches other devices once they're uploaded.",
                    left,
                    waited // 60,
                )
                return False
            sleep(POLL_S)
            waited += POLL_S
    except MusicError as e:
        log.warning("Couldn't check whether iCloud Music Library has the show's breaks: %s", e)
    return True


def _put_in(app: MusicApp, package: dict, folder: Path, names: dict, title: str, settle: float, sleep):
    """Add a show's breaks (copied to `folder`) to the library and make its playlist, noting each step
    beside the breaks: (breaks noted, the playlist's track ids, its key, its name, the ids left out)."""
    # One break at a time, each noted as soon as it's in: the note is how the show is found again and its
    # breaks taken out, so an add that never answers loses track of one break at most (and that one is
    # marked, never taken for a song).
    found: dict[str, str | None] = {}
    breaks: dict[str, str] = {}
    for bid, name in names.items():
        try:
            (pid,) = app.add([(folder / name).resolve()])
        except MusicError as e:
            pid = next((x for x in e.added if x), None)  # in before it stopped
            if pid:
                with contextlib.suppress(OSError):
                    _note(folder, package["show_id"], None, title, breaks | {pid: name})
            raise
        found[bid] = pid
        if pid:
            breaks[pid] = name
        try:
            _note(folder, package["show_id"], None, title, breaks)
        except OSError as e:
            with contextlib.suppress(MusicError):
                app.delete_tracks(list(breaks))
            raise MusicError(f"Couldn't write in {folder}: {e.strerror or e}") from None
    if lost := sorted(bid for bid, pid in found.items() if not pid):
        raise MusicError(f"The Music app didn't add breaks {lost} from {folder} to its library.")
    uploaded = _wait_for_icloud(app, list(breaks), settle, sleep) if settle else True
    wanted = [found[i["id"]] if i["type"] == "break" else str(i["track_id"]) for i in package["items"]]
    # Made empty and noted before it's filled: a playlist an error cuts short is still found.
    key, made_title = app.make_playlist(title)
    with contextlib.suppress(OSError):  # without its id the playlist is found by name
        uploading = None if uploaded else time.time()
        _note(folder, package["show_id"], key, made_title, breaks, uploading=uploading)
    missing = app.fill_playlist(key, wanted)
    if lost := sorted(set(breaks) & set(missing)):
        raise MusicError(f"The Music app lost {len(lost)} of the show's breaks before the playlist was made.")
    return breaks, wanted, key, made_title, missing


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
    with contextlib.suppress(Exception):
        _tidy(app, dest_root, folder)
    if (folder / NOTE).is_file():
        # An earlier try at this show: take out what it made (its playlist, its breaks) so a retry never
        # leaves a second playlist, or breaks no note names.
        _take_out(app, find_show(app, dest_root, package["show_id"], folder=folder, any_playlist=True))
        (folder / NOTE).unlink(missing_ok=True)
    names = copy_breaks(show_dir, package, folder)
    for name in names.values():
        mark_break(folder / name)
    try:
        breaks, wanted, key, made_title, missing = _put_in(app, package, folder, names, title, settle, sleep)
    except BaseException:
        # Failed shows aren't tried again: take out what this try put in the Music app (it would sync to
        # the listener's devices with nothing to remove it). Music not answering, it stays, marked and noted,
        # for the next delivery to tidy up. With no note (it's not known which breaks went in), the folder
        # stays too: its breaks are marked, so they're never taken for songs.
        if (folder / NOTE).is_file():
            try:
                _take_out(
                    app, find_show(app, dest_root, package["show_id"], folder=folder, any_playlist=True)
                )
                shutil.rmtree(folder)
            except Exception:
                with contextlib.suppress(OSError):
                    note = _read_note(folder)
                    _note(
                        folder,
                        package["show_id"],
                        note.get("playlist_key"),
                        str(note.get("title") or title),
                        note.get("breaks") if isinstance(note.get("breaks"), dict) else {},
                        failed=True,
                    )
        raise
    expected = [pid for pid in wanted if pid not in set(missing)]
    have = expected
    # The playlist is made: failing now would make a second one on the retry. What goes wrong checking it is
    # logged, and the show is delivered as it is.
    try:
        for n in range(FILLS + 1):
            if settle:
                sleep(settle)
            got = app.playlist(key)
            if got is None:
                log.warning(
                    "The playlist %r went from the Music app while Radio Booth checked it.", made_title
                )
                break
            have = [t["id"] for t in got[1]]
            if have == expected:
                break
            if n < FILLS:
                app.fill_playlist(key, expected)
    except MusicError as e:
        log.warning("Couldn't check the playlist %r in the Music app: %s", made_title, e)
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


def _playing(
    app: MusicApp, title: str, breaks: dict, *, partial: bool = False
) -> tuple[str | None, list[dict] | None]:
    """The playlist called `title` that plays all of these breaks: for a show whose note never got its
    playlist's id. `partial`: or one that plays only some of them (a try cut short; never an empty one,
    which could be the listener's own)."""
    for key in app.find_playlists(title):
        got = app.playlist(key)
        if got is None:
            continue
        played = {t["id"] for t in got[1]}
        if breaks and (set(breaks) <= played or (partial and set(breaks) & played)):
            return key, got[1]
    return None, None


def find_show(
    app: MusicApp,
    dest_root: Path,
    show_id: str,
    hint: str = "",
    folder: Path | None = None,
    *,
    any_playlist: bool = False,
) -> MusicShow:
    """A delivered show: its breaks folder and its playlist (from the note beside the breaks). The playlist
    is None when it's been deleted in the Music app, or no longer plays the show's breaks. `any_playlist`:
    the note's playlist whatever it plays (a delivery cut short, taken out before trying again)."""
    folder = folder or show_folder(dest_root, show_id, hint)
    if folder is None:
        raise MusicError("That show's breaks aren't in Radio Booth's breaks folder any more.")
    note = _read_note(folder)
    breaks = note.get("breaks") if isinstance(note.get("breaks"), dict) else {}
    key, items = note.get("playlist_key"), None
    if key:
        # The one Radio Booth made (its id is the Music app's own): the show's, whatever's been done to it.
        got = app.playlist(str(key))
        key, items = (key, got[1]) if got else (None, None)
    elif note.get("title"):
        # Never noted: the playlist called this that plays all of the show's breaks, never one of the
        # listener's own. Taking out a try cut short, also one it left empty or part filled.
        key, items = _playing(app, str(note["title"]), breaks, partial=any_playlist)
    title = note.get("title") or hint or folder.name
    return MusicShow(show_id, title, folder, str(key) if key else None, items or [], dict(breaks))


def _tidy(app: MusicApp, dest_root: Path, skip: Path) -> None:
    """Take out what failed tries left in the Music app when it didn't answer then (their notes say so)."""
    for f in dest_root.iterdir():
        if f == skip or not SHOW_FOLDER.match(f.name):
            continue
        note = _read_note(f)
        if not note.get("failed"):
            continue
        with contextlib.suppress(Exception):
            show = find_show(app, dest_root, str(note.get("show_id") or ""), folder=f, any_playlist=True)
            _take_out(app, show)
            shutil.rmtree(f)


def unstick(app: MusicApp, dest_root: Path, *, sleep=time.sleep, now=time.time) -> list[str]:
    """Get playlists made before their breaks had uploaded going, now that they have: the titles of those.

    Such a playlist can stay off the listener's other devices for good, until something in it is edited (a
    tester's Mac: adding a song had it there at once). So its first track is added at the end, and taken out
    again a little later: gentler than making the playlist again, which could stop it playing. What was added
    is noted first, so closing Radio Booth in between never leaves it there. Never opens the Music app."""
    waiting = []
    try:
        folders = list(dest_root.iterdir())
    except OSError:
        return []
    for f in folders:
        if SHOW_FOLDER.match(f.name):
            note = _read_note(f)
            if isinstance(note.get("uploading"), int | float):
                waiting.append((f, note))
    if not waiting or not app.running():
        return []
    done = []
    for folder, note in waiting:
        try:
            if now() - note["uploading"] < UNSTICK_S:
                if app.uploading([str(b) for b in note.get("breaks") or {}]):
                    continue
                if _nudge(app, folder, note, sleep):
                    done.append(str(note.get("title") or folder.name))
        except MusicNotFound:
            pass  # the listener deleted the playlist: nothing to get going
        for k in ("uploading", "nudge"):
            note.pop(k, None)
        with contextlib.suppress(OSError):  # removed meanwhile
            _save_note(folder, note)
    return done


def _nudge(app: MusicApp, folder: Path, note: dict, sleep) -> bool:
    """Add a show's first track at the end of its playlist and take it out again. False: nothing to add."""
    key = str(note.get("playlist_key") or "")
    nudge = note.get("nudge")
    if not nudge:  # else one cut short: only its track to take out
        got = app.playlist(key) if key else None
        if not got or not got[1]:
            return False
        nudge = note["nudge"] = {"track": str(got[1][0]["id"]), "length": len(got[1])}
        try:
            _save_note(folder, note)
        except OSError:
            return False  # removed meanwhile, or can't be noted
        app.add_last(key, nudge["track"])
        sleep(SETTLE_S)
    app.drop_last(key, nudge["track"], nudge["length"])
    return True


def refresh(app: MusicApp, library: str | None = None) -> None:
    """Nothing to do: the Music app has no folder to scan (and shows in Apple Music are never archived)."""


def ours(dest_root: Path) -> set[str]:
    """The persistent IDs of Radio Booth's own tracks in the library: every show's breaks (from the notes
    beside them). The catalog leaves them out."""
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
    _take_out(app, show)
    shutil.rmtree(show.folder)


def _media_copies(app: MusicApp, show: MusicShow) -> list[Path]:
    """The copies the Music app made of a show's breaks in its own media folder ("Copy files to Music Media
    folder when adding to Library"): files the library has for the show's breaks, outside Radio Booth's
    folder, the same size as Radio Booth's own copy beside the note."""
    try:
        where = app.locations(list(show.breaks))
    except MusicError:
        return []
    out = []
    for pid, path in where.items():
        copy, ours = Path(path), show.folder / show.breaks[pid]
        try:
            if copy.resolve().is_relative_to(show.folder.resolve()):
                continue  # Radio Booth's own: the folder goes as a whole
            if copy.is_file() and ours.is_file() and copy.stat().st_size == ours.stat().st_size:
                out.append(copy)
        except OSError:
            continue
    return out


def _take_out(app: MusicApp, show: MusicShow) -> None:
    """Take a show out of the Music app: its playlist, its breaks, and any copies of the breaks the Music app
    made in its media folder (with the album and artist folders that leaves empty)."""
    copies = _media_copies(app, show)
    if show.playlist_key:
        app.delete_playlist(show.playlist_key)  # gone already: its breaks still go
    with contextlib.suppress(MusicNotFound):
        app.delete_tracks(list(show.breaks))
    for copy in copies:
        with contextlib.suppress(OSError):
            copy.unlink()
            for empty in (copy.parent, copy.parent.parent):
                empty.rmdir()  # only when nothing else is in it

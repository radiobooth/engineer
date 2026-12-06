"""Deliver a finished show to Navidrome (or another Subsonic-API music server).

As for Plex (targets/plex.py): the show's break files are copied into a folder the server reads (normally a
library of their own, "Radio Booth", so breaks never mix into the listener's music), the server is asked to
scan, and once it lists the breaks, a playlist of the listener's songs and the breaks in running order is
made, owned by the user Radio Booth signs in as.

Subsonic servers don't say where a song's file is (Navidrome makes up a path unless told otherwise), so the
breaks are found by what's in them: each break's title tag ("Break 3") and its file's size, among the
songs of the album the breaks make (the show's title). A small note beside the breaks names the show, its
playlist and which songs on the server are its breaks, to find it again: to copy it whole into a folder, mix
it into one file, archive or remove it. Songs for a copy are fetched from the server to this computer;
nothing goes anywhere else.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from radiobooth.sources.subsonic import (
    NOT_FOUND,
    SubsonicAuthError,
    SubsonicClient,
    SubsonicError,
    SubsonicUnreachable,
    leading,
    listed,
    music_folders,
)
from radiobooth.targets import plex as plex_target
from radiobooth.targets.plex import (
    NOTE,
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

SCAN_TIMEOUT = 180  # seconds to wait for the server to pick up new breaks
NEWEST = 50  # newest albums looked through for a show's breaks


def _tags(path: Path) -> tuple[str, str]:
    """A break file's title and album tags, as the server will list them ("" when they can't be read)."""
    from mutagen import File, MutagenError

    try:
        audio = File(str(path), easy=True)
    except (OSError, MutagenError, ValueError):
        return "", ""
    if audio is None or audio.tags is None:
        return "", ""
    first = lambda k: str((audio.tags.get(k) or [""])[0])  # noqa: E731
    return first("title"), first("album")


def _date(path: Path, day: str) -> None:
    """Give a break the show's day as its release date, so the server files each show's breaks as an album
    of its own: Navidrome puts albums of one name and artist together unless their release dates differ, and
    two shows can have the same title. (ID3 2.4, which has a release date frame.)"""
    from mutagen import MutagenError
    from mutagen.id3 import ID3, TDRC, TDRL, ID3NoHeaderError

    if not day or path.suffix.lower() != ".mp3":
        return
    try:
        try:
            tags = ID3(str(path))
        except ID3NoHeaderError:
            return
        if tags.getall("TDRL"):
            return
        tags.add(TDRL(encoding=3, text=[day]))
        if not tags.getall("TDRC") and not tags.getall("TYER"):
            tags.add(TDRC(encoding=3, text=[day]))
        tags.save(str(path), v2_version=4)
    except (OSError, MutagenError, ValueError):
        pass  # only how the server groups its albums


@dataclass
class Break:
    bid: str  # its id in the package
    name: str  # its file name in the show's breaks folder
    size: int
    title: str
    album: str


def _wanted(folder: Path, names: dict[str, str]) -> list[Break]:
    out = []
    for bid, name in names.items():
        path = folder / name
        title, album = _tags(path)
        out.append(Break(bid, name, path.stat().st_size, title, album))
    return out


def _album_songs(client: SubsonicClient, album_id: str) -> list[dict]:
    try:
        album = client.get("getAlbum", {"id": album_id}).get("album") or {}
    except SubsonicError as e:
        if e.code == NOT_FOUND:
            return []
        raise
    return [s for s in listed(album.get("song")) if isinstance(s, dict)]


def _candidates(client: SubsonicClient, albums: set[str], folder_id: str | None) -> list[dict]:
    """Songs of the albums named like the show's breaks: from the newest albums, else by searching."""
    names = {a.casefold() for a in albums if a}
    newest = (
        client.get("getAlbumList2", {"type": "newest", "size": NEWEST, "musicFolderId": folder_id}).get(
            "albumList2"
        )
        or {}
    )
    ids = [
        str(a["id"])
        for a in listed(newest.get("album"))
        if isinstance(a, dict) and a.get("id") and str(a.get("name") or "").casefold() in names
    ]
    if not ids:  # filed with an older album of the same name and artist, say
        for name in albums:
            found = (
                client.get(
                    "search3",
                    {
                        "query": name,
                        "albumCount": 20,
                        "artistCount": 0,
                        "songCount": 0,
                        "musicFolderId": folder_id,
                    },
                ).get("searchResult3")
                or {}
            )
            ids += [
                str(a["id"])
                for a in listed(found.get("album"))
                if isinstance(a, dict) and a.get("id") and str(a.get("name") or "").casefold() in names
            ]
    songs, seen = [], set()
    for album_id in ids:
        if album_id not in seen:
            seen.add(album_id)
            songs += _album_songs(client, album_id)
    return songs


def find_breaks(
    client: SubsonicClient, folder: str, wanted: list[Break], folder_id: str | None = None
) -> dict[str, str]:
    """Break id -> the server's song id, for the breaks it lists so far. A break is the song with its title
    and its file's size, in an album named as it's tagged (or, on a server that tells, at its path)."""
    songs = _candidates(client, {b.album for b in wanted}, folder_id)
    found: dict[str, str] = {}
    taken: set[str] = set()
    for b in wanted:
        tail = f"/{folder}/{b.name}"
        at = [s for s in songs if str(s.get("path") or "").replace("\\", "/").endswith(tail)]
        same = at or [
            s for s in songs if s.get("size") == b.size and (not b.title or s.get("title") == b.title)
        ]
        same = [s for s in same if str(s.get("id")) not in taken]
        if len(same) == 1:
            found[b.bid] = str(same[0]["id"])
            taken.add(found[b.bid])
    return found


def folder_id(client: SubsonicClient, library: str | None) -> str | None:
    """The id of the music folder (library) named `library`, for a server with more than one; else None."""
    if not library:
        return None
    folders = music_folders(client)
    if len(folders) < 2:
        return None
    return next((f["id"] for f in folders if f["name"] == library), None)


def start_scan(client: SubsonicClient) -> bool:
    """Ask the server to look for new files. False when this user isn't allowed to (Navidrome lets only its
    admins): the server's own watching then picks the breaks up."""
    try:
        client.get("startScan")
    except (SubsonicAuthError, SubsonicUnreachable):
        raise
    except SubsonicError:  # NOT_ALLOWED, or a server without startScan
        return False
    return True


def deliver(
    client: SubsonicClient,
    show_dir: Path,
    library: str | None,
    dest_root: Path,
    *,
    wait=SCAN_TIMEOUT,
    sleep=time.sleep,
    prefix="",
    public=False,
) -> Delivery:
    """Copy the show's breaks into `dest_root` (a folder the server reads; `library`: its library's name,
    when the server has several), have the server scan, find the breaks and make the show's playlist.
    `prefix` goes before the playlist's title: whose show it is, when people share this Booth. `public`:
    make the playlist one every user of the server sees (another person's show, in the account Radio Booth
    signs in as), where the server allows it; a show is delivered either way."""
    package = load_package(show_dir)
    title = f"{prefix}{package['title']}"
    folder = folder_name(package)
    if not (dest_root / folder).resolve().is_relative_to(dest_root.resolve()):
        raise SubsonicError(f"Refusing to write outside {dest_root}.")
    day = str(package.get("created_at") or "")[:10]
    with tempfile.TemporaryDirectory(prefix="radiobooth-") as stage:  # dated before the server can see them
        names = copy_breaks(show_dir, package, Path(stage))
        for name in names.values():
            _date(Path(stage) / name, day)
        (dest_root / folder).mkdir(parents=True, exist_ok=True)
        for name in names.values():
            shutil.copyfile(Path(stage) / name, dest_root / folder / name)
    wanted = _wanted(dest_root / folder, names)
    where = folder_id(client, library)
    scanned = start_scan(client)

    deadline, found = time.monotonic() + wait, {}
    while True:
        found = find_breaks(client, folder, wanted, where)
        if len(found) == len(names) or time.monotonic() > deadline:
            break
        sleep(3)
    missing = sorted(set(names) - set(found))
    if missing:
        how = ""
        if not scanned:
            how = (
                " Radio Booth's user isn't allowed to start a scan there, so it waited for the server to"
                " notice the new files itself: sign in as an admin, or turn on the server's folder watching."
            )
        which = f"its {library!r} library" if library else "it"
        raise SubsonicError(
            f"{leading(client.name)} didn't pick up breaks {missing} within {wait} s. Check that {dest_root}"
            f" is a folder {which} reads.{how}"
        )

    ids = [found[i["id"]] if i["type"] == "break" else str(i["track_id"]) for i in package["items"]]
    breaks = {found[bid]: names[bid] for bid in names}
    # The note first: it's how the show is found again (to copy, archive or remove it), so a breaks folder
    # that can't take it fails the delivery before there's a playlist to leave behind.
    try:
        _note(dest_root / folder, package["show_id"], None, title, breaks)
    except OSError as e:
        raise SubsonicError(f"Couldn't write in {dest_root / folder}: {e.strerror or e}") from None
    reply = client.post("createPlaylist", {"name": title, "songId": ids})
    playlist = reply.get("playlist") if isinstance(reply.get("playlist"), dict) else None
    if playlist is None or not playlist.get("id"):  # older servers answer with nothing: look for it
        key, _ = _playing(client, title, breaks)
        playlist = {"id": key, "name": title} if key else None
    if playlist is None:
        raise SubsonicError(f"{leading(client.name)} made no playlist for {title!r}.")
    key = str(playlist["id"])
    if public:
        # The playlist is made: failing now would make a second one on the retry. If it can't be made
        # public it stays in the account Radio Booth signs in as, for them to find there.
        with contextlib.suppress(SubsonicError):
            client.get("updatePlaylist", {"playlistId": key, "public": "true"})
    with contextlib.suppress(OSError):  # without its id the playlist is found by name and breaks
        _note(dest_root / folder, package["show_id"], key, str(playlist.get("name") or title), breaks)
    return Delivery(
        playlist_key=key,
        title=str(playlist.get("name") or title),
        tracks=sum(1 for i in package["items"] if i["type"] == "track"),
        breaks=len(names),
        folder=dest_root / folder,
    )


def _note(folder: Path, show_id: str, playlist_id: str | None, title: str, breaks: dict[str, str]) -> None:
    """Note beside the breaks which show and playlist they are, and the server's ids for them."""
    note = {"show_id": show_id, "playlist_key": playlist_id, "title": title, "breaks": breaks}
    (folder / NOTE).write_text(json.dumps(note), encoding="utf-8")


def _playing(client: SubsonicClient, title: str, breaks: dict) -> tuple[str | None, list[dict] | None]:
    """The playlist named `title` that plays all of these breaks (ids no other show has), newest first:
    for a show whose note never got its playlist's id."""
    found = listed((client.get("getPlaylists").get("playlists") or {}).get("playlist"))
    named = [p for p in found if isinstance(p, dict) and p.get("name") == title and p.get("id")]
    for p in sorted(named, key=lambda p: str(p.get("created") or ""), reverse=True):
        items = _entries(client, str(p["id"]))
        if items is not None and set(breaks) <= {str(s.get("id")) for s in items}:
            return str(p["id"]), items
    return None, None


@dataclass
class SubsonicShow:
    show_id: str
    title: str
    folder: Path  # its breaks, on this computer
    playlist_key: str | None  # the playlist's id on the server; None once it's been deleted there
    items: list[dict] = field(default_factory=list)  # the playlist's songs, as the server lists them
    breaks: dict[str, str] = field(default_factory=dict)  # the server's song id -> the break's file name


def _entries(client: SubsonicClient, playlist_id: str) -> list[dict] | None:
    """A playlist's songs, or None if the server has no such playlist (deleted). Any other error is raised:
    taken for a deleted playlist, it would leave the show's playlist behind when it's removed."""
    try:
        reply = client.get("getPlaylist", {"id": playlist_id}).get("playlist") or {}
    except SubsonicError as e:
        if e.code == NOT_FOUND:  # never HTTP 404: that's a wrong address, not a deleted playlist
            return None
        raise
    return [s for s in listed(reply.get("entry")) if isinstance(s, dict)]


def find_show(
    client: SubsonicClient, dest_root: Path, show_id: str, hint: str = "", folder: Path | None = None
) -> SubsonicShow:
    """A delivered show: its breaks folder and its playlist (from the note beside the breaks). The playlist
    is None when it's been deleted on the server, or no longer plays the show's breaks."""
    folder = folder or show_folder(dest_root, show_id, hint)
    if folder is None:
        raise SubsonicError("That show's breaks aren't in Radio Booth's breaks folder any more.")
    note = _read_note(folder)
    breaks = note.get("breaks") if isinstance(note.get("breaks"), dict) else {}
    key = note.get("playlist_key")
    if key:
        items = _entries(client, str(key))
    elif breaks and note.get("title"):
        key, items = _playing(client, str(note["title"]), breaks)
    else:
        items = None
    played = {str(s.get("id")) for s in items or []}
    if items is None or not breaks or not set(breaks) <= played:
        # Deleted, or no longer the show (its breaks taken out): never looked for elsewhere, so a playlist of
        # the listener's own is never taken for it, and deleted on Remove.
        key, items = None, None
    title = note.get("title") or hint or folder.name
    return SubsonicShow(show_id, title, folder, str(key) if key else None, items or [], dict(breaks))


def songs(show: SubsonicShow) -> list[Song]:
    out = []
    for m in show.items:
        sid = str(m.get("id") or "")
        name = show.breaks.get(sid)
        suffix = str(m.get("suffix") or "").strip(".")
        ext = Path(name).suffix if name else (f".{suffix}" if suffix else ".mp3")
        artist = str(m.get("displayArtist") or m.get("artist") or "")
        title = str(m.get("title") or name or sid)
        album = None
        if m.get("albumId"):
            album = f"{m['albumId']}|{m.get('discNumber') or 1}"
        out.append(
            Song(
                label=f"{artist} - {title}" if artist and not name else title,
                seconds=round(m.get("duration") or 0),
                kind="break" if name else "song",
                ext=ext,
                local=show.folder / name if name else None,
                part_key=None if name else sid,
                album=None if name else album,
                track=m.get("track") if not name else None,
                artist=artist,
            )
        )
    return out


def _playlist_show(client, dest_root: Path, show_id: str, hint: str) -> tuple[SubsonicShow, list[Song]]:
    show = find_show(client, dest_root, show_id, hint)
    if show.playlist_key is None:
        raise SubsonicError(f"That show's playlist isn't in {client.name} any more.")
    return show, songs(show)


def copy_out(client, dest_root: Path, copies: Path, show_id: str, hint: str = "", progress=None):
    """Copy a show whole into `copies/<title>/`: songs fetched from the server, breaks from their folder."""
    from radiobooth.targets import playlist

    show, items = _playlist_show(client, dest_root, show_id, hint)
    entries = [
        (f"{s.seconds or -1},{s.label}", s.ext, lambda dest, s=s: _fetch(client, s, dest)) for s in items
    ]
    return playlist.write_copy(copies, show.title, show_id, entries, progress)


def one_file(client, dest_root: Path, copies: Path, show_id: str, hint: str = "", progress=None):
    """Mix a show into `copies/<title>.mp3` (see targets/plex.py's one_file)."""
    show, _items = _playlist_show(client, dest_root, show_id, hint)
    return mix(client, show, copies, progress)


def mix(client, show: SubsonicShow, copies: Path, progress=None):
    return plex_target.mix(client, show, copies, progress, items=songs(show))


def refresh(client: SubsonicClient, library: str | None = None) -> None:
    """Have the server look for changed files (after breaks or an archived show changed in its folder)."""
    start_scan(client)


def remove(client, dest_root: Path, library: str | None, show_id: str, hint: str = "") -> bool:
    """Delete a show from the server: its playlist and its breaks (never the listener's music). False when
    its breaks folder isn't here."""
    folder = show_folder(dest_root, show_id, hint)
    if folder is None:
        return False
    remove_found(client, dest_root, library, find_show(client, dest_root, show_id, hint, folder))
    return True


def remove_found(client, dest_root: Path, library: str | None, show: SubsonicShow) -> None:
    """Delete a show `find_show` found: its playlist, then its breaks."""
    if not show.folder.resolve().is_relative_to(dest_root.resolve()):
        raise SubsonicError(f"Refusing to delete outside {dest_root}.")
    if show.playlist_key:
        try:
            client.get("deletePlaylist", {"id": show.playlist_key})
        except SubsonicError as e:
            if e.code != NOT_FOUND:  # deleted on the server since: its breaks still go
                raise
    shutil.rmtree(show.folder)
    try:  # so the server drops the breaks
        refresh(client, library)
    except SubsonicAuthError:
        raise
    except SubsonicError:
        pass

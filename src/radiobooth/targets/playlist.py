"""Deliver a finished show as a playlist file, for music kept in a plain folder.

Each show becomes one .m3u8 playlist in the shows folder, beside a breaks/ folder holding its breaks.
The playlist lists the user's own files where they are (nothing is copied or moved) and the breaks between
them, so any player that opens playlists plays the show: foobar2000, MusicBee, VLC, Winamp, Music on a Mac.
Paths are written relative to the playlist, with forward slashes, whenever the music is on the same drive or
share as the shows folder, so the same playlist plays on any computer that reaches that share.

A playlist names its show on a comment line, so delivering the same show again rewrites its own playlist,
and Booth's page can list and remove shows without keeping a list of its own.

A show can also be copied whole into a folder of its own (`copy_out`): its songs and breaks as numbered files
plus a playlist, to put on a phone, a USB stick or a car's drive, where it plays in order even without the
playlist. Or it can be made into one MP3 (`one_file`), mixed like a radio show with a chapter per song and
break, in the same Copies folder.
"""

from __future__ import annotations

import errno
import os
import re
import shutil
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from radiobooth import config
from radiobooth.targets.plex import folder_name, load_package

MARK = "#BOOTH-SHOW:"  # show id, on its own line in each playlist Booth writes
BREAKS = "breaks"
COPIES = "Copies"  # in the shows folder: shows copied whole, to take along


class Mixing:
    """One copy or one-file mix at a time, whether Booth's page asked for it, a phone did, or a `booth shows`
    command run alongside (they share Copies/, and removing a show must wait for them): a lock in this
    process, and a lock file next to the config for other processes. Used like threading.Lock."""

    def __init__(self, name: str = "mixing.lock", pause: float = 0.5):
        self._here = threading.Lock()
        self._name, self._pause = name, pause
        self._file = None

    def acquire(self, blocking: bool = True) -> bool:
        if not self._here.acquire(blocking):
            return False
        while True:
            try:
                f = config.lock_file(config.path().parent / self._name)
            except OSError:  # no lock file to be had (a read-only config folder): this process's lock only
                return True
            if f is not None:
                self._file = f
                return True
            if not blocking:
                self._here.release()
                return False
            time.sleep(self._pause)

    def release(self) -> None:
        f, self._file = self._file, None
        config.unlock_close(f)
        self._here.release()

    def locked(self) -> bool:
        return self._here.locked()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *exc) -> None:
        self.release()


MIXING = Mixing()
FILE_MARK = "BOOTH-SHOW"  # the ID3 TXXX tag a one-file show keeps its show id in
# The ID3 TXXX tag a one-file show keeps the number of its files that couldn't be read (or were cut short) in,
# 0 for the whole show. One with more, or without it (made by an earlier version), is never archived as it.
MISSING_MARK = "BOOTH-MISSING"
ARCHIVE = "Archive"  # where archived shows go (see archive.py): Remove deletes a show's file there too
# Names Windows keeps for devices, with or without an extension.
_RESERVED = {"con", "prn", "aux", "nul", *(f"{d}{i}" for d in ("com", "lpt") for i in range(1, 10))}


class PlaylistError(Exception):
    """The show couldn't be written as a playlist."""


@dataclass
class Delivery:
    title: str
    playlist: Path
    tracks: int
    breaks: int
    missing: int  # tracks no longer in the music folder, left out of the playlist
    folder: Path  # the show's breaks


def file_name(title: str) -> str:
    """A playlist file name every system accepts, close to the title."""
    name = unicodedata.normalize("NFC", title)
    name = re.sub(r"\s+", " ", name)
    name = re.sub(r"\s*:\s*", " - ", name)
    name = re.sub(r"[/\\|]", "-", name)
    name = re.sub(r'[<>"?*\x00-\x1f\x7f]', "", name)
    name = re.sub(r"\s+", " ", name).strip(" .")[:100].strip(" .")
    if not name or name.split(".")[0].lower() in _RESERVED:
        name = f"Radio Booth show {name}".strip()
    return name


def _header(playlist: Path) -> dict[str, str]:
    """The `#PLAYLIST:` title and Booth's show mark from the top of a playlist file, as far as it has them."""
    found = {}
    try:
        with playlist.open(encoding="utf-8", errors="replace") as f:
            for _, line in zip(range(5), f, strict=False):
                for key, start in (("show_id", MARK), ("title", "#PLAYLIST:")):
                    if line.startswith(start) and (value := line[len(start) :].strip()):
                        found[key] = value
    except OSError:
        pass
    return found


def show_of(playlist: Path) -> str | None:
    """The show id a playlist file names, or None for one Booth didn't write."""
    return _header(playlist).get("show_id")


def _line(text: str) -> str:
    """One line of playlist text: no line breaks, whatever a tag holds."""
    return re.sub(r"[\r\n]+", " ", text).strip()


def _ref(path: Path, root: Path) -> str:
    """How the playlist in `root` names a file: relative to it, with forward slashes, so it plays wherever the
    drive or share is reached; the full path when there's no way there from `root` (another Windows drive)."""
    try:
        rel = os.path.relpath(path, root)
    except ValueError:
        return str(path)
    rel = rel.replace(os.sep, "/")
    return f"./{rel}" if rel.startswith("#") else rel  # a line starting "#" would read as a comment


def _free(folder: Path, base: str, ext: str, mine: Callable[[Path], bool]) -> Path | None:
    """`folder/<base><ext>`, or `<base> (2)<ext>` and so on: the first that's free or already `mine`."""
    for n in range(1, 1000):
        candidate = folder / (f"{base}{ext}" if n == 1 else f"{base} ({n}){ext}")
        if not candidate.exists() or mine(candidate):
            return candidate
    return None


def _place(out_root: Path, title: str, show_id: str) -> Path:
    """The show's playlist file: its own from an earlier delivery, else a free name."""
    base = file_name(title)
    found = _free(out_root, base, ".m3u8", lambda p: show_of(p) == show_id)
    if found is None:
        raise PlaylistError(f"Too many playlists named {base!r} in {out_root}.")
    return found


def _music_file(music_root: Path, rel: str) -> Path | None:
    """The file a track's path inside the music folder names, if it's still there. Linked folders inside the
    music folder are fine (the scan follows them), so this checks the path itself, not where links lead."""
    parts = PurePosixPath(rel).parts
    if not parts or PurePosixPath(rel).is_absolute() or ".." in parts or ":" in parts[0]:
        return None
    path = music_root.joinpath(*parts)
    if path.is_file():
        return path
    # The index keeps names composed (NFC); a disk that doesn't fold names (Linux, most NAS) may hold some
    # of them decomposed, folder by folder, as they were copied from a Mac. Look each part up as it is there.
    here = music_root
    for part in parts:
        if not (here / part).exists():
            try:
                names = [n for n in os.listdir(here) if unicodedata.normalize("NFC", n) == part]
            except OSError:
                return None
            if not names:
                return None
            part = min(names)  # two spellings side by side: the scan used the first, so the same here
        here = here / part
    return here if here.is_file() else None


def deliver(
    show_dir: Path,
    out_root: Path,
    music_root: Path,
    lookup: Callable[[str], tuple[str, dict] | None],
    prefix: str = "",
) -> Delivery:
    """Write the show's playlist and copy its breaks into `out_root`. `lookup(track id)` gives the track's
    file inside `music_root` and its tags, or None when it's gone; `prefix` goes before the title (whose
    show it is, when people share this Booth)."""
    package = load_package(show_dir)
    show_id = str(package["show_id"])
    title = f"{prefix}{package['title']}"
    root = out_root.resolve()
    folder = root / BREAKS / folder_name(package)
    if not folder.resolve().is_relative_to(root):
        raise PlaylistError(f"Refusing to write outside {out_root}.")
    music_root = music_root.resolve()
    host = _line(package.get("dj", {}).get("name") or "") or "Radio Booth"

    lines = ["#EXTM3U", f"#PLAYLIST:{_line(title)}", f"{MARK}{_line(show_id)}"]
    tracks = breaks = missing = 0
    copies: list[tuple[Path, Path]] = []
    for item in package["items"]:
        if item["type"] == "break":
            breaks += 1
            src = show_dir / item["file"]
            copies.append((src, folder / src.name))
            secs = max(1, round(item["duration_ms"] / 1000))
            lines += [f"#EXTINF:{secs},{host} - Break {breaks}", _ref(folder / src.name, root)]
            continue
        found = lookup(item["track_id"])
        path = _music_file(music_root, found[0]) if found else None
        if path is None:
            missing += 1
            continue
        tracks += 1
        tags = found[1]
        ms = tags.get("duration_ms")
        secs = max(1, round(ms / 1000)) if isinstance(ms, int) and ms > 0 else -1
        name = " - ".join(_line(str(tags[k])) for k in ("artist", "title") if tags.get(k))
        lines += [f"#EXTINF:{secs},{name or path.stem}", _ref(path, root)]
    if not tracks:
        raise PlaylistError("None of this show's tracks are in the music folder any more.")

    folder.mkdir(parents=True, exist_ok=True)
    for src, dest in copies:
        shutil.copyfile(src, dest)
    playlist = _place(root, title, show_id)
    config.write_atomically(playlist, "\n".join(lines) + "\n")
    return Delivery(title, playlist, tracks, breaks, missing, folder)


@dataclass
class Show:
    show_id: str
    title: str
    playlist: Path
    made_at: float  # when the playlist was written (seconds since the epoch)


def shows(out_root: Path) -> list[Show]:
    """The shows Booth has delivered into this folder, newest first."""
    found = []
    try:
        entries = list(out_root.glob("*.m3u8"))
    except OSError:
        return []
    for p in entries:
        header = _header(p)
        if "show_id" not in header:
            continue
        try:
            made = p.stat().st_mtime
        except OSError:
            continue
        found.append(Show(header["show_id"], header.get("title") or p.stem, p, made))
    return sorted(found, key=lambda s: s.made_at, reverse=True)


def _entries(playlist: Path) -> list[tuple[str, Path]]:
    """What a playlist plays, in order: (its #EXTINF info, "seconds,name"; the file, read relative to the
    playlist)."""
    found, info = [], "-1,"
    for line in playlist.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("#EXTINF:"):
            info = line.removeprefix("#EXTINF:").strip()
        elif line.strip() and not line.startswith("#"):
            found.append((info, playlist.parent / line.strip()))
            info = "-1,"
    return found


@dataclass
class Copy:
    folder: Path
    files: int
    missing: int  # files the playlist names that weren't there to copy


def _show(root: Path, show_id: str) -> Show:
    """The show with this id in the shows folder `root`."""
    show = next((s for s in shows(root) if s.show_id == show_id), None)
    if show is None:
        raise PlaylistError("That show isn't in your shows folder any more.")
    return show


def copy_out(out_root: Path, show_id: str, progress: Callable[[int, int], None] | None = None) -> Copy:
    """Copy a show whole into `Copies/<title>/` in the shows folder: each song and break as a numbered file,
    in playing order, and a playlist of them. Copied again, it replaces its own earlier copy."""
    root = out_root.resolve()
    show = _show(root, show_id)
    listed = _entries(show.playlist)
    entries = [
        (_named(info, path.stem), path.suffix, lambda dest, src=path: shutil.copyfile(src, dest))
        for info, path in listed
        if path.is_file()
    ]
    if not entries:
        raise PlaylistError("None of this show's files are there to copy.")
    made = write_copy(root / COPIES, show.title, show_id, entries, progress)
    made.missing += len(listed) - len(entries)
    return made


def _named(info: str, name: str) -> str:
    """#EXTINF info ("seconds,name"), with `name` when it has none."""
    secs, _, said = info.partition(",")
    return info if said.strip() else f"{secs},{name}"


# Errors writing where a copy goes: every file after would fail too, so the copy stops rather than skip them.
FULL = {errno.ENOSPC, errno.EDQUOT, errno.EROFS}


# A file to put in a copy: its #EXTINF info ("seconds,name"), its extension, and how to write it to a path.
Entry = tuple[str, str, Callable[[Path], None]]


def write_copy(
    copies: Path,
    title: str,
    show_id: str,
    entries: list[Entry],
    progress: Callable[[int, int], None] | None = None,
) -> Copy:
    """Write a show's files into `copies/<title>/`, numbered in playing order, with a playlist of them
    marked with the show's id. Written again, it replaces its own earlier copy. A file that can't be
    written is left out and counted."""
    base = file_name(title)
    folder = _free(copies, base, "", lambda d: any(show_of(p) == show_id for p in d.glob("*.m3u8")))
    if folder is None:
        raise PlaylistError(f"Too many copies named {base!r} in {copies}.")
    partial = copies / f".{folder.name}.partial"
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    width = max(2, len(str(len(entries))))
    lines = ["#EXTM3U", f"#PLAYLIST:{_line(title)}", f"{MARK}{_line(show_id)}"]
    written = 0
    try:
        for n, (info, ext, fill) in enumerate(entries):
            if progress:
                progress(n, len(entries))
            label = info.partition(",")[2].strip() or f"Track {n + 1}"
            name = f"{written + 1:0{width}d} {file_name(label)}{ext.lower()}"
            try:
                fill(partial / name)
            except OSError as e:
                (partial / name).unlink(missing_ok=True)
                if e.errno in FULL:
                    raise
                continue
            written += 1
            lines += [f"#EXTINF:{_line(info)}", name]
        if not written:
            raise PlaylistError("None of this show's files could be copied.")
        (partial / f"{base}.m3u8").write_text("\n".join(lines) + "\n", encoding="utf-8")
        shutil.rmtree(folder, ignore_errors=True)  # this show's earlier copy
        partial.rename(folder)
    finally:
        shutil.rmtree(partial, ignore_errors=True)
    if progress:
        progress(len(entries), len(entries))
    return Copy(folder, written, len(entries) - written)


@dataclass
class OneFile:
    path: Path
    seconds: float
    missing: int  # files the playlist names that weren't there or couldn't be read, left out


def file_show(path: Path) -> str | None:
    """The show id a one-file show was tagged with, or None for any other MP3."""
    from mutagen import MutagenError
    from mutagen.id3 import ID3

    try:
        marks = ID3(str(path)).getall(f"TXXX:{FILE_MARK}")
    except (OSError, MutagenError, ValueError):  # not tagged, or tagged in a way mutagen doesn't read
        return None
    return str(marks[0].text[0]) if marks and marks[0].text else None


def made_file(copies: Path, show_id: str) -> Path | None:
    """The show's one file, if it's been made already (it's only ever in place once it's whole)."""
    try:
        found = [p for p in copies.glob("*.mp3") if not p.name.startswith(".")]
    except OSError:
        return None
    return next((p for p in sorted(found) if p.is_file() and file_show(p) == show_id), None)


def phone_copy(made: Path, into: Path) -> Path:
    """A one file made on Booth's page, copied into `into` to send to a phone, so the page can replace or
    remove its own while this one uploads (a link would keep Windows from deleting it meanwhile)."""
    into.mkdir(parents=True, exist_ok=True)
    out = into / made.name
    shutil.copyfile(made, out)
    return out


def one_file_path(copies: Path, title: str, show_id: str) -> Path:
    """Where a show's one file goes in `copies`: its own from an earlier time, else a free name after its
    title, so it never replaces another show's file."""
    base = file_name(title)
    out = _free(copies, base, ".mp3", lambda p: file_show(p) == show_id)
    if out is None:
        raise PlaylistError(f"Too many files named {base!r} in {copies}.")
    return out


def one_file(
    out_root: Path,
    show_id: str,
    progress: Callable[[int, int], None] | None = None,
    into: Path | None = None,
) -> OneFile:
    """Mix a show into one MP3, `Copies/<title>.mp3` in the shows folder (or in `into`), with a chapter per
    song and break. Made again, it replaces its own earlier file."""
    from radiobooth import render

    root = out_root.resolve()
    show = _show(root, show_id)
    items, tags = render.from_playlist(show.playlist)
    listed = len(items)
    items = [it for it in items if it.path.is_file()]
    if not items:
        raise PlaylistError("None of this show's files are there to make it from.")
    made = render_into(into or root / COPIES, show.title, show_id, items, tags, progress)
    made.missing += listed - len(items)
    return made


def render_into(
    copies: Path,
    title: str,
    show_id: str,
    items: list,
    tags: dict,
    progress: Callable[[int, int], None] | None = None,
) -> OneFile:
    """Mix `items` (render.Item) into `copies/<title>.mp3`, replacing this show's own earlier file."""
    from radiobooth import render

    copies.mkdir(parents=True, exist_ok=True)
    for stale in copies.glob(".*.mp3.partial"):  # left by a render Booth was closed during (one at a time)
        stale.unlink(missing_ok=True)
    out = one_file_path(copies, title, show_id)
    try:
        made = render.render(items, out, progress=progress, **tags)
    except render.RenderError as e:
        raise PlaylistError(str(e)) from None
    render.write_cue(
        made.path, title=tags["title"], artist=tags["artist"], show_id=show_id, chapters=made.chapters
    )
    return OneFile(made.path, made.seconds, len(made.skipped))


def missing_marked(path: Path) -> int | None:
    """How many of a one-file show's files couldn't be read or were cut short, as the render tagged it (0:
    none). None when it has no such tag: made before Radio Booth tagged it, or it can't be read."""
    from mutagen import MutagenError
    from mutagen.id3 import ID3

    try:
        marks = ID3(str(path)).getall(f"TXXX:{MISSING_MARK}")
        return int(str(marks[0].text[0])) if marks and marks[0].text else None
    except (OSError, MutagenError, ValueError):
        return None


def marked_missing(path: Path) -> bool:
    """Whether a one-file show was made without some of its files (or with one cut short)."""
    return bool(missing_marked(path))


def drop_copies(copies: Path, show_id: str) -> None:
    """Delete the show's copies in `Copies/` (found by the mark in their playlists) and its one file."""
    try:
        entries = [d for d in copies.iterdir() if not d.name.startswith(".")]
    except OSError:
        return
    for d in entries:
        if d.is_dir() and any(show_of(p) == show_id for p in d.glob("*.m3u8")):
            shutil.rmtree(d, ignore_errors=True)
        elif d.suffix.lower() == ".mp3" and d.is_file() and file_show(d) == show_id:
            d.unlink(missing_ok=True)
            d.with_suffix(".cue").unlink(missing_ok=True)


def remove(out_root: Path, show_id: str, copies: bool = True) -> bool:
    """Delete a show's playlist, its breaks and (`copies`) any copy of it, in Copies/ or Archive/ (never the
    user's music). False when there's no such show."""
    root = out_root.resolve()
    gone = False
    for s in shows(root):
        if s.show_id != show_id:
            continue
        for line in s.playlist.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("#"):
                continue
            breaks = (root / line).parent  # relative to the playlist; older playlists name full paths
            if breaks.parent == root / BREAKS and breaks.resolve().is_relative_to(root / BREAKS):
                shutil.rmtree(breaks, ignore_errors=True)
                break
        s.playlist.unlink(missing_ok=True)
        gone = True
    if gone and copies:
        drop_copies(root / COPIES, show_id)
        drop_copies(root / ARCHIVE, show_id)  # left by an archive that failed after its file was made
    return gone

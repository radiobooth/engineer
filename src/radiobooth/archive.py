"""Archive a show: move it out of the listener's playlists without losing it.

When the listener clicks Archive under a show on Radio Booth's page (or runs `booth shows archive`), the show
is mixed into one MP3, as Make one file does (a chapter for each song and break), and kept in an Archive
folder; then its playlist and breaks are removed, as Remove does. For Plex the Archive folder is inside the
folder the breaks library watches, so the archived show stays in that library, one file under the DJ's name;
for a music folder it's in the shows folder. Only ever when asked: nothing is archived by itself.

Everything stays on this computer and the listener's own music server: nothing is uploaded. The caller holds
MIXING, like a copy or a one-file mix, so a show is never archived while it's being copied, mixed, sent to a
phone or removed.
"""

from __future__ import annotations

import contextlib
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from radiobooth import config
from radiobooth.sources.plex import PlexClient
from radiobooth.targets import playlist as playlist_target
from radiobooth.targets import plex as plex_target

ARCHIVE = "Archive"  # the folder archived shows go into
KEPT = 1000  # show ids kept in the config's list of archived shows, newest last


class ArchiveError(Exception):
    """Something to tell the listener: the show wasn't archived, and stays as it was."""


@dataclass
class Old:
    """A delivered show to archive."""

    show_id: str
    title: str


def listed(settings: dict, key: str) -> set[str]:
    found = settings.get(key)
    return {i for i in found if isinstance(i, str)} if isinstance(found, list) else set()


def _archived(show_id: str) -> None:
    with contextlib.suppress(OSError), config.changing():  # only so the page can say so
        settings = config.load()
        ids = [i for i in (settings.get("archived_shows") or []) if isinstance(i, str) and i != show_id]
        settings["archived_shows"] = (ids + [show_id])[-KEPT:]
        config.save(settings)


def _place(made: Path | None, archive: Path, title: str, show_id: str) -> playlist_target.OneFile | None:
    """The show's one file made on Booth's page (Make one file), copied into the archive: no mixing again.
    The copy stays where it is, the listener's to keep or delete."""
    if made is None:
        return None
    archive.mkdir(parents=True, exist_ok=True)
    out = playlist_target.one_file_path(archive, title, show_id)
    partial = out.with_name(f".{out.name}.partial")
    try:
        shutil.copyfile(made, partial)
        partial.replace(out)
    except BaseException:  # never a half copy left in the archive (for Plex, in the breaks library)
        partial.unlink(missing_ok=True)
        raise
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


def _whole(made: Path, items: int) -> bool:
    """Whether a one file made earlier has every item of the show in it, a chapter each: one made while
    Plex didn't send a song is without it."""
    from mutagen import MutagenError
    from mutagen.id3 import ID3

    try:
        return len(ID3(str(made)).getall("CHAP")) == items
    except (OSError, MutagenError, ValueError):
        return False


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
    folder = plex_target.show_folder(dest_root, show.show_id, show.title)
    if folder is None or not folder.is_dir():
        raise ArchiveError("That show's breaks aren't in Radio Booth's breaks folder any more.")
    found = plex_target.find_show(client, dest_root, show.show_id, show.title, folder)
    if found.playlist_key is None:
        raise ArchiveError("That show's playlist isn't in Plex any more, so there's nothing to archive.")
    archive = dest_root / ARCHIVE
    earlier = playlist_target.made_file(copies, show.show_id)
    if earlier is not None and not _whole(earlier, len(found.items)):
        earlier = None  # made while a song was missing: mixed again, whole
    made = _place(earlier, archive, found.title, show.show_id)
    if made is None:
        made = plex_target.mix(client, found, archive, progress)
    if made.missing:  # a song Plex didn't send this time: never archive the show without it
        _drop(made)
        raise ArchiveError(
            f"{made.missing} of its songs and breaks couldn't be fetched from Plex or read, so it stays a"
            " playlist. Try again."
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


def where(settings: dict) -> Callable[..., playlist_target.OneFile] | None:
    """For this setup: how to archive a show (`archive(show, progress)`). None when it isn't set up to
    deliver shows."""
    from radiobooth import engine

    if engine.folder_mode(settings):
        found, missing = engine.folder_settings(settings)
        if missing:
            return None
        shows = Path(found["shows"]).expanduser()

        def archive_here(show: Old, progress=None) -> playlist_target.OneFile:
            return archive_folder(shows, show, progress)

        return archive_here
    found, missing = engine.delivery_settings(settings)
    if missing:
        return None
    client = PlexClient(found["url"], found["token"])
    dest, library, copies = Path(found["dest"]).expanduser(), found["library"], engine.copies_folder(settings)

    def archive(show: Old, progress=None) -> playlist_target.OneFile:
        return archive_plex(client, dest, library, copies, show, progress)

    return archive

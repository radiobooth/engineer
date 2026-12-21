"""Archive a show: move it out of the listener's playlists without losing it.

When the listener clicks Archive under a show on Radio Booth's page (or runs `booth shows archive`), the show
is mixed into one MP3, as Make one file does (a chapter for each song and break), and kept in an Archive
folder; then its playlist and breaks are removed, as Remove does. For Plex (or Navidrome...) the Archive
folder is inside the folder the breaks library watches, so the archived show stays in that library; for a
music folder it's in the shows folder. Only ever when asked: nothing is archived by itself.

An archived show is tagged as an album of its own, all on one shelf: album artist "Radio Booth" (every
archived show together, whoever its DJ), the show's title as the album, its DJ as the track's artist, the day
it was delivered here as its date (so the newest shows come first) and genre "Radio Booth Archive". Shows
archived before that were tagged as a track of a "Radio Booth shows" album under their DJ: `relabel` tags
them again, once, when Radio Booth starts.

Everything stays on this computer and the listener's own music server: nothing is uploaded. The caller holds
MIXING, like a copy or a one-file mix, so a show is never archived while it's being copied, mixed, sent to a
phone or removed.
"""

from __future__ import annotations

import contextlib
import re
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from radiobooth import config
from radiobooth.sources.plex import PlexError
from radiobooth.targets import playlist as playlist_target
from radiobooth.targets import plex as plex_target

ARCHIVE = playlist_target.ARCHIVE  # the folder archived shows go into
KEPT = 1000  # show ids kept in the config's list of archived shows, newest last
SHELF = "Radio Booth"  # every archived show's album artist, so they're all in one place
GENRE = "Radio Booth Archive"


class ArchiveError(Exception):
    """Something to tell the listener: the show wasn't archived, and stays as it was."""

    gone = False


class ArchiveGone(ArchiveError):
    """The show isn't on this computer any more (removed here, say): there's nothing to archive. Only once
    the folder it would be in was there to look in: one that can't be reached is a plain ArchiveError."""

    gone = True


@dataclass
class Old:
    """A delivered show to archive."""

    show_id: str
    title: str


def _reachable(folder: Path, what: str) -> None:
    """Before saying a show is gone: the folder it would be in can be listed now. Listings elsewhere treat a
    folder that can't be read as empty, and a share that dropped for a moment mustn't read as a show gone."""
    try:
        if not folder.is_dir():
            raise OSError
        next(folder.iterdir(), None)
    except OSError:
        raise ArchiveError(f"{what} can't be reached right now. Try again.") from None


def _playlists_readable(root: Path) -> None:
    """Before saying a folder show is gone: every playlist in the shows folder could be read now (listing the
    shows passes over one that can't be, which would make its show look gone)."""
    try:
        for playlist in root.glob("*.m3u8"):
            with playlist.open("rb") as f:
                f.read(1)
    except OSError:
        raise ArchiveError("Your shows folder can't be read right now. Try again.") from None


def _files_readable(folder: Path, what: str) -> None:
    """Before saying a server show is gone: its breaks folder, and each file in it (its note too), can be read
    now. Finding the show treats a note or folder it can't read as no show."""
    try:
        for path in folder.iterdir():
            if path.is_file():
                with path.open("rb") as f:
                    f.read(1)
    except OSError:
        raise ArchiveError(f"{what} can't be read right now. Try again.") from None


def listed(settings: dict, key: str) -> set[str]:
    found = settings.get(key)
    return {i for i in found if isinstance(i, str)} if isinstance(found, list) else set()


def _archived(show_id: str) -> None:
    # Only so the page can say so: the show is archived already, so a damaged config (ValueError) mustn't
    # report it as failed.
    with contextlib.suppress(OSError, ValueError), config.changing():
        settings = config.load()
        ids = [i for i in (settings.get("archived_shows") or []) if isinstance(i, str) and i != show_id]
        settings["archived_shows"] = (ids + [show_id])[-KEPT:]
        config.save(settings)


def aired(show_id: str, folder: Path | None = None) -> str | None:
    """The day (YYYY-MM-DD) the show was delivered here, as this computer's clock has it, from Radio Booth's
    play history; else the day its breaks folder (`folder`) is named for, the day it was made in UTC (which
    can be a day later than the evening it was made). None when neither says."""
    from radiobooth import history

    with contextlib.suppress(OSError, ValueError):
        if day := _local_day(history.delivered().get(show_id)):
            return day
    if folder is not None and (day := re.match(r"(\d{4}-\d{2}-\d{2})-", folder.name)):
        with contextlib.suppress(ValueError):
            return datetime.strptime(day[1], "%Y-%m-%d").date().isoformat()
    return None


def _local_day(at: str | None) -> str | None:
    """A time from the play history, as this computer's own day."""
    from radiobooth import history

    if not at:
        return None
    try:
        return history._utc(at).astimezone().date().isoformat()
    except ValueError:
        return None


def label(path: Path, day: str | None, name: str, title: str = "") -> None:
    """Tag a show's one file as an archived show (see above), keeping its chapters, cover and marks. `name`:
    the file's name in the archive; `title`: the show's (else as the file has it). Only on a file not in
    place yet (a copy): a tag write cut short never damages an archived show."""
    from mutagen.id3 import ID3, TALB, TCMP, TCON, TDOR, TDRC, TIT2, TPE2, TRCK

    tags = ID3(str(path))
    title = title or (str(tags["TIT2"]) if "TIT2" in tags else "") or Path(name).stem
    tags.setall("TIT2", [TIT2(encoding=3, text=title)])
    # Plex makes one album of every file with the same album and album artist: a show whose file had to be
    # named "<title> (2)" (another archived show is called the same) is an album called that too.
    base, stem = playlist_target.file_name(title), Path(name).stem
    tail = stem.removeprefix(base).strip() if stem.startswith(base) else ""
    tags.setall("TALB", [TALB(encoding=3, text=f"{title} {tail}".strip())])
    tags.setall("TPE2", [TPE2(encoding=3, text=SHELF)])
    tags.setall("TCON", [TCON(encoding=3, text=GENRE)])
    tags.setall("TCMP", [TCMP(encoding=3, text="0")])  # one DJ's show, never a various-artists album
    tags.setall("TRCK", [TRCK(encoding=3, text="1/1")])
    for old in ("TDRC", "TDOR", "TYER", "TDAT", "TIME", "TORY"):  # any earlier date
        tags.delall(old)
    if day:
        # The whole day, which ID3 2.4 keeps (2.3 keeps only the year): Plex sorts albums by it.
        tags.setall("TDRC", [TDRC(encoding=3, text=day)])
        tags.setall("TDOR", [TDOR(encoding=3, text=day)])
    tags.save(str(path), v2_version=4)


def _finished(path: Path, show_id: str, folder: Path | None = None) -> None:
    """An archive finished after it stopped: its file (made by an earlier version, maybe) tagged as an
    archived show if it isn't yet. Never what keeps the archive from finishing (a file Plex is scanning can't
    be replaced on Windows): Radio Booth tries again when it next starts. The caller holds MIXING."""
    copy = path.with_name(f".{path.name}.partial")  # never the name a relabel running meanwhile uses
    try:
        if labelled(path):
            return
        day = aired(show_id, folder) or _day_of(path)
        shutil.copyfile(path, copy)
        label(copy, day, path.name)
        copy.replace(path)
    except Exception:  # noqa: BLE001
        with contextlib.suppress(OSError, ValueError):
            config.update({"archive_labels": ""})
    finally:
        copy.unlink(missing_ok=True)


def _day_of(path: Path) -> str:
    """The day a file was last written (for an archived show, the day it was archived), as this computer's
    clock has it: the nearest day Radio Booth knows for a show its play history no longer has."""
    return datetime.fromtimestamp(path.stat().st_mtime).date().isoformat()


def _show_in(path: Path) -> str | None:
    """The show id a file in the archive is marked with; None for a file that isn't a show (no ID3 tag, or
    no mark). Raises when it can't be read (a share dropping), so it's tried again rather than passed over."""
    from mutagen.id3 import ID3, ID3NoHeaderError

    try:
        tags = ID3(str(path))
    except ID3NoHeaderError:
        return None
    marks = tags.getall(f"TXXX:{playlist_target.FILE_MARK}")
    return str(marks[0].text[0]) if marks and marks[0].text else None


def labelled(path: Path) -> bool:
    """Whether an archived show's file is tagged as `label` tags it."""
    from mutagen import MutagenError
    from mutagen.id3 import ID3

    try:
        tags = ID3(str(path))
    except (OSError, MutagenError, ValueError):
        return False
    return str(tags.get("TPE2", "")) == SHELF and str(tags.get("TCON", "")) == GENRE


def _place(
    made: Path | None, archive: Path, title: str, show_id: str, day: str | None
) -> playlist_target.OneFile | None:
    """The show's one file (made on Booth's page with Make one file, or mixed to archive it) copied into the
    archive and tagged as an archived show. A one file made on the page stays where it is, the listener's to
    keep or delete."""
    if made is None:
        return None
    archive.mkdir(parents=True, exist_ok=True)
    for stale in archive.glob(".*.mp3.partial"):  # left by an archive Radio Booth was closed during
        stale.unlink(missing_ok=True)
    out = playlist_target.one_file_path(archive, title, show_id)
    partial = out.with_name(f".{out.name}.partial")
    try:
        shutil.copyfile(made, partial)
        label(partial, day, out.name, title)
        partial.replace(out)
    except BaseException:  # never a half copy left in the archive (for Plex, in the breaks library)
        partial.unlink(missing_ok=True)
        raise
    cue = made.with_suffix(".cue")
    if cue.is_file():
        with contextlib.suppress(OSError):
            # The cue sheet names its MP3: the archived one, whose name can differ (another show's file
            # already called that in the archive).
            text = cue.read_bytes().replace(
                f'FILE "{made.name}" MP3'.encode(), f'FILE "{out.name}" MP3'.encode()
            )
            out.with_suffix(".cue").write_bytes(text)
    return playlist_target.OneFile(out, _seconds(out), 0)


def _remove(client, dest_root: Path, library: str | None, found, target=plex_target) -> None:
    """Delete an archived show's playlist and breaks, and note it archived. Once they're gone, the archive is
    done: a refresh Plex refused after that (a token it no longer takes, say) leaves the file for its next
    scan, never an archive said to have failed with nothing left to retry."""
    try:
        target.remove_found(client, dest_root, library, found)
    except PlexError:
        if found.folder.exists():
            raise
    _archived(found.show_id)


def _seconds(path: Path) -> float:
    from mutagen import MutagenError
    from mutagen.mp3 import MP3

    try:
        return float(MP3(str(path)).info.length)
    except (OSError, MutagenError, ValueError):  # only for what the page says
        return 0.0


def _whole(made: Path, titles: list[str]) -> bool:
    """Whether a one file made earlier is the show as it is now: every item in it, a chapter each, in order
    and named as the show's items are (`titles`), none of them cut short. One made while Plex didn't send a
    song, or a file couldn't be read, is without it; one made before a song in the playlist was swapped has
    the old song. One without the render's count of what it left out (made by an earlier version) can't say,
    so it's mixed again."""
    from mutagen import MutagenError
    from mutagen.id3 import ID3

    if playlist_target.missing_marked(made) != 0:
        return False
    try:
        tags = ID3(str(made))
    except (OSError, MutagenError, ValueError):
        return False
    chapters = sorted(tags.getall("CHAP"), key=lambda c: c.start_time)
    named = [str(c.sub_frames["TIT2"]) if "TIT2" in c.sub_frames else None for c in chapters]
    return named == list(titles)


def _titles(playlist: Path) -> list[str]:
    """A playlist file's items as a one file made from it names its chapters."""
    from radiobooth import render

    try:
        # Only those there to mix, as one_file mixes them: a song gone from the music folder is left out.
        return [it.title for it in render.from_playlist(playlist)[0] if it.path.is_file()]
    except (OSError, ValueError):
        return []


def archive_plex(
    client,
    dest_root: Path,
    library: str | None,
    copies: Path,
    show: Old,
    progress: Callable[[int, int], None] | None = None,
    target=plex_target,
) -> playlist_target.OneFile:
    """Archive a Plex show: one MP3 in `dest_root/Archive`, then its playlist and breaks removed. The caller
    holds MIXING. ArchiveError, and nothing removed, when the show can't be made whole. `target`: the module
    that delivers to this kind of server (targets/plex.py, or targets/subsonic.py with its client)."""
    name = plex_target.server_name(client)
    breaks_folder = "Radio Booth's breaks folder"
    _reachable(dest_root, breaks_folder)  # a share that dropped, say: never "gone" (see ArchiveGone)
    archive = dest_root / ARCHIVE
    folder = target.show_folder(dest_root, show.show_id, show.title)
    if folder is None or not folder.is_dir():
        done = playlist_target.made_file(archive, show.show_id)
        if done is not None and not playlist_target.marked_missing(done):
            # Archived already (its config note couldn't be saved, say): asked again, it's done.
            _archived(show.show_id)
            return playlist_target.OneFile(done, _seconds(done), 0)
        _reachable(dest_root, breaks_folder)  # still: it wasn't an empty listing of one that dropped
        raise ArchiveGone("That show's breaks aren't in Radio Booth's breaks folder any more.")
    found = target.find_show(client, dest_root, show.show_id, show.title, folder)
    if found.playlist_key is None:
        done = playlist_target.made_file(archive, show.show_id)
        if done is None or playlist_target.marked_missing(done):
            _reachable(dest_root, breaks_folder)
            _files_readable(folder, breaks_folder)
            raise ArchiveGone(
                f"That show's playlist isn't in {name} any more, so there's nothing to archive."
            )
        # An archive that stopped after its file was made and its playlist deleted (its breaks couldn't be
        # deleted, say): finish it.
        _finished(done, show.show_id, folder)
        _remove(client, dest_root, library, found, target)
        return playlist_target.OneFile(done, _seconds(done), 0)
    earlier = playlist_target.made_file(copies, show.show_id)
    if earlier is not None and not _whole(earlier, [s.label for s in target.songs(found)]):
        earlier = None  # made while a song was missing, or before the playlist changed: mixed again
    day = aired(show.show_id, folder) or date.today().isoformat()
    made = _place(earlier, archive, found.title, show.show_id, day)
    if made is None:
        # A DJ break is only ever in its show's breaks folder: one gone never comes back, so trying again
        # wouldn't help (a song Plex didn't send, below, might).
        breaks = [s for s in target.songs(found) if s.kind == "break"]
        if lost := sum(1 for s in breaks if s.local is None or not s.local.is_file()):
            raise ArchiveError(
                f"{lost} of its DJ breaks {'isn' if lost == 1 else 'aren'}'t in Radio Booth's breaks folder,"
                " so it stays a playlist."
            )
        # Mixed beside Copies, not in the archive: the songs it fetches would sit in the folder Plex watches
        # meanwhile, for any scan (another show delivered) to pick up. Only the finished file moves in.
        work = copies.parent / ".archiving"
        shutil.rmtree(work, ignore_errors=True)  # left by an archive Booth was closed during
        try:
            mixed = target.mix(client, found, work, progress)
            if mixed.missing:  # a song Plex didn't send this time: never archive the show without it
                raise ArchiveError(
                    f"{mixed.missing} of its songs and breaks couldn't be fetched from {name} or read, so it"
                    " stays a playlist. Try again."
                )
            made = _place(mixed.path, archive, found.title, show.show_id, day)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    _remove(client, dest_root, library, found, target)  # its refresh picks up the archived file
    return made


def archive_folder(
    shows_root: Path, show: Old, progress: Callable[[int, int], None] | None = None
) -> playlist_target.OneFile:
    """Archive a show delivered as a playlist file: one MP3 in `Archive/` in the shows folder, then its
    playlist and breaks removed. Songs gone from the music folder are left out, as the playlist already
    does without them. The caller holds MIXING."""
    root = shows_root.resolve()
    _reachable(
        root, "Your shows folder"
    )  # a drive or share that dropped, say: never "gone" (see ArchiveGone)
    archive = root / ARCHIVE
    here = next((s for s in playlist_target.shows(root) if s.show_id == show.show_id), None)
    if here is None and (done := playlist_target.made_file(archive, show.show_id)) is not None:
        if playlist_target.marked_missing(done):
            _reachable(root, "Your shows folder")
            _playlists_readable(root)
            raise ArchiveGone("That show isn't in your shows folder any more.")
        # An archive that stopped after its file was made and its playlist removed: finish it.
        _finished(done, show.show_id)
        _archived(show.show_id)
        return playlist_target.OneFile(done, _seconds(done), 0)
    if here is None:
        _reachable(root, "Your shows folder")  # still: it wasn't an empty listing of one that dropped
        _playlists_readable(root)
        raise ArchiveGone("That show isn't in your shows folder any more.")
    folder = None  # the show's breaks folder, named for the day it was made
    if here is not None:
        # A DJ break is only ever in its show: one gone is never left out, as a song gone from the music
        # folder is, since the show is deleted after.
        breaks = (root / playlist_target.BREAKS).resolve()
        ours = [p for _, p in playlist_target._entries(here.playlist) if p.parent.parent.resolve() == breaks]
        if lost := sum(1 for p in ours if not p.is_file()):
            raise ArchiveError(
                f"{lost} of its DJ breaks {'isn' if lost == 1 else 'aren'}'t in your shows folder, so it"
                " stays a playlist."
            )
        folder = ours[0].parent if ours else None
    title = here.title if here else show.title
    made_here = playlist_target.made_file(root / playlist_target.COPIES, show.show_id)
    if made_here is not None and (here is None or not _whole(made_here, _titles(here.playlist))):
        made_here = None  # made while a file couldn't be read, or its show is gone: mixed again (or refused)
    day = aired(show.show_id, folder) or date.today().isoformat()
    made = _place(made_here, archive, title, show.show_id, day)
    if made is None:
        # Mixed beside the archive, then tagged and moved in, as a one file made on the page is.
        work = root / ".archiving"
        shutil.rmtree(work, ignore_errors=True)  # left by an archive Booth was closed during
        try:
            try:
                mixed = playlist_target.one_file(root, show.show_id, progress, into=work)
            except playlist_target.PlaylistError as e:
                raise ArchiveError(str(e)) from None
            if skipped := playlist_target.missing_marked(mixed.path):
                # A file that couldn't be read this time (a share dropping, say): never archived without it.
                raise ArchiveError(
                    f"{skipped} of its songs and breaks couldn't be read, so it stays a playlist. Try again."
                )
            made = _place(mixed.path, archive, title, show.show_id, day)
            made.missing = mixed.missing
        finally:
            shutil.rmtree(work, ignore_errors=True)
    playlist_target.remove(root, show.show_id, copies=False)
    _archived(show.show_id)
    return made


_relabelling = threading.Lock()  # one relabel at a time in this process
RELABEL = ".relabel"  # the end of a relabelled copy's name while it's being made


def _archive_of(settings: dict):
    """This setup's archive folder, and for a music server (Plex, Navidrome...) the server (engine.Server).
    (None, None) when it isn't set up to deliver shows."""
    from radiobooth import engine

    if engine.folder_mode(settings):
        found, missing = engine.folder_settings(settings)
        return (None if missing else Path(found["shows"]).expanduser() / ARCHIVE), None
    server = engine.music_server(settings)
    if server is None:
        return None, None
    return server.dest / ARCHIVE, server


def relabel(settings: dict, log: Callable[[str], None]) -> int:
    """Tag the shows archived before archived shows were all put on one shelf (see above) as `label` tags
    them, then have Plex read them again: once for each archive folder, after which the config notes it
    (`archive_labels`). How many were tagged.

    Each file is copied and tagged beside it, then takes its place, so one cut short never damages an
    archived show. MIXING is held only while it takes its place (if it's still the same file), never while
    a show is copied: the page's buttons and a phone aren't kept waiting meanwhile."""
    if not _relabelling.acquire(blocking=False):
        return 0
    try:
        return _relabel(settings, log)
    finally:
        _relabelling.release()


def _relabel(settings: dict, log: Callable[[str], None]) -> int:
    from radiobooth import history

    archive, plex = _archive_of(settings)
    if archive is None or settings.get("archive_labels") == str(archive) or not archive.is_dir():
        return 0  # nothing archived here (yet): every show archived from now on is tagged as it's archived
    try:
        for stale in archive.glob(f".*{RELABEL}"):  # left by a relabel cut short (Radio Booth closed)
            stale.unlink(missing_ok=True)
        files = sorted(p for p in archive.glob("*.mp3") if not p.name.startswith(".") and p.is_file())
    except OSError:
        return 0
    try:
        begun = config.load().get("archive_labels")  # an archive finished meanwhile may ask to look again
    except (OSError, ValueError):
        begun = None
    try:
        delivered = history.delivered()  # read once, not for each show
    except (OSError, ValueError):
        delivered = {}
    done = failed = 0
    for path in files:
        try:
            show_id = _show_in(path)
            if show_id is None or labelled(path):
                continue  # not a show, or tagged already
            before = path.stat()
            # The day it was delivered here; else (its history gone) the day it was archived.
            day = _local_day(delivered.get(show_id)) or _day_of(path)
            copy = path.with_name(f".{path.name}{RELABEL}")
            try:
                shutil.copyfile(path, copy)
                label(copy, day, path.name)
                with playlist_target.MIXING:
                    try:
                        now = path.stat()
                    except FileNotFoundError:
                        continue  # removed meanwhile
                    if (now.st_size, now.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                        continue  # archived again meanwhile (tagged then): left as it is now
                    copy.replace(path)
            finally:
                copy.unlink(missing_ok=True)
            done += 1
        except FileNotFoundError:
            continue  # removed meanwhile
        except Exception as e:  # noqa: BLE001 - this one stays as it was, and is tried again next start
            failed += 1
            log(f"Couldn't tag the archived show {path.name!r} for the Radio Booth shelf ({e}).")
    if done:
        log(
            f"Tagged {done} archived {'show' if done == 1 else 'shows'} to sit together under Radio Booth,"
            " newest first."
        )
    if done and plex is not None:
        try:  # so the server reads the new tags
            plex.target.refresh(plex.client, plex.library)
        except Exception as e:  # noqa: BLE001 - a timeout too: only a nicety
            log(
                f"{plex.name} didn't scan the archived shows again ({e}): they move to the shelf at its next"
                " scan."
            )
    if not failed:
        with contextlib.suppress(OSError, ValueError), config.changing():
            now = config.load()
            if now.get("archive_labels") == begun:
                now["archive_labels"] = str(archive)
                config.save(now)
    return done


_started: set[str] = set()  # archive folders a relabel has been started for in this process
_threads: list[threading.Thread] = []


def relabel_soon(settings: dict, log: Callable[[str], None]) -> None:
    """`relabel` in the background, when it may have something to do: once for each archive folder while
    Radio Booth runs (a file that couldn't be tagged is tried again when it next starts, not at every
    reconnect)."""
    archive, _ = _archive_of(settings)
    if archive is None or settings.get("archive_labels") == str(archive) or str(archive) in _started:
        return
    _started.add(str(archive))
    thread = threading.Thread(target=relabel, args=(settings, log), name="booth-relabel", daemon=True)
    _threads.append(thread)
    thread.start()


def relabel_wait() -> None:
    """Wait for a relabel started here to finish (before a single check-in, `booth run --once`, exits)."""
    for thread in list(_threads):
        thread.join()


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
    server = engine.music_server(settings)
    if server is None or engine.playlist_only(settings):
        return None
    copies = engine.copies_folder(settings)

    def archive(show: Old, progress=None) -> playlist_target.OneFile:
        return archive_plex(
            server.client, server.dest, server.library, copies, show, progress, target=server.target
        )

    return archive

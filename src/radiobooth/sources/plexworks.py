"""Classical work tags for a Plex library, read from the songs' own files.

Plex doesn't keep a file's work and movement tags (WORK, MOVEMENTNAME, MOVEMENT, MOVEMENTTOTAL, as
MusicBrainz Picard and iTunes write them), and without them Booth DJ can only guess a work's movements from
their titles. So for albums that look classical, Radio Booth reads those tags from the files themselves:
straight from disk when this computer sees the file where Plex says it is (Radio Booth on the Plex
computer), else through Plex, a few blocks of each file (where its tags are; never the whole audio).

Only the four catalog fields come out of here; files and their paths never leave this computer. What's read
is kept in work-tags.json beside the settings, so each file is read once, and again only when Plex says it
changed. Reading goes on in the background, so a show's catalog never waits for it: what's been read by then
is in it, and the rest is in later shows' catalogs. Work tags are a bonus: nothing here ever stops a catalog.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath, PureWindowsPath

from radiobooth import config
from radiobooth.sources import tags as tagreader
from radiobooth.sources.plex import PlexAuthError, PlexError

FIELDS = ("work", "movement", "movement_number", "movement_count")
READ_S = 0.0  # seconds of reading a show's catalog waits for: none, it's all read in the background
REQUEST_S = 20.0  # the longest one request through Plex may take
TRIES = 3  # rounds in which Plex refuses one file (gone, say) before it's left alone for a while...
RETRY = timedelta(days=7)  # ... this long, in case it was on a drive that's back
SAVE_S = 30.0  # seconds of reading between saves, so a stop (an update, say) loses little
GIVE_UP = 5  # failures in a row (Plex not answering, or cut off) that end a round of reading
BLOCK = 64 * 1024
MAX_BYTES = 32 << 20  # read from one file at most: past this, it isn't tags (FLAC art is skipped)
FORGET = timedelta(days=90)  # a track not in any catalog this long is gone from the library

# What makes an album worth reading: a classical genre, or a title that names a work or a movement. Plex's
# genres are the album's (from the tags or Plex's own matching), so one classical album in a rock
# library is read, and the rock isn't, nor are "Chamber Pop", "Symphonic Metal" or "Rock Opera".
CLASSICAL = re.compile(
    r"classical|classique|cl[aá]sica|classica|klassi[ks]|baroque|barock|opera|orchest|symphon|concerto"
    r"|chamber music|choral|cantata|oratorio|early music|renaissance|medieval|art song|lieder",
    re.IGNORECASE,
)
NOT_CLASSICAL = re.compile(
    r"pop|rock|metal|punk|indie|jazz|hip.?hop|rap\b|electr|soul|folk|hardcore|metalcore|deathcore",
    re.IGNORECASE,
)
# A catalogue number, a kind of work with a number or key ("Symphony No. 5", "Suite in D"), or a movement
# numbered in roman numerals or as "Mvt. 2": a "Suite" or "Movement" alone in a song's title isn't one.
WORKISH = re.compile(
    r"\b(?:op|opus|bwv|kv?|hob|rv|hwv|woo|sz)\.?\s*\d"
    r"|(?:symphon|concert[oi]|konzert|sonat[ae]|\bsuite|quartet|quintet|\bmass\b|requiem|cantata|partita"
    r"|serenade|variation).*?(?:\bno\.?\s*\d|\bnr\.?\s*\d"
    r"|\bin\s+[a-g](?:[- ]?(?:flat|sharp|♭|♯))?\s+(?:major|minor|dur|moll)\b)"
    r"|^\s*[IVXL]+[.)]\s|:\s+[IVXL]+[.)]\s|\b(?:mvt|movement)\.?\s*\d",
    re.IGNORECASE,
)


def classical(genre: str) -> bool:
    return bool(CLASSICAL.search(genre)) and not NOT_CLASSICAL.search(genre)


class TooMuch(Exception):
    """A file asked to read far more than its tags take."""


class FileTrouble(PlexError):
    """Plex answered, but about this one file: it's gone, or not what Plex says it is (shorter, say)."""


GONE = {404, 410, 416}  # Plex's answers about a file itself, not about Plex


class OutOfTime(Exception):
    """The catalog's time for reading ran out partway through a file."""


class RangeFile:
    """A Plex media file as a read-only file object for mutagen, fetched in blocks with HTTP ranges (only
    what mutagen reads: the tags and a little audio), and never more than MAX_BYTES of it."""

    def __init__(
        self, fetch: Callable[[int, int], bytes], size: int, name: str, deadline: float | None = None
    ):
        self.fetch, self.size, self.name = fetch, size, name  # mutagen tells formats apart partly by name
        self.deadline = deadline  # time.monotonic() past which nothing more is fetched
        self.pos = 0
        self.got = 0
        self.blocks: dict[int, bytes] = {}
        # The first failure to fetch: mutagen wraps errors from some formats in its own (an MP4's as
        # MP4StreamInfoError), and Plex failing must never pass for a damaged file.
        self.error: Exception | None = None

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        base = {0: 0, 1: self.pos, 2: self.size}[whence]
        if base + offset < 0:
            raise OSError("seek before the start of the file")
        self.pos = base + offset
        return self.pos

    def _load(self, first: int, last: int) -> None:
        """Blocks first..last, fetching each run of missing ones with one request."""
        i = first
        while i <= last:
            if i in self.blocks:
                i += 1
                continue
            j = i
            while j + 1 <= last and j + 1 not in self.blocks:
                j += 1
            start, end = i * BLOCK, min(self.size, (j + 1) * BLOCK) - 1
            self.got += end - start + 1
            if self.got > MAX_BYTES:
                raise TooMuch(f"{self.name}: more than {MAX_BYTES} bytes read")
            try:
                if self.deadline is not None and time.monotonic() >= self.deadline:
                    raise OutOfTime()
                data = self.fetch(start, end)
                if len(data) != end - start + 1:
                    raise FileTrouble(f"Plex sent {len(data)} bytes of {end - start + 1} asked for")
            except (PlexError, OutOfTime) as e:
                self.error = self.error or e
                raise
            for k in range(i, j + 1):
                self.blocks[k] = data[(k - i) * BLOCK : (k - i + 1) * BLOCK]
            i = j + 1

    def read(self, n: int | None = -1) -> bytes:
        end = self.size if n is None or n < 0 else min(self.size, self.pos + n)
        if end <= self.pos:
            return b""
        first, last = self.pos // BLOCK, (end - 1) // BLOCK
        self._load(first, last)
        data = b"".join(self.blocks[k] for k in range(first, last + 1))
        out = data[self.pos - first * BLOCK : end - first * BLOCK]
        self.pos = end
        return out

    def close(self) -> None:
        self.blocks.clear()


def _name(file: str) -> str:
    """The file's name from Plex's path for it, whichever system's path that is."""
    return (PureWindowsPath(file) if "\\" in file else PurePosixPath(file)).name


def part_of(meta: dict) -> dict | None:
    """A Plex track's file: its Part's key, path, size and what changes when the file does."""
    for media in meta.get("Media") or []:
        for part in media.get("Part") or []:
            key, size = part.get("key"), part.get("size")
            if (
                isinstance(key, str)
                and key.startswith("/library/parts/")
                and isinstance(size, int)
                and size > 0
            ):
                file = str(part.get("file") or "")
                # Not the track's updatedAt, which a metadata refresh changes too: a Part's key changes
                # with its file (Plex puts the file's time in it), and so may its size.
                return {
                    "key": key,
                    "file": file,
                    "size": size,
                    "stamp": f"{key}|{size}",
                }
    return None


def wanted(files: dict) -> dict[str, dict]:
    """The tracks whose files are worth reading, by id (see CLASSICAL and WORKISH), with their files.
    `files`: what plex.read_section collected."""
    metas, album_genres = files.get("tracks", []), files.get("album_genres", {})
    albums: dict[str, list[dict]] = defaultdict(list)
    for meta in metas:
        if meta.get("ratingKey"):
            albums[str(meta.get("parentRatingKey"))].append(meta)
    out: dict[str, dict] = {}
    for key, group in albums.items():
        genres = list(album_genres.get(key, [])) + [
            g["tag"] for m in group for g in m.get("Genre", []) if g.get("tag")
        ]
        if any(classical(g) for g in genres) or any(WORKISH.search(m.get("title") or "") for m in group):
            for meta in group:
                if part := part_of(meta):
                    out[str(meta["ratingKey"])] = part
    return out


def fields_of(found: tagreader.Tags) -> dict:
    return {k: found.fields[k] for k in FIELDS if k in found.fields}


def read_file(client, part: dict, deadline: float | None = None) -> dict:
    """One file's work tags: from disk when it's here, as Plex says (same size), else through Plex, each
    request waiting until `deadline` (time.monotonic()) at most. Raises PlexError when Plex fails and
    OutOfTime when time runs out; any other error means the file can't be read."""
    file = part["file"]
    try:
        if file and os.path.getsize(file) == part["size"]:
            return fields_of(tagreader.read(file))
    except (OSError, tagreader.Unreadable):
        pass  # not on this computer, or not readable here (Plex's own permissions): through Plex instead
    if deadline is not None and time.monotonic() >= deadline:
        raise OutOfTime()

    def fetch(a: int, b: int) -> bytes:
        wait = REQUEST_S if deadline is None else max(1.0, min(REQUEST_S, deadline - time.monotonic()))
        return client.read_range(part["key"], a, b, timeout=wait)

    f = RangeFile(fetch, part["size"], _name(file) or "track", deadline)
    try:
        if (fields := tagreader.flac_fields(f)) is not None:  # FLAC: only its comments, never its art
            return {k: fields[k] for k in FIELDS if k in fields}
        f.seek(0)
        return fields_of(tagreader.read(f))
    except Exception:
        if f.error:
            raise f.error from None
        raise
    finally:
        f.close()


def path() -> Path:
    return config.path().with_name("work-tags.json")


def annotate(
    catalog: dict,
    files: dict,
    client,
    budget: float | None = READ_S,
    progress: Callable[[int], None] | None = None,
) -> int:
    """The work tags read so far on the catalog's tracks (see WorkTags.annotate); never raises."""
    try:
        return shared().annotate(catalog["tracks"], wanted(files), client, budget, progress)
    except Exception:  # a bonus: never what stops a show
        return 0


def _entries(text: str) -> dict[str, dict]:
    """work-tags.json's entries, leaving out any that aren't one (a damaged file is read again)."""
    try:
        known = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(known, dict):
        return {}
    kinds = {"work": str, "movement": str, "movement_number": int, "movement_count": int}
    out = {}
    for k, v in known.items():
        if not (isinstance(v, dict) and isinstance(v.get("stamp"), str) and isinstance(v.get("seen"), str)):
            continue
        fields = v.get("fields") if isinstance(v.get("fields"), dict) else {}
        fields = {f: x for f, x in fields.items() if f in kinds and type(x) is kinds[f]}
        out[k] = {"stamp": v["stamp"], "seen": v["seen"], "fields": fields}
        if isinstance(v.get("gone"), str):
            out[k]["gone"] = v["gone"]
    return out


class WorkTags:
    """The work tags read so far (work-tags.json), shared by everyone's catalogs on this computer."""

    def __init__(self, file: Path):
        self.file = file
        self.lock = threading.Lock()  # self.known, self.failed and self.reading
        self.saving = threading.Lock()  # one write of the file at a time
        self.reading: threading.Thread | None = None
        self.failed: dict[str, int] = {}  # rounds in which Plex refused a file, by track
        self.known: dict[str, dict] = {}
        self.stamp: tuple | None = None  # the file's (mtime, size) when last loaded or written
        self._load()

    def _load(self) -> None:
        """Take in what another Radio Booth here (`booth index`, say) wrote since: the file wins over what's
        in memory for any track it has; a deleted file starts over."""
        try:
            st = self.file.stat()
        except OSError:
            if self.stamp is not None:  # deleted while running: start over
                with self.lock:
                    self.known, self.stamp = {}, None
            return
        if (st.st_mtime_ns, st.st_size) == self.stamp:
            return
        try:
            theirs = _entries(self.file.read_text("utf-8"))
        except OSError:
            return
        with self.lock:
            self.known.update(theirs)
            self.stamp = (st.st_mtime_ns, st.st_size)

    def save(self) -> None:
        """Write what's known, with what another Radio Booth on this computer (`booth index`, say) wrote
        meanwhile."""
        with self.saving:
            try:
                theirs = _entries(self.file.read_text("utf-8"))
            except OSError:
                theirs = {}
            cutoff = (datetime.now(UTC) - FORGET).date().isoformat()
            with self.lock:
                for k, v in theirs.items():
                    mine = self.known.get(k)
                    if mine is None or (
                        v["stamp"] != mine["stamp"] and v.get("seen", "") > mine.get("seen", "")
                    ):
                        self.known[k] = v
                self.known = {k: v for k, v in self.known.items() if v.get("seen", "") >= cutoff}
                text = json.dumps(self.known, ensure_ascii=False, separators=(",", ":"))
            try:
                self.file.parent.mkdir(parents=True, exist_ok=True)
                config.write_atomically(self.file, text)
                st = self.file.stat()
                self.stamp = (st.st_mtime_ns, st.st_size)
            except OSError:
                pass  # read again next time

    def annotate(
        self,
        tracks: list[dict],
        parts: dict[str, dict],
        client,
        budget: float | None = READ_S,
        progress: Callable[[int], None] | None = None,
    ) -> int:
        """Put the work tags read so far on `tracks` (the catalog's, changed in place), reading files not
        read yet for up to `budget` seconds (None: all of them, telling `progress` how many first) and the
        rest in the background. How many files are still to read."""
        today = datetime.now(UTC).date().isoformat()
        self._load()
        todo = self._todo(parts, today)
        with self.lock:
            mine = bool(todo) and not (self.reading and self.reading.is_alive())
            if mine:
                self.reading = threading.current_thread()  # no background reading starts meanwhile
            # A file read before, to tell files gone from the music's drive being away (see _read).
            probe = next(
                (
                    p
                    for k, p in parts.items()
                    if (g := self.known.get(k, {})).get("stamp") == p["stamp"] and "gone" not in g
                ),
                None,
            )
        if mine:
            left: list = []
            try:
                if progress:
                    progress(len(todo))
                left = self._read(client, todo, budget, probe)
            finally:
                with self.lock:
                    self.reading = None
                    if left:
                        self.reading = threading.Thread(
                            target=self._read, args=(client, left, None, probe), daemon=True
                        )
                        self.reading.start()
        with self.lock:
            for t in tracks:
                # Only what was read from this very file: after a move to another Plex server, the same
                # track and part ids can be another song's.
                got = self.known.get(t["id"])
                if t["id"] in parts and got and got["stamp"] == parts[t["id"]]["stamp"]:
                    t.update(got["fields"])
            return sum(self.known.get(k, {}).get("stamp") != p["stamp"] for k, p in parts.items())

    def _todo(self, parts: dict[str, dict], today: str) -> list[tuple[str, dict]]:
        """The files not read yet (or left alone as gone for RETRY), any that Plex refused before last, so
        they never hold the rest up."""
        retry = (datetime.fromisoformat(today) - RETRY).date().isoformat()
        with self.lock:
            todo = []
            for track, part in parts.items():
                got = self.known.get(track)
                if got and got.get("stamp") == part["stamp"] and got.get("gone", today) > retry:
                    got["seen"] = today
                else:
                    todo.append((track, part))
            return sorted(todo, key=lambda item: self.failed.get(item[0], 0))

    def _keep(self, track: str, part: dict, fields: dict, today: str, gone: bool = False) -> None:
        with self.lock:
            self.known[track] = {"stamp": part["stamp"], "seen": today, "fields": fields}
            if gone:
                self.known[track]["gone"] = today  # tried again after RETRY
            self.failed.pop(track, None)

    def _read(
        self, client, todo: list[tuple[str, dict]], budget: float | None, probe: dict | None = None
    ) -> list[tuple[str, dict]]:
        """Read `todo` in order until done, out of time or Plex keeps failing; what's left when time ran out
        (nothing when Plex failed: the next catalog tries again). Files Plex refused TRIES times are left
        alone only when Plex serves another file in the same round (one of `todo`, or `probe`, a file read
        before): otherwise the music's drive is more likely away than the files gone."""
        deadline = None if budget is None else time.monotonic() + budget
        failed, missing, done, left = 0, 0, 0, []  # Plex failing, files refused, in a row; files read
        saved = time.monotonic()
        # Files refused often enough to leave alone, once the music's surely there.
        gone: list[tuple[str, dict]] = []
        read_one = False
        today = datetime.now(UTC).date().isoformat()
        for i, (track, part) in enumerate(todo):
            if deadline is not None and time.monotonic() >= deadline:
                left = todo[i:]
                break
            with self.lock:
                if (got := self.known.get(track)) and got["stamp"] == part["stamp"] and "gone" not in got:
                    continue  # read meanwhile (by `booth index`, say)
            try:
                got = read_file(client, part, deadline)
            except OutOfTime:
                left = todo[i:]
                break
            except PlexAuthError:
                break  # signing in to Plex again fixes this, not reading on
            except PlexError as e:
                if isinstance(e, FileTrouble) or e.status in GONE:  # about this file: it may be gone
                    with self.lock:
                        self.failed[track] = tries = self.failed.get(track, 0) + 1
                    if tries >= TRIES:
                        gone.append((track, part))
                    # Many in a row: more likely the music's drive is away than all those files gone.
                    missing += 1
                    if missing >= GIVE_UP * 4:
                        break
                    continue
                if deadline is not None and time.monotonic() >= deadline:
                    left = todo[i:]  # most likely cut short by the time left: read in the background
                    break
                failed += 1  # Plex not answering, busy or refusing: after a few, it's not about this file
                if failed >= GIVE_UP:
                    break
                continue
            except Exception:  # a damaged or odd file: no work tags, and not read again until it changes
                got = {}
            failed, missing, read_one = 0, 0, True
            self._keep(track, part, got, today)
            done += 1
            if time.monotonic() - saved >= SAVE_S:
                self.save()
                saved = time.monotonic()
        if gone and not read_one and probe is not None:
            try:
                read_file(client, probe)
                read_one = True
            except Exception:
                pass
        if read_one:  # Plex served other files this round: the refused ones are left alone until they change
            for track, part in gone:
                self._keep(track, part, {}, today, gone=True)
                done += 1
        if done:
            self.save()
        return left


_shared: dict[Path, WorkTags] = {}
_shared_lock = threading.Lock()


def shared() -> WorkTags:
    """This computer's WorkTags (one for every catalog read in this process)."""
    with _shared_lock:
        file = path()
        if file not in _shared:
            _shared[file] = WorkTags(file)
        return _shared[file]

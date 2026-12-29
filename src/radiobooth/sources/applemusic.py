"""Read the Music app's library on a Mac (Apple Music) into a catalog.

There's no server to sign in to: Radio Booth asks the Music app on this Mac, through macOS's own scripting
(`osascript`, JavaScript for Automation, nothing to install), as Shortcuts and other Mac apps do. macOS
asks the listener once whether Radio Booth may control Music. Only metadata is read: titles, artists,
albums, genres, composers, works, ratings and lengths; never where the files are (the script checks on
this Mac which songs' files are missing, and only says which).

Every song in the library counts, wherever it plays from: files on this Mac, songs in iCloud Music Library
(bought, matched or uploaded) and songs added from an Apple Music subscription. Songs the Music app can't
play (removed from Apple Music, or an upload that failed) are left out, as are music videos and radio
stations. Each track's id is the Music app's persistent ID, which stays the same while the song is in the
library.

The errors are PlexError's kinds (unreachable, refused, unreadable), so everything that handles a Plex
server's problems handles these too.

All the talking to the Music app goes through one `runner(op, args)`: `osascript` on a Mac, a fake in the
tests. SCRIPT is the JavaScript each op runs.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path

from radiobooth.sources import formats
from radiobooth.sources.plex import NoSuchLibrary, PlexAuthError, PlexError, PlexUnreachable, PlexUnreadable

NAME = "Apple Music"  # what the listener calls it, in what they read
LIBRARY = "Apple Music"  # the one library's name, as check-ins and catalogs say it (one per Mac)
ARCHIVE_GENRE = "Radio Booth Archive"  # an archived show's genre (archive.GENRE)

# The Music app's track details read for the catalog (each one in a single request for every track).
COLUMNS = (
    "persistentID",
    "name",
    "artist",
    "albumArtist",
    "album",
    "discNumber",
    "trackNumber",
    "year",
    "genre",
    "composer",
    "duration",
    "rating",
    "ratingKind",
    "compilation",
    "mediaKind",
    "cloudStatus",
    "work",
    "movement",
    "movementNumber",
    "movementCount",
    "class",
    "comment",  # only to know Radio Booth's own breaks (BREAK_MARK); never sent
)

FORMAT_COLUMNS = ("kind", "bitRate")  # read only for a look at the library (formats.py)

BREAK_MARK = "Radio Booth break"  # the comment on every break Radio Booth adds to the library

# cloudStatus values of songs the Music app can't play (normalized: lower case, no spaces). Not
# "ineligible": a file on this Mac that iCloud won't take still plays here.
UNPLAYABLE = {"removed", "error", "nolongeravailable", "prerelease"}
# Of those, the ones a file on this Mac still plays despite (an upload that failed).
FILE_PLAYS = {"error"}
# cloudStatus values of songs only on this Mac (no copy in iCloud to play instead): one of these whose file is
# missing can't be played at all.
LOCAL_ONLY = {"", "unknown", "ineligible", "notuploaded", "localonly"}
# cloudStatus values only songs in iCloud Music Library have: one of these in the library says it's on.
IN_CLOUD = {"uploaded", "matched", "subscription"}
# cloudStatus values of a file just added that iCloud doesn't have yet. It reads "unknown" for a minute or
# two, then "uploaded" (or "matched", or "ineligible" and the like when iCloud won't take it).
UPLOADING = {"", "unknown", "notuploaded"}

# macOS error numbers osascript reports (in brackets at the end of its message)
NOT_ALLOWED = -1743  # the listener said no (or hasn't been asked) to Radio Booth controlling Music
NOT_ANSWERING = -1712  # an Apple event timed out: Music busy, or showing a dialog
NOT_RUNNING = -600  # Music quit while it was asked something
NO_SUCH_OBJECT = -1728  # a track or playlist that isn't there (any more)

# The JavaScript for Automation every op runs: `run(argv)` gets {"op", "args"} as JSON and answers JSON,
# {"ok": value} or {"error": "not_found"} for what isn't there. Anything else thrown reaches osascript's
# error output with its macOS error number.
SCRIPT = r"""
function norm(v) { return v === undefined ? null : v; }

function library(Music) {
  try {
    const lib = Music.sources.whose({kind: 'library'})[0].libraryPlaylists[0];
    lib.name();  // a specifier is only checked when it's used: here, so the fallback can take over
    return lib;
  } catch (e) { return Music.libraryPlaylists[0]; }
}

function trackById(lib, id) {
  const found = lib.tracks.whose({persistentID: id});
  return found.length > 0 ? found[0] : null;
}

function playlistById(Music, id) {
  const found = Music.userPlaylists.whose({persistentID: id});
  return found.length > 0 ? found[0] : null;
}

// Errors that are about asking at all (macOS said no, Music busy or quit), never about one detail: these go
// on to osascript's error output, so the listener is told what's wrong.
const FATAL = [-1743, -1712, -600];

function fatal(e) { return FATAL.indexOf(e.errorNumber) >= 0; }

function columns(tracks, names) {
  const out = {};
  for (const name of names) {
    try { out[name] = tracks[name](); } catch (e) {
      if (name === 'persistentID' || fatal(e)) throw e;
      out[name] = null;  // a detail an older Music app doesn't have
    }
  }
  return out;
}

function fill(Music, lib, playlist, ids) {
  const missing = [];
  for (const id of ids) {
    const track = trackById(lib, id);
    if (track === null) { missing.push(id); continue; }
    try { Music.duplicate(track, {to: playlist}); } catch (e) {
      if (fatal(e)) throw e;
      missing.push(id);  // a song the Music app won't put in a playlist (no longer available, say)
    }
  }
  return missing;
}

const OPS = {
  about: function (Music, args) {
    return {version: Music.version(), tracks: library(Music).tracks.length};
  },
  tracks: function (Music, args) {
    const lib = library(Music);
    // Each detail is its own ask, so a track added or taken out meanwhile (iCloud syncing, say) would pair
    // one song's id with the next one's title: read again until the ids are the same after as before.
    let out = null;
    for (let tries = 0; tries < 3 && out === null; tries++) {
      const cols = columns(lib.tracks, args.columns);
      const ids = cols.persistentID, again = lib.tracks.persistentID();
      const lined = again.length === ids.length && again.every(function (id, i) { return id === ids[i]; })
        && args.columns.every(function (c) { return cols[c] === null || cols[c].length === ids.length; });
      if (lined) out = cols;
    }
    if (out === null) throw new Error('The library kept changing while Radio Booth read it.');
    // The songs whose file isn't where the library says (shown with "!" in Music): only their ids, never
    // where any file is.
    let missing = null;
    try {
      const ids = lib.fileTracks.persistentID();
      const where = lib.fileTracks.location();
      const again = lib.fileTracks.persistentID();
      if (again.length === ids.length && where.length === ids.length
          && again.every(function (id, i) { return id === ids[i]; })) {
        missing = ids.filter(function (id, i) { return !where[i]; });
      }
    } catch (e) {
      // Only a check: a big library slow to say where every file is (-1712) still reads. A refusal doesn't.
      if (fatal(e) && e.errorNumber !== -1712) throw e;
    }
    return Object.assign(out, {missingFiles: missing});
  },
  add: function (Music, args) {
    // Stopped partway (macOS said no, Music busy), it still says which files went in, to be noted.
    const ids = [];
    for (const p of args.paths) {
      try {
        const added = Music.add(Path(p));
        const track = Array.isArray(added) ? added[0] : added;
        ids.push(track ? track.persistentID() : null);
      } catch (e) {
        if (fatal(e)) return {ids: ids, stopped: '(' + e.errorNumber + ')'};
        ids.push(null);  // a file the Music app won't take
      }
    }
    return {ids: ids, stopped: null};
  },
  make_playlist: function (Music, args) {
    // Empty: its id is noted before anything goes in, so one cut short by an error is found and taken out.
    const playlist = Music.make({new: 'userPlaylist', withProperties: {name: args.name}});
    return {id: playlist.persistentID(), name: playlist.name()};
  },
  fill_playlist: function (Music, args) {
    const playlist = playlistById(Music, args.id);
    if (playlist === null) return {error: 'not_found'};
    if (playlist.tracks.length > 0) Music.delete(playlist.tracks);
    return {missing: fill(Music, library(Music), playlist, args.ids)};
  },
  playlist: function (Music, args) {
    const playlist = playlistById(Music, args.id);
    if (playlist === null) return {error: 'not_found'};
    const cols = columns(playlist.tracks, ['persistentID', 'name', 'artist', 'duration']);
    return {name: playlist.name(), tracks: cols};
  },
  find_playlists: function (Music, args) {
    const found = Music.userPlaylists.whose({name: args.name});
    const out = [];
    for (let i = 0; i < found.length; i++) out.push(found[i].persistentID());
    return out;
  },
  delete_playlist: function (Music, args) {
    const playlist = playlistById(Music, args.id);
    if (playlist === null) return {error: 'not_found'};
    Music.delete(playlist);
    return true;
  },
  locations: function (Music, args) {
    // Where the library keeps these tracks' files: Radio Booth's own breaks only, to delete the copies the
    // Music app made of them in its media folder. Used on this Mac, never sent anywhere.
    const lib = library(Music);
    return args.ids.map(function (id) {
      const track = trackById(lib, id);
      if (track === null) return null;
      try { const where = track.location(); return where ? where.toString() : null; } catch (e) {
        if (fatal(e)) throw e;
        return null;
      }
    });
  },
  cloud_status: function (Music, args) {
    // How iCloud Music Library has these tracks; with no ids, every status in the library, each once.
    const lib = library(Music);
    if (!args.ids) {
      return lib.tracks.cloudStatus().filter(function (s, i, all) { return all.indexOf(s) === i; });
    }
    return args.ids.map(function (id) {
      const track = trackById(lib, id);
      return track === null ? 'removed' : norm(track.cloudStatus());
    });
  },
  running: function (Music, args) {
    return Music.running();  // asking anything else would open Music
  },
  add_last: function (Music, args) {
    const playlist = playlistById(Music, args.id);
    const track = trackById(library(Music), args.track);
    if (playlist === null || track === null) return {error: 'not_found'};
    Music.duplicate(track, {to: playlist});
    return true;
  },
  drop_last: function (Music, args) {
    // Only what add_last put there: this track, last, in a playlist exactly one longer than it was.
    const playlist = playlistById(Music, args.id);
    if (playlist === null) return {error: 'not_found'};
    if (playlist.tracks.length !== args.length + 1) return false;
    const last = playlist.tracks[args.length];
    if (last.persistentID() !== args.track) return false;
    Music.delete(last);  // out of the playlist: the library keeps it
    return true;
  },
  delete_tracks: function (Music, args) {
    const lib = library(Music);
    let gone = 0;
    for (const id of args.ids) {
      try {
        const track = trackById(lib, id);
        if (track !== null) { Music.delete(track); gone++; }
      } catch (e) { if (e.errorNumber !== -1728) throw e; }  // gone meanwhile: the rest still go
    }
    return gone;
  },
};

function run(argv) {
  const req = JSON.parse(argv[0]);
  const Music = Application('Music');
  const out = OPS[req.op](Music, req.args || {});
  if (out !== null && typeof out === 'object' && out.error) return JSON.stringify(out);
  return JSON.stringify({ok: norm(out)});
}
"""


class MusicError(PlexError):
    """The Music app refused a request, or answered with an error."""

    def __init__(self, message: str = "", code: int | None = None):
        PlexError.__init__(self, message)
        self.code = code  # the macOS error number, when osascript gave one
        self.added: list[str | None] = []  # add: the files that went in before it stopped


class MusicNotFound(MusicError):
    """The track or playlist asked about isn't in the Music app (any more)."""


class MusicUnreachable(MusicError, PlexUnreachable):
    """The Music app didn't answer (busy, showing a dialog, or not on this computer)."""


class MusicUnreadable(MusicError, PlexUnreadable):
    """The Music app answered with something Radio Booth can't read; asking again gets the same."""


class MusicAuthError(MusicError, PlexAuthError):
    """macOS doesn't let Radio Booth control the Music app. Only the listener can change that."""

    def __init__(self, message: str = "", code: int | None = NOT_ALLOWED):
        MusicError.__init__(
            self,
            message
            or "macOS isn't letting Radio Booth use the Music app. Open System Settings > Privacy &"
            " Security > Automation, and under Radio Booth (or the Terminal you run it in) turn on Music.",
            code,
        )


class MusicNoSuchLibrary(MusicError, NoSuchLibrary):
    """A show asked for a library this Mac doesn't have (there's one: Apple Music)."""


Runner = Callable[[str, dict], object]

TIMEOUT_S = 600  # for one osascript run: reading every track of a big library takes a while


def _code(text: str) -> int | None:
    found = re.search(r"\((-?\d+)\)\s*$", text.strip())
    return int(found.group(1)) if found else None


def osascript(op: str, args: dict, timeout: float = TIMEOUT_S) -> object:
    """Run one op of SCRIPT in the Music app, through osascript; its answer (the "ok" part)."""
    if sys.platform != "darwin":
        raise MusicUnreachable("Apple Music works only on a Mac, with the Music app.")
    request = json.dumps({"op": op, "args": args}, ensure_ascii=False)
    try:
        done = subprocess.run(
            ["/usr/bin/osascript", "-l", "JavaScript", "-e", SCRIPT, request],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise MusicUnreachable(
            "The Music app didn't answer in time. Is it showing a dialog? Close it and Radio Booth tries"
            " again."
        ) from None
    except OSError as e:
        raise MusicUnreachable(f"Radio Booth couldn't ask the Music app ({e.strerror or e}).") from None
    if done.returncode != 0:
        raise error_from(done.stderr)
    return answer(done.stdout, op)


def error_from(stderr: str) -> MusicError:
    """osascript's error output as the error it means."""
    said = stderr.strip()
    code = _code(said)
    if code == NOT_ALLOWED:
        return MusicAuthError()
    if code in (NOT_ANSWERING, NOT_RUNNING):
        return MusicUnreachable(
            "The Music app didn't answer. Is it showing a dialog? Close it and Radio Booth tries again.", code
        )
    if code == NO_SUCH_OBJECT:
        return MusicNotFound("That's not in the Music app any more.", code)
    tail = said.removeprefix("execution error:").strip() or "no reason given"
    return MusicError(f"The Music app said: {tail}", code)


def answer(stdout: str, op: str) -> object:
    """The "ok" part of an op's JSON answer; MusicNotFound for {"error": "not_found"}."""
    try:
        reply = json.loads(stdout)
    except ValueError:
        raise MusicUnreadable(f"The Music app sent an answer Radio Booth couldn't read ({op}).") from None
    if not isinstance(reply, dict):
        raise MusicUnreadable(f"The Music app sent an answer Radio Booth couldn't read ({op}).")
    if reply.get("error") == "not_found":
        raise MusicNotFound("That's not in the Music app any more.")
    if reply.get("error"):
        raise MusicError(f"The Music app said: {reply['error']} ({op})")
    if "ok" not in reply:
        raise MusicUnreadable(f"The Music app sent an answer Radio Booth couldn't read ({op}).")
    return reply["ok"]


class MusicApp:
    """The Music app on this Mac. `dest`: Radio Booth's breaks folder. `runner`: how each op is run
    (osascript; a fake in tests)."""

    name = NAME
    base_url = "music://this-mac"  # stands for "where" in the show history, as a server's address does

    def __init__(self, dest: Path | None = None, runner: Runner | None = None):
        self.dest = dest
        self.runner = runner or osascript

    def call(self, op: str, **args) -> object:
        return self.runner(op, args)

    def about(self) -> dict:
        """The Music app's version and how many tracks its library has. The first ask is what has macOS ask
        the listener whether Radio Booth may control Music."""
        out = self.call("about")
        if not isinstance(out, dict):
            raise MusicUnreadable("The Music app sent an answer Radio Booth couldn't read (about).")
        return out

    def tracks(self, names: Iterable[str] = COLUMNS) -> dict[str, list]:
        """Each of `names` for every track in the library: {name: [value per track]}, in one order. A detail
        this Music app doesn't have (an older one) comes back as None."""
        out = self.call("tracks", columns=list(names))
        if not isinstance(out, dict) or not isinstance(out.get("persistentID"), list):
            raise MusicUnreadable("The Music app sent an answer Radio Booth couldn't read (tracks).")
        return out

    def add(self, paths: list[Path]) -> list[str | None]:
        """Add files to the library (each found again if it's there already): their persistent IDs, None
        for one the Music app didn't take."""
        out = self.call("add", paths=[str(p) for p in paths])
        ids = out.get("ids") if isinstance(out, dict) else None
        if not isinstance(ids, list) or len(ids) > len(paths):
            raise MusicUnreadable("The Music app sent an answer Radio Booth couldn't read (add).")
        added = [str(x) if x else None for x in ids]
        if out.get("stopped"):
            # Stopped partway: the error it stopped on, with the ids of the files added before (`added`).
            error = error_from(f"execution error: it stopped adding files {out['stopped']}")
            error.added = added
            raise error
        if len(added) != len(paths):
            raise MusicUnreadable("The Music app sent an answer Radio Booth couldn't read (add).")
        return added

    def make_playlist(self, name: str) -> tuple[str, str]:
        """A new, empty playlist: (its persistent ID, its name). fill_playlist puts the tracks in."""
        out = self.call("make_playlist", name=name)
        if not isinstance(out, dict) or not out.get("id"):
            raise MusicUnreadable("The Music app sent an answer Radio Booth couldn't read (make_playlist).")
        return str(out["id"]), str(out.get("name") or name)

    def fill_playlist(self, playlist_id: str, ids: list[str]) -> list[str]:
        """Empty a playlist and put these tracks in it, in this order: the ids left out (not in the
        library)."""
        out = self.call("fill_playlist", id=playlist_id, ids=ids)
        return [str(x) for x in (out or {}).get("missing") or []] if isinstance(out, dict) else []

    def playlist(self, playlist_id: str) -> tuple[str, list[dict]] | None:
        """A playlist's name and tracks ({"id", "title", "artist", "seconds"}), or None when the Music app has
        no such playlist."""
        try:
            out = self.call("playlist", id=playlist_id)
        except MusicNotFound:
            return None
        cols = out.get("tracks") if isinstance(out, dict) else None
        if not isinstance(cols, dict) or not isinstance(cols.get("persistentID"), list):
            raise MusicUnreadable("The Music app sent an answer Radio Booth couldn't read (playlist).")
        keys = {"id": "persistentID", "title": "name", "artist": "artist", "seconds": "duration"}
        n = len(cols["persistentID"])
        items = [{k: _at(cols.get(c), i) for k, c in keys.items()} for i in range(n)]
        return str(out.get("name") or ""), items

    def find_playlists(self, name: str) -> list[str]:
        """The persistent IDs of the playlists called `name`."""
        out = self.call("find_playlists", name=name)
        return [str(x) for x in out] if isinstance(out, list) else []

    def delete_playlist(self, playlist_id: str) -> bool:
        """Delete a playlist (never its songs). False when it was gone already."""
        try:
            self.call("delete_playlist", id=playlist_id)
        except MusicNotFound:
            return False
        return True

    def locations(self, ids: list[str]) -> dict[str, str]:
        """Where the library keeps these tracks' files (Radio Booth's own breaks only): id -> path, for the
        ones that have a file. Stays on this Mac."""
        if not ids:
            return {}
        out = self.call("locations", ids=ids)
        if not isinstance(out, list) or len(out) != len(ids):
            raise MusicUnreadable("The Music app sent an answer Radio Booth couldn't read (locations).")
        return {i: str(p) for i, p in zip(ids, out, strict=True) if isinstance(p, str) and p}

    def in_cloud(self) -> bool:
        """Whether iCloud Music Library looks to be on: some song in the library is in it."""
        out = self.call("cloud_status")
        return isinstance(out, list) and any(_norm(s) in IN_CLOUD for s in out)

    def uploading(self, ids: list[str]) -> int:
        """How many of these tracks iCloud Music Library doesn't have yet."""
        out = self.call("cloud_status", ids=ids)
        if not isinstance(out, list) or len(out) != len(ids):
            raise MusicUnreadable("The Music app sent an answer Radio Booth couldn't read (cloud_status).")
        return sum(1 for s in out if _norm(s) in UPLOADING)

    def running(self) -> bool:
        """Whether the Music app is open (asking doesn't open it)."""
        return self.call("running") is True

    def add_last(self, playlist_id: str, track: str) -> None:
        """Put a track from the library at the end of a playlist."""
        self.call("add_last", id=playlist_id, track=track)

    def drop_last(self, playlist_id: str, track: str, length: int) -> bool:
        """Take out what `add_last` put at the end of a playlist that had `length` tracks (never out of the
        library). False, leaving it alone, when the playlist has changed since."""
        return self.call("drop_last", id=playlist_id, track=track, length=length) is True

    def delete_tracks(self, ids: list[str]) -> int:
        """Take these tracks out of the library (only ever Radio Booth's own breaks)."""
        if not ids:
            return 0
        out = self.call("delete_tracks", ids=ids)
        return out if isinstance(out, int) else 0


def _at(values, i: int):
    return values[i] if isinstance(values, list) and i < len(values) else None


# Reading the library


def _norm(value) -> str:
    """An enumerated value as the Music app names it ("music video", "noLongerAvailable"...), compared
    without spaces or case."""
    return re.sub(r"[\s_-]+", "", str(value or "")).casefold()


def _number(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else None


def _text(value) -> str | None:
    # The Music app keeps a tag's closing NUL in what it says (a break's comment, read on a real Mac).
    text = value.strip().strip("\x00").strip() if isinstance(value, str) else ""
    return text or None


def to_track(song: dict) -> dict | None:
    """One track of the Music app (its details by COLUMNS name) to a catalog track, or None if it can't be
    one (not a song, can't be played, or lacks a title, artist or length)."""
    if _norm(song.get("mediaKind")) not in ("song", ""):
        return None  # a music video, say
    if _norm(song.get("class")) == "urltrack":
        return None  # an internet radio station
    if _norm(song.get("cloudStatus")) in UNPLAYABLE:
        return None
    title, artist, pid = _text(song.get("name")), _text(song.get("artist")), _text(song.get("persistentID"))
    duration = song.get("duration")
    if not (pid and title and artist and isinstance(duration, int | float) and duration > 0):
        return None
    album_artist = _text(song.get("albumArtist"))
    year = song.get("year")
    genre, composer = _text(song.get("genre")), _text(song.get("composer"))
    rating = song.get("rating")
    user_rated = _norm(song.get("ratingKind")) in ("user", "")
    track = {
        "id": pid,
        "title": title,
        "artist": artist,
        "album_artist": album_artist if album_artist and album_artist != artist else None,
        "album": _text(song.get("album")),
        "disc_number": _number(song.get("discNumber")),
        "track_number": _number(song.get("trackNumber")),
        "work": _text(song.get("work")),
        "movement": _text(song.get("movement")),
        "movement_number": _number(song.get("movementNumber")),
        "movement_count": _number(song.get("movementCount")),
        "year": year if isinstance(year, int) and 1800 <= year <= 2200 else None,
        "genres": [genre] if genre else None,
        "composers": [composer] if composer else None,
        "compilation": True if song.get("compilation") is True else None,
        "duration_ms": int(round(duration * 1000)),
        # The listener's own stars only: a rating the Music app works out from an album's songs isn't theirs.
        # Not played count or date added: Radio Booth keeps its own (history.py, arrivals.py).
        "rating": round(rating / 100, 2)
        if user_rated and isinstance(rating, int | float) and 0 < rating <= 100
        else None,
    }
    if genre == ARCHIVE_GENRE or _text(song.get("comment")) == BREAK_MARK:
        return None  # an archived Radio Booth show, or one of its breaks
    return {k: v for k, v in track.items() if v is not None}


# Words of a song's kind ("Purchased AAC audio file") and the encoding they mean, checked in this order. The
# kind is in the Mac's language, but these names hardly change; one with none of them says nothing.
KINDS = (("lossless", "alac"), ("alac", "alac"), ("aac", "aac"), ("mpeg", "mp3"), ("mp3", "mp3"))
KINDS += (("aiff", "aiff"), ("wav", "wav"))


def file_format(song: dict) -> dict | None:
    """A song's format (formats.py), from its kind and bitrate."""
    kind = (_text(song.get("kind")) or "").casefold()
    codec = next((c for word, c in KINDS if word in kind), None)
    return formats.describe(codec, song.get("bitRate"))


def build_catalog(
    app: MusicApp,
    library: str | None = None,
    ours: Callable[[], set[str]] | None = None,
    state: dict | None = None,
    with_formats: bool = False,
) -> tuple[dict, int]:
    """The catalog of the Music app's library, and the skipped-track count. `library`: the one a show asked
    for (only LIBRARY is here). `ours()`: the persistent IDs of Radio Booth's own breaks and archived shows
    in the library, left out. `state`, when given, gets "unused": the ids of tracks that can't be used.
    `with_formats`: each track says its file's format too, for a look at the library, not a show
    (formats.py)."""
    if library and library != LIBRARY:
        raise MusicNoSuchLibrary(f"This Mac has no library called {library!r}; its music is in {LIBRARY}.")
    names = COLUMNS + (FORMAT_COLUMNS if with_formats else ())
    cols = app.tracks(names)
    skip = ours() if ours else set()
    ids = cols["persistentID"]
    lost = {str(x) for x in cols.get("missingFiles") or []}  # files moved or deleted outside Music
    files_known = isinstance(cols.get("missingFiles"), list)
    tracks, skipped, seen = [], 0, set()
    unused = state.setdefault("unused", []) if state is not None else []
    for i in range(len(ids)):
        pid = str(ids[i] or "")
        if not pid or pid in skip or pid in seen:
            continue
        seen.add(pid)
        song = {c: _at(cols.get(c), i) for c in names}
        status = _norm(song.get("cloudStatus"))
        here = files_known and pid not in lost and _norm(song.get("class")) == "filetrack"
        if here and status in FILE_PLAYS:
            song["cloudStatus"] = None  # iCloud failed to take it, but its file plays here
        track = None if pid in lost and status in LOCAL_ONLY else to_track(song)
        if track is None:
            skipped += 1
            unused.append(pid)
        else:
            if with_formats:
                formats.put(track, file_format(song))
            tracks.append(track)
    if state is not None:
        state["scanning"] = False
    catalog = {
        "protocol": "radiobooth/catalog@0",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "source": {"kind": "applemusic", "library": LIBRARY},
        "tracks": tracks,
    }
    return catalog, skipped


def library_names() -> list[str]:
    """The libraries a show can be made from here: the Music app has one."""
    return [LIBRARY]

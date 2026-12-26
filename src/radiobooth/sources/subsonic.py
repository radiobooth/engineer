"""Read a Navidrome (or other Subsonic-API) music library into a catalog.

Talks to the server's Subsonic API (https://opensubsonic.netlify.app) with the listener's user name and
password, as music apps do: the password itself never travels, only a salted hash of it (Subsonic "token"
sign-in), unless the server can't check those (an LDAP sign-in, say), when it's sent hex-encoded as the
Subsonic API allows. Only metadata is read; file paths in the server's replies are dropped here and never
reach the catalog. OpenSubsonic servers (Navidrome, gonic and others) send more about each song than plain
Subsonic ones do; every one of those details is optional here.

The errors are PlexError's kinds (unreachable, refused sign-in, unreadable reply, still scanning), so
everything that handles a Plex server's problems handles these too.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path

from radiobooth import __version__
from radiobooth.catalog import check
from radiobooth.sources import formats
from radiobooth.sources.plex import (
    NoSuchLibrary,
    PlexAuthError,
    PlexError,
    PlexScanning,
    PlexUnreachable,
    PlexUnreadable,
)

API_VERSION = "1.16.1"  # the Subsonic API version Radio Booth speaks (what every current server knows)
CLIENT = "Radio Booth"  # how the server lists Radio Booth among its players
PAGE_SIZE = 500
VARIOUS = "various artists"

# Subsonic error codes (https://opensubsonic.netlify.app/docs/responses/error/)
WRONG_SIGN_IN = 40
NO_TOKENS = 41  # token sign-in not supported for this user (LDAP, say): send the password instead
NOT_ALLOWED = 50
NOT_FOUND = 70

# The names servers give themselves (getOpenSubsonicExtensions' `type`), as the listener knows them.
NAMES = {
    "navidrome": "Navidrome",
    "gonic": "gonic",
    "airsonic": "Airsonic",
    "airsonic-advanced": "Airsonic-Advanced",
    "ampache": "Ampache",
    "lms": "LMS",
    "funkwhale": "Funkwhale",
    "jellyfin": "Jellyfin",
    "subsonic": "Subsonic",
}


def server_name(kind: str | None) -> str:
    """What to call a server of this kind (as getOpenSubsonicExtensions names it) in what listeners read."""
    return NAMES.get((kind or "").casefold(), "your music server")


def leading(name: str) -> str:
    """`name` to start a sentence with ("Your music server", "Navidrome")."""
    return name[:1].upper() + name[1:]


class SubsonicError(PlexError):
    """The music server refused a request, or answered with an error."""

    def __init__(self, message: str = "", status: int | None = None, code: int | None = None):
        PlexError.__init__(self, message, status)  # not super(): PlexAuthError's takes a message only
        self.code = code  # the Subsonic error code, when the server gave one


class SubsonicUnreachable(SubsonicError, PlexUnreachable):
    """The server didn't answer at all."""


class SubsonicUnreadable(SubsonicError, PlexUnreadable):
    """The server answered with something Radio Booth can't read; asking again gets the same."""


class SubsonicAuthError(SubsonicError, PlexAuthError):
    """The server no longer accepts Radio Booth's user name and password. Only setup fixes that."""

    def __init__(self, message: str = "", status: int | None = None, code: int | None = None):
        SubsonicError.__init__(
            self,
            message
            or "Your music server no longer accepts Radio Booth's user name and password. Open Radio Booth"
            " and choose to change its settings, or run `booth setup`, and sign in again.",
            status,
            code,
        )


SCANNING_FAILURE = (
    "Your music server was still reading your music, with no songs Radio Booth could use yet. Ask for the"
    " show again once it has finished."
)


class SubsonicNoSuchLibrary(SubsonicError, NoSuchLibrary):
    """The music library asked for by name isn't on the server (renamed or removed)."""


class SubsonicScanning(SubsonicError, PlexScanning):
    """The server is still scanning, and has no songs Radio Booth can use yet: the show waits for it."""

    report = SCANNING_FAILURE


def listed(value) -> list:
    """A list in a reply. Servers whose JSON is made from XML send a list of one as the item itself."""
    if isinstance(value, dict):
        return [value]
    return value if isinstance(value, list) else []


def base_url(address: str) -> str:
    """The server's address as Radio Booth keeps it: with http:// when none was typed, without the page
    (Navidrome's /app/#/..., say) or /rest that a pasted address may carry."""
    address = address.strip().strip('"')
    if address and "://" not in address:
        address = f"http://{address}"
    parts = urllib.parse.urlsplit(address)
    path = parts.path.rstrip("/")  # only the page's own last part goes: a proxy's /web/... prefix stays
    path = re.sub(r"/(?:rest(?:/[^/]*)?|app|web|index\.html)$", "", path)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path.rstrip("/"), "", ""))


class SubsonicClient:
    """One server, one user. `password` stays on this computer: each request carries a fresh salt and the
    hash of the password with it."""

    def __init__(self, url: str, user: str, password: str, timeout: float = 60, kind: str | None = None):
        """`kind`: what the server said it is at setup (navidrome, gonic...), to name it before asking."""
        self.base_url = base_url(url)
        self.kind = kind
        self.user = user
        self.password = password
        self.timeout = timeout
        self.tokens = True  # False once the server says it can't check token sign-ins (code 41)
        self._about: dict | None = None

    def _auth(self) -> dict:
        if not self.tokens:
            return {"u": self.user, "p": "enc:" + self.password.encode("utf-8").hex()}
        salt = secrets.token_hex(8)
        token = hashlib.md5((self.password + salt).encode("utf-8")).hexdigest()  # noqa: S324 - the API's
        return {"u": self.user, "t": token, "s": salt}

    def _url(self, method: str, params: dict | None = None) -> str:
        query = {**self._auth(), "v": API_VERSION, "c": CLIENT, "f": "json"}
        query |= {k: v for k, v in (params or {}).items() if v is not None}
        return f"{self.base_url}/rest/{method}?{urllib.parse.urlencode(query, doseq=True)}"

    def get(self, method: str, params: dict | None = None) -> dict:
        """The `subsonic-response` of a Subsonic API call (`method` as in getAlbum), raising its error."""
        try:
            return self._get(method, params)
        except SubsonicError as e:
            if e.code != NO_TOKENS or not self.tokens:
                raise
            self.tokens = False  # this user signs in elsewhere (LDAP): send the password as the API allows
            return self._get(method, params)

    def _get(self, method: str, params: dict | None) -> dict:
        req = urllib.request.Request(
            self._url(method, params), headers={"Accept": "application/json", "User-Agent": user_agent()}
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body, ctype = resp.read(), resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise SubsonicAuthError(status=401) from None
            if e.code == 404:
                raise SubsonicError(
                    f"{self.base_url} has no Subsonic API (HTTP 404 for {method}). Check the address,"
                    " including the port (Navidrome usually listens on 4533).",
                    404,
                ) from None
            raise SubsonicError(f"The music server returned HTTP {e.code} for {method}", e.code) from None
        except urllib.error.URLError as e:
            raise SubsonicUnreachable(
                f"Could not reach your music server at {self.base_url}: {e.reason}"
            ) from None
        except (http.client.HTTPException, OSError) as e:
            raise SubsonicUnreachable(
                f"Your music server at {self.base_url} stopped answering ({type(e).__name__})"
            ) from None
        return self._reply(body, ctype, method)

    def _reply(self, body: bytes, ctype: str, method: str) -> dict:
        text = body.decode("utf-8", errors="replace")
        try:
            reply = json.loads(text, strict=False)
        except ValueError:
            if "json" in ctype.lower():
                raise SubsonicUnreadable(
                    f"Your music server sent a reply Radio Booth couldn't read for {method}."
                ) from None
            raise SubsonicError(
                f"{self.base_url} answered with {ctype or 'something'} instead of a Subsonic reply. Check the"
                " address, including the port (Navidrome usually listens on 4533)."
            ) from None
        out = reply.get("subsonic-response") if isinstance(reply, dict) else None
        if not isinstance(out, dict):
            raise SubsonicUnreadable(
                f"Your music server sent a reply Radio Booth couldn't read for {method}."
            )
        if out.get("status") != "ok":
            error = out.get("error") if isinstance(out.get("error"), dict) else {}
            code, said = error.get("code"), str(error.get("message") or "").strip()
            if code == WRONG_SIGN_IN:
                raise SubsonicAuthError(
                    "Your music server didn't accept that user name and password." if said else "", code=code
                )
            if code in (42, 43, 44):  # a sign-in this server doesn't take
                raise SubsonicAuthError(
                    f"Your music server refused Radio Booth's sign-in ({said}).", code=code
                )
            raise SubsonicError(
                f"Your music server said: {said or 'error'} (code {code}, {method})",
                code=code if isinstance(code, int) else None,
            )
        return out

    def about(self) -> dict:
        """What the server says it is: {"type": "navidrome", "serverVersion": ..., "openSubsonic": bool,
        "extensions": names}. Plain Subsonic servers have no getOpenSubsonicExtensions: just `ping` then."""
        if self._about is None:
            try:
                reply = self.get("getOpenSubsonicExtensions")
                found = listed(reply.get("openSubsonicExtensions"))
                names = {e.get("name") for e in found if isinstance(e, dict)}
            except (SubsonicAuthError, SubsonicUnreachable):
                raise
            except SubsonicError:
                reply, names = self.get("ping"), set()
            self._about = {
                "type": str(reply.get("type") or "subsonic"),
                "serverVersion": str(reply.get("serverVersion") or reply.get("version") or ""),
                "openSubsonic": bool(reply.get("openSubsonic")),
                "extensions": names,
            }
        return self._about

    @property
    def name(self) -> str:
        """The server's name as the listener knows it (Navidrome, gonic...), once known."""
        return server_name(self._about["type"] if self._about else self.kind)

    def post(self, method: str, params: dict) -> dict:
        """A call that changes something (a playlist, say), with its many parameters in a form rather than
        the address when the server takes that (the formPost extension), so a long show isn't cut short."""
        if "formPost" not in self.about()["extensions"]:
            return self.get(method, params)
        fields = {**self._auth(), "v": API_VERSION, "c": CLIENT, "f": "json"}
        fields |= {k: v for k, v in params.items() if v is not None}
        data = urllib.parse.urlencode(fields, doseq=True).encode()
        req = urllib.request.Request(
            f"{self.base_url}/rest/{method}",
            data=data,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": user_agent(),
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body, ctype = resp.read(), resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise SubsonicAuthError(status=401) from None
            raise SubsonicError(f"The music server returned HTTP {e.code} for {method}", e.code) from None
        except urllib.error.URLError as e:
            raise SubsonicUnreachable(
                f"Could not reach your music server at {self.base_url}: {e.reason}"
            ) from None
        except (http.client.HTTPException, OSError) as e:
            raise SubsonicUnreachable(
                f"Your music server at {self.base_url} stopped answering ({type(e).__name__})"
            ) from None
        try:
            return self._reply(body, ctype, method)
        except SubsonicError as e:
            if e.code != NO_TOKENS or not self.tokens:
                raise
            self.tokens = False
            return self.post(method, params)

    def download(self, song_id: str, dest: Path) -> None:
        """Save one of the server's songs (by id) to `dest`, on this computer, as it is (never transcoded):
        for copies of a show the listener asked for. Nothing is sent anywhere else. Servers that don't let
        this user download send the song as they'd play it (`stream`, as it is where they can)."""
        try:
            self._save("download", song_id, dest)
        except SubsonicError as e:
            if isinstance(e, SubsonicAuthError | SubsonicUnreachable) or e.code == NOT_FOUND:
                raise
            self._save("stream", song_id, dest, {"format": "raw"})

    def _open(self, req: urllib.request.Request):
        """urlopen, with a server that times out or drops the connection before answering said as such."""
        try:
            return urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.URLError:
            raise
        except (http.client.HTTPException, OSError) as e:
            raise SubsonicUnreachable(
                f"Your music server at {self.base_url} stopped answering ({type(e).__name__})"
            ) from None

    def _save(self, method: str, song_id: str, dest: Path, params: dict | None = None) -> None:
        # Asked for in JSON, so an error comes back as one (the song itself comes as it is).
        url = self._url(method, {"id": song_id, **(params or {})})
        req = urllib.request.Request(url, headers={"User-Agent": user_agent()})
        try:
            with self._open(req) as resp:
                ctype = resp.headers.get("Content-Type", "")
                if ctype.startswith(("application/json", "text/xml", "application/xml", "text/html")):
                    self._reply(resp.read(), ctype, method)  # raises the server's error, if it said one
                    raise SubsonicError(f"The music server sent no song for {method}")
                with dest.open("wb") as out:
                    while True:
                        try:
                            chunk = resp.read(1 << 20)
                        except http.client.HTTPException:
                            raise
                        except OSError as e:  # the connection, not this computer's disk
                            raise SubsonicUnreachable(
                                f"Your music server at {self.base_url} stopped answering ({type(e).__name__})"
                            ) from None
                        if not chunk:
                            break
                        out.write(chunk)
                # A body cut short of its Content-Length reads as a plain end, not IncompleteRead.
                if resp.length:
                    raise SubsonicError("The music server stopped sending a song's file partway")
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise SubsonicAuthError(status=401) from None
            raise SubsonicError(
                f"The music server returned HTTP {e.code} for a song's file", e.code
            ) from None
        except urllib.error.URLError as e:
            raise SubsonicUnreachable(
                f"Could not reach your music server at {self.base_url}: {e.reason}"
            ) from None
        except http.client.HTTPException as e:  # cut off partway (IncompleteRead, say)
            raise SubsonicError(
                f"The music server stopped sending a song's file ({type(e).__name__})"
            ) from None


def user_agent() -> str:
    return f"RadioBooth/{__version__}"


# Reading the library


def music_folders(client: SubsonicClient) -> list[dict]:
    """The server's music folders (libraries, in Navidrome): [{"id", "name"}]."""
    reply = client.get("getMusicFolders").get("musicFolders") or {}
    found = listed(reply.get("musicFolder")) if isinstance(reply, dict) else []
    return [
        {"id": str(f["id"]), "name": str(f.get("name") or f["id"])}
        for f in found
        if isinstance(f, dict) and f.get("id") is not None
    ]


def scan_status(client: SubsonicClient) -> dict:
    """The server's getScanStatus ({"scanning": bool, "lastScan": ...}); {} from a server that won't say."""
    try:
        status = client.get("getScanStatus").get("scanStatus") or {}
    except SubsonicAuthError:
        raise
    except SubsonicError:
        return {}
    return status if isinstance(status, dict) else {}


def scanning(client: SubsonicClient) -> bool:
    """Whether the server is scanning for new music now. A server that won't say counts as not scanning."""
    return bool(scan_status(client).get("scanning"))


def first_scan(status: dict) -> bool:
    """Whether a scan under way may be the library's first: no finished scan to its name (Navidrome says
    when its last one finished; servers that never say count too), so its songs are still coming in."""
    last = str(status.get("lastScan") or "")
    return bool(status.get("scanning")) and (not last or last.startswith("0001-"))


def _new_page(found: list, seen: set) -> bool:
    """Whether a page brings anything not seen on the ones before: a server that ignores the offset sends
    the same page again and again, and reading would never end."""
    ids = {str(x.get("id")) for x in found if isinstance(x, dict)}
    fresh = bool(ids - seen)
    seen |= ids
    return fresh


def _songs(client: SubsonicClient, folder: str | None) -> Iterator[dict]:
    """Every song in one music folder (or all, `folder` None), a page at a time, from search3 with an empty
    query: what OpenSubsonic servers (Navidrome, gonic) answer with all their songs."""
    offset, seen = 0, set()
    while True:
        params = {
            "query": "",
            "songCount": PAGE_SIZE,
            "songOffset": offset,
            "artistCount": 0,
            "albumCount": 0,
        }
        reply = client.get("search3", params | {"musicFolderId": folder})
        found = listed((reply.get("searchResult3") or {}).get("song"))
        if not _new_page(found, seen):
            return
        yield from (s for s in found if isinstance(s, dict))
        offset += len(found)  # on to the next page, until an empty one: some servers send fewer than asked


def _albums(client: SubsonicClient, folder: str | None) -> Iterator[dict]:
    offset, seen = 0, set()
    while True:
        params = {"type": "alphabeticalByName", "size": PAGE_SIZE, "offset": offset}
        reply = client.get("getAlbumList2", params | {"musicFolderId": folder})
        found = listed((reply.get("albumList2") or {}).get("album"))
        if not _new_page(found, seen):
            return
        yield from (a for a in found if isinstance(a, dict))
        offset += len(found)  # on to the next page, until an empty one: some servers send fewer than asked


def _album_songs(client: SubsonicClient, albums: Iterable[dict]) -> Iterator[dict]:
    """Each album's songs, an album at a time: for servers whose search3 doesn't answer an empty query."""
    for a in albums:
        try:
            album = client.get("getAlbum", {"id": a["id"]}).get("album") or {}
        except SubsonicError as e:
            if e.code == NOT_FOUND:  # gone since the list was read
                continue
            raise
        yield from (s for s in listed(album.get("song")) if isinstance(s, dict))


def _artist_ids(client: SubsonicClient, folder: str | None) -> dict[str, str]:
    """Artist id -> MusicBrainz artist id, for the artists that have one."""
    try:
        reply = client.get("getArtists", {"musicFolderId": folder}).get("artists") or {}
    except SubsonicAuthError:
        raise
    except SubsonicError:
        return {}
    out = {}
    for index in listed(reply.get("index")):
        for a in listed(index.get("artist")) if isinstance(index, dict) else []:
            mbid = a.get("musicBrainzId") if isinstance(a, dict) else None
            if mbid and MBID.fullmatch(str(mbid)):
                out[str(a.get("id"))] = str(mbid).lower()
    return out


MBID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _year(value) -> int | None:
    """A year from an OpenSubsonic ItemDate ({"year", "month", "day"}) or a plain number."""
    if isinstance(value, dict):
        value = value.get("year")
    return value if isinstance(value, int) and not isinstance(value, bool) and 1800 <= value <= 2200 else None


def _names(items, key: str = "name") -> list[str]:
    out = []
    for i in items if isinstance(items, list) else []:
        name = i.get(key) if isinstance(i, dict) else None
        if isinstance(name, str) and name.strip() and name.strip() not in out:
            out.append(name.strip())
    return out


def album_details(meta: dict) -> dict:
    """What an album (getAlbumList2's AlbumID3) adds to each of its songs. Navidrome gives an album's
    `year` as when it first came out; `releaseDate` is the copy the listener has."""
    released, original = _year(meta.get("releaseDate")), _year(meta.get("originalReleaseDate"))
    year = released or _year(meta.get("year"))
    labels = _names(meta.get("recordLabels"))
    label = next((n for n in labels if not (n.startswith("[") and n.endswith("]"))), None)
    compilation = meta.get("isCompilation")
    if not isinstance(compilation, bool):
        compilation = (meta.get("artist") or "").casefold() == VARIOUS or None
    return {
        "year": year,
        "original_year": original if original and original != year else None,
        "genres": _names(meta.get("genres"))
        or ([meta["genre"]] if isinstance(meta.get("genre"), str) else []),
        "label": label,
        "compilation": compilation or None,
        "artist": meta.get("artist"),
    }


def to_track(
    song: dict, album: dict | None = None, artist_mbids: dict[str, str] | None = None
) -> dict | None:
    """One Subsonic song (a Child) to a catalog track, or None if it lacks what the catalog requires.
    `album`: its album's details (`album_details`); `artist_mbids`: artist id -> MusicBrainz id."""
    album = album or {}
    title = song.get("title")
    artist = song.get("displayArtist") or song.get("artist")
    album_artist = song.get("displayAlbumArtist") or album.get("artist")
    duration = song.get("duration")
    if song.get("isDir") or song.get("isVideo") or song.get("type") not in (None, "music"):
        return None
    if not (song.get("id") and isinstance(title, str) and title and isinstance(artist, str) and artist):
        return None
    if not (isinstance(duration, int | float) and duration > 0):
        return None
    artists = _names(song.get("artists"))
    composers = [
        c["artist"]["name"]
        for c in listed(song.get("contributors"))
        if isinstance(c, dict)
        and c.get("role") == "composer"
        and isinstance(c.get("artist"), dict)
        and isinstance(c["artist"].get("name"), str)
    ]
    if not composers and isinstance(song.get("displayComposer"), str) and song["displayComposer"].strip():
        composers = [song["displayComposer"].strip()]
    rating = song.get("userRating")
    works, movements = _names(song.get("works")), song.get("movements")
    movement = (
        movements[0] if isinstance(movements, list) and movements and isinstance(movements[0], dict) else {}
    )
    mbids = artist_mbids or {}
    mine = len(listed(song.get("albumArtists"))) <= 1 and (not album_artist or album_artist == artist)
    track = {
        "id": str(song["id"]),
        "title": title,
        "artist": artist,
        "artists": artists if len(artists) > 1 else None,
        "album_artist": album_artist if isinstance(album_artist, str) and album_artist != artist else None,
        "album": song.get("album"),
        "disc_number": song.get("discNumber"),
        "track_number": song.get("track"),
        "work": works[0] if works else None,
        "movement": movement.get("name") or None,
        "movement_number": movement.get("number"),
        "movement_count": movement.get("count"),
        "year": album.get("year") or _year(song.get("year")),
        "original_year": album.get("original_year"),
        "genres": _names(song.get("genres"))
        or album.get("genres")
        or ([song["genre"]] if isinstance(song.get("genre"), str) and song["genre"] else None),
        "composers": composers or None,
        "label": album.get("label"),
        "compilation": album.get("compilation"),
        "duration_ms": int(round(duration * 1000)),
        # Not `created` or `playCount`: add dates are when the server first scanned a song, and play counts
        # miss every other player the listener uses. Radio Booth keeps its own (history.py, arrivals.py).
        "rating": round(rating / 5, 2) if isinstance(rating, int | float) and 1 <= rating <= 5 else None,
        # From the file's own tags (unlike Plex's), so a real recording id.
        "musicbrainz_id": song["musicBrainzId"].lower()
        if isinstance(song.get("musicBrainzId"), str) and MBID.fullmatch(song["musicBrainzId"])
        else None,
        # The artist's id, only where the song is theirs alone (not a guest's or a compilation's).
        "musicbrainz_artist_id": mbids.get(str(song.get("artistId"))) if mine and len(artists) <= 1 else None,
    }
    if track["year"] is None or track["original_year"] == track["year"]:
        track["original_year"] = None
    for key in ("disc_number", "track_number", "movement_number", "movement_count"):
        v = track[key]
        if not (isinstance(v, int) and not isinstance(v, bool) and v >= 1):
            track[key] = None
    return {k: v for k, v in track.items() if v is not None}


BREAK_TITLE = re.compile(r"Break \d+")
ARCHIVE_GENRE = "Radio Booth Archive"  # an archived show's genre (archive.GENRE)


def is_break(song: dict, sizes: set[int]) -> bool:
    """Whether a song is one of Radio Booth's own breaks or archived shows, in a library that holds music too
    (one music folder for both): titled like a break (or tagged as an archived show), and the size of a file
    in the breaks folder."""
    if song.get("size") not in sizes:
        return False
    genres = {song.get("genre")} | set(_names(song.get("genres")))
    title = song.get("title")
    return bool(isinstance(title, str) and BREAK_TITLE.fullmatch(title)) or ARCHIVE_GENRE in genres


def library_names(client: SubsonicClient, breaks: str | None = None) -> list[str]:
    """The names of the server's music libraries a show can be made from: every one but `breaks`."""
    return [f["name"] for f in music_folders(client) if f["name"] != breaks]


def pick_folders(folders: list[dict], library: str | None, breaks: str | None) -> list[dict]:
    """The music folders to read: the one named `library`, else all but the breaks library `breaks`."""
    if library:
        chosen = [f for f in folders if f["name"] == library or f["id"] == library]
        if not chosen:
            names = ", ".join(repr(f["name"]) for f in folders) or "none"
            raise SubsonicNoSuchLibrary(
                f"No music library named {library!r} on your music server (it has {names})."
            )
        return chosen[:1]
    rest = [f for f in folders if not breaks or f["name"] != breaks]
    return rest or folders


def build_catalog(
    client: SubsonicClient,
    library: str | None = None,
    breaks: str | None = None,
    break_sizes: Callable[[], Iterable[int]] | None = None,
    state: dict | None = None,
    during_scan: bool = False,
    with_formats: bool = False,
) -> tuple[dict, int]:
    """The catalog for one music library (by name; None: all but `breaks`, the library that holds Radio
    Booth's breaks), and the skipped-track count. `break_sizes()`: the sizes of the break files in the breaks
    folder, asked for only when the music read may hold breaks too (one library for both), to leave them
    out. While the server scans, a library with no usable songs yet raises SubsonicScanning (the show waits),
    and so does what may be the library's first scan, without `during_scan` (as for Plex). `state`, when
    given, gets "scanning" (whether the server was scanning, so this read may be partial) and "unused": the
    ids of songs that can't be used. `with_formats`: each track says its file's format too, for a look at the
    library, not a show (formats.py)."""
    about = client.about()
    status = scan_status(client)
    busy = bool(status.get("scanning"))
    if busy and first_scan(status) and not during_scan:
        raise SubsonicScanning(
            f"{leading(server_name(about['type']))} is still reading your music library; Radio Booth gives it"
            " a few minutes."
        )
    if state is not None:
        state["scanning"] = busy
    folders = music_folders(client)
    chosen = pick_folders(folders, library, breaks) if folders else [{"id": None, "name": "Music"}]
    together = len(folders) < 2 or not breaks or any(f["name"] == breaks for f in chosen)
    sizes = set(break_sizes()) if together and break_sizes else set()
    tracks, skipped = [], 0
    unused = state.setdefault("unused", []) if state is not None else []
    for folder in chosen:
        fid = folder["id"] if len(folders) > 1 else None  # one folder: as all of it (older servers' search)
        albums = {str(a.get("id")): a for a in _albums(client, fid)}
        details = {k: album_details(a) for k, a in albums.items()}
        mbids = _artist_ids(client, fid)
        listed = _songs(client, fid)
        try:
            first = next(listed, None)
        except (SubsonicAuthError, SubsonicUnreachable):
            raise
        except SubsonicError:  # a server that refuses an empty search: read album by album
            first = None
        # A server whose search3 doesn't list everything for an empty query: each album's songs instead.
        songs = _album_songs(client, albums.values()) if first is None else _chain(first, listed)
        for song in songs:
            if sizes and is_break(song, sizes):
                continue
            track = to_track(song, details.get(str(song.get("albumId"))), mbids)
            if track is None:
                skipped += 1
                if song.get("id") and not song.get("isDir"):
                    unused.append(str(song["id"]))
            else:
                if with_formats:
                    formats.put(track, formats.describe(song.get("suffix"), song.get("bitRate")))
                tracks.append(track)
    if busy and not check({"tracks": tracks})[0]["tracks"]:
        raise SubsonicScanning(
            f"{leading(server_name(about['type']))} is still reading your music and has no songs Radio Booth"
            " can use yet; Radio Booth gives it a few minutes."
        )
    catalog = {
        "protocol": "radiobooth/catalog@0",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "source": {
            "kind": "subsonic",
            "library": " + ".join(f["name"] for f in chosen),
            "server": about["type"],
        },
        "tracks": _unique(tracks),
    }
    return catalog, skipped


def _chain(first: dict, rest: Iterator[dict]) -> Iterator[dict]:
    yield first
    yield from rest


def _unique(tracks: list[dict]) -> list[dict]:
    """Each song once: a page boundary moving while the server scans can list one twice."""
    seen, out = set(), []
    for t in tracks:
        if t["id"] not in seen:
            seen.add(t["id"])
            out.append(t)
    return out

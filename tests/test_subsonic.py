"""Navidrome and other Subsonic-API servers: reading the library, delivering shows, finding them again."""

import hashlib
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB, TIT2
from test_render import tone

from radiobooth import config, engine, setup_flow, websetup
from radiobooth.catalog import check
from radiobooth.onboard import SetupError
from radiobooth.sources import subsonic
from radiobooth.sources.plex import PlexAuthError, PlexError
from radiobooth.sources.subsonic import (
    SubsonicAuthError,
    SubsonicClient,
    SubsonicError,
    SubsonicScanning,
    SubsonicUnreachable,
)
from radiobooth.targets import subsonic as target

# A song as Navidrome 0.64 sends it (search3, getAlbum, getPlaylist), trimmed to what matters.
SONG = {
    "id": "s1",
    "parent": "al1",
    "isDir": False,
    "title": "Symphony No. 7: I",
    "album": "Symphony No. 7",
    "artist": "Berlin Phil",
    "track": 1,
    "discNumber": 1,
    "year": 1812,
    "genre": "Classical",
    "size": 120591,
    "suffix": "flac",
    "duration": 30,
    "path": "Berlin Phil/Symphony No. 7/01 - Symphony No. 7: I.flac",
    "created": "2026-12-06T19:16:05Z",
    "playCount": 4,
    "userRating": 4,
    "albumId": "al1",
    "artistId": "ar1",
    "type": "music",
    "musicBrainzId": "B1C2D3E4-0000-4000-8000-000000000001",
    "genres": [{"name": "Classical"}, {"name": "Symphony"}],
    "artists": [{"id": "ar1", "name": "Berlin Phil"}],
    "displayArtist": "Berlin Phil",
    "albumArtists": [{"id": "ar1", "name": "Berlin Phil"}],
    "displayAlbumArtist": "Berlin Phil",
    "contributors": [{"role": "composer", "artist": {"id": "ar9", "name": "Ludwig van Beethoven"}}],
    "displayComposer": "Ludwig van Beethoven",
    "works": [{"name": "Symphony No. 7 in A major, Op. 92"}],
    "movements": [{"name": "Poco sostenuto", "number": 1, "count": 4}],
}
ALBUM = {
    "id": "al1",
    "name": "Symphony No. 7",
    "artist": "Berlin Phil",
    "year": 1812,
    "releaseDate": {"year": 1963},
    "originalReleaseDate": {"year": 1812},
    "isCompilation": False,
    "recordLabels": [{"name": "[no label]"}, {"name": "DG"}],
    "genres": [{"name": "Classical"}],
}


def test_a_navidrome_song_becomes_a_catalog_track():
    track = subsonic.to_track(
        SONG, subsonic.album_details(ALBUM), {"ar1": "0383dadf-2a4e-4d10-a46a-e9e041da8eb3"}
    )
    assert track == {
        "id": "s1",
        "title": "Symphony No. 7: I",
        "artist": "Berlin Phil",
        "album": "Symphony No. 7",
        "disc_number": 1,
        "track_number": 1,
        "work": "Symphony No. 7 in A major, Op. 92",
        "movement": "Poco sostenuto",
        "movement_number": 1,
        "movement_count": 4,
        "year": 1963,  # the copy the listener has; Navidrome's `year` is when it first came out
        "original_year": 1812,
        "genres": ["Classical", "Symphony"],
        "composers": ["Ludwig van Beethoven"],
        "label": "DG",  # not MusicBrainz's "[no label]"
        "duration_ms": 30000,
        "rating": 0.8,
        "musicbrainz_id": "b1c2d3e4-0000-4000-8000-000000000001",
        "musicbrainz_artist_id": "0383dadf-2a4e-4d10-a46a-e9e041da8eb3",
    }
    # Never the server's add date or play count, nor its file path.
    assert check({"tracks": [track]})[0]["tracks"] == [track]


def test_plain_subsonic_songs_and_odd_details():
    plain = {"id": 7, "title": "Ashby", "artist": "Ada Mae", "album": "Sunday Sides", "duration": 20.4}
    album = subsonic.album_details({"artist": "Various Artists", "year": 2005, "genre": "Soul"})
    assert subsonic.to_track(plain, album) == {
        "id": "7",
        "title": "Ashby",
        "artist": "Ada Mae",
        "album_artist": "Various Artists",
        "album": "Sunday Sides",
        "year": 2005,
        "genres": ["Soul"],
        "compilation": True,
        "duration_ms": 20400,
    }
    # What the catalog requires, or it's left out: a title, an artist, a length; never a folder or a video.
    assert subsonic.to_track(plain | {"duration": 0}) is None
    assert subsonic.to_track(plain | {"artist": ""}) is None
    assert subsonic.to_track(plain | {"isDir": True}) is None
    assert subsonic.to_track(plain | {"type": "podcast"}) is None
    # A guest's song on someone else's album isn't the album artist's MusicBrainz id; ratings of 0 mean none.
    guest = SONG | {"artistId": "ar2", "artists": [{"id": "ar2", "name": "Guest"}], "displayArtist": "Guest"}
    track = subsonic.to_track(
        guest | {"userRating": 0}, None, {"ar1": "0383dadf-2a4e-4d10-a46a-e9e041da8eb3"}
    )
    assert "musicbrainz_artist_id" not in track and "rating" not in track
    assert track["album_artist"] == "Berlin Phil"
    # Several credited artists are listed; a malformed MusicBrainz id is dropped.
    duo = SONG | {"artists": [{"name": "A"}, {"name": "B"}], "musicBrainzId": "not-an-id"}
    track = subsonic.to_track(duo)
    assert track["artists"] == ["A", "B"] and "musicbrainz_id" not in track


def test_addresses_are_kept_plain():
    assert subsonic.base_url("nash:4533") == "http://nash:4533"
    assert subsonic.base_url(" http://nash:4533/app/#/album/recentlyAdded ") == "http://nash:4533"
    assert subsonic.base_url("https://music.example.com/navidrome/rest/ping.view") == (
        "https://music.example.com/navidrome"
    )
    assert subsonic.base_url("https://music.example.com/navidrome/") == "https://music.example.com/navidrome"
    assert subsonic.base_url("https://nas.example/web/navidrome") == "https://nas.example/web/navidrome"
    assert subsonic.base_url("https://nas.example/apps/music/app/") == "https://nas.example/apps/music"


# A small Subsonic server on 127.0.0.1, for the client's own HTTP


class Fake(BaseHTTPRequestHandler):
    users = {"admin": "pw"}
    tokens = True  # False: like an LDAP user, the server checks only plain passwords
    form_post = True
    seen: list = []

    def log_message(self, *a):
        pass

    def _params(self) -> dict:
        query = urllib.parse.urlsplit(self.path).query
        if self.command == "POST":
            query = self.rfile.read(int(self.headers["Content-Length"])).decode()
        return urllib.parse.parse_qs(query)

    def _reply(self, body: dict, status: str = "ok") -> None:
        data = json.dumps({"subsonic-response": {"status": status, "version": "1.16.1"} | body}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle(self) -> None:
        method = urllib.parse.urlsplit(self.path).path.rsplit("/", 1)[-1]
        p = {k: v[0] if len(v) == 1 else v for k, v in self._params().items()}
        type(self).seen.append((self.command, method, p))
        if method == "html":
            data = b"<html>hello</html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if method == "getOpenSubsonicExtensions":  # needs no sign-in
            ext = [{"name": "formPost", "versions": [1]}] if self.form_post else []
            return self._reply({"type": "navidrome", "openSubsonic": True, "openSubsonicExtensions": ext})
        password = self.users.get(p.get("u"))
        if "t" in p:
            if not self.tokens:
                return self._reply({"error": {"code": 41, "message": "no tokens"}}, "failed")
            ok = password and hashlib.md5((password + p["s"]).encode()).hexdigest() == p["t"]
        else:
            ok = password and p.get("p") == "enc:" + password.encode().hex()
        if not ok:
            return self._reply({"error": {"code": 40, "message": "Wrong username or password"}}, "failed")
        if method == "getMusicFolders":
            return self._reply({"musicFolders": {"musicFolder": [{"id": 1, "name": "Music"}]}})
        if method == "createPlaylist":
            return self._reply({"playlist": {"id": "p1", "name": p["name"], "songs": p["songId"]}})
        if method == "getPlaylist":
            return self._reply({"error": {"code": 70, "message": "not found"}}, "failed")
        if method == "download":
            data = b"ID3song"
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        return self._reply({"error": {"code": 0, "message": f"no {method}"}}, "failed")

    do_GET = _handle
    do_POST = _handle


@pytest.fixture
def server():
    Fake.seen, Fake.tokens, Fake.form_post, Fake.users = [], True, True, {"admin": "pw"}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_the_client_signs_in_with_a_salted_token(server):
    client = SubsonicClient(server, "admin", "pw")
    assert subsonic.music_folders(client) == [{"id": "1", "name": "Music"}]
    _, _, params = Fake.seen[-1]
    assert "p" not in params and params["t"] and params["s"] and params["c"] == "Radio Booth"
    assert params["f"] == "json"
    with pytest.raises(SubsonicAuthError) as e:
        subsonic.music_folders(SubsonicClient(server, "admin", "wrong"))
    assert isinstance(e.value, PlexAuthError) and e.value.code == 40  # handled as a refused sign-in
    assert client.about()["type"] == "navidrome" and client.name == "Navidrome"


def test_a_user_the_server_checks_elsewhere_signs_in_with_the_password(server):
    Fake.tokens = False
    client = SubsonicClient(server, "admin", "pw")
    assert subsonic.music_folders(client)[0]["name"] == "Music"
    assert not client.tokens and Fake.seen[-1][2]["p"] == "enc:" + b"pw".hex()


def test_playlists_are_posted_where_the_server_takes_forms(server, tmp_path):
    client = SubsonicClient(server, "admin", "pw")
    reply = client.post("createPlaylist", {"name": "Show", "songId": ["a", "b", "a"]})
    assert reply["playlist"]["id"] == "p1"
    command, _, params = Fake.seen[-1]
    assert command == "POST" and params["songId"] == ["a", "b", "a"]  # a song twice stays twice
    Fake.form_post = False
    client = SubsonicClient(server, "admin", "pw")
    client.post("createPlaylist", {"name": "Show", "songId": ["a"]})
    assert Fake.seen[-1][0] == "GET"
    client.download("s1", tmp_path / "s1.mp3")
    assert (tmp_path / "s1.mp3").read_bytes() == b"ID3song"


def test_what_isnt_a_subsonic_server_says_so(server):
    client = SubsonicClient(server, "admin", "pw")
    with pytest.raises(SubsonicError, match="instead of a Subsonic reply"):
        client.get("html")
    with pytest.raises(SubsonicError, match=r"no getGenres \(code 0"):
        client.get("getGenres")
    with pytest.raises(SubsonicUnreachable):
        SubsonicClient("http://127.0.0.1:9", "admin", "pw", timeout=2).get("ping")


# A Subsonic server in memory, for reading libraries and delivering shows


class Server:
    """Libraries of songs and albums, playlists, and a scan that reads new break files from folders."""

    def __init__(self, folders=None, watched: dict | None = None, admin=True, kind="navidrome"):
        self.folders = folders or [{"id": 1, "name": "Music"}]
        self.songs: dict[str, dict] = {}  # id -> song (with "_folder")
        self.albums: dict[str, dict] = {}
        self.playlists: dict[str, dict] = {}
        self.watched = watched or {}  # folder on disk -> music folder id, read at each scan
        self.admin, self.kind = admin, kind
        self.scanning, self.calls = False, []
        self.last_scan = "2026-12-01T05:00:00Z"  # None: never finished one (a new library)
        self.search_lists_all = True
        self.page_cap = None  # most songs a search sends, whatever's asked
        self.name = subsonic.server_name(kind)
        self.base_url = "http://nash:4533"
        self.fetched: list[str] = []

    def about(self):
        return {"type": self.kind, "serverVersion": "1", "openSubsonic": True, "extensions": {"formPost"}}

    def add(self, sid, title, artist="The Band", album="Album", folder=1, **more):
        album_id = f"al-{album}-{folder}"
        self.albums.setdefault(album_id, {"id": album_id, "name": album, "artist": artist, "_folder": folder})
        self.songs[sid] = {
            "id": sid,
            "title": title,
            "artist": artist,
            "album": album,
            "albumId": album_id,
            "duration": 200,
            "size": 1000 + len(self.songs),
            "_folder": folder,
        } | more

    def scan(self):
        for root, fid in self.watched.items():
            for show in sorted(Path(root).iterdir()):
                for f in sorted(show.glob("*.mp3")) if show.is_dir() else []:
                    sid = f"brk-{show.name}-{f.name}"
                    if sid not in self.songs:
                        tags = ID3(str(f))
                        self.add(
                            sid,
                            str(tags["TIT2"]),
                            artist="Penrose",
                            album=str(tags["TALB"]),
                            folder=fid,
                            size=f.stat().st_size,
                            path=f"Penrose/{tags['TALB']}/{f.name}",  # a made-up path, as Navidrome's
                        )

    def _in(self, items, params):
        fid = params.get("musicFolderId")
        return [i for i in items if fid is None or str(i["_folder"]) == str(fid)]

    def get(self, method, params=None):
        params = {k: v for k, v in (params or {}).items() if v is not None}
        self.calls.append((method, params))
        if method == "getMusicFolders":
            return {"musicFolders": {"musicFolder": self.folders}}
        if method == "getScanStatus":
            return {"scanStatus": {"scanning": self.scanning, "lastScan": self.last_scan}}
        if method == "startScan":
            if not self.admin:
                raise SubsonicError("not allowed", code=50)
            self.scan()
            return {}
        if method == "search3":
            songs = self._in(list(self.songs.values()), params)
            query = params.get("query", "")
            if query:
                albums = [
                    a
                    for a in self._in(list(self.albums.values()), params)
                    if query.lower() in a["name"].lower()
                ]
                return {"searchResult3": {"album": albums}}
            if not self.search_lists_all:
                return {"searchResult3": {}}
            start, n = params.get("songOffset", 0), params.get("songCount", 20)
            n = min(n, self.page_cap or n)
            return {"searchResult3": {"song": songs[start : start + n]}}
        if method == "getAlbumList2":
            albums = self._in(list(self.albums.values()), params)
            if params["type"] == "newest":
                albums = albums[::-1]
            start = params.get("offset", 0)
            return {"albumList2": {"album": albums[start : start + params["size"]]}}
        if method == "getAlbum":
            album = self.albums.get(params["id"])
            if album is None:
                raise SubsonicError("gone", code=70)
            return {
                "album": album | {"song": [s for s in self.songs.values() if s["albumId"] == album["id"]]}
            }
        if method == "getArtists":
            return {"artists": {"index": [{"artist": [{"id": "ar1", "musicBrainzId": "not-one"}]}]}}
        if method == "getPlaylist":
            if params["id"] not in self.playlists:
                raise SubsonicError("not found", code=70)
            p = self.playlists[params["id"]]
            return {"playlist": p | {"entry": [self.songs[i] for i in p["songs"] if i in self.songs]}}
        if method == "getPlaylists":
            return {"playlists": {"playlist": list(self.playlists.values())}}
        if method == "deletePlaylist":
            if self.playlists.pop(params["id"], None) is None:
                raise SubsonicError("not found", code=70)
            return {}
        if method == "updatePlaylist":
            self.playlists[params["playlistId"]]["public"] = params["public"] == "true"
            return {}
        raise SubsonicError(f"no {method}")

    def post(self, method, params):
        self.calls.append((method, params))
        assert method == "createPlaylist"
        pid = f"pl{len(self.playlists) + 1}"
        self.playlists[pid] = {"id": pid, "name": params["name"], "songs": list(params["songId"])}
        return {"playlist": {"id": pid, "name": params["name"]}}

    def download(self, song_id, dest):
        self.fetched.append(song_id)
        if song_id == "gone":
            raise SubsonicError("not found", code=70)
        tone(dest, "mp3", 1, 440, 0.3)


def test_the_catalog_reads_one_library_and_leaves_breaks_out():
    server = Server(folders=[{"id": 1, "name": "Music"}, {"id": 2, "name": "Radio Booth"}])
    server.add("s1", "One")
    server.add("s2", "Two", album="Other", folder=2)
    built, skipped = subsonic.build_catalog(server, None, "Radio Booth")
    assert [t["id"] for t in built["tracks"]] == ["s1"] and skipped == 0
    assert built["source"] == {"kind": "subsonic", "library": "Music", "server": "navidrome"}
    # A library named on purpose is read even if it's the breaks one; an unknown name says what there is.
    assert [t["id"] for t in subsonic.build_catalog(server, "Radio Booth", None)[0]["tracks"]] == ["s2"]
    with pytest.raises(SubsonicError, match="'Music', 'Radio Booth'"):
        subsonic.build_catalog(server, "Jazz", None)


def test_breaks_and_archived_shows_sharing_the_music_library_are_left_out():
    server = Server()
    server.add("s1", "Break 1", size=5000)  # a song of the listener's own that happens to be called that
    server.add("b1", "Break 1", artist="Penrose", album="Wipers On", size=7000)
    server.add("a1", "Wipers On", artist="Penrose", album="Wipers On", size=9000, genre="Radio Booth Archive")
    server.add("s2", "Two", size=9000)  # a song the size of the archived show's file
    state: dict = {}
    built, skipped = subsonic.build_catalog(server, None, None, lambda: {7000, 9000}, state=state)
    assert sorted(t["id"] for t in built["tracks"]) == ["s1", "s2"] and skipped == 0
    assert state == {"scanning": False, "unused": []}


def test_a_server_whose_search_lists_nothing_is_read_album_by_album():
    server = Server()
    server.add("s1", "One")
    server.add("s2", "Two", album="B")
    server.add("bad", "", album="B")  # no title: left out, its id noted
    server.search_lists_all = False
    state: dict = {}
    built, skipped = subsonic.build_catalog(server, state=state)
    assert sorted(t["id"] for t in built["tracks"]) == ["s1", "s2"]
    assert skipped == 1 and state["unused"] == ["bad"]


def test_a_library_still_scanning_with_nothing_usable_holds_the_show():
    server = Server()
    server.scanning = True
    with pytest.raises(SubsonicScanning) as e:
        subsonic.build_catalog(server)
    assert e.value.waiting == "library_scanning" and "Navidrome is still reading" in str(e.value)
    server.add("s1", "One")  # songs so far: a show can be made from them
    state: dict = {}
    assert len(subsonic.build_catalog(server, state=state)[0]["tracks"]) == 1 and state["scanning"]


# Delivering


def make_show(
    tmp_path, title="Wipers On", show_id="show_abcdef123456", songs=("s1", "s2"), day="2026-11-03", longer=0
):
    show = tmp_path / f"package-{show_id}"
    (show / "breaks").mkdir(parents=True)
    items = []
    for n in (1, 2):
        path = show / "breaks" / f"{n:02d}.mp3"
        tone(path, "mp3", 1 + n + longer, 300 + 100 * n, 0.3)
        tags = ID3()
        tags.add(TIT2(encoding=3, text=[f"Break {n}"]))
        tags.add(TALB(encoding=3, text=[title]))
        tags.save(str(path), v2_version=3)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        items.append({"type": "break", "id": f"b{n}", "file": f"breaks/{n:02d}.mp3", "sha256": sha})
        if n == 1:
            items += [{"type": "track", "track_id": s} for s in songs]
    package = {
        "protocol": "radiobooth/show-package@0",
        "show_id": show_id,
        "created_at": f"{day}T05:00:00Z",
        "title": title,
        "items": items,
    }
    (show / "show.json").write_text(json.dumps(package))
    return show


@pytest.fixture
def delivered(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    server = Server(folders=[{"id": 1, "name": "Music"}, {"id": 2, "name": "Radio Booth"}], watched={dest: 2})
    server.add("s1", "One", suffix="mp3", track=1)
    server.add("s2", "Two", suffix="mp3", track=2)
    done = target.deliver(server, make_show(tmp_path), "Radio Booth", dest, sleep=lambda s: None)
    return server, dest, done


def test_a_show_is_delivered_as_a_playlist_with_its_breaks(delivered):
    server, dest, done = delivered
    folder = dest / "2026-11-03-wipers-on-123456"
    assert done.title == "Wipers On" and done.folder == folder and (done.tracks, done.breaks) == (2, 2)
    playlist = server.playlists[done.playlist_key]
    b1, b2 = "brk-2026-11-03-wipers-on-123456-01.mp3", "brk-2026-11-03-wipers-on-123456-02.mp3"
    assert playlist["songs"] == [b1, "s1", "s2", b2] and "public" not in playlist
    note = json.loads((folder / target.NOTE).read_text())
    assert note == {
        "show_id": "show_abcdef123456",
        "playlist_key": done.playlist_key,
        "title": "Wipers On",
        "breaks": {b1: "01.mp3", b2: "02.mp3"},
    }
    # Dated, so two shows of the same title are albums of their own; looked for in the breaks library.
    assert [str(f) for f in ID3(str(folder / "01.mp3")).getall("TDRL")] == ["2026-11-03"]
    assert ("getAlbumList2", {"type": "newest", "size": 50, "musicFolderId": "2"}) in server.calls


def test_breaks_the_user_cant_ask_to_scan_for_are_found_once_the_server_sees_them(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    server = Server(watched={dest: 1}, admin=False)
    server.add("s1", "One")
    server.add("s2", "Two")
    looks = []

    def sleep(s):  # the server's own watching picks the files up a moment later
        looks.append(s)
        server.scan()

    done = target.deliver(server, make_show(tmp_path), None, dest, sleep=sleep, prefix="Jen: ", public=True)
    assert looks == [3] and done.title == "Jen: Wipers On"
    assert server.playlists[done.playlist_key]["public"] is True  # another person's: theirs to see too


def test_breaks_the_server_never_lists_fail_the_delivery_saying_why(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    server = Server(admin=False)  # not watching that folder at all
    with pytest.raises(
        SubsonicError, match=r"didn't pick up breaks \['b1', 'b2'\].*isn't allowed to start a scan"
    ):
        target.deliver(server, make_show(tmp_path), None, dest, wait=0, sleep=lambda s: None)


def test_two_shows_of_one_title_find_their_own_breaks(tmp_path, delivered):
    server, dest, first = delivered
    again = make_show(tmp_path, show_id="show_zzzzzz999999", songs=("s2",), day="2026-11-04", longer=1)
    done = target.deliver(server, again, "Radio Booth", dest, wait=0, sleep=lambda s: None)
    songs = server.playlists[done.playlist_key]["songs"]
    assert songs[0].startswith("brk-2026-11-04-wipers-on-999999") and songs[1] == "s2"
    assert not set(songs) & set(server.playlists[first.playlist_key]["songs"]) - {"s2"}


def test_a_delivered_show_is_found_copied_mixed_and_removed(tmp_path, delivered):
    server, dest, done = delivered
    show = target.find_show(server, dest, "show_abcdef123456")
    assert show.playlist_key == done.playlist_key and show.title == "Wipers On"
    items = target.songs(show)
    assert [(s.kind, s.label, s.ext) for s in items] == [
        ("break", "Break 1", ".mp3"),
        ("song", "The Band - One", ".mp3"),
        ("song", "The Band - Two", ".mp3"),
        ("break", "Break 2", ".mp3"),
    ]
    assert items[0].local == done.folder / "01.mp3" and items[1].part_key == "s1"
    copy = target.copy_out(server, dest, tmp_path / "Copies", "show_abcdef123456")
    assert copy.files == 4 and copy.missing == 0 and server.fetched == ["s1", "s2"]
    made = target.one_file(server, dest, tmp_path / "Copies", "show_abcdef123456")
    assert made.path.name == "Wipers On.mp3" and made.missing == 0
    assert target.shows_here(dest, {"show_abcdef123456": "Wipers On", "show_other00000": "x"}) == {
        "show_abcdef123456"
    }
    target.remove_found(server, dest, "Radio Booth", show)
    assert done.playlist_key not in server.playlists and not done.folder.exists()
    assert server.calls[-1] == ("startScan", {})  # so the server drops the breaks


def test_a_playlist_deleted_or_changed_on_the_server_isnt_the_show_any_more(tmp_path, delivered):
    server, dest, done = delivered
    playlist = server.playlists[done.playlist_key]
    playlist["songs"] = playlist["songs"][1:]  # its first break taken out: a playlist of the listener's now
    show = target.find_show(server, dest, "show_abcdef123456")
    assert show.playlist_key is None
    with pytest.raises(PlexError, match="isn't in Navidrome any more"):
        target.copy_out(server, dest, tmp_path / "Copies", "show_abcdef123456")
    target.remove_found(server, dest, "Radio Booth", show)  # its breaks go; the playlist stays
    assert done.playlist_key in server.playlists and not done.folder.exists()
    with pytest.raises(PlexError, match="breaks aren't in"):
        target.find_show(server, dest, "show_abcdef123456")


def test_an_older_server_answering_create_with_nothing_has_its_playlist_found(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    server = Server(watched={dest: 1})
    server.add("s1", "One")
    server.add("s2", "Two")
    post = server.post
    server.post = lambda m, p: (post(m, p), {})[1]
    done = target.deliver(server, make_show(tmp_path), None, dest, sleep=lambda s: None)
    assert done.playlist_key == "pl1"


# Setting up


def test_engine_reads_a_subsonic_setup(tmp_path, monkeypatch):
    for env in ("SUBSONIC_URL", "SUBSONIC_USER", "SUBSONIC_PASSWORD", "BOOTH_BREAKS_DIR", "BOOTH_SOURCE"):
        monkeypatch.delenv(env, raising=False)
    settings = {
        "music_source": "subsonic",
        "subsonic_url": "http://nash:4533",
        "subsonic_user": "thomas",
        "subsonic_password": "pw",
        "subsonic_kind": "navidrome",
        "breaks_dir": str(tmp_path),
    }
    assert engine.subsonic_mode(settings) and not engine.folder_mode(settings)
    found, missing, folders = engine.needs(settings)
    assert missing == [] and folders == [str(tmp_path)] and found["music"] is None
    assert engine.needs(settings | {"subsonic_password": ""})[1] == ["SUBSONIC_PASSWORD"]
    server = engine.music_server(settings)
    assert server.name == "Navidrome" and server.target is target and server.library is None
    assert engine.server_name(settings) == "Navidrome" and engine.server_name({}) == "Plex"
    monkeypatch.setenv("SUBSONIC_PASSWORD", "from-env")  # the environment wins, as for Plex
    assert engine.subsonic_settings(settings)[0]["password"] == "from-env"


def test_break_sizes_are_the_breaks_and_archived_shows(tmp_path):
    (tmp_path / "2026-11-03-show-abc123").mkdir()
    (tmp_path / "2026-11-03-show-abc123" / "01.mp3").write_bytes(b"x" * 10)
    (tmp_path / "2026-11-03-show-abc123" / ".booth-show.json").write_text("{}")
    (tmp_path / "Archive").mkdir()
    (tmp_path / "Archive" / "Show.mp3").write_bytes(b"x" * 20)
    (tmp_path / "Albums").mkdir()  # breaks share a music folder: its albums aren't breaks
    (tmp_path / "Albums" / "song.mp3").write_bytes(b"x" * 30)
    assert engine.break_sizes(tmp_path) == {10, 20}
    assert engine.break_sizes(tmp_path / "nope") == set()


def test_desks_say_shows_go_to_a_subsonic_server(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTH_CONFIG", str(tmp_path / "config.json"))
    settings = {
        "server": "https://my.radiobooth.fm",
        "device_token": "t",
        "music_source": "subsonic",
        "subsonic_url": "http://nash:4533",
        "subsonic_user": "thomas",
        "subsonic_password": "pw",
        "breaks_dir": str(tmp_path),
    }
    config.save(settings)

    class Link:
        def __init__(self, server, token):
            self.delivers_to = None

    from radiobooth import link as link_module

    monkeypatch.setattr(link_module, "Link", Link)
    monkeypatch.setattr(engine, "Link", Link)
    found, _ = engine.desks(settings, print, lambda s, t: Link(s, t))
    assert found[0][0].delivers_to == "subsonic"


@pytest.fixture
def navidrome(monkeypatch, tmp_path):
    monkeypatch.setenv("BOOTH_CONFIG", str(tmp_path / "cfg" / "config.json"))
    server = Server(
        folders=[{"id": 1, "name": "Music"}, {"id": 2, "name": "Jazz"}, {"id": 3, "name": "Radio Booth"}]
    )
    server.base_url, server.user, server.password = "http://nash:4533", "thomas", "pw"

    def connect(url, user, password):
        if password != "pw":
            raise SetupError("Your music server didn't accept that user name and password.")
        return server, subsonic.music_folders(server)

    monkeypatch.setattr(websetup, "connect_subsonic", connect)
    return server


def test_setting_up_navidrome_on_the_page(navidrome, tmp_path):
    saved = []
    setup = websetup.WebSetup(lambda: "", "linus", on_saved=lambda: saved.append(1))
    with pytest.raises(SetupError, match="didn't accept"):
        setup.start_subsonic("nash:4533", "thomas", "nope")
    setup.start_subsonic("nash:4533", "thomas", "pw")
    assert setup.state() | {"error": ""} == {
        "step": "library",
        "error": "",
        "sign_in_url": "",
        "choices": ["Music", "Jazz", "All of them"],
        "folder_hint": "",
        "kind": "subsonic",
        "current": "",
    }
    setup.choose(0)
    assert setup.step == "folder" and "'Radio Booth' library in Navidrome" in setup.folder_hint
    with pytest.raises(SetupError, match="isn't reachable"):
        setup.use_folder(str(tmp_path / "not-there"))  # its library's folder: it must be there already
    (tmp_path / "rb").mkdir()
    setup.use_folder(str(tmp_path / "rb"))
    assert setup.step == "done" and saved == [1]
    settings = config.load()
    assert {k: settings[k] for k in settings if k != "plex_client_id"} == {
        "subsonic_url": "http://nash:4533",
        "subsonic_user": "thomas",
        "subsonic_password": "pw",
        "subsonic_kind": "navidrome",
        "music_library": "Music",
        "breaks_library": "Radio Booth",
        "breaks_dir": str(tmp_path / "rb"),
        "music_source": "subsonic",
    }
    assert websetup.music_ready(settings)


def test_setting_up_navidrome_with_one_library_makes_the_breaks_folder(navidrome, tmp_path):
    navidrome.folders = [{"id": 1, "name": "Music"}]
    setup = websetup.WebSetup(lambda: "", "linus", on_saved=lambda: None)
    setup.start_subsonic("nash:4533", "thomas", "pw")
    assert setup.step == "folder" and "inside your music folder" in setup.folder_hint
    with pytest.raises(SetupError, match="isn't reachable"):  # a share that isn't connected: never made here
        setup.use_folder(str(tmp_path / "music" / "Radio Booth"))
    assert not (tmp_path / "music").exists()
    (tmp_path / "music").mkdir()
    setup.use_folder(str(tmp_path / "music" / "Radio Booth"))  # made, inside the music folder
    settings = config.load()
    assert settings["breaks_library"] is None and settings["music_library"] == "Music"
    assert (tmp_path / "music" / "Radio Booth").is_dir()


def test_booth_setup_asks_for_navidrome(navidrome, tmp_path):
    (tmp_path / "rb").mkdir()
    answers = iter(["nash:4533", "thomas", "nash:4533", "thomas", "3", str(tmp_path / "rb")])
    passwords = iter(["nope", "pw"])
    said = []
    got = setup_flow.subsonic_step(
        {}, ask=lambda q: (said.append(q), next(answers))[1], secret=lambda q: next(passwords)
    )
    assert got["music_source"] == "subsonic" and got["music_library"] is None  # 3: all of them
    assert got["breaks_library"] == "Radio Booth" and got["breaks_dir"] == str(tmp_path / "rb")


def test_the_page_says_where_shows_go_and_never_the_password(navidrome, tmp_path, monkeypatch):
    from radiobooth import web

    for env in ("SUBSONIC_URL", "SUBSONIC_USER", "SUBSONIC_PASSWORD", "BOOTH_BREAKS_DIR", "BOOTH_SOURCE"):
        monkeypatch.delenv(env, raising=False)
    app = web.App("linus", platform="linux", engine_=engine.Idle())
    app.act("subsonic", {"url": "nash:4533", "user": "thomas", "password": "pw"})
    app.act("choose", {"index": 2})  # all of them
    (tmp_path / "rb").mkdir()
    app.act("folder", {"path": str(tmp_path / "rb")})
    music = app.music(config.load())
    assert music["kind"] == "subsonic" and music["ready"] and music["server_name"] == "Navidrome"
    assert music["subsonic"] == {
        "url": "http://nash:4533",
        "user": "thomas",
        "music": None,
        "library": "Radio Booth",
        "dest": str(tmp_path / "rb"),
    }
    assert "pw" not in json.dumps(app.music(config.load()))
    with pytest.raises(SetupError, match="only for Plex"):
        app.plex_users()


def test_one_unreadable_show_folder_doesnt_hide_the_other_breaks(tmp_path):
    (tmp_path / "2026-11-01-stray-file").write_bytes(b"x")  # a file named like a show folder
    for n, name in enumerate(("2026-11-02-a-abc123", "2026-11-03-b-def456"), 1):
        (tmp_path / name).mkdir()
        (tmp_path / name / "01.mp3").write_bytes(b"x" * 10 * n)
    assert engine.break_sizes(tmp_path) == {10, 20}


def test_a_shared_show_whose_playlist_cant_be_made_public_is_still_delivered(tmp_path):
    class Offline(Server):
        def get(self, method, params=None):
            if method == "updatePlaylist":
                raise SubsonicUnreachable("dropped")
            return super().get(method, params)

    dest = tmp_path / "breaks"
    dest.mkdir()
    server = Offline(watched={dest: 1})
    server.add("s1", "One", suffix="mp3", track=1)
    server.add("s2", "Two", suffix="mp3", track=2)
    done = target.deliver(server, make_show(tmp_path), None, dest, sleep=lambda s: None, public=True)
    assert list(server.playlists) == [done.playlist_key]  # one playlist, found again by its note
    assert target.find_show(server, dest, "show_abcdef123456") is not None


def test_booth_setup_doesnt_keep_a_password_the_server_stopped_taking(server, tmp_path, capsys):
    Fake.users = {"thomas": "new"}
    settings = {
        "music_source": "subsonic",
        "subsonic_url": server,
        "subsonic_user": "thomas",
        "subsonic_password": "old",
        "breaks_dir": str(tmp_path),
    }
    assert setup_flow.current_subsonic(settings) is None
    assert "no longer accepts" in capsys.readouterr().out
    assert setup_flow.current_subsonic(settings | {"subsonic_password": "new"})


def test_run_with_a_library_named_reads_that_library(tmp_path, monkeypatch):
    for env in (
        "SUBSONIC_URL",
        "SUBSONIC_USER",
        "SUBSONIC_PASSWORD",
        "BOOTH_BREAKS_DIR",
        "BOOTH_MUSIC_LIBRARY",
    ):
        monkeypatch.delenv(env, raising=False)
    asked = []

    def build(client, music, library, sizes, state, during_scan):
        asked.append(music)
        return {"tracks": []}, {}

    monkeypatch.setattr(engine.subsonic_source, "build_catalog", build)
    monkeypatch.setattr(engine.history, "annotate", lambda catalog, *a, **k: catalog)
    settings = {
        "music_source": "subsonic",
        "subsonic_url": "http://nash:4533",
        "subsonic_user": "thomas",
        "subsonic_password": "pw",
        "music_library": "Music",
        "breaks_dir": str(tmp_path),
    }
    engine.station(settings, lambda m: None, music="Classical").catalog()
    engine.station(settings, lambda m: None).catalog()
    assert asked == ["Classical", "Music"]


def test_a_password_user_on_a_form_taking_server_still_posts_the_form(server):
    Fake.tokens = False
    client = SubsonicClient(server, "admin", "pw")
    client.post("createPlaylist", {"name": "Show", "songId": ["a", "b"]})
    command, _, params = Fake.seen[-1]
    assert command == "POST" and params["songId"] == ["a", "b"] and not client.tokens


def test_an_unreachable_server_is_said_once(monkeypatch):
    client = SubsonicClient("http://127.0.0.1:9", "admin", "pw", timeout=2)
    asked = []
    real = client.get
    monkeypatch.setattr(
        client, "get", lambda method, params=None: asked.append(method) or real(method, params)
    )
    with pytest.raises(SubsonicUnreachable):
        client.about()
    assert asked == ["getOpenSubsonicExtensions"]  # no second wait on ping


def test_a_server_that_ignores_the_offset_is_read_once(monkeypatch):
    class Stuck(Server):
        def get(self, method, params=None):
            if method == "search3":
                return {"searchResult3": {"song": [self.songs[i] for i in self.songs]}}
            return super().get(method, params)

    server = Stuck(folders=[{"id": 1, "name": "Music"}])
    for n in range(3):
        server.add(f"s{n}", f"Song {n}")
    monkeypatch.setattr(subsonic, "PAGE_SIZE", 3)
    assert len(list(subsonic._songs(server, None))) == 3


def test_a_wrong_address_isnt_taken_for_a_deleted_playlist(tmp_path, delivered):
    server, dest, done = delivered

    def gone(method, params=None):
        raise SubsonicError("no Subsonic API", 404)

    server.get = gone
    with pytest.raises(SubsonicError):
        target.find_show(server, dest, "show_abcdef123456")


def test_a_breaks_folder_that_cant_take_the_note_fails_before_any_playlist(tmp_path, monkeypatch):
    dest = tmp_path / "breaks"
    dest.mkdir()
    server = Server(watched={dest: 1})
    server.add("s1", "One", suffix="mp3", track=1)
    server.add("s2", "Two", suffix="mp3", track=2)

    def refuse(*a, **k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(target, "_note", refuse)
    with pytest.raises(SubsonicError, match="Couldn't write"):
        target.deliver(server, make_show(tmp_path), None, dest, sleep=lambda s: None)
    assert server.playlists == {}


def test_a_note_without_its_playlist_id_finds_the_playlist_by_its_breaks(tmp_path, delivered):
    server, dest, done = delivered
    folder = done.folder
    note = json.loads((folder / target.NOTE).read_text())
    (folder / target.NOTE).write_text(json.dumps(note | {"playlist_key": None}))
    found = target.find_show(server, dest, "show_abcdef123456")
    assert found.playlist_key == done.playlist_key and len(found.items) == 4


def test_a_server_that_refuses_an_empty_search_is_read_album_by_album():
    class Picky(Server):
        def get(self, method, params=None):
            if method == "search3" and not (params or {}).get("query"):
                raise SubsonicError("required parameter missing", code=10)
            return super().get(method, params)

    server = Picky()
    server.add("s1", "One")
    built, _ = subsonic.build_catalog(server)
    assert [t["id"] for t in built["tracks"]] == ["s1"]


def test_booth_setup_for_plex_doesnt_keep_a_navidrome_setup(tmp_path, monkeypatch):
    settings = {
        "music_source": "subsonic",
        "plex_url": "http://nash:32400",
        "plex_token": "tok",
        "music_library": "Music",
        "breaks_library": "Radio Booth",
        "breaks_dir": str(tmp_path),
    }
    monkeypatch.setattr(setup_flow, "still_signed_in", lambda *a: True)
    asked = []

    def stop(*a, **k):
        raise SystemExit("signing in")

    monkeypatch.setattr(setup_flow.onboard, "sign_in", stop)
    with pytest.raises(SystemExit, match="signing in"):
        setup_flow.plex_step(settings, ask=lambda q: asked.append(q) or "y", open_browser=False)
    assert not any("Keep it?" in q for q in asked)


def test_booth_deliver_sends_a_show_to_navidrome(tmp_path, monkeypatch, capsys):
    from radiobooth import cli

    dest = tmp_path / "breaks"
    dest.mkdir()
    server = Server(watched={dest: 1})
    server.add("s1", "One", suffix="mp3", track=1)
    server.add("s2", "Two", suffix="mp3", track=2)
    settings = {
        "music_source": "subsonic",
        "subsonic_url": "http://nash:4533",
        "subsonic_user": "thomas",
        "subsonic_password": "pw",
        "subsonic_kind": "navidrome",
        "breaks_dir": str(dest),
    }
    for env in ("SUBSONIC_URL", "SUBSONIC_USER", "SUBSONIC_PASSWORD", "BOOTH_BREAKS_DIR", "BOOTH_SOURCE"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setattr(config, "load", lambda: settings)
    monkeypatch.setattr(engine, "SubsonicClient", lambda *a, **k: server)
    monkeypatch.setattr(cli, "remember", lambda *a: None)
    args = cli.argparse.Namespace(show=str(make_show(tmp_path)), library=None, dest=None)
    assert cli.deliver(args) == 0
    assert len(server.playlists) == 1 and "is in Navidrome" in capsys.readouterr().err


def test_a_new_librarys_first_scan_holds_the_show_until_its_waited_long_enough():
    server = Server()
    server.add("s1", "One")
    server.scanning, server.last_scan = True, None
    with pytest.raises(SubsonicScanning, match="still reading your music library"):
        subsonic.build_catalog(server)
    assert len(subsonic.build_catalog(server, during_scan=True)[0]["tracks"]) == 1
    server.last_scan = "2026-12-01T05:00:00Z"  # a later scan: what's there already is the library
    assert len(subsonic.build_catalog(server)[0]["tracks"]) == 1


def test_a_server_sending_fewer_songs_than_asked_is_read_to_the_end(monkeypatch):
    server = Server()
    for n in range(7):
        server.add(f"s{n}", f"Song {n}")
    server.page_cap = 2
    assert len(subsonic.build_catalog(server)[0]["tracks"]) == 7


def test_booth_deliver_stops_when_the_breaks_folder_isnt_there(tmp_path, monkeypatch, capsys):
    from radiobooth import cli

    settings = {
        "music_source": "subsonic",
        "subsonic_url": "http://nash:4533",
        "subsonic_user": "thomas",
        "subsonic_password": "pw",
        "breaks_dir": str(tmp_path / "share" / "Radio Booth"),
    }
    for env in ("SUBSONIC_URL", "SUBSONIC_USER", "SUBSONIC_PASSWORD", "BOOTH_BREAKS_DIR", "BOOTH_SOURCE"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setattr(config, "load", lambda: settings)
    args = cli.argparse.Namespace(show=str(tmp_path / "show"), library=None, dest=None)
    assert cli.deliver(args) == 1
    assert "is the share mounted" in capsys.readouterr().err and not (tmp_path / "share").exists()


def test_sharing_with_a_plex_user_is_refused_on_navidrome(monkeypatch, capsys):
    from radiobooth import commands

    settings = {"music_source": "subsonic", "subsonic_kind": "navidrome"}
    monkeypatch.delenv("BOOTH_SOURCE", raising=False)
    monkeypatch.setattr(config, "load", lambda: settings)
    monkeypatch.setattr(commands, "make_app", lambda: object())
    monkeypatch.setattr(commands, "person_for", lambda name: ("p1", "Sam"))
    args = commands.argparse.Namespace(action="plex", name="Sam", user="Jen", nobody=False)
    assert commands.people(args) == 1
    assert "public, for everyone with an account there" in capsys.readouterr().out


def test_a_list_of_one_sent_as_the_item_itself_is_still_read():
    class Classic(Server):
        def get(self, method, params=None):
            reply = super().get(method, params)
            if method == "getMusicFolders":
                return {"musicFolders": {"musicFolder": self.folders[0]}}
            if method == "search3" and reply.get("searchResult3", {}).get("song"):
                return {"searchResult3": {"song": reply["searchResult3"]["song"][0]}}
            return reply

    server = Classic()
    server.add("s1", "Single")
    assert subsonic.music_folders(server) == [{"id": "1", "name": "Music"}]
    assert [t["id"] for t in subsonic.build_catalog(server)[0]["tracks"]] == ["s1"]


def test_a_download_cut_off_by_the_network_says_the_server_stopped_answering(server, tmp_path, monkeypatch):
    class Dropping:
        headers = {"Content-Type": "audio/mpeg"}
        length = None

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            raise ConnectionResetError(104, "reset")

    client = SubsonicClient(server, "admin", "pw")
    monkeypatch.setattr(subsonic.urllib.request, "urlopen", lambda *a, **k: Dropping())
    with pytest.raises(SubsonicUnreachable, match="stopped answering"):
        client.download("s1", tmp_path / "s1.mp3")


def test_setup_doesnt_save_a_folder_for_a_sign_in_replaced_in_another_window(navidrome, tmp_path):
    setup = websetup.WebSetup(lambda: "", "linus", on_saved=lambda: None)
    setup.start_subsonic("nash:4533", "thomas", "pw")
    first = setup._subsonic
    setup._subsonic = Server()  # another window signs in meanwhile (to another server)
    with pytest.raises(SetupError):
        setup._save_subsonic(tmp_path, first)


def test_a_server_that_times_out_before_answering_a_download_is_unreachable(server, tmp_path, monkeypatch):
    def slow(*a, **k):
        raise TimeoutError("timed out")

    monkeypatch.setattr(subsonic.urllib.request, "urlopen", slow)
    with pytest.raises(SubsonicUnreachable):
        SubsonicClient(server, "admin", "pw").download("s1", tmp_path / "s1.mp3")


def test_setup_says_why_a_server_refused_a_sign_in_it_doesnt_take(monkeypatch):
    def refuse(self):
        raise SubsonicAuthError("Your music server refused Radio Booth's sign-in (no tokens).", code=42)

    monkeypatch.setattr(SubsonicClient, "about", refuse)
    with pytest.raises(SetupError, match="no tokens"):
        websetup.connect_subsonic("nash:4533", "thomas", "pw")

    def proxy(self):
        raise SubsonicAuthError(status=401)

    monkeypatch.setattr(SubsonicClient, "about", proxy)
    with pytest.raises(SetupError, match="proxy"):
        websetup.connect_subsonic("nash:4533", "thomas", "pw")


def test_a_collection_check_reads_the_library_without_noting_history(tmp_path, monkeypatch):
    for env in (
        "SUBSONIC_URL",
        "SUBSONIC_USER",
        "SUBSONIC_PASSWORD",
        "BOOTH_BREAKS_DIR",
        "BOOTH_MUSIC_LIBRARY",
    ):
        monkeypatch.delenv(env, raising=False)
    server = Server()
    server.add("s1", "One")
    monkeypatch.setattr(engine, "SubsonicClient", lambda *a, **k: server)
    noted = []
    monkeypatch.setattr(engine.history, "annotate", lambda catalog, *a, **k: noted.append(1) or catalog)
    settings = {
        "music_source": "subsonic",
        "subsonic_url": "http://nash:4533",
        "subsonic_user": "thomas",
        "subsonic_password": "pw",
        "breaks_dir": str(tmp_path),
    }
    station = engine.station(settings, lambda m: None)
    assert [t["id"] for t in station.look()["tracks"]] == ["s1"] and noted == []


def test_a_show_can_pick_a_navidrome_library(tmp_path, monkeypatch):
    from radiobooth.sources.plex import LibraryGone

    for env in (
        "SUBSONIC_URL",
        "SUBSONIC_USER",
        "SUBSONIC_PASSWORD",
        "BOOTH_BREAKS_DIR",
        "BOOTH_MUSIC_LIBRARY",
    ):
        monkeypatch.delenv(env, raising=False)
    server = Server(
        folders=[{"id": 1, "name": "Music"}, {"id": 2, "name": "Jazz"}, {"id": 3, "name": "Radio Booth"}]
    )
    server.add("s1", "One", folder=1)
    server.add("j1", "Blue", folder=2)
    monkeypatch.setattr(engine, "SubsonicClient", lambda *a, **k: server)
    monkeypatch.setattr(engine.history, "annotate", lambda catalog, *a, **k: catalog)
    settings = {
        "music_source": "subsonic",
        "subsonic_url": "http://nash:4533",
        "subsonic_user": "thomas",
        "subsonic_password": "pw",
        "music_library": "Music",
        "breaks_library": "Radio Booth",
        "breaks_dir": str(tmp_path),
    }
    station = engine.station(settings, lambda m: None)
    station.libraries.read()  # what the check-ins say, read now rather than on its thread
    assert station.libraries.read() == {"libraries": ["Music", "Jazz"], "library": "Music"}
    assert [t["id"] for t in station.catalog()["tracks"]] == ["s1"]
    assert [t["id"] for t in station.catalog(library_asked="Jazz")["tracks"]] == ["j1"]
    with pytest.raises(LibraryGone):
        station.catalog(library_asked="Classical")

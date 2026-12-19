"""Apple Music (the Music app on a Mac), against a fake Music app: everything but osascript itself, which
needs a Mac (see docs/apple-music-testing.md for what to try on a real one)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from test_render import tone
from test_subsonic import make_show

from radiobooth import archive, config, engine, setup_flow, websetup
from radiobooth.catalog import check
from radiobooth.onboard import SetupError
from radiobooth.sources import applemusic
from radiobooth.sources.applemusic import MusicApp, MusicAuthError, MusicError, MusicNotFound
from radiobooth.sources.plex import LibraryGone, PlexAuthError, PlexUnreachable
from radiobooth.targets import applemusic as target


class FakeMusic:
    """The Music app's library and playlists, answering SCRIPT's ops as the real one would (as far as the
    tests need). `cut_short`: how many times a new or refilled playlist loses its last item soon after (the
    iCloud Music Library quirk). `refused`: macOS says no to Radio Booth controlling Music."""

    def __init__(self, cut_short=0, refused=False):
        self.tracks: dict[str, dict] = {}
        self.playlists: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self.cut_short, self.refused = cut_short, refused
        self.n = 0

    def _id(self) -> str:
        self.n += 1
        return f"{self.n:016X}"

    def song(self, pid: str, title: str, artist: str = "The Band", location: Path | None = None, **more):
        self.tracks[pid] = {
            "persistentID": pid,
            "name": title,
            "artist": artist,
            "album": "Album",
            "duration": 2.5,
            "mediaKind": "song",
            "class": "fileTrack",
            "location": str(location) if location else None,
            **more,
        }

    def __call__(self, op: str, args: dict):
        self.calls.append((op, args))
        if self.refused:
            raise MusicAuthError()
        return getattr(self, f"op_{op}")(**args)

    def _shorten(self, playlist: dict) -> None:
        if self.cut_short:
            self.cut_short -= 1
            playlist["pending_cut"] = True

    def op_about(self):
        return {"version": "1.6.2", "tracks": len(self.tracks)}

    def op_tracks(self, columns):
        rows = list(self.tracks.values())
        return {c: [r.get(c) for r in rows] for c in columns}

    def op_add(self, paths):
        out = []
        for p in paths:
            same = next((t for t in self.tracks.values() if t.get("location") == p), None)
            if same:
                out.append(same["persistentID"])
                continue
            if not Path(p).is_file():
                out.append(None)
                continue
            pid = self._id()
            self.song(pid, Path(p).stem, "Radio Booth DJ", Path(p), genre="Radio Booth")
            out.append(pid)
        return out

    def op_make_playlist(self, name, ids):
        pid = self._id()
        have = [i for i in ids if i in self.tracks]
        self.playlists[pid] = {"name": name, "ids": have}
        self._shorten(self.playlists[pid])
        return {"id": pid, "name": name, "missing": [i for i in ids if i not in self.tracks]}

    def _get(self, pid):
        if pid not in self.playlists:
            raise MusicNotFound("That's not in the Music app any more.")
        return self.playlists[pid]

    def op_fill_playlist(self, id, ids):
        playlist = self._get(id)
        playlist["ids"] = [i for i in ids if i in self.tracks]
        self._shorten(playlist)
        return {"missing": [i for i in ids if i not in self.tracks]}

    def op_playlist(self, id):
        playlist = self._get(id)
        if playlist.pop("pending_cut", False):
            playlist["ids"] = playlist["ids"][:-1]  # iCloud hadn't registered the file: cut short
        rows = [self.tracks[i] for i in playlist["ids"] if i in self.tracks]
        names = ("persistentID", "name", "artist", "albumArtist", "album", "discNumber", "trackNumber")
        cols = {c: [r.get(c) for r in rows] for c in names}
        cols["duration"] = [r.get("duration") for r in rows]
        cols["location"] = [r.get("location") for r in rows]
        return {"name": playlist["name"], "tracks": cols}

    def op_find_playlists(self, name):
        return [k for k, p in self.playlists.items() if p["name"] == name]

    def op_delete_playlist(self, id):
        self._get(id)
        del self.playlists[id]
        return True

    def op_delete_tracks(self, ids):
        gone = 0
        for i in ids:
            if self.tracks.pop(i, None):
                gone += 1
                for p in self.playlists.values():
                    p["ids"] = [x for x in p["ids"] if x != i]
        return gone

    def op_locations(self, ids):
        return {i: (self.tracks[i].get("location") if i in self.tracks else None) for i in ids}

    def op_refresh(self, ids):
        return True


def no_sleep(_s):
    pass


# Talking to the Music app


def test_the_script_is_javascript_node_can_read(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node isn't here to check the script")
    script = tmp_path / "music.js"
    script.write_text(applemusic.SCRIPT)
    assert subprocess.run(["node", "--check", str(script)], capture_output=True).returncode == 0


def test_osascript_errors_say_what_they_mean():
    assert isinstance(
        applemusic.error_from("execution error: Not authorized to send Apple events to Music. (-1743)"),
        MusicAuthError,
    )
    busy = applemusic.error_from("execution error: Error: AppleEvent timed out. (-1712)")
    assert isinstance(busy, PlexUnreachable) and "dialog" in str(busy)
    assert isinstance(applemusic.error_from("execution error: Can't get object. (-1728)"), MusicNotFound)
    other = applemusic.error_from("execution error: Error: Something odd. (-10000)")
    assert other.code == -10000 and "Something odd" in str(other)
    assert isinstance(MusicAuthError(), PlexAuthError)  # so the page asks the listener to fix it


def test_answers_are_read_or_refused():
    assert applemusic.answer('{"ok": [1, 2]}', "x") == [1, 2]
    assert applemusic.answer('{"ok": null}', "x") is None
    with pytest.raises(MusicNotFound):
        applemusic.answer('{"error": "not_found"}', "x")
    with pytest.raises(applemusic.MusicUnreadable):
        applemusic.answer("not json", "x")
    with pytest.raises(applemusic.MusicUnreadable):
        applemusic.answer("[]", "x")


def test_osascript_runs_only_on_a_mac(monkeypatch):
    monkeypatch.setattr(applemusic.sys, "platform", "linux")
    with pytest.raises(PlexUnreachable, match="only on a Mac"):
        applemusic.osascript("about", {})


def test_osascript_is_asked_with_the_script_and_the_request_as_json(monkeypatch):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["timeout"] = cmd, kw["timeout"]
        return subprocess.CompletedProcess(cmd, 0, stdout='{"ok": {"version": "1.6"}}\n', stderr="")

    monkeypatch.setattr(applemusic.sys, "platform", "darwin")
    monkeypatch.setattr(applemusic.subprocess, "run", run)
    assert MusicApp().about() == {"version": "1.6"}
    assert seen["cmd"][:4] == ["/usr/bin/osascript", "-l", "JavaScript", "-e"]
    assert seen["cmd"][4] == applemusic.SCRIPT and json.loads(seen["cmd"][5]) == {"op": "about", "args": {}}

    def refused(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: No. (-1743)\n")

    monkeypatch.setattr(applemusic.subprocess, "run", refused)
    with pytest.raises(MusicAuthError, match="Privacy & Security > Automation"):
        MusicApp().about()

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(applemusic.subprocess, "run", slow)
    with pytest.raises(PlexUnreachable, match="didn't answer in time"):
        MusicApp().about()


# Reading the library


def test_a_music_app_track_becomes_a_catalog_track():
    track = applemusic.to_track(
        {
            "persistentID": "ABCDEF0123456789",
            "name": "Allegro",
            "artist": "Orchestra",
            "albumArtist": "Composer & Orchestra",
            "album": "Symphonies",
            "discNumber": 2,
            "trackNumber": 0,
            "year": 1999,
            "genre": "Classical",
            "composer": "Ludwig van Beethoven",
            "duration": 431.25,
            "rating": 80,
            "ratingKind": "user",
            "compilation": False,
            "mediaKind": "song",
            "cloudStatus": "matched",
            "work": "Symphony No. 5",
            "movement": "Allegro con brio",
            "movementNumber": 1,
            "movementCount": 4,
            "class": "fileTrack",
        }
    )
    assert track == {
        "id": "ABCDEF0123456789",
        "title": "Allegro",
        "artist": "Orchestra",
        "album_artist": "Composer & Orchestra",
        "album": "Symphonies",
        "disc_number": 2,
        "work": "Symphony No. 5",
        "movement": "Allegro con brio",
        "movement_number": 1,
        "movement_count": 4,
        "year": 1999,
        "genres": ["Classical"],
        "composers": ["Ludwig van Beethoven"],
        "duration_ms": 431250,
        "rating": 0.8,
    }
    assert check({"tracks": [track]})[1] == 0


def test_only_songs_the_music_app_can_play_are_tracks():
    song = {"persistentID": "1", "name": "A", "artist": "B", "duration": 3.0}
    assert applemusic.to_track(song)["id"] == "1"
    assert applemusic.to_track(song | {"cloudStatus": "subscription"}) is not None  # added from Apple Music
    assert applemusic.to_track(song | {"cloudStatus": "ineligible"}) is not None  # a file only on this Mac
    for gone in ("removed", "error", "no longer available", "noLongerAvailable", "prerelease"):
        assert applemusic.to_track(song | {"cloudStatus": gone}) is None, gone
    assert applemusic.to_track(song | {"mediaKind": "music video"}) is None
    assert applemusic.to_track(song | {"class": "URLTrack"}) is None
    assert applemusic.to_track(song | {"duration": 0}) is None
    assert applemusic.to_track(song | {"artist": "  "}) is None
    assert applemusic.to_track(song | {"genre": "Radio Booth Archive"}) is None
    # A rating the Music app worked out from the album isn't the listener's; none at all isn't a rating.
    assert "rating" not in applemusic.to_track(song | {"rating": 60, "ratingKind": "computed"})
    assert "rating" not in applemusic.to_track(song | {"rating": 0})
    assert applemusic.to_track(song | {"compilation": True, "year": 0})["compilation"] is True
    assert "year" not in applemusic.to_track(song | {"year": 0})


def test_the_catalog_is_the_library_less_radio_booths_own(tmp_path):
    music = FakeMusic()
    music.song("S1", "One")
    music.song("S2", "Two", cloudStatus="removed")
    music.song("S3", "Three")
    music.song("BRK", "Break 1")
    state: dict = {}
    catalog, skipped = applemusic.build_catalog(MusicApp(runner=music), None, lambda: {"BRK"}, state)
    assert [t["id"] for t in catalog["tracks"]] == ["S1", "S3"] and skipped == 1
    assert catalog["source"] == {"kind": "applemusic", "library": "Apple Music"}
    assert state == {"unused": ["S2"], "scanning": False}
    assert check(catalog)[1] == 0
    assert applemusic.build_catalog(MusicApp(runner=music), "Apple Music")[0]["tracks"]
    with pytest.raises(applemusic.MusicNoSuchLibrary):
        applemusic.build_catalog(MusicApp(runner=music), "Music Library")


def test_an_older_music_app_without_some_details_still_reads():
    music = FakeMusic()
    music.song("S1", "One")
    real = music.op_tracks
    music.op_tracks = lambda columns: real(columns) | {"work": None, "movement": None, "class": None}
    catalog, _ = applemusic.build_catalog(MusicApp(runner=music))
    assert catalog["tracks"][0]["title"] == "One"


# Delivering


@pytest.fixture
def delivered(tmp_path):
    dest = tmp_path / "Music" / "Radio Booth"
    dest.mkdir(parents=True)
    songs = tmp_path / "songs"
    songs.mkdir()
    music = FakeMusic()
    for pid, title in (("s1", "One"), ("s2", "Two")):
        tone(songs / f"{pid}.mp3", "mp3", 2, 440, 0.3)
        music.song(pid, title, location=songs / f"{pid}.mp3", trackNumber=int(pid[1]))
    app = MusicApp(dest, runner=music)
    done = target.deliver(app, make_show(tmp_path), None, dest, sleep=no_sleep)
    return music, app, dest, done


def test_a_show_is_delivered_as_a_playlist_with_its_breaks(delivered):
    music, app, dest, done = delivered
    folder = dest / "2026-11-03-wipers-on-123456"
    assert done.title == "Wipers On" and done.folder == folder and (done.tracks, done.breaks) == (2, 2)
    assert done.left_out == 0
    note = json.loads((folder / target.NOTE).read_text())
    b1, b2 = list(note["breaks"])
    assert note == {
        "show_id": "show_abcdef123456",
        "playlist_key": done.playlist_key,
        "title": "Wipers On",
        "breaks": {b1: "01.mp3", b2: "02.mp3"},
    }
    assert music.playlists[done.playlist_key]["ids"] == [b1, "s1", "s2", b2]
    assert music.tracks[b1]["location"] == str((folder / "01.mp3").resolve())
    # Breaks went into the library before the playlist was made, so iCloud has them by then.
    ops = [op for op, _ in music.calls]
    assert ops.index("add") < ops.index("make_playlist")
    # And Radio Booth's breaks never become songs for later shows.
    assert target.ours(dest) == {b1, b2}
    catalog, _ = applemusic.build_catalog(app, None, lambda: target.ours(dest))
    assert [t["id"] for t in catalog["tracks"]] == ["s1", "s2"]


def test_it_waits_between_adding_breaks_and_making_the_playlist(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic()
    music.song("s1", "One")
    music.song("s2", "Two")
    waits = []
    target.deliver(MusicApp(dest, runner=music), make_show(tmp_path), None, dest, sleep=waits.append)
    assert waits == [target.SETTLE_S, target.SETTLE_S]  # before making it, and before checking it


def test_a_playlist_icloud_cut_short_is_filled_again(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic(cut_short=1)
    music.song("s1", "One")
    music.song("s2", "Two")
    done = target.deliver(MusicApp(dest, runner=music), make_show(tmp_path), None, dest, sleep=no_sleep)
    assert len(music.playlists[done.playlist_key]["ids"]) == 4 and done.left_out == 0
    assert [op for op, _ in music.calls].count("fill_playlist") == 1


def test_a_playlist_that_stays_short_is_kept_and_says_so(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic(cut_short=99)
    music.song("s1", "One")
    music.song("s2", "Two")
    done = target.deliver(MusicApp(dest, runner=music), make_show(tmp_path), None, dest, sleep=no_sleep)
    assert done.playlist_key in music.playlists and done.left_out == 1
    assert [op for op, _ in music.calls].count("fill_playlist") == target.FILLS


def test_songs_gone_from_the_library_are_left_out(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic()
    music.song("s1", "One")  # s2 deleted since the show was planned
    done = target.deliver(MusicApp(dest, runner=music), make_show(tmp_path), None, dest, sleep=no_sleep)
    assert len(music.playlists[done.playlist_key]["ids"]) == 3 and done.left_out == 1


def test_breaks_the_music_app_wont_add_fail_the_delivery(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic()
    music.op_add = lambda paths: [None for _ in paths]
    with pytest.raises(MusicError, match=r"didn't add breaks \['b1', 'b2'\]"):
        target.deliver(MusicApp(dest, runner=music), make_show(tmp_path), None, dest, sleep=no_sleep)
    assert not music.playlists


def test_a_retried_delivery_finds_its_breaks_already_in_the_library(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic()
    music.song("s1", "One")
    music.song("s2", "Two")
    app, show = MusicApp(dest, runner=music), make_show(tmp_path)
    first = target.deliver(app, show, None, dest, sleep=no_sleep)
    del music.playlists[first.playlist_key]
    target.deliver(app, show, None, dest, sleep=no_sleep)
    assert sum(1 for t in music.tracks.values() if t.get("genre") == "Radio Booth") == 2


def test_a_delivered_show_is_found_copied_mixed_and_removed(tmp_path, delivered):
    music, app, dest, done = delivered
    show = target.find_show(app, dest, "show_abcdef123456")
    assert show.playlist_key == done.playlist_key and show.title == "Wipers On"
    items = target.songs(show)
    assert [(s.kind, s.label, s.ext) for s in items] == [
        ("break", "01", ".mp3"),
        ("song", "The Band - One", ".mp3"),
        ("song", "The Band - Two", ".mp3"),
        ("break", "02", ".mp3"),
    ]
    assert items[0].local == done.folder / "01.mp3" and items[1].part_key == "s1"
    copy = target.copy_out(app, dest, tmp_path / "Copies", "show_abcdef123456")
    assert copy.files == 4 and copy.missing == 0
    made = target.one_file(app, dest, tmp_path / "Copies", "show_abcdef123456")
    assert made.path.name == "Wipers On.mp3" and made.missing == 0
    assert target.shows_here(dest, {"show_abcdef123456": "Wipers On", "show_other00000": "x"}) == {
        "show_abcdef123456"
    }
    breaks = list(show.breaks)
    target.remove_found(app, dest, None, show)
    assert done.playlist_key not in music.playlists and not done.folder.exists()
    assert not set(breaks) & set(music.tracks) and {"s1", "s2"} <= set(music.tracks)  # never their songs


def test_a_song_that_plays_from_icloud_is_left_out_of_a_copy(tmp_path, delivered):
    music, app, dest, _ = delivered
    music.tracks["s2"]["location"] = None  # not downloaded to this Mac
    copy = target.copy_out(app, dest, tmp_path / "Copies", "show_abcdef123456")
    assert copy.files == 3 and copy.missing == 1


def test_a_playlist_deleted_or_changed_isnt_the_show_any_more(tmp_path, delivered):
    music, app, dest, done = delivered
    playlist = music.playlists[done.playlist_key]
    playlist["ids"] = playlist["ids"][1:]  # its first break taken out: a playlist of the listener's now
    show = target.find_show(app, dest, "show_abcdef123456")
    assert show.playlist_key is None
    with pytest.raises(MusicError, match="isn't in the Music app any more"):
        target.copy_out(app, dest, tmp_path / "Copies", "show_abcdef123456")
    target.remove_found(app, dest, None, show)  # its breaks go; the playlist stays
    assert done.playlist_key in music.playlists and not done.folder.exists()
    with pytest.raises(MusicError, match="breaks aren't in"):
        target.find_show(app, dest, "show_abcdef123456")


def test_a_note_without_its_playlist_finds_it_by_name_and_breaks(tmp_path, delivered):
    music, app, dest, done = delivered
    note = done.folder / target.NOTE
    note.write_text(json.dumps(json.loads(note.read_text()) | {"playlist_key": None}))
    assert target.find_show(app, dest, "show_abcdef123456").playlist_key == done.playlist_key


def test_an_archived_show_goes_into_the_library_and_its_playlist_out(tmp_path, delivered, monkeypatch):
    music, app, dest, done = delivered
    monkeypatch.setattr(config, "path", lambda: tmp_path / "home" / "config.json")
    made = archive.archive_plex(
        app, dest, None, tmp_path / "Copies", archive.Old("show_abcdef123456", "Wipers On"), target=target
    )
    assert made.path.parent == dest / archive.ARCHIVE and done.playlist_key not in music.playlists
    noted = json.loads((dest / archive.ARCHIVE / target.ARCHIVE_NOTE).read_text())
    (pid,) = noted.values()
    assert music.tracks[pid]["location"] == str(made.path.resolve())
    assert target.ours(dest) == {pid}  # never a song for later shows
    # Taken out of the archive folder: out of the library too, at the next refresh.
    made.path.unlink()
    target.refresh(app)
    assert (
        pid not in music.tracks
        and json.loads((dest / archive.ARCHIVE / target.ARCHIVE_NOTE).read_text()) == {}
    )


# The engine and setup


def test_engine_reads_an_apple_music_setup(tmp_path, monkeypatch):
    for env in ("BOOTH_BREAKS_DIR", "BOOTH_SOURCE"):
        monkeypatch.delenv(env, raising=False)
    settings = {"music_source": "applemusic", "breaks_dir": str(tmp_path)}
    assert engine.applemusic_mode(settings) and not engine.subsonic_mode(settings)
    assert not engine.plex_mode(settings) and engine.plex_mode({})
    found, missing, folders = engine.needs(settings)
    assert missing == [] and folders == [str(tmp_path)]
    assert engine.needs({"music_source": "applemusic"})[1] == ["BOOTH_BREAKS_DIR"]
    server = engine.music_server(settings)
    assert server.name == "Apple Music" and server.target is target and server.library is None
    assert server.client.dest == tmp_path and engine.server_name(settings) == "Apple Music"
    assert engine.music_server({"music_source": "applemusic"}) is None


def test_a_station_reads_delivers_and_says_its_one_library(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "path", lambda: tmp_path / "home" / "config.json")
    for env in ("BOOTH_BREAKS_DIR", "BOOTH_SOURCE"):
        monkeypatch.delenv(env, raising=False)
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic()
    music.song("s1", "One")
    music.song("s2", "Two")
    monkeypatch.setattr(applemusic, "osascript", music)
    monkeypatch.setattr(target, "SETTLE_S", 0)
    monkeypatch.setattr(target.deliver, "__kwdefaults__", target.deliver.__kwdefaults__ | {"settle": 0})
    logged = []
    station = engine.station({"music_source": "applemusic", "breaks_dir": str(dest)}, logged.append)
    catalog = station.catalog()
    assert [t["id"] for t in catalog["tracks"]] == ["s1", "s2"]
    assert station.catalog(library_asked="Apple Music")["tracks"]
    with pytest.raises(LibraryGone):
        station.catalog(library_asked="Music Library")
    assert station.libraries.read() == {"libraries": ["Apple Music"], "library": "Apple Music"}
    assert station.deliver(make_show(tmp_path)) == "Wipers On"
    assert [t["id"] for t in station.catalog()["tracks"]] == ["s1", "s2"]  # its breaks aren't songs
    assert station.look()["tracks"]


def test_a_refusal_from_macos_asks_the_listener_to_fix_it(tmp_path, monkeypatch):
    monkeypatch.setattr(applemusic, "osascript", FakeMusic(refused=True))
    refused = []
    station = engine.station(
        {"music_source": "applemusic", "breaks_dir": str(tmp_path)},
        lambda m: None,
        on_plex_refused=lambda: refused.append(True),
    )
    with pytest.raises(PlexAuthError):
        station.catalog()
    assert refused == [True]


def test_check_ins_say_shows_go_to_apple_music(tmp_path, monkeypatch):
    from radiobooth.link import Link

    monkeypatch.setattr(config, "path", lambda: tmp_path / "home" / "config.json")
    settings = {
        "music_source": "applemusic",
        "breaks_dir": str(tmp_path),
        "server": "https://booth.example",
        "device_token": "t",
    }
    (out, _people) = engine.desks(settings, lambda m: None, lambda server, token: Link(server, token))
    assert out[0][0].delivers_to == "applemusic"


def test_setup_on_the_command_line(tmp_path, monkeypatch):
    music = FakeMusic()
    monkeypatch.setattr(websetup, "default_music_breaks", lambda home=None: tmp_path / "Radio Booth")
    answers = iter([""])
    settings = setup_flow.apple_music_step({}, ask=lambda q: next(answers), app=MusicApp(runner=music))
    assert settings == {
        "music_source": "applemusic",
        "breaks_dir": str(tmp_path / "Radio Booth"),
        "music_library": None,
        "breaks_library": None,
    }
    assert (tmp_path / "Radio Booth").is_dir() and music.calls[0][0] == "about"
    assert setup_flow.current_apple_music(settings).startswith("Apple Music is already set up")


def test_setup_says_when_macos_says_no(tmp_path):
    answers = iter(["n"])
    with pytest.raises(SetupError, match="Automation"):
        setup_flow.apple_music_step(
            {}, ask=lambda q: next(answers), app=MusicApp(runner=FakeMusic(refused=True))
        )


def test_apple_music_is_offered_only_on_a_mac(monkeypatch):
    assert "applemusic" in setup_flow.sources("darwin")
    assert "applemusic" not in setup_flow.sources("win32") and "applemusic" not in setup_flow.sources("linux")
    monkeypatch.setattr(websetup.sys, "platform", "linux")
    with pytest.raises(SetupError, match="only on a Mac"):
        websetup.connect_music()


def test_setup_on_the_page(tmp_path, monkeypatch):
    import threading

    monkeypatch.setattr(config, "path", lambda: tmp_path / "home" / "config.json")
    monkeypatch.setattr(websetup, "default_music_breaks", lambda home=None: tmp_path / "Radio Booth")
    saved = threading.Event()
    setup = websetup.WebSetup(lambda: "", "", on_saved=saved.set)
    setup.music_app = lambda: MusicApp(runner=FakeMusic())
    setup.start_apple_music()
    assert saved.wait(5) and setup.state()["step"] == "done"
    now = config.load()
    assert now["music_source"] == "applemusic" and now["breaks_dir"] == str(tmp_path / "Radio Booth")
    assert websetup.music_ready(now)

    refused = websetup.WebSetup(lambda: "", "", on_saved=lambda: None)
    refused.music_app = lambda: MusicApp(runner=FakeMusic(refused=True))
    refused.start_apple_music()
    for _ in range(100):
        if refused.state()["step"] == "idle":
            break
        threading.Event().wait(0.05)
    assert "Automation" in refused.state()["error"]

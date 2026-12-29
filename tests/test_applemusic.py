"""Apple Music (the Music app on a Mac), against a fake Music app: everything but osascript itself, which
needs a Mac (engineer PR #88 lists what to try on a real one)."""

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
    iCloud Music Library quirk). `refused`: macOS says no to Radio Booth controlling Music. `media`: "Copy
    files to Music Media folder when adding to Library" is on, copying added files into this folder."""

    def __init__(self, cut_short=0, refused=False, media: Path | None = None):
        self.tracks: dict[str, dict] = {}
        self.playlists: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self.cut_short, self.refused, self.media = cut_short, refused, media
        self.stop_adding: int | None = None  # Music stops answering after adding this many files
        self.upload_looks = 0  # looks at a new file's cloud status before it says uploaded
        self.open = True  # the Music app is running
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
        missing = [r["persistentID"] for r in rows if r.get("class") == "fileTrack" and r.get("file_gone")]
        return {c: [r.get(c) for r in rows] for c in columns} | {"missingFiles": missing}

    def op_locations(self, ids):
        return [self.tracks[i].get("location") if i in self.tracks else None for i in ids]

    def op_add(self, paths):
        out = []
        for p in paths:
            same = next(
                (t for t in self.tracks.values() if p in (t.get("location"), t.get("added_from"))), None
            )
            if same:
                out.append(same["persistentID"])
                continue
            if not Path(p).is_file():
                out.append(None)
                continue
            pid = self._id()
            where = Path(p)
            if self.media:
                where = self.media / "Radio Booth DJ" / Path(p).parent.name / f"{pid} {Path(p).name}"
                where.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, where)
            self.song(pid, Path(p).stem, "Radio Booth DJ", where, genre="Radio Booth")
            self.tracks[pid]["added_from"] = p
            self.tracks[pid]["comment"] = _comment(Path(p))
            out.append(pid)
            if self.stop_adding is not None and len(out) >= self.stop_adding:
                return {"ids": out, "stopped": "(-1712)"}
        return {"ids": out, "stopped": None}

    def op_make_playlist(self, name):
        pid = self._id()
        self.playlists[pid] = {"name": name, "ids": []}
        return {"id": pid, "name": name}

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
        cols = {c: [r.get(c) for r in rows] for c in ("persistentID", "name", "artist", "duration")}
        return {"name": playlist["name"], "tracks": cols}

    def op_cloud_status(self, ids=None):
        if ids is None:
            return list({t.get("cloudStatus") for t in self.tracks.values()})
        if self.upload_looks:
            self.upload_looks -= 1
            return ["unknown" for _ in ids]
        return ["uploaded" for _ in ids]

    def op_running(self):
        return self.open

    def op_add_last(self, id, track):
        self._get(id)["ids"].append(track)
        return True

    def op_drop_last(self, id, track, length):
        ids = self._get(id)["ids"]
        if len(ids) != length + 1 or ids[-1] != track:
            return False
        ids.pop()
        return True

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


def _comment(path: Path) -> str | None:
    """A file's comment, as the Music app reads it on adding the file."""
    from mutagen.id3 import ID3

    try:
        found = ID3(path).getall("COMM")
    except Exception:
        return None
    return str(found[0].text[0]) if found else None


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


def cloud_show(tmp_path, music):
    """Deliver a show to a Mac with iCloud Music Library on: (what was delivered, the waits)."""
    dest = tmp_path / "breaks"
    dest.mkdir()
    music.song("s1", "One", cloudStatus="matched")
    music.song("s2", "Two", cloudStatus="subscription")
    waits = []
    done = target.deliver(MusicApp(dest, runner=music), make_show(tmp_path), None, dest, sleep=waits.append)
    return done, waits


def test_the_playlist_waits_until_icloud_has_the_breaks(tmp_path):
    # Made while a break is still uploading, a playlist can take hours to reach the listener's iPhone.
    music = FakeMusic()
    music.upload_looks = 3
    done, waits = cloud_show(tmp_path, music)
    assert waits == [target.SETTLE_S, *[target.POLL_S] * 3, target.SETTLE_S]
    ops = [op for op, _ in music.calls]
    last_look = len(ops) - 1 - ops[::-1].index("cloud_status")
    assert last_look < ops.index("make_playlist")
    assert music.calls[last_look][1]["ids"] == list(target._read_note(done.folder)["breaks"])


def test_an_upload_that_never_ends_doesnt_hold_the_show_back_for_good(tmp_path, caplog):
    music = FakeMusic()
    music.upload_looks = 10_000
    done, waits = cloud_show(tmp_path, music)
    assert done.playlist_key in music.playlists and done.left_out == 0
    assert target.UPLOAD_S <= sum(waits) <= target.UPLOAD_S + target.POLL_S + target.SETTLE_S
    assert "still doesn't have 2" in caplog.text


def slow_show(tmp_path):
    """A show whose breaks were still uploading when its playlist was made."""
    music = FakeMusic()
    music.upload_looks = 10_000
    done, _ = cloud_show(tmp_path, music)
    music.calls.clear()
    return music, MusicApp(runner=music), done, tmp_path / "breaks"


def test_a_playlist_made_mid_upload_is_got_going_once_the_breaks_are_up(tmp_path):
    music, app, done, dest = slow_show(tmp_path)
    before = list(music.playlists[done.playlist_key]["ids"])
    assert target.unstick(app, dest, sleep=no_sleep) == []  # still uploading
    assert music.playlists[done.playlist_key]["ids"] == before
    music.upload_looks = 0
    during = []
    look = lambda s: during.append((s, list(music.playlists[done.playlist_key]["ids"])))  # noqa: E731
    assert target.unstick(app, dest, sleep=look) == ["Wipers On"]
    assert during == [(target.SETTLE_S, [*before, before[0]])]
    assert music.playlists[done.playlist_key]["ids"] == before and set(before) <= set(music.tracks)
    note = target._read_note(done.folder)
    assert "uploading" not in note and "nudge" not in note and note["playlist_key"] == done.playlist_key
    music.calls.clear()
    assert target.unstick(app, dest, sleep=no_sleep) == [] and music.calls == []  # once


def test_a_nudge_cut_short_is_finished_the_next_time(tmp_path):
    music, app, done, dest = slow_show(tmp_path)
    music.upload_looks = 0
    before = list(music.playlists[done.playlist_key]["ids"])

    def closed(_s):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        target.unstick(app, dest, sleep=closed)
    assert len(music.playlists[done.playlist_key]["ids"]) == len(before) + 1
    assert target.unstick(app, dest, sleep=closed) == ["Wipers On"]
    assert music.playlists[done.playlist_key]["ids"] == before


def test_a_playlist_changed_meanwhile_is_left_alone(tmp_path):
    music, app, done, dest = slow_show(tmp_path)
    music.upload_looks = 0
    ids = music.playlists[done.playlist_key]["ids"]
    target.unstick(app, dest, sleep=lambda s: ids.append("s2"))  # the listener added a song just then
    assert ids[-1] == "s2" and "uploading" not in target._read_note(done.folder)


def test_unsticking_never_opens_music_and_gives_up_in_the_end(tmp_path):
    music, app, done, dest = slow_show(tmp_path)
    music.open = False
    assert target.unstick(app, dest, sleep=no_sleep) == []
    assert [op for op, _ in music.calls] == ["running"]
    music.open = True
    late = target._read_note(done.folder)["uploading"] + target.UNSTICK_S
    assert target.unstick(app, dest, sleep=no_sleep, now=lambda: late) == []
    assert "uploading" not in target._read_note(done.folder)


def test_a_playlist_deleted_meanwhile_is_forgotten(tmp_path):
    music, app, done, dest = slow_show(tmp_path)
    music.upload_looks = 0
    del music.playlists[done.playlist_key]
    assert target.unstick(app, dest, sleep=no_sleep) == []
    assert "uploading" not in target._read_note(done.folder)


def test_only_what_was_added_is_dropped_from_a_playlist(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node isn't here to run the script")
    probe = tmp_path / "probe.js"
    probe.write_text(
        applemusic.SCRIPT
        + """
function drop(ids, args) {
  const gone = [];
  const tracks = ids.map(function (id, i) { return {persistentID: function () { return id; }, at: i}; });
  const found = [{tracks: tracks}];
  const Music = {
    userPlaylists: {whose: function () { return found; }},
    delete: function (t) { gone.push(t.at); },
  };
  return [OPS.drop_last(Music, args), gone];
}
console.log(JSON.stringify([
  drop(['a', 'b', 'a'], {id: 'p', track: 'a', length: 2}),
  drop(['a', 'b'], {id: 'p', track: 'a', length: 2}),
  drop(['a', 'b', 'c'], {id: 'p', track: 'a', length: 2}),
]));
"""
    )
    got = subprocess.run(["node", str(probe)], capture_output=True, text=True, check=True)
    assert json.loads(got.stdout) == [[True, [2]], [False, []], [False, []]]


def test_the_station_looks_after_slow_uploads_now_and_then(tmp_path, monkeypatch):
    music, _, done, dest = slow_show(tmp_path)
    music.upload_looks = 0
    monkeypatch.setattr(applemusic, "osascript", music)
    monkeypatch.setattr(target.unstick, "__kwdefaults__", target.unstick.__kwdefaults__ | {"sleep": no_sleep})
    logged = []
    station = engine.station({"music_source": "applemusic", "breaks_dir": str(dest)}, logged.append)
    station.upkeep()
    assert "on its way to your other devices" in logged[-1]
    music.calls.clear()
    station.upkeep()  # not again so soon
    assert music.calls == []


def test_not_knowing_the_cloud_status_never_fails_a_show(tmp_path):
    class Unsure(FakeMusic):
        def op_cloud_status(self, ids=None):
            raise MusicError("no such detail")

    music = Unsure()
    done, waits = cloud_show(tmp_path, music)
    assert done.playlist_key in music.playlists and waits == [target.SETTLE_S, target.SETTLE_S]


def test_breaks_icloud_wont_take_arent_waited_for():
    app = MusicApp(runner=lambda op, args: ["ineligible", "error", "uploaded", "not uploaded", "unknown"])
    assert app.uploading(["a", "b", "c", "d", "e"]) == 2


def test_a_playlist_icloud_cut_short_is_filled_again(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic(cut_short=1)
    music.song("s1", "One")
    music.song("s2", "Two")
    done = target.deliver(MusicApp(dest, runner=music), make_show(tmp_path), None, dest, sleep=no_sleep)
    assert len(music.playlists[done.playlist_key]["ids"]) == 4 and done.left_out == 0
    assert [op for op, _ in music.calls].count("fill_playlist") == 2  # filling it, then again


def test_a_playlist_that_stays_short_is_kept_and_says_so(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic(cut_short=99)
    music.song("s1", "One")
    music.song("s2", "Two")
    done = target.deliver(MusicApp(dest, runner=music), make_show(tmp_path), None, dest, sleep=no_sleep)
    assert done.playlist_key in music.playlists and done.left_out == 1
    assert [op for op, _ in music.calls].count("fill_playlist") == 1 + target.FILLS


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
    music.op_add = lambda paths: {"ids": [None for _ in paths], "stopped": None}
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


def test_a_delivered_show_is_found_and_removed(tmp_path, delivered):
    music, app, dest, done = delivered
    show = target.find_show(app, dest, "show_abcdef123456")
    assert show.playlist_key == done.playlist_key and show.title == "Wipers On"
    assert target.shows_here(dest, {"show_abcdef123456": "Wipers On", "show_other00000": "x"}) == {
        "show_abcdef123456"
    }
    breaks = list(show.breaks)
    target.remove_found(app, dest, None, show)
    assert done.playlist_key not in music.playlists and not done.folder.exists()
    assert not set(breaks) & set(music.tracks) and {"s1", "s2"} <= set(music.tracks)  # never their songs
    assert target.remove(app, dest, None, "show_abcdef123456") is False  # gone already


def test_the_playlist_radio_booth_made_is_the_shows_even_changed_and_goes_on_remove(tmp_path, delivered):
    music, app, dest, done = delivered
    playlist = music.playlists[done.playlist_key]
    playlist["ids"] = playlist["ids"][1:]  # a break taken out (by hand, or iCloud cut it)
    show = target.find_show(app, dest, "show_abcdef123456")
    assert show.playlist_key == done.playlist_key
    target.remove_found(app, dest, None, show)
    assert done.playlist_key not in music.playlists and not done.folder.exists()
    with pytest.raises(MusicError, match="breaks aren't in"):
        target.find_show(app, dest, "show_abcdef123456")


def test_a_playlist_deleted_in_music_leaves_the_show_without_one(tmp_path, delivered):
    music, app, dest, done = delivered
    del music.playlists[done.playlist_key]
    assert target.find_show(app, dest, "show_abcdef123456").playlist_key is None


def test_a_note_without_its_playlist_finds_it_by_name_and_breaks(tmp_path, delivered):
    music, app, dest, done = delivered
    note = done.folder / target.NOTE
    note.write_text(json.dumps(json.loads(note.read_text()) | {"playlist_key": None}))
    assert target.find_show(app, dest, "show_abcdef123456").playlist_key == done.playlist_key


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
    assert station.one_file is None  # playlists only: no file for the phone


def test_shows_in_apple_music_are_playlists_only(tmp_path, monkeypatch):
    from radiobooth.link import Link

    monkeypatch.setattr(config, "path", lambda: tmp_path / "home" / "config.json")
    settings = {"music_source": "applemusic", "breaks_dir": str(tmp_path)}
    assert engine.playlist_only(settings) and not engine.playlist_only({})
    assert archive.where(settings) is None
    wired = settings | {"server": "https://booth.example", "device_token": "t"}
    (out, _people) = engine.desks(wired, lambda m: None, lambda server, token: Link(server, token))
    assert out[0][1].archive is None and out[0][1].one_file is None  # the phone's asks are answered "can't"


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


def test_never_changes_play_counts_or_ratings():
    # Radio Booth only reads the listener's library: it never sets a song's stars, plays, skips or loves in
    # Music (its own play history lives in history.py). Any property assignment in the script fails this.
    import re

    from radiobooth.sources import applemusic

    script = applemusic.SCRIPT
    assert not re.findall(r"\.\w+\s*=(?!=)", script)
    for word in ("playedCount", "playedDate", "skippedCount", "skippedDate", "loved", "disliked"):
        assert word not in script


def test_songs_whose_files_are_missing_are_left_out_unless_icloud_has_them():
    music = FakeMusic()
    music.song("S1", "Here")
    music.song("S2", "Moved away", file_gone=True, cloudStatus="unknown")
    music.song("S3", "Only here", file_gone=True, cloudStatus="ineligible")
    music.song("S4", "In iCloud", file_gone=True, cloudStatus="uploaded")
    catalog, skipped = applemusic.build_catalog(MusicApp(runner=music))
    assert [t["id"] for t in catalog["tracks"]] == ["S1", "S4"] and skipped == 2


def test_the_script_passes_on_being_refused_instead_of_a_missing_detail(tmp_path):
    # columns() leaves out a detail an older Music app lacks, but never hides macOS saying no (or Music
    # not answering) behind it: that has to reach osascript's error output.
    if not shutil.which("node"):
        pytest.skip("node isn't here to run the script")
    probe = tmp_path / "probe.js"
    probe.write_text(
        applemusic.SCRIPT
        + """
function thrower(n) { return function () { const e = new Error('x'); e.errorNumber = n; throw e; }; }
const out = columns({persistentID: () => ['A'], work: thrower(-1728)}, ['persistentID', 'work']);
let refused = 'not thrown';
try { columns({persistentID: () => ['A'], work: thrower(-1743)}, ['persistentID', 'work']); }
catch (e) { refused = e.errorNumber; }
console.log(JSON.stringify({out: out, refused: refused}));
"""
    )
    got = subprocess.run(["node", str(probe)], capture_output=True, text=True, check=True)
    assert json.loads(got.stdout) == {"out": {"persistentID": ["A"], "work": None}, "refused": -1743}


def test_a_failed_check_after_the_playlist_is_made_still_delivers(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic()
    music.song("s1", "One")
    music.song("s2", "Two")

    def busy(id):
        raise applemusic.MusicUnreachable("The Music app didn't answer.")

    music.op_playlist = busy
    done = target.deliver(MusicApp(dest, runner=music), make_show(tmp_path), None, dest, sleep=no_sleep)
    assert list(music.playlists) == [done.playlist_key]


def test_a_retry_takes_out_what_the_first_try_made(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic(cut_short=99)
    music.song("s1", "One")
    music.song("s2", "Two")
    app, show = MusicApp(dest, runner=music), make_show(tmp_path)
    first = target.deliver(app, show, None, dest, sleep=no_sleep)  # its playlist cut short
    second = target.deliver(app, show, None, dest, sleep=no_sleep)
    assert list(music.playlists) == [second.playlist_key] != [first.playlist_key]
    assert sum(1 for t in music.tracks.values() if t.get("genre") == "Radio Booth") == 2


def test_a_failed_delivery_takes_out_what_it_put_in(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic()
    music.song("s1", "One")
    real, takes = music.op_add, iter([True, False])
    music.op_add = lambda paths: real(paths) if next(takes) else {"ids": [None], "stopped": None}
    with pytest.raises(MusicError, match=r"didn't add breaks \['b2'\]"):
        target.deliver(MusicApp(dest, runner=music), make_show(tmp_path), None, dest, sleep=no_sleep)
    assert not any(t.get("genre") == "Radio Booth" for t in music.tracks.values()) and not music.playlists
    assert not list(dest.iterdir())


def test_remove_deletes_the_copies_the_music_app_made_of_the_breaks(tmp_path):
    dest, media = tmp_path / "breaks", tmp_path / "Media"
    dest.mkdir()
    (media / "The Band").mkdir(parents=True)
    music = FakeMusic(media=media)
    music.song("s1", "One", location=media / "The Band" / "one.mp3")
    music.song("s2", "Two")
    (media / "The Band" / "one.mp3").write_bytes(b"song")
    app = MusicApp(dest, runner=music)
    target.deliver(app, make_show(tmp_path), None, dest, sleep=no_sleep)
    assert len(list((media / "Radio Booth DJ").rglob("*.mp3"))) == 2
    assert target.remove(app, dest, None, "show_abcdef123456")
    assert not (media / "Radio Booth DJ").exists()  # the copies, and the folders they leave empty
    assert (media / "The Band" / "one.mp3").exists()  # never the listener's songs


def test_checking_apple_music_again_keeps_the_breaks_folder_it_has(tmp_path, monkeypatch):
    import threading

    monkeypatch.setattr(config, "path", lambda: tmp_path / "home" / "config.json")
    monkeypatch.setattr(websetup, "default_music_breaks", lambda home=None: tmp_path / "Radio Booth")
    chosen = tmp_path / "My breaks"
    config.update(websetup.apple_music_settings(chosen))
    saved = threading.Event()
    setup = websetup.WebSetup(lambda: "", "", on_saved=saved.set)
    setup.music_app = lambda: MusicApp(runner=FakeMusic())
    setup.start_apple_music()
    assert saved.wait(5) and config.load()["breaks_dir"] == str(chosen)


def test_a_playlist_an_error_cut_short_is_taken_out_on_the_retry(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic()
    music.song("s1", "One")
    music.song("s2", "Two")
    app, show = MusicApp(dest, runner=music), make_show(tmp_path)
    real = music.op_fill_playlist

    def stuck(id, ids):
        music.playlists[id]["ids"] = ids[:1]  # Music stopped answering partway
        raise applemusic.MusicUnreachable("The Music app didn't answer.")

    music.op_fill_playlist = stuck
    with pytest.raises(applemusic.MusicUnreachable):
        target.deliver(app, show, None, dest, sleep=no_sleep)
    music.op_fill_playlist = real
    done = target.deliver(app, show, None, dest, sleep=no_sleep)
    assert list(music.playlists) == [done.playlist_key]


def test_the_script_passes_on_being_refused_when_adding_breaks(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node isn't here to run the script")
    probe = tmp_path / "probe.js"
    probe.write_text(
        applemusic.SCRIPT
        + """
function Path(p) { return p; }
function refusing(n) { return {add: function () { const e = new Error('x'); e.errorNumber = n; throw e; }}; }
const odd = OPS.add(refusing(-50), {paths: ['/a.mp3']});
const refused = OPS.add(refusing(-1743), {paths: ['/a.mp3', '/b.mp3']});
console.log(JSON.stringify({odd: odd, refused: refused}));
"""
    )
    got = subprocess.run(["node", str(probe)], capture_output=True, text=True, check=True)
    assert json.loads(got.stdout) == {
        "odd": {"ids": [None], "stopped": None},
        "refused": {"ids": [], "stopped": "(-1743)"},
    }
    music = FakeMusic()
    music.op_add = lambda paths: {"ids": [], "stopped": "(-1743)"}
    with pytest.raises(MusicAuthError):
        MusicApp(runner=music).add([Path("/a.mp3")])


def test_breaks_left_when_music_stops_answering_are_noted_and_marked(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic()
    music.song("s1", "One")
    music.song("s2", "Two")
    music.stop_adding = 1
    real = music.op_delete_tracks

    def busy(ids):
        raise applemusic.MusicUnreachable("The Music app didn't answer.")

    music.op_delete_tracks = busy  # still not answering when Radio Booth tidies up
    app, show = MusicApp(dest, runner=music), make_show(tmp_path)
    with pytest.raises(applemusic.MusicUnreachable):
        target.deliver(app, show, None, dest, sleep=no_sleep)
    added = {k for k, t in music.tracks.items() if t.get("genre") == "Radio Booth"}
    assert len(added) == 1 and target.ours(dest) == added
    assert music.tracks[next(iter(added))]["comment"] == applemusic.BREAK_MARK
    catalog, _ = applemusic.build_catalog(app)  # even without the notes
    assert {t["id"] for t in catalog["tracks"]} == {"s1", "s2"}
    music.stop_adding, music.op_delete_tracks = None, real
    target.deliver(app, show, None, dest, sleep=no_sleep)  # a later try takes the first one out
    assert sum(1 for t in music.tracks.values() if t.get("genre") == "Radio Booth") == 2


def test_a_file_icloud_failed_to_take_still_counts_but_not_a_removed_song():
    music = FakeMusic()
    music.song("S1", "Upload failed", cloudStatus="error")
    music.song("S2", "Upload failed, file gone", cloudStatus="error", file_gone=True)
    music.song("S3", "Removed from Apple Music", cloudStatus="removed", **{"class": "sharedTrack"})
    catalog, skipped = applemusic.build_catalog(MusicApp(runner=music))
    assert [t["id"] for t in catalog["tracks"]] == ["S1"] and skipped == 2


def test_the_script_reads_again_when_the_library_changes_while_it_reads(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node isn't here to run the script")
    probe = tmp_path / "probe.js"
    probe.write_text(
        applemusic.SCRIPT
        + """
let asks = 0;
const ids = [['A', 'B'], ['A', 'X', 'B'], ['A', 'X', 'B'], ['A', 'X', 'B']];
const lib = {
  tracks: {persistentID: function () { return ids[Math.min(asks++, 3)]; },
           name: function () { return asks < 2 ? ['a', 'b'] : ['a', 'x', 'b']; }},
  fileTracks: {persistentID: function () { return []; }, location: function () { return []; }},
};
library = function () { return lib; };
console.log(JSON.stringify(OPS.tracks({}, {columns: ['persistentID', 'name']})));
"""
    )
    got = subprocess.run(["node", str(probe)], capture_output=True, text=True, check=True)
    out = json.loads(got.stdout)
    assert out["persistentID"] == ["A", "X", "B"] and out["name"] == ["a", "x", "b"]


def test_a_part_filled_playlist_a_cut_short_try_left_is_taken_out_on_the_next(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic()
    music.song("s1", "One")
    music.song("s2", "Two")
    app, show = MusicApp(dest, runner=music), make_show(tmp_path)
    first = target.deliver(app, show, None, dest, sleep=no_sleep)
    note = first.folder / target.NOTE
    note.write_text(json.dumps(json.loads(note.read_text()) | {"playlist_key": None}))
    music.playlists[first.playlist_key]["ids"] = music.playlists[first.playlist_key]["ids"][:1]  # cut short
    music.playlists["MINE"] = {"name": "Wipers On", "ids": []}  # the listener's own, empty: never taken
    second = target.deliver(app, show, None, dest, sleep=no_sleep)
    assert set(music.playlists) == {second.playlist_key, "MINE"}


def test_the_next_delivery_tidies_up_a_failed_show_music_didnt_answer_for(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic()
    music.song("s1", "One")
    music.song("s2", "Two")
    app = MusicApp(dest, runner=music)
    real_fill, real_find = music.op_fill_playlist, music.op_playlist

    def busy(*args, **kwargs):
        raise applemusic.MusicUnreachable("The Music app didn't answer.")

    music.op_fill_playlist = music.op_playlist = music.op_delete_tracks = busy  # stuck, tidying up too
    with pytest.raises(applemusic.MusicUnreachable):
        target.deliver(app, make_show(tmp_path), None, dest, sleep=no_sleep)
    (folder,) = dest.iterdir()
    assert json.loads((folder / target.NOTE).read_text())["failed"] is True
    del music.op_delete_tracks
    music.op_fill_playlist, music.op_playlist = real_fill, real_find
    done = target.deliver(
        app, make_show(tmp_path, title="Next", show_id="show_bbbbbb222222"), None, dest, sleep=no_sleep
    )
    assert list(music.playlists) == [done.playlist_key] and not folder.exists()
    assert sum(1 for t in music.tracks.values() if t.get("genre") == "Radio Booth") == 2


def test_a_song_music_wont_put_in_the_playlist_is_left_out(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node isn't here to run the script")
    probe = tmp_path / "probe.js"
    probe.write_text(
        applemusic.SCRIPT
        + """
const put = [];
const Music = {duplicate: function (t) {
  if (t === 'B') { const e = new Error('x'); e.errorNumber = -10000; throw e; }
  put.push(t);
}};
const lib = {tracks: {whose: function (q) { return [q.persistentID]; }}};
console.log(JSON.stringify({missing: fill(Music, lib, {}, ['A', 'B', 'C']), put: put}));
"""
    )
    got = subprocess.run(["node", str(probe)], capture_output=True, text=True, check=True)
    assert json.loads(got.stdout) == {"missing": ["B"], "put": ["A", "C"]}


def test_an_add_that_never_answered_keeps_the_marked_breaks_folder(tmp_path):
    dest = tmp_path / "breaks"
    dest.mkdir()
    music = FakeMusic()
    music.song("s1", "One")

    def hung(paths):
        raise applemusic.MusicUnreachable("The Music app didn't answer.")

    music.op_add = hung
    with pytest.raises(applemusic.MusicUnreachable):
        target.deliver(MusicApp(dest, runner=music), make_show(tmp_path), None, dest, sleep=no_sleep)
    (folder,) = dest.iterdir()  # which breaks went in isn't known: their files stay, marked
    assert _comment(folder / "01.mp3") == applemusic.BREAK_MARK


def test_a_break_is_known_by_its_comment_as_the_music_app_reads_it():
    music = FakeMusic()
    music.song("S1", "One")
    music.song("B1", "Break 1", comment="Radio Booth break\x00")  # as Music said it on a real Mac
    catalog, _ = applemusic.build_catalog(MusicApp(runner=music))
    assert [t["id"] for t in catalog["tracks"]] == ["S1"]

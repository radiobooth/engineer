"""Old shows archived: one MP3 each in an Archive folder, then out of the playlists."""

import json
import time
from datetime import UTC, datetime

import pytest
from test_plex_shows import FOLDER, SHOW, TITLE, PlexWithPlaylists
from test_render import tone

from radiobooth import archive, config
from radiobooth.targets import playlist
from radiobooth.targets import plex as target

DAY = archive.DAY


@pytest.fixture(autouse=True)
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTH_CONFIG", str(tmp_path / "cfg" / "config.json"))


@pytest.fixture
def plex_show(tmp_path):
    """A noted Plex show whose songs are all on the server (Three, which isn't, taken out)."""
    dest = tmp_path / "radiobooth"
    breaks = dest / FOLDER
    breaks.mkdir(parents=True)
    tone(breaks / "01.mp3", "libmp3lame", 3, 220, 0.3, rate=24000)
    tone(breaks / "02.mp3", "libmp3lame", 3, 330, 0.3, rate=24000)
    server = tmp_path / "server"
    server.mkdir()
    files = {
        f"/library/parts/{n}/1/file.flac": tone(server / f"{n}.flac", "flac", 5, 400 + 100 * n, 0.3)
        for n in (1, 2)
    }
    plex = PlexWithPlaylists(files)
    plex.playlists["5555"].pop()
    (breaks / target.NOTE).write_text(json.dumps({"show_id": SHOW, "playlist_key": "5555", "title": TITLE}))
    return plex, dest, tmp_path / "Booth shows" / "Copies"


def old(show_id, made_at, **kw):
    return archive.Old(show_id, show_id, made_at, **kw)


def test_due_is_nothing_while_off_then_the_old_shows_oldest_first_less_those_kept():
    now = 100 * DAY
    shows = [old("a", now - 40 * DAY), old("b", now - 90 * DAY), old("c", now - 5 * DAY), old("k", 0)]
    assert archive.due(shows, {}, now) == []
    assert archive.due(shows, {"archive_days": 0}, now) == []  # not a setting: off
    assert archive.due(shows, {"archive_days": True}, now) == []
    settings = {"archive_days": 30, "kept_shows": ["k"], "archive_skipped": ["x"]}
    assert [s.show_id for s in archive.due(shows, settings, now)] == ["b", "a"]


def test_plex_shows_are_dated_by_their_folder_and_older_ones_named_by_it(tmp_path):
    (tmp_path / FOLDER).mkdir()
    (tmp_path / FOLDER / target.NOTE).write_text(json.dumps({"show_id": SHOW, "title": TITLE}))
    (tmp_path / "2026-10-01-an-older-one-abc123").mkdir()  # from before notes
    (tmp_path / archive.ARCHIVE).mkdir()  # archived shows: not a show folder
    (tmp_path / "2026-10-02-a-file-abc124").write_text("not a folder")
    found = {s.show_id: s for s in archive.plex_shows(tmp_path)}
    assert set(found) == {SHOW, "2026-10-01-an-older-one-abc123"}
    assert found[SHOW].title == TITLE and found[SHOW].noted
    assert datetime.fromtimestamp(found[SHOW].made_at, UTC).date().isoformat() == "2026-11-03"
    assert not found["2026-10-01-an-older-one-abc123"].noted


def test_a_plex_show_is_archived_as_one_file_then_its_playlist_and_breaks_go(plex_show):
    plex, dest, copies = plex_show
    show = next(s for s in archive.plex_shows(dest) if s.show_id == SHOW)
    made = archive.archive_plex(plex, dest, "Radio Booth", copies, show)
    assert made.path == dest / archive.ARCHIVE / f"{TITLE}.mp3" and made.missing == 0
    assert playlist.file_show(made.path) == SHOW
    assert plex.deleted == ["5555"] and "77" in plex.playlists  # the listener's own playlist stays
    assert not (dest / FOLDER).exists()
    assert ("GET", "/library/sections/7/refresh", None) in plex.calls  # so Plex picks the file up
    assert config.load()["archived_shows"] == [SHOW]
    assert archive.plex_shows(dest) == []


def test_a_song_plex_didnt_send_leaves_the_show_a_playlist(plex_show):
    plex, dest, copies = plex_show
    plex.playlists["5555"].append(plex._song(3, "Three", 2, missing=True))  # not on the server
    with pytest.raises(archive.ArchiveError, match="1 of its songs"):
        archive.archive_plex(plex, dest, "Radio Booth", copies, old(SHOW, 0, folder=dest / FOLDER))
    assert plex.deleted == [] and (dest / FOLDER).is_dir()
    assert list((dest / archive.ARCHIVE).glob("*.mp3")) == []


def test_a_show_whose_playlist_is_gone_is_left_alone_and_not_tried_again(plex_show, monkeypatch):
    plex, dest, copies = plex_show
    plex.playlists.pop("5555")
    shows = archive.plex_shows(dest)
    with pytest.raises(archive.Gone):
        archive.archive_plex(plex, dest, "Radio Booth", copies, shows[0])
    assert (dest / FOLDER).is_dir()

    def run(show, progress=None):
        return archive.archive_plex(plex, dest, "Radio Booth", copies, show)

    monkeypatch.setattr(archive, "where", lambda _settings: ((lambda: shows), run))
    logged = []
    assert archive.run_pass({"archive_days": 1}, logged.append) == 0
    assert archive.run_pass(config.load() | {"archive_days": 1}, logged.append) == 0
    assert len(logged) == 1 and "isn't in Plex any more" in logged[0]  # said once
    assert config.load()["archive_skipped"] == [SHOW]


def test_a_one_file_made_already_is_archived_without_mixing_again(plex_show):
    plex, dest, copies = plex_show
    made = target.one_file(plex, dest, copies, SHOW, TITLE)
    plex.files.clear()  # a song fetched again would fail now
    done = archive.archive_plex(plex, dest, "Radio Booth", copies, old(SHOW, 0, folder=dest / FOLDER))
    assert done.path.read_bytes() == made.path.read_bytes() and done.seconds > 0
    assert made.path.exists()  # the listener's own copy stays
    assert plex.deleted == ["5555"]


def test_an_older_show_without_a_note_is_archived_without_writing_one(plex_show, monkeypatch):
    plex, dest, copies = plex_show
    (dest / FOLDER / target.NOTE).unlink()
    seen = []
    monkeypatch.setattr(target, "_note", lambda *a: seen.append(a))
    show = archive.plex_shows(dest)[0]
    assert show.show_id == FOLDER and not show.noted
    made = archive.archive_plex(plex, dest, "Radio Booth", copies, show)
    assert seen == [] and made.path.exists() and plex.deleted == ["5555"]


def test_a_pass_waits_while_a_show_is_being_copied_or_mixed(plex_show, monkeypatch):
    plex, dest, copies = plex_show
    shows = archive.plex_shows(dest)
    monkeypatch.setattr(archive, "where", lambda _s: ((lambda: shows), lambda show: pytest.fail("archived")))
    with playlist.MIXING:
        assert archive.run_pass({"archive_days": 1}, print) == 0
    assert (dest / FOLDER).is_dir()


def test_a_folder_show_is_archived_beside_the_shows_and_its_copies_stay(tmp_path):
    shows = tmp_path / "Booth shows"
    breaks = shows / "breaks" / "Night drive"
    breaks.mkdir(parents=True)
    music = tmp_path / "Music"
    music.mkdir()
    tone(music / "one.flac", "flac", 5, 440, 0.3)
    tone(breaks / "01.mp3", "libmp3lame", 3, 220, 0.3, rate=24000)
    lines = ["#EXTM3U", "#PLAYLIST:Night drive", "#BOOTH-SHOW:show_abc", "breaks/Night drive/01.mp3"]
    (shows / "Night drive.m3u8").write_text("\n".join(lines + ["../Music/one.flac"]) + "\n", encoding="utf-8")
    copy = playlist.copy_out(shows, "show_abc")
    settings = {"archive_days": 7, "music_source": "folder", "music_folder": str(music)}
    settings["shows_folder"] = str(shows)
    assert archive.run_pass(settings, print, now=time.time() + 8 * DAY) == 1
    made = shows.resolve() / archive.ARCHIVE / "Night drive.mp3"
    assert playlist.file_show(made) == "show_abc"
    assert not (shows / "Night drive.m3u8").exists() and not breaks.exists()
    assert copy.folder.is_dir() and (music / "one.flac").exists()
    assert playlist.shows(shows) == []


def test_keep_and_the_lists_stay_short():
    archive.keep("show_a")
    archive.keep("show_b")
    archive.keep("show_a")
    assert config.load()["kept_shows"] == ["show_b", "show_a"]
    archive.keep("show_b", False)
    assert archive.listed(config.load(), "kept_shows") == {"show_a"}


def test_the_archiver_runs_a_pass_after_settling_and_when_poked(monkeypatch):
    passes = []
    monkeypatch.setattr(archive, "run_pass", lambda settings, *a: passes.append(settings))
    a = archive.Archiver(print, load=lambda: {"archive_days": 3}, settle_s=0.01, every_s=60)
    a.start()
    deadline = time.monotonic() + 5
    while not passes and time.monotonic() < deadline:
        time.sleep(0.01)
    a.poke()
    while len(passes) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    a.stop()
    assert passes[:2] == [{"archive_days": 3}] * 2

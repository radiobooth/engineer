"""A show archived: one MP3 in an Archive folder, then out of the playlists."""

import json

import pytest
from test_plex_shows import FOLDER, SHOW, TITLE, PlexWithPlaylists
from test_render import tone

from radiobooth import archive, config
from radiobooth.targets import playlist
from radiobooth.targets import plex as target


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


def test_a_plex_show_is_archived_as_one_file_then_its_playlist_and_breaks_go(plex_show):
    plex, dest, copies = plex_show
    made = archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    assert made.path == dest / archive.ARCHIVE / f"{TITLE}.mp3" and made.missing == 0
    assert playlist.file_show(made.path) == SHOW
    assert plex.deleted == ["5555"] and "77" in plex.playlists  # the listener's own playlist stays
    assert not (dest / FOLDER).exists()
    assert ("GET", "/library/sections/7/refresh", None) in plex.calls  # so Plex picks the file up
    assert config.load()["archived_shows"] == [SHOW]


def test_a_song_plex_didnt_send_leaves_the_show_a_playlist(plex_show):
    plex, dest, copies = plex_show
    plex.playlists["5555"].append(plex._song(3, "Three", 2, missing=True))  # not on the server
    with pytest.raises(archive.ArchiveError, match="1 of its songs"):
        archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    assert plex.deleted == [] and (dest / FOLDER).is_dir()
    assert list((dest / archive.ARCHIVE).glob("*.mp3")) == []


def test_a_one_file_made_already_is_archived_without_mixing_again(plex_show):
    plex, dest, copies = plex_show
    made = target.one_file(plex, dest, copies, SHOW, TITLE)
    plex.files.clear()  # a song fetched again would fail now
    done = archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    assert done.path.read_bytes() == made.path.read_bytes() and done.seconds > 0
    assert made.path.exists()  # the listener's own copy stays
    assert plex.deleted == ["5555"]


def test_a_one_file_made_without_a_song_is_never_archived_as_the_show(plex_show):
    plex, dest, copies = plex_show
    plex.playlists["5555"].append(plex._song(3, "Three", 2, missing=True))  # not on the server
    assert target.one_file(plex, dest, copies, SHOW, TITLE).missing == 1
    with pytest.raises(archive.ArchiveError, match="1 of its songs"):
        archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    assert plex.deleted == [] and (dest / FOLDER).is_dir()


def test_a_show_whose_playlist_is_gone_is_left_alone(plex_show):
    plex, dest, copies = plex_show
    plex.playlists.pop("5555")
    with pytest.raises(archive.ArchiveError, match="isn't in Plex any more"):
        archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    assert (dest / FOLDER).is_dir() and not (dest / archive.ARCHIVE).exists()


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
    settings = {"music_source": "folder", "music_folder": str(music), "shows_folder": str(shows)}
    made = archive.where(settings)(archive.Old("show_abc", ""))
    assert made.path == shows.resolve() / archive.ARCHIVE / "Night drive.mp3"
    assert playlist.file_show(made.path) == "show_abc"
    assert not (shows / "Night drive.m3u8").exists() and not breaks.exists()
    assert copy.folder.is_dir() and (music / "one.flac").exists()
    assert playlist.shows(shows) == [] and config.load()["archived_shows"] == ["show_abc"]


def test_an_archive_stopped_after_its_playlist_went_is_finished(plex_show):
    plex, dest, copies = plex_show
    made = target.one_file(plex, dest, dest / archive.ARCHIVE, SHOW, TITLE)  # its file made, then...
    plex.playlists.pop("5555")  # ...its playlist deleted, and its breaks not
    done = archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    assert done.path == made.path and not (dest / FOLDER).exists()
    assert config.load()["archived_shows"] == [SHOW]


def test_a_one_file_from_before_the_missing_count_is_mixed_again(plex_show):
    from mutagen.id3 import ID3

    plex, dest, copies = plex_show
    made = target.one_file(plex, dest, copies, SHOW, TITLE)
    tags = ID3(str(made.path))
    tags.delall(f"TXXX:{playlist.MISSING_MARK}")  # as an earlier version made it: it can't say it's whole
    tags.save(str(made.path), v2_version=3)
    plex.files.clear()  # so mixing again fails: the earlier file was never taken for the whole show
    with pytest.raises(playlist.PlaylistError, match="songs could be read"):
        archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    assert plex.deleted == [] and (dest / FOLDER).is_dir()


def test_a_folder_show_missing_a_break_stays_a_playlist(tmp_path):
    shows = tmp_path / "Booth shows"
    breaks = shows / "breaks" / "Night drive"
    breaks.mkdir(parents=True)
    music = tmp_path / "Music"
    music.mkdir()
    tone(music / "one.flac", "flac", 5, 440, 0.3)
    tone(breaks / "01.mp3", "libmp3lame", 3, 220, 0.3, rate=24000)
    lines = ["#EXTM3U", "#PLAYLIST:Night drive", "#BOOTH-SHOW:show_abc", "breaks/Night drive/01.mp3"]
    lines += ["../Music/one.flac", "breaks/Night drive/02.mp3"]  # 02 gone
    (shows / "Night drive.m3u8").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(archive.ArchiveError, match="1 of its DJ breaks"):
        archive.archive_folder(shows, archive.Old("show_abc", ""))
    assert (shows / "Night drive.m3u8").exists() and (breaks / "01.mp3").exists()
    assert not (shows / archive.ARCHIVE).exists()


def test_removing_a_show_drops_a_file_a_failed_archive_left(tmp_path):
    shows = tmp_path / "Booth shows"
    breaks = shows / "breaks" / "Night drive"
    breaks.mkdir(parents=True)
    tone(breaks / "01.mp3", "libmp3lame", 3, 220, 0.3, rate=24000)
    tone(tmp_path / "one.flac", "flac", 5, 440, 0.3)
    lines = ["#EXTM3U", "#PLAYLIST:Night drive", "#BOOTH-SHOW:show_abc", "breaks/Night drive/01.mp3"]
    lines.append("../one.flac")
    (shows / "Night drive.m3u8").write_text("\n".join(lines) + "\n", encoding="utf-8")
    left = playlist.one_file(shows, "show_abc", into=shows / archive.ARCHIVE).path
    assert playlist.remove(shows, "show_abc") and not left.exists()

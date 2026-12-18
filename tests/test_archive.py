"""A show archived: one MP3 in an Archive folder, then out of the playlists."""

import json
from pathlib import Path

import pytest
from mutagen.mp3 import MP3
from test_plex_shows import FOLDER, SHOW, TITLE, PlexWithPlaylists
from test_render import tone

from radiobooth import archive, config, engine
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
    assert MP3(str(done.path)).info.length == MP3(str(made.path)).info.length and done.seconds > 0
    assert _chapters(done.path) == _chapters(made.path)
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


def test_a_one_file_made_before_a_song_was_swapped_is_mixed_again(plex_show):
    plex, dest, copies = plex_show
    made = target.one_file(plex, dest, copies, SHOW, TITLE)
    items = plex.playlists["5555"]
    items[1], items[2] = items[2], items[1]  # the listener reordered the playlist in Plex since
    done = archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    assert done.path.read_bytes() != made.path.read_bytes()
    chapters = sorted(MP3(str(done.path)).tags.getall("CHAP"), key=lambda c: c.start_time)
    assert [str(c.sub_frames["TIT2"]) for c in chapters] == [
        "Break 1",
        "The Band - Two",
        "The Band - One",
        "Break 2",
    ]


def test_a_phone_looks_in_the_archive_only_for_an_archived_show(tmp_path, monkeypatch):
    from radiobooth import engine

    seen = []
    real = playlist.made_file
    monkeypatch.setattr(
        playlist, "made_file", lambda folder, show_id: seen.append(folder.name) or real(folder, show_id)
    )
    shows = tmp_path / "Booth shows"
    shows.mkdir()
    settings = {"music_source": "folder", "music_folder": str(tmp_path), "shows_folder": str(shows)}
    st = engine.folder_station(settings, print, None, None, None, "")
    with pytest.raises(playlist.PlaylistError):
        st.one_file("show_abc", "", tmp_path / "phone")
    assert seen == ["Copies"]
    config.update({"archived_shows": ["show_abc"]})
    seen.clear()
    with pytest.raises(playlist.PlaylistError):
        st.one_file("show_abc", "", tmp_path / "phone")
    assert seen == ["Copies", archive.ARCHIVE]


def _chapters(path):
    from mutagen.id3 import ID3

    chapters = sorted(ID3(str(path)).getall("CHAP"), key=lambda c: c.start_time)
    return [(str(c.sub_frames["TIT2"]), c.start_time) for c in chapters]


def test_an_archived_show_is_an_album_of_its_own_on_the_radio_booth_shelf(plex_show):
    from mutagen.id3 import ID3

    plex, dest, copies = plex_show
    made = archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    tags = ID3(str(made.path))
    assert tags.version[:2] == (2, 4)  # keeps the whole day, where 2.3 keeps only the year
    assert str(tags["TPE2"]) == "Radio Booth"  # album artist: every archived show together
    assert str(tags["TALB"]) == TITLE and str(tags["TIT2"]) == TITLE
    assert str(tags["TPE1"]) != "Radio Booth"  # the DJ stays the track's artist
    assert str(tags["TCON"]) == "Radio Booth Archive" and str(tags["TCMP"]) == "0"
    # No history of it here: the day its breaks folder is named for.
    assert str(tags["TDRC"]) == "2026-11-03" and str(tags["TDOR"]) == "2026-11-03"
    assert playlist.file_show(made.path) == SHOW and not playlist.marked_missing(made.path)
    assert len(tags.getall("CHAP")) == 4 and tags.getall("CTOC")
    assert archive._whole(made.path, [c for c, _ in _chapters(made.path)])
    assert list((dest / archive.ARCHIVE).glob(".*")) == []  # no partial left in the library


def test_the_day_a_show_was_delivered_here_comes_from_the_play_history():
    from datetime import UTC, datetime

    from radiobooth import history

    first, other = datetime(2026, 12, 4, 3, 0, tzinfo=UTC), datetime(2026, 12, 9, 12, tzinfo=UTC)
    history.record(["t1"], first, show=SHOW, title=TITLE)
    history.record(["t1"], datetime(2026, 12, 20, tzinfo=UTC), show="show_later")
    history.record(["t2"], other, person="p1", show="show_other")
    assert history.delivered()[SHOW] == "2026-12-04T03:00:00Z"
    # This computer's own day (the evening of the 3rd in Minnesota is already the 4th in UTC).
    assert archive.aired(SHOW) == first.astimezone().date().isoformat()
    assert archive.aired("show_other") == other.astimezone().date().isoformat()  # another person's history
    assert archive.aired("show_nowhere") is None
    assert archive.aired("show_nowhere", config.path().parent / FOLDER) == "2026-11-03"


def test_two_archived_shows_called_the_same_are_two_albums(plex_show):
    from mutagen.id3 import ID3

    plex, dest, copies = plex_show
    (dest / archive.ARCHIVE).mkdir()
    earlier = tone(dest / archive.ARCHIVE / f"{TITLE}.mp3", "libmp3lame", 3, 220, 0.3)
    from radiobooth import render

    render._tag(earlier, title=TITLE, artist="Quade", show_id="show_earlier", cover=None, chapters=[])
    made = archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    assert made.path.name == f"{TITLE} (2).mp3"
    assert str(ID3(str(made.path))["TALB"]) == f"{TITLE} (2)"
    assert str(ID3(str(made.path))["TIT2"]) == TITLE


def test_an_archive_finished_later_isnt_stopped_by_its_tags(plex_show, monkeypatch):
    plex, dest, copies = plex_show
    target.one_file(plex, dest, dest / archive.ARCHIVE, SHOW, TITLE)  # made by 0.5.13, then...
    plex.playlists.pop("5555")  # ...its playlist deleted, and its breaks not

    def busy(*_):
        raise PermissionError("in use")

    monkeypatch.setattr(archive, "label", busy)
    archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    assert not (dest / FOLDER).exists() and config.load()["archive_labels"] == ""  # tagged at the next start
    assert list((dest / archive.ARCHIVE).glob(".*")) == []


def test_shows_archived_before_are_tagged_again_once(tmp_path):
    from datetime import date

    from mutagen.id3 import ID3

    from radiobooth import render

    shows = tmp_path / "Booth shows"
    archived = shows / archive.ARCHIVE
    archived.mkdir(parents=True)
    old = tone(archived / "Night drive.mp3", "libmp3lame", 3, 220, 0.3)
    # As 0.5.13 tagged it: a track of a "Radio Booth shows" album under its DJ.
    render._tag(
        old,
        title="Night drive",
        artist="Quade",
        show_id="show_abc",
        cover=b"\x89PNG cover",
        chapters=[("One", 0, 3000)],
    )
    other = tone(archived / "Mine.mp3", "libmp3lame", 3, 330, 0.3)  # not a show: left alone
    before = other.read_bytes()
    archived_day = date.fromtimestamp(old.stat().st_mtime).isoformat()
    settings = {"music_source": "folder", "music_folder": str(tmp_path), "shows_folder": str(shows)}
    said = []
    assert archive.relabel(settings, said.append) == 1
    tags = ID3(str(old))
    assert str(tags["TPE2"]) == "Radio Booth" and str(tags["TALB"]) == "Night drive"
    assert str(tags["TPE1"]) == "Quade" and str(tags["TCON"]) == "Radio Booth Archive"
    # No play history of it here: the day it was archived, the nearest day Radio Booth knows.
    assert str(tags["TDRC"]) == archived_day
    assert playlist.file_show(old) == "show_abc" and _chapters(old) == [("One", 0)]
    assert tags.getall("APIC")[0].data == b"\x89PNG cover"
    assert other.read_bytes() == before and said and "Tagged 1 archived show" in said[0]
    assert config.load()["archive_labels"] == str(archived)
    assert archive.relabel(config.load() | settings, said.append) == 0  # once for this archive
    archive.relabel_soon(config.load() | settings, said.append)
    assert not archive._relabelling.locked()  # nothing started
    assert sorted(p.name for p in archived.iterdir()) == ["Mine.mp3", "Night drive.mp3"]


def test_a_relabelled_plex_archive_is_scanned_again(plex_show, monkeypatch):
    from radiobooth import render

    plex, dest, _copies = plex_show
    (dest / archive.ARCHIVE).mkdir()
    old = tone(dest / archive.ARCHIVE / f"{TITLE}.mp3", "libmp3lame", 3, 220, 0.3)
    render._tag(old, title=TITLE, artist="Quade", show_id=SHOW, cover=None, chapters=[])
    settings = {
        "plex_url": "http://plex",
        "plex_token": "t",
        "breaks_dir": str(dest),
        "breaks_library": "Radio Booth",
    }
    monkeypatch.setattr(engine, "PlexClient", lambda url, token: plex)
    assert archive.relabel(settings, print) == 1
    assert ("GET", "/library/sections/7/refresh", None) in plex.calls
    assert archive.labelled(old)


def test_an_archived_show_that_cant_be_read_is_tried_again_next_start(tmp_path, monkeypatch):
    shows = tmp_path / "Booth shows"
    (shows / archive.ARCHIVE).mkdir(parents=True)
    tone(shows / archive.ARCHIVE / "Night drive.mp3", "libmp3lame", 3, 220, 0.3)

    def dropped(path):
        raise OSError("the share dropped")

    monkeypatch.setattr(archive, "_show_in", dropped)
    settings = {"music_source": "folder", "music_folder": str(tmp_path), "shows_folder": str(shows)}
    said = []
    assert archive.relabel(settings, said.append) == 0
    assert "the share dropped" in said[0] and "archive_labels" not in config.load()


def test_archiving_again_after_it_finished_finds_the_archived_file(plex_show, monkeypatch):
    plex, dest, copies = plex_show
    monkeypatch.setattr(archive, "_archived", lambda show_id: None)  # its config note couldn't be saved
    done = archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    monkeypatch.undo()
    again = archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    assert again.path == done.path  # archived, not "gone"
    with pytest.raises(archive.ArchiveGone):  # one that never was here is gone
        archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old("show_000000000000", "x"))


def test_a_folder_that_cant_be_reached_is_never_said_to_be_gone(plex_show, tmp_path):
    plex, _, copies = plex_show
    for call in (
        lambda: archive.archive_plex(
            plex, tmp_path / "offline", "Radio Booth", copies, archive.Old(SHOW, TITLE)
        ),
        lambda: archive.archive_folder(tmp_path / "unplugged", archive.Old(SHOW, TITLE)),
    ):
        with pytest.raises(archive.ArchiveError, match="can't be reached") as e:
            call()
        assert not e.value.gone


def test_a_listing_that_fails_after_the_folder_looked_fine_is_never_gone(plex_show, monkeypatch, tmp_path):
    plex, dest, copies = plex_show
    looks = iter([True, False])  # there at first; then listing it fails (a share blipping)
    real = archive._reachable

    def blipping(folder, what):
        if not next(looks, False):
            raise archive.ArchiveError(f"{what} can't be reached right now. Try again.")
        real(folder, what)

    monkeypatch.setattr(archive, "_reachable", blipping)
    with pytest.raises(archive.ArchiveError, match="can't be reached") as e:
        archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old("show_000000000000", "x"))
    assert not e.value.gone


def test_a_playlist_that_cant_be_read_never_makes_its_show_gone(tmp_path, monkeypatch):
    shows = tmp_path / "Booth shows"
    shows.mkdir()
    (shows / "Night drive.m3u8").write_text("#EXTM3U\n#BOOTH-SHOW:show_abc\n", encoding="utf-8")
    real = Path.open

    def flaky(self, *a, **k):
        if self.suffix == ".m3u8":
            raise OSError(5, "I/O error")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "open", flaky)
    with pytest.raises(archive.ArchiveError, match="can't be read") as e:
        archive.archive_folder(shows, archive.Old("show_abc", ""))
    assert not e.value.gone
    monkeypatch.undo()
    with pytest.raises(archive.ArchiveGone):  # readable, and not there: gone
        archive.archive_folder(shows, archive.Old("show_000000000000", ""))


def test_a_show_folder_that_cant_be_read_never_makes_a_server_show_gone(plex_show, monkeypatch):
    plex, dest, copies = plex_show
    plex.playlists.pop("5555")  # its playlist not found (as when its note couldn't be read)
    real = Path.open

    def flaky(self, *a, **k):
        if self.parent == dest / FOLDER:
            raise OSError(5, "I/O error")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "open", flaky)
    with pytest.raises(archive.ArchiveError, match="can't be read") as e:
        archive.archive_plex(plex, dest, "Radio Booth", copies, archive.Old(SHOW, TITLE))
    assert not e.value.gone

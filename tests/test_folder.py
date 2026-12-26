"""The folder source: tags read faithfully from every format, stable ids, and nothing that can't be used."""

import json
import os
import shutil
import unicodedata
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from mutagen.asf import ASF
from mutagen.flac import FLAC
from mutagen.id3 import (
    GRP1,
    ID3,
    MVIN,
    MVNM,
    PCNT,
    TALB,
    TCON,
    TDOR,
    TDRC,
    TIT1,
    TIT2,
    TPE1,
    TPE2,
    TRCK,
    TXXX,
    UFID,
    Encoding,
)
from mutagen.mp4 import MP4, MP4FreeForm
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis
from mutagen.wave import WAVE

from radiobooth.cli import main
from radiobooth.sources import folder, tags

AUDIO = Path(__file__).parent / "audio"
SCHEMA = json.loads((Path(__file__).parent.parent / "protocol" / "catalog.schema.json").read_text("utf-8"))
REC = "8f3471b5-7e6a-48da-86a9-c1c07a0f47ae"
KEY = b"k" * 32


def put(root: Path, rel: str, blank: str = "blank.flac") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(AUDIO / blank, path)
    return path


def id3(path: Path, *frames, version: int = 4) -> Path:
    t = ID3()
    for f in frames:
        t.add(f)
    t.save(path, v2_version=version)
    return path


def vorbis(path: Path, cls=FLAC, **values) -> Path:
    f = cls(path)
    for k, v in values.items():
        f[k] = v
    f.save()
    return path


def scan(root: Path, home: Path, **kw):
    return folder.build_catalog(root, "Music", KEY, home, **kw)


def test_mp3_id3v24_lists_and_musicbrainz(tmp_path):
    p = id3(
        put(tmp_path, "a.mp3", "blank.mp3"),
        TIT2(encoding=3, text="Life During Wartime"),
        TPE1(encoding=3, text=["Talking Heads", "Brian Eno"]),
        TPE2(encoding=3, text="Talking Heads"),
        TALB(encoding=3, text="Fear of Music"),
        TRCK(encoding=3, text="03/11"),
        TDRC(encoding=3, text="2005-10-24"),
        TDOR(encoding=3, text="1979-08-03"),
        TCON(encoding=3, text=["New Wave", "Art Rock"]),
        UFID(owner="http://musicbrainz.org", data=REC.encode()),
        TXXX(encoding=3, desc="MusicBrainz Release Group Id", text=REC.upper()),
    )
    f = tags.read(p).fields
    assert f["artist"] == "Talking Heads & Brian Eno" and f["artists"] == ["Talking Heads", "Brian Eno"]
    assert "album_artist" not in f or f["album_artist"] == "Talking Heads"
    assert (f["track_number"], f["year"], f["original_year"]) == (3, 2005, 1979)
    assert f["genres"] == ["New Wave", "Art Rock"]
    assert f["musicbrainz_id"] == REC and f["musicbrainz_release_group_id"] == REC
    assert 400 < f["duration_ms"] < 1000  # the audio's own length


def test_names_are_never_split_by_guessing(tmp_path):
    """AC/DC is one band; ID3v2.3 can't hold lists, so a "/" there stays as tagged."""
    p = id3(put(tmp_path, "a.mp3", "blank.mp3"), TIT2(encoding=3, text="T"), TPE1(encoding=3, text="AC/DC"))
    assert tags.read(p).fields["artist"] == "AC/DC"
    id3(p, TIT2(encoding=3, text="T"), TPE1(encoding=3, text="Simon & Garfunkel"), version=3)
    f = tags.read(p).fields
    assert f["artist"] == "Simon & Garfunkel" and "artists" not in f


def test_id3v1_genre_numbers_become_names(tmp_path):
    p = id3(put(tmp_path, "a.mp3", "blank.mp3"), TIT2(encoding=3, text="T"), TCON(encoding=3, text="(17)"))
    assert tags.read(p).fields["genres"] == ["Rock"]


def test_mis_encoded_text_is_repaired_only_when_safe(tmp_path):
    p = put(tmp_path, "a.mp3", "blank.mp3")
    id3(p, TIT2(encoding=Encoding.LATIN1, text="BjÃ¶rk"), TPE1(encoding=Encoding.LATIN1, text="Björk"))
    t = tags.read(p)
    assert (t.fields["title"], t.fields["artist"], t.repaired) == ("Björk", "Björk", True)
    # Looks damaged, but isn't valid UTF-8: left as tagged and counted.
    id3(p, TIT2(encoding=Encoding.LATIN1, text="BjÃ¶rk Ã"), TPE1(encoding=3, text="X"))
    t = tags.read(p)
    assert t.fields["title"] == "BjÃ¶rk Ã" and t.garbled and not t.repaired


@pytest.mark.parametrize(
    "blank,cls", [("blank.flac", FLAC), ("blank.ogg", OggVorbis), ("blank.opus", OggOpus)]
)
def test_vorbis_comments(tmp_path, blank, cls):
    p = vorbis(
        put(tmp_path, "a" + Path(blank).suffix, blank),
        cls,
        TITLE="CRΣΣKS",
        ARTIST="Bon Iver",
        ARTISTS=["Bon Iver"],
        DATE="2019",
        ORIGINALYEAR="2019",
        GENRE=["Indie", "indie", "Folk"],
        COMPOSER=["Justin Vernon", "BJ Burton"],
        LABEL="Jagjaguwar",
        COMPILATION="0",
        MUSICBRAINZ_TRACKID=REC,
        MUSICBRAINZ_ALBUMID=REC,
    )
    t = tags.read(p)
    f = t.fields
    assert f["title"] == "CRΣΣKS" and f["year"] == 2019 and "original_year" not in f  # same year: not news
    assert f["genres"] == ["Indie", "Folk"] and f["composers"] == ["Justin Vernon", "BJ Burton"]
    assert f["label"] == "Jagjaguwar" and "compilation" not in f and "artists" not in f
    assert t.release_id == REC and t.lossless == (cls is FLAC)


@pytest.mark.parametrize("blank,lossless", [("blank.m4a", False), ("blank-alac.m4a", True)])
def test_mp4_atoms(tmp_path, blank, lossless):
    f = MP4(p := put(tmp_path, "a.m4a", blank))
    f["©nam"], f["©ART"], f["aART"] = ["Track"], ["Guest"], ["Various Artists"]
    f["trkn"], f["disk"], f["cpil"] = [(7, 12)], [(2, 2)], True
    f["----:com.apple.iTunes:MusicBrainz Track Id"] = [MP4FreeForm(REC.encode())]
    f["----:com.apple.iTunes:LABEL"] = [MP4FreeForm(b"Rhino")]
    f.save()
    t = tags.read(p)
    assert t.fields["album_artist"] == "Various Artists" and t.fields["compilation"] is True
    assert (t.fields["track_number"], t.fields["disc_number"], t.fields["label"]) == (7, 2, "Rhino")
    assert t.fields["musicbrainz_id"] == REC and t.lossless is lossless


def test_wma_and_wav(tmp_path):
    f = ASF(p := put(tmp_path, "a.wma", "blank.wma"))
    f["Title"], f["Author"], f["WM/TrackNumber"], f["WM/Year"] = ["W"], ["A"], [4], ["1999"]
    f.save()
    assert tags.read(p).fields | {"duration_ms": 0} == {
        "title": "W",
        "artist": "A",
        "track_number": 4,
        "year": 1999,
        "duration_ms": 0,
    }
    w = WAVE(p := put(tmp_path, "b.wav", "blank.wav"))
    w.add_tags()
    w.tags.add(TIT2(encoding=3, text="Wave"))
    w.save()
    assert tags.read(p).fields["title"] == "Wave" and tags.read(p).lossless


def test_no_play_counts_ratings_or_add_dates(tmp_path):
    p = id3(put(tmp_path, "a.mp3", "blank.mp3"), TIT2(encoding=3, text="T"), PCNT(count=12))
    f = tags.read(p).fields
    assert not {"play_count", "rating", "added_at", "last_played_at"} & f.keys()


def tagged(root: Path, rel: str, blank="blank.flac", **values) -> Path:
    p = put(root, rel, blank)
    if blank.endswith(".mp3"):
        frames = {"TITLE": TIT2, "ARTIST": TPE1, "ALBUM": TALB, "TRACKNUMBER": TRCK}
        return id3(p, *(frames[k](encoding=3, text=v) for k, v in values.items()))
    return vorbis(p, **values)


def test_folder_catalog_matches_the_protocol_and_sends_no_paths(tmp_path):
    music, home = tmp_path / "music", tmp_path / "home"
    tagged(music, "Talking Heads/Remain in Light/01.flac", TITLE="Born Under Punches", ARTIST="Talking Heads")
    tagged(music, "x/y.flac", TITLE="CRΣΣKS", ARTIST="Bon Iver", DATE="2019")
    catalog, report = scan(music, home)
    Draft202012Validator(SCHEMA).validate(catalog)
    assert catalog["source"] == {"kind": "folder", "library": "Music"}
    text = json.dumps(catalog, ensure_ascii=False)
    assert "Remain in Light/01" not in text and ".flac" not in text and str(music) not in text
    assert all("added_at" not in t and "rating" not in t for t in catalog["tracks"])
    assert report.used == 2 and report.files == 2


def test_ids_are_keyed_stable_and_follow_moves(tmp_path):
    music, home = tmp_path / "music", tmp_path / "home"
    a = tagged(music, "A/one.flac", TITLE="One", ARTIST="A")
    tagged(music, "A/two.flac", TITLE="Two", ARTIST="A")
    first = {t["title"]: t["id"] for t in scan(music, home)[0]["tracks"]}
    assert first == {t["title"]: t["id"] for t in scan(music, home)[0]["tracks"]}  # the same each scan
    assert first["One"] != folder.track_id(b"other key" * 4, "A/one.flac")[:24]  # keyed, so per install
    # A move or rename keeps the id (and so the show history); a new file at the old path gets its own.
    (music / "B").mkdir()
    a.rename(music / "B" / "renamed.flac")
    tagged(music, "A/one.flac", TITLE="New", ARTIST="A")
    after = {t["title"]: t["id"] for t in scan(music, home)[0]["tracks"]}
    assert after["One"] == first["One"] and after["Two"] == first["Two"]
    assert after["New"] not in first.values()


def test_retagging_in_place_keeps_the_id(tmp_path):
    music, home = tmp_path / "music", tmp_path / "home"
    p = tagged(music, "a.flac", TITLE="Wrong", ARTIST="A")
    before = scan(music, home)[0]["tracks"][0]["id"]
    vorbis(p, TITLE="Right, after fixing the tags")
    (t,) = scan(music, home)[0]["tracks"]
    assert t["title"].startswith("Right") and t["id"] == before


def test_macos_decomposed_names_give_the_same_id(tmp_path):
    nfd = unicodedata.normalize("NFD", "Björk/Jóga.flac")
    assert folder.relative(tmp_path, tmp_path / nfd) == unicodedata.normalize("NFC", "Björk/Jóga.flac")


def test_changed_files_are_read_again_and_index_is_reused(tmp_path, monkeypatch):
    music, home = tmp_path / "music", tmp_path / "home"
    p = tagged(music, "a.flac", TITLE="Old", ARTIST="A")
    scan(music, home)
    reads = []
    real = tags.read
    monkeypatch.setattr(tags, "read", lambda path: reads.append(path) or real(path))
    assert scan(music, home)[0]["tracks"][0]["title"] == "Old" and reads == []  # nothing changed
    vorbis(p, TITLE="A much longer new title, so the size changes too")
    assert scan(music, home)[0]["tracks"][0]["title"].startswith("A much longer") and len(reads) == 1


def test_names_from_folders_only_where_the_layout_matches_the_tags(tmp_path):
    music, home = tmp_path / "music", tmp_path / "home"
    # "CD" is laid out Artist/Album/Track, as its tagged files show; "from_web" isn't.
    for i in range(1, 6):
        tagged(
            music, f"CD/Pixies/Doolittle/0{i} x.flac", TITLE=f"Song {i}", ARTIST="Pixies", ALBUM="Doolittle"
        )
        tagged(music, f"from_web/MashUp/{i} y.flac", TITLE=f"Mash {i}", ARTIST=f"DJ {i}", ALBUM="Mixes")
    put(music, "CD/Pixies/Doolittle/07 Wave of Mutilation.flac")
    put(music, "CD/Pixies/Doolittle/08 Unknown Track.flac")  # a ripper's placeholder is no name
    put(music, "from_web/MashUp/55 DJ ZEBRA  Got to stand it up.flac")
    put(music, "loose.flac")
    catalog, report = scan(music, home)
    (t,) = [t for t in catalog["tracks"] if t.get("from_path")]
    assert t | {"id": "x", "duration_ms": 1} == {
        "id": "x",
        "artist": "Pixies",
        "album": "Doolittle",
        "title": "Wave of Mutilation",
        "track_number": 7,
        "duration_ms": 1,
        "from_path": True,
    }
    assert sorted(report.samples[folder.NO_NAMES]) == [
        "CD/Pixies/Doolittle/08 Unknown Track.flac",
        "from_web/MashUp/55 DJ ZEBRA  Got to stand it up.flac",
        "loose.flac",
    ]


def test_placeholder_tags_are_no_name(tmp_path):
    p = vorbis(put(tmp_path, "a.flac"), TITLE="Track 15", ARTIST="Unknown Artist", ALBUM="Unknown Album")
    assert not {"title", "artist", "album"} & tags.read(p).fields.keys()
    p = vorbis(p, TITLE="Untitled", ARTIST="Unknown Mortal Orchestra", ALBUM="II")
    assert (
        tags.read(p).fields["artist"] == "Unknown Mortal Orchestra"
        and tags.read(p).fields["title"] == "Untitled"
    )


def test_best_copy_of_a_recording_is_kept(tmp_path):
    music, home = tmp_path / "music", tmp_path / "home"
    names = {"TITLE": "Debaser", "ARTIST": "Pixies", "ALBUM": "Doolittle", "TRACKNUMBER": "1"}
    tagged(music, "mp3/01.mp3", "blank.mp3", **names)
    tagged(music, "flac/01.flac", **names)
    tagged(music, "other/01.flac", **(names | {"ALBUM": "Death to the Pixies"}))  # another album: kept
    catalog, report = scan(music, home)
    assert len(catalog["tracks"]) == 2 and report.duplicates == [("mp3/01.mp3", "flac/01.flac")]


def test_bad_files_are_counted_never_fatal(tmp_path):
    music, home = tmp_path / "music", tmp_path / "home"
    tagged(music, "good.flac", TITLE="Good", ARTIST="A")
    (music / "broken.mp3").write_bytes(b"\x00not audio" * 50)
    (music / "album.flac").write_bytes((AUDIO / "blank.flac").read_bytes())
    (music / "album.cue").write_text("FILE album.flac WAVE\n")
    (music / "odd.ape").write_bytes(b"MAC ")
    (music / ".hidden").mkdir()
    put(music, ".hidden/x.flac")
    put(music, "@eaDir/thumb.flac")
    catalog, report = scan(music, home)
    assert [t["title"] for t in catalog["tracks"]] == ["Good"]
    assert report.skipped[folder.UNREADABLE] == 1 and report.skipped[folder.ONE_FILE_ALBUM] == 1
    assert report.other_types == {".ape": 1} and report.files == 3
    assert any("couldn't be read" in line for line in report.lines())


def test_report_leads_with_coverage_and_shows_few_examples(tmp_path):
    music, home = tmp_path / "music", tmp_path / "home"
    for i in range(5):
        tagged(music, f"good{i}.flac", TITLE=f"Song {i}", ARTIST="A", DATE="1991")
        put(music, f"loose{i}.flac")
    (music / "broken.mp3").write_bytes(b"\x00not audio" * 50)
    lines = scan(music, home)[1].lines()
    assert lines[0] == "Tagged with a title and artist: 50% (5 of 10 files)."  # not the one it couldn't read
    assert "year 100%" in lines[1] and "genre 0%" in lines[1]
    # What a tag gives the DJ is said only for the tags most tracks lack.
    assert not any("With years" in line for line in lines) and any("With genres" in line for line in lines)
    assert "Music files found: 11. Used: 5." in lines
    at = lines.index(f"Left out, {folder.NO_NAMES}: 5")
    assert lines[at + 1 : at + 5] == [
        "    loose0.flac",
        "    loose1.flac",
        "    loose2.flac",
        "    and 2 more",
    ]


def test_report_shares_never_round_a_few_to_none_or_most_to_all():
    assert [folder._percent(n, 1000) for n in (0, 1, 10, 999, 1000)] == [
        "0%",
        "under 1%",
        "1%",
        "99%",
        "100%",
    ]


def test_scan_command_reports_and_writes_the_catalog(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BOOTH_CONFIG", str(tmp_path / "cfg" / "config.json"))
    music = tmp_path / "music"
    tagged(music, "a.flac", TITLE="Song", ARTIST="Band", DATE="1991", GENRE="Rock")
    put(music, "loose.flac")
    out = tmp_path / "catalog.json"
    assert main(["scan", str(music), "--catalog", str(out), "--name", "Records"]) == 0
    text = capsys.readouterr().out
    assert "Music files found: 2. Used: 1." in text and "loose.flac" in text and "year 100%" in text
    assert text.startswith("Tagged with a title and artist: 50% (1 of 2 files).")
    catalog = json.loads(out.read_text(encoding="utf-8"))
    Draft202012Validator(SCHEMA).validate(catalog)
    assert catalog["source"]["library"] == "Records" and catalog["tracks"][0]["title"] == "Song"
    assert main(["scan", str(tmp_path / "nowhere")]) == 1


def test_a_file_that_failed_is_tried_again(tmp_path, monkeypatch):
    music, home = tmp_path / "music", tmp_path / "home"
    tagged(music, "a.flac", TITLE="Song", ARTIST="A")
    real = tags.read
    monkeypatch.setattr(tags, "read", lambda path: (_ for _ in ()).throw(PermissionError("share dropped")))
    assert scan(music, home)[0]["tracks"] == []
    monkeypatch.setattr(tags, "read", real)
    assert [t["title"] for t in scan(music, home)[0]["tracks"]] == ["Song"]  # same file, read this time


def test_a_new_way_of_reading_reads_every_file_again(tmp_path, monkeypatch):
    music, home = tmp_path / "music", tmp_path / "home"
    tagged(music, "a.flac", TITLE="Song", ARTIST="A")
    before = scan(music, home)[0]["tracks"][0]["id"]
    monkeypatch.setattr(folder, "READER", folder.READER + 1)
    reads = []
    real = tags.read
    monkeypatch.setattr(tags, "read", lambda path: reads.append(path) or real(path))
    assert scan(music, home)[0]["tracks"][0]["id"] == before and len(reads) == 1
    assert scan(music, home) and len(reads) == 1  # and then not again


def test_two_spellings_of_one_name_dont_stop_the_scan(tmp_path):
    music, home = tmp_path / "music", tmp_path / "home"
    nfc, nfd = unicodedata.normalize("NFC", "Jóga.flac"), unicodedata.normalize("NFD", "Jóga.flac")
    tagged(music, nfc, TITLE="One", ARTIST="Björk")
    if (music / nfd).exists():
        pytest.skip("this file system treats the two spellings as one name")
    tagged(music, nfd, TITLE="Two", ARTIST="Björk")
    catalog, report = scan(music, home)
    assert len(catalog["tracks"]) == 1 and report.skipped[folder.SAME_NAME] == 1


@pytest.mark.skipif(os.name == "nt", reason="making symlinks needs extra rights on Windows")
def test_linked_folders_are_followed_once(tmp_path):
    music, home, elsewhere = tmp_path / "music", tmp_path / "home", tmp_path / "nas"
    tagged(elsewhere, "Rips/a.flac", TITLE="Ripped", ARTIST="A")
    music.mkdir()
    (music / "Rips").symlink_to(elsewhere / "Rips", target_is_directory=True)
    (elsewhere / "Rips" / "loop").symlink_to(elsewhere / "Rips", target_is_directory=True)
    catalog, _ = scan(music, home)
    assert [t["title"] for t in catalog["tracks"]] == ["Ripped"]


def test_audiobooks_and_videos_are_not_music(tmp_path):
    music, home = tmp_path / "music", tmp_path / "home"
    f = MP4(put(music, "book.m4b", "blank.m4a"))
    f["©nam"], f["©ART"] = ["Chapter 1"], ["Narrator"]
    f.save()
    catalog, report = scan(music, home)
    assert catalog["tracks"] == [] and report.files == 0


def test_ids_follow_the_music_through_swaps_and_renumbering(tmp_path):
    music, home = tmp_path / "music", tmp_path / "home"
    tagged(music, "01.flac", TITLE="X", ARTIST="A")
    tagged(music, "02.flac", TITLE="Y", ARTIST="A")
    first = {t["title"]: t["id"] for t in scan(music, home)[0]["tracks"]}
    # Renumbered: 01 -> 02 and 02 -> 03 (made in two steps, as a file manager would).
    (music / "02.flac").rename(music / "03.flac")
    (music / "01.flac").rename(music / "02.flac")
    assert {t["title"]: t["id"] for t in scan(music, home)[0]["tracks"]} == first
    # Swapped names.
    (music / "02.flac").rename(music / "tmp.flac")
    (music / "03.flac").rename(music / "02.flac")
    (music / "tmp.flac").rename(music / "03.flac")
    assert {t["title"]: t["id"] for t in scan(music, home)[0]["tracks"]} == first


def test_junk_play_counts_dont_make_a_file_unreadable(tmp_path):
    p = vorbis(put(tmp_path, "a.flac"), TITLE="T", FMPS_PLAYCOUNT="inf")
    assert "play_count" not in tags.read(p).fields


def test_folders_without_inode_numbers_are_all_scanned(tmp_path, monkeypatch):
    music, home = tmp_path / "music", tmp_path / "home"
    tagged(music, "a/b/c.flac", TITLE="Deep", ARTIST="A")
    real = folder._stat_dir

    class NoInode:
        def __init__(self, st):
            self.st_dev, self.st_ino = st.st_dev, 0

    monkeypatch.setattr(folder, "_stat_dir", lambda here: NoInode(real(here)))
    assert [t["title"] for t in scan(music, home)[0]["tracks"]] == ["Deep"]


@pytest.mark.parametrize(
    ("name", "title", "number"),
    [
        ("Paul Simon/Still Crazy/50 Ways to Leave Your Lover.flac", None, None),  # the title's own number
        ("Paul Simon/Still Crazy/05 50 Ways to Leave Your Lover.flac", "50 Ways to Leave Your Lover", 5),
        ("Nena/99 Luftballons/01 - Nena - 99 Luftballons.flac", "99 Luftballons", 1),
        ("Pixies/Doolittle/7. Wave of Mutilation.flac", "Wave of Mutilation", 7),
    ],
)
def test_names_from_paths_keep_numbers_that_belong_to_the_title(name, title, number):
    found = folder.from_path(name)
    assert found.get("title") == title and found.get("track_number") == number


def test_booths_own_shows_folder_inside_the_music_is_never_read(tmp_path):
    music, home = tmp_path / "music", tmp_path / "home"
    tagged(music, "A/1.flac", TITLE="One", ARTIST="A")
    tagged(music, "Booth shows/breaks/x/01.flac", TITLE="Break", ARTIST="Radio Booth")
    catalog, report = scan(music, home, skip=[music / "Booth shows"])
    assert [t["title"] for t in catalog["tracks"]] == ["One"] and report.files == 1


# A classical work's own tags (WORK, MOVEMENTNAME, MOVEMENT, MOVEMENTTOTAL), as Picard writes them.

WORK = "Symphony No. 3 in E-flat major, Op. 55 “Eroica”"


def test_work_tags_from_id3(tmp_path):
    p = id3(
        put(tmp_path, "a.mp3", "blank.mp3"),
        TIT2(encoding=3, text="Marcia funebre"),
        TXXX(encoding=3, desc="WORK", text=WORK),
        MVNM(encoding=3, text="Marcia funebre. Adagio assai"),
        MVIN(encoding=3, text="2/4"),
    )
    f = tags.read(p).fields
    assert (f["work"], f["movement"]) == (WORK, "Marcia funebre. Adagio assai")
    assert (f["movement_number"], f["movement_count"]) == (2, 4)


def test_tit1_is_a_work_only_beside_its_movements(tmp_path):
    p = put(tmp_path, "a.mp3", "blank.mp3")
    id3(p, TIT2(encoding=3, text="T"), TIT1(encoding=3, text="Road trip"))
    assert "work" not in tags.read(p).fields  # a grouping, not a work
    id3(p, TIT2(encoding=3, text="T"), TIT1(encoding=3, text="Live set"), GRP1(encoding=3, text="Road trip"))
    assert "work" not in tags.read(p).fields  # Mp3tag's content group beside its grouping
    id3(p, TIT2(encoding=3, text="T"), TIT1(encoding=3, text=WORK), MVIN(encoding=3, text="1/4"))
    assert tags.read(p).fields["work"] == WORK  # iTunes: a work and its movement, no grouping


@pytest.mark.parametrize("blank,cls", [("blank.flac", FLAC), ("blank.ogg", OggVorbis)])
def test_work_tags_from_vorbis_comments(tmp_path, blank, cls):
    p = vorbis(
        put(tmp_path, "a" + Path(blank).suffix, blank),
        cls,
        TITLE="Scherzo",
        WORK=WORK,
        MOVEMENTNAME="Scherzo. Allegro vivace",
        MOVEMENT="3",
        MOVEMENTTOTAL="4",
    )
    f = tags.read(p).fields
    assert (f["work"], f["movement"], f["movement_number"], f["movement_count"]) == (
        WORK,
        "Scherzo. Allegro vivace",
        3,
        4,
    )


def test_work_tags_from_mp4(tmp_path):
    f = MP4(p := put(tmp_path, "a.m4a", "blank.m4a"))
    f["©nam"], f["©wrk"], f["©mvn"], f["©mvi"], f["©mvc"] = ["Finale"], [WORK], ["Finale"], [4], [4]
    f.save()
    t = tags.read(p).fields
    assert (t["work"], t["movement"], t["movement_number"], t["movement_count"]) == (WORK, "Finale", 4, 4)


@pytest.mark.parametrize(
    "movement,total,want",
    [("2", None, (2, None)), ("2 of 4", None, (2, 4)), ("03/04", "", (3, 4)), ("5/4", None, (5, None)),
     ("II", "4", (None, 4)), ("0", "4", (None, 4)), ("2", "x", (2, None))],
)  # fmt: skip
def test_movement_numbers(tmp_path, movement, total, want):
    extra = {"MOVEMENTTOTAL": total} if total is not None else {}
    p = vorbis(put(tmp_path, "a.flac"), TITLE="T", MOVEMENT=movement, **extra)
    f = tags.read(p).fields
    assert (f.get("movement_number"), f.get("movement_count")) == want


def test_work_tags_reach_the_catalog(tmp_path):
    root = tmp_path / "Music"
    vorbis(put(root, "Eroica/01.flac"), TITLE="Allegro con brio", ARTIST="O", ALBUM="Eroica",
           TRACKNUMBER="1", WORK=WORK, MOVEMENT="1")  # fmt: skip
    catalog, _ = scan(root, tmp_path / "home")
    t = catalog["tracks"][0]
    assert (t["work"], t["movement_number"]) == (WORK, 1)
    Draft202012Validator(SCHEMA).validate(catalog)


def test_a_collection_check_reads_the_index_as_it_is(tmp_path):
    root, home = tmp_path / "music", tmp_path / "home"
    tagged(root, "A/Album/01.flac", TITLE="One", ARTIST="A", ALBUM="Album")
    built, _ = scan(root, home)
    tagged(root, "B/Later/01.flac", TITLE="Two", ARTIST="B", ALBUM="Later")  # not read yet
    looked = folder.indexed_catalog(root, "Music", KEY, home)
    [kind] = [t.pop("file_format") for t in looked["tracks"]]  # only a look has it, never a show
    assert kind == {"codec": "FLAC", "lossless": True}
    assert looked["tracks"] == built["tracks"] and looked["source"] == built["source"]
    assert [t["title"] for t in looked["tracks"]] == ["One"]

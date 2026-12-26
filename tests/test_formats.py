"""What kind of file each song is (sources/formats.py), as each source tells it, for a look at the library."""

import pytest
from test_applemusic import FakeMusic
from test_folder import AUDIO
from test_plex import TRACKS, FakePlex

from radiobooth import catalog as catalogs
from radiobooth.sources import applemusic, folder, formats, plex, subsonic
from radiobooth.sources.applemusic import MusicApp


@pytest.mark.parametrize(
    "said, found",
    [
        (("mp3", 192), {"codec": "MP3", "lossless": False, "kbps": 192}),
        (("mp3", 191.6), {"codec": "MP3", "lossless": False, "kbps": 192}),
        ((".FLAC", 912), {"codec": "FLAC", "lossless": True}),  # its bitrate says nothing about quality
        (("m4a", 256), {"codec": "AAC", "lossless": False, "kbps": 256}),
        (("m4a", 850), {"codec": "ALAC", "lossless": True}),
        (("m4a", 400), {"codec": "AAC or ALAC", "kbps": 400}),
        (("m4a", 256, True), {"codec": "ALAC", "lossless": True}),
        (("m4a", None), {"codec": "AAC or ALAC"}),
        (("wma", 128), {"codec": "WMA", "lossless": False, "kbps": 128}),
        (("wma", 800), {"codec": "WMA Lossless", "lossless": True}),
        (("dsd_lsbf_planar", 5645), {"codec": "DSD", "lossless": True}),
        (("pcm_s16le", 1411), {"codec": "PCM", "lossless": True}),
        (("wv", 900), {"codec": "WavPack", "kbps": 900}),
        (("newthing", 0), {"codec": "NEWTHING"}),
        (("mp3", True), {"codec": "MP3", "lossless": False}),
        ((None, 192), None),
        (("", 192), None),
    ],
)
def test_describe(said, found):
    assert formats.describe(*said) == found


def test_a_show_never_carries_it():
    song = {"id": "1", "title": "x", "artist": "y", "duration_ms": 1, formats.FORMAT: {"codec": "MP3"}}
    assert formats.FORMAT not in catalogs.check({"tracks": [song]})[0]["tracks"][0]


def test_plex_formats(monkeypatch):
    media = [
        {"audioCodec": "mp3", "bitrate": 320},
        {"audioCodec": "flac", "container": "flac", "bitrate": 900},
    ]
    assert plex.file_format({"Media": media}) == {"codec": "FLAC", "lossless": True}
    assert plex.file_format({"Media": media[:1]})["kbps"] == 320
    wav = {"audioCodec": "pcm", "container": "wav", "bitrate": 1411}  # as a real Plex has a WAV file
    assert plex.file_format({"Media": [wav]}) == {"codec": "WAV", "lossless": True}
    assert plex.file_format({"Media": [{"Part": []}, "odd"]}) is None and plex.file_format({}) is None
    monkeypatch.setitem(TRACKS[0], "Media", media[:1])
    looked = plex.build_catalog(FakePlex(page_size=500), with_formats=True)[0]["tracks"]
    assert looked[0][formats.FORMAT] == {"codec": "MP3", "lossless": False, "kbps": 320}
    shown = plex.build_catalog(FakePlex(page_size=500))[0]["tracks"]
    assert not any(formats.FORMAT in t for t in shown)


def test_apple_music_formats():
    music = FakeMusic()
    music.song("A", "Bought", kind="Purchased AAC audio file", bitRate=256)
    music.song("B", "Ripped", kind="Apple Lossless audio file", bitRate=812)
    music.song("C", "Old", kind="MPEG audio file", bitRate=128)
    music.song("D", "Unsaid", kind="Something else", bitRate=128)
    looked = applemusic.build_catalog(MusicApp(runner=music), with_formats=True)[0]["tracks"]
    assert [t.get(formats.FORMAT) for t in looked] == [
        {"codec": "AAC", "lossless": False, "kbps": 256},
        {"codec": "ALAC", "lossless": True},
        {"codec": "MP3", "lossless": False, "kbps": 128},
        None,
    ]
    applemusic.build_catalog(MusicApp(runner=music))
    assert "kind" not in music.calls[-1][1]["columns"]  # a show doesn't ask for it


def test_folder_formats():
    def found(rel, **tags):
        return folder.file_format(folder.Found(rel, 1, 1, "i", tags, None))

    assert found("a/b.mp3", bitrate=191_000) == {"codec": "MP3", "lossless": False, "kbps": 191}
    assert found("a/b.m4a", bitrate=300_000, lossless=True) == {"codec": "ALAC", "lossless": True}
    assert found("a/b.M4A", bitrate=400_000, lossless=False) == {
        "codec": "AAC",
        "lossless": False,
        "kbps": 400,
    }
    assert found("a/b.flac", bitrate=1, lossless=True) == {"codec": "FLAC", "lossless": True}


@pytest.mark.parametrize(
    "blank, codec, lossless",
    [
        ("blank-alac.m4a", "ALAC", True),
        ("blank.m4a", "AAC", False),
        ("blank.mp3", "MP3", False),
        ("blank.flac", "FLAC", True),
        ("blank.wav", "WAV", True),
        ("blank.opus", "Opus", False),
    ],
)
def test_real_files(blank, codec, lossless):
    tags, _ = folder._read(AUDIO / blank)
    found = folder.file_format(folder.Found(blank, 1, 1, "i", tags, None))
    assert found["codec"] == codec and found["lossless"] is lossless


def test_subsonic_formats(monkeypatch):
    song = {"id": "1", "title": "x", "artist": "y", "duration": 9, "suffix": "mp3", "bitRate": 256}

    class Server:
        def about(self):
            return {"type": "navidrome"}

    monkeypatch.setattr(subsonic, "scan_status", lambda c: {})
    monkeypatch.setattr(subsonic, "music_folders", lambda c: [])
    monkeypatch.setattr(subsonic, "_albums", lambda c, f: [])
    monkeypatch.setattr(subsonic, "_artist_ids", lambda c, f: {})
    monkeypatch.setattr(subsonic, "_songs", lambda c, f: iter([dict(song)]))
    [looked] = subsonic.build_catalog(Server(), with_formats=True)[0]["tracks"]
    assert looked[formats.FORMAT] == {"codec": "MP3", "lossless": False, "kbps": 256}
    [shown] = subsonic.build_catalog(Server())[0]["tracks"]
    assert formats.FORMAT not in shown

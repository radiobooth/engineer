"""Work tags for a Plex library, read from the files (Plex doesn't keep them)."""

import json
import shutil
import socketserver
import threading
import time
from pathlib import Path

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3, MVIN, MVNM, TIT2, TXXX
from mutagen.mp4 import MP4

from radiobooth.sources import plex, plexworks

AUDIO = Path(__file__).parent / "audio"
WORK = "Symphony No. 3 in E-flat major, Op. 55 “Eroica”"


def flac(path: Path, n: int, work: str = WORK) -> Path:
    shutil.copy(AUDIO / "blank.flac", path)
    f = FLAC(path)
    f["TITLE"], f["WORK"], f["MOVEMENTNAME"], f["MOVEMENT"] = f"Movement {n}", work, f"Movement {n}", str(n)
    f.save()
    return path


class Files:
    """Plex's media files, served from `files` (key -> path) by range, counting what's asked for."""

    def __init__(self, files: dict[str, Path], fail: type[Exception] | None = None):
        self.files, self.fail = files, fail
        self.gone: set[str] = set()
        self.asked: list[tuple[str, int, int]] = []

    def read_range(self, key: str, start: int, end: int, timeout: float | None = None) -> bytes:
        self.asked.append((key, start, end))
        if self.fail:
            raise self.fail("no")
        if key in self.gone:
            raise plex.PlexError("HTTP 404", 404)
        with self.files[key].open("rb") as f:
            f.seek(start)
            return f.read(end - start + 1)


def meta(
    i: int, path: Path, album: str = "900", title: str = "Allegro", file: str | None = None, **kw
) -> dict:
    part = {"key": f"/library/parts/{i}/1/file.flac", "size": path.stat().st_size, "file": file or ""}
    return {
        "ratingKey": i,
        "parentRatingKey": album,
        "title": title,
        "updatedAt": 1,
        "Media": [{"Part": [part]}],
    } | kw


def symphony(tmp_path: Path, n: int = 4) -> tuple[dict, Files, list[dict]]:
    """A classical album of `n` movements, served by Plex from files this computer can't see."""
    paths = [flac(tmp_path / f"{i}.flac", i) for i in range(1, n + 1)]
    files = {"tracks": [meta(i, p) for i, p in enumerate(paths, 1)], "album_genres": {"900": ["Classical"]}}
    client = Files({f"/library/parts/{i}/1/file.flac": p for i, p in enumerate(paths, 1)})
    tracks = [{"id": str(i), "title": "Allegro", "artist": "O", "duration_ms": 1} for i in range(1, n + 1)]
    return files, client, tracks


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTH_CONFIG", str(tmp_path / "home" / "config.json"))
    plexworks._shared.clear()
    yield tmp_path / "home"
    for w in plexworks._shared.values():
        if w.reading:
            w.reading.join(5)
    plexworks._shared.clear()


def test_work_tags_come_through_plex_by_range_and_are_kept(tmp_path, home):
    files, client, tracks = symphony(tmp_path)
    assert plexworks.annotate({"tracks": tracks}, files, client) == 0
    assert [(t["work"], t["movement_number"], t["movement"]) for t in tracks] == [
        (WORK, i, f"Movement {i}") for i in range(1, 5)
    ]
    # Only blocks of each file, never more than its tags take (these files are small: all of them).
    assert all(end - start < plexworks.MAX_BYTES for _, start, end in client.asked)
    saved = json.loads((home / "work-tags.json").read_text())
    assert saved["1"]["fields"]["work"] == WORK and str(tmp_path) not in json.dumps(saved)
    # Read once: the next catalog has them without asking Plex again.
    client.asked.clear()
    plexworks._shared.clear()
    again = [{"id": "2", "title": "Allegro", "artist": "O", "duration_ms": 1}]
    plexworks.annotate({"tracks": again}, files, client)
    assert again[0]["movement_number"] == 2 and client.asked == []


def test_a_changed_file_is_read_again(tmp_path):
    files, client, tracks = symphony(tmp_path, 1)
    plexworks.annotate({"tracks": tracks}, files, client)
    # A metadata refresh in Plex changes the track's updatedAt, not its file: nothing to read again.
    files["tracks"][0]["updatedAt"] = 2
    client.asked.clear()
    plexworks.annotate({"tracks": tracks}, files, client)
    assert client.asked == [] and tracks[0]["work"] == WORK
    # A retagged file gets a new Part key from Plex.
    flac(tmp_path / "1.flac", 1, work="Symphony No. 4")
    client.files["/library/parts/1/2/file.flac"] = tmp_path / "1.flac"
    files["tracks"][0] = meta(1, tmp_path / "1.flac") | {"Media": [{"Part": [{
        "key": "/library/parts/1/2/file.flac", "size": (tmp_path / "1.flac").stat().st_size, "file": ""
    }]}]}  # fmt: skip
    plexworks.annotate({"tracks": tracks}, files, client)
    assert tracks[0]["work"] == "Symphony No. 4"


def test_files_this_computer_sees_are_read_from_disk(tmp_path):
    p = flac(tmp_path / "1.flac", 3)
    files = {"tracks": [meta(1, p, file=str(p))], "album_genres": {"900": ["Classical"]}}
    client = Files({})
    tracks = [{"id": "1", "title": "Allegro", "artist": "O", "duration_ms": 1}]
    plexworks.annotate({"tracks": tracks}, files, client)
    assert tracks[0]["movement_number"] == 3 and client.asked == []


def test_only_albums_that_look_classical_are_read(tmp_path):
    p = flac(tmp_path / "1.flac", 1)
    files = {
        "tracks": [
            meta(1, p, album="900", title="Pepper"),  # rock
            meta(2, p, album="901", title="Lacrimosa"),  # classical by its genre
            meta(3, p, album="902", title="Symphony No. 5 in C minor, Op. 67: I. Allegro con brio"),
            meta(4, p, album="902", title="Encore"),  # on an album that names a work
            meta(5, p, album="903", title="III. Presto"),
            meta(6, p, album="904", title="Song", Genre=[{"tag": "Baroque"}]),
            meta(7, p, album="905", title="Suite: Judy Blue Eyes"),  # words alone aren't a work
            meta(8, p, album="906", title="Wake Up"),
            meta(9, p, album="907", title="Ghost Love Score"),
        ],
        "album_genres": {
            "900": ["Rock"],
            "901": ["Classical"],
            "906": ["Chamber Pop"],
            "907": ["Symphonic Metal"],
        },
    }
    assert sorted(plexworks.wanted(files)) == ["2", "3", "4", "5", "6"]


def test_a_catalog_waits_only_so_long_and_the_rest_is_read_after(tmp_path, monkeypatch):
    files, client, tracks = symphony(tmp_path)
    slow = client.read_range

    def read_range(key, start, end, timeout=None):
        time.sleep(0.05)
        return slow(key, start, end)

    client.read_range = read_range
    assert plexworks.annotate({"tracks": tracks}, files, client, budget=0) == 4  # out of time at once
    assert not any("work" in t for t in tracks)
    plexworks.shared().reading.join(10)
    plexworks.annotate({"tracks": tracks}, files, client, budget=0)
    assert all(t["work"] == WORK for t in tracks)


@pytest.mark.parametrize("fail", [plex.PlexError, plex.PlexAuthError])
def test_plex_failing_never_stops_the_catalog_and_is_tried_again(tmp_path, home, fail):
    files, client, tracks = symphony(tmp_path, 8)
    client.fail = fail
    assert plexworks.annotate({"tracks": tracks}, files, client) == 8
    assert len(client.asked) == (plexworks.GIVE_UP if fail is plex.PlexError else 1)
    assert plexworks.shared().reading is None  # nothing left reading in the background
    assert not (home / "work-tags.json").exists()
    client.fail = None
    plexworks.annotate({"tracks": tracks}, files, client)
    assert all(t["work"] == WORK for t in tracks)


def test_a_damaged_file_is_left_without_work_tags_until_it_changes(tmp_path):
    p = tmp_path / "1.flac"
    p.write_bytes(b"fLaC" + b"\x00" * 200)
    files = {"tracks": [meta(1, p)], "album_genres": {"900": ["Classical"]}}
    client = Files({"/library/parts/1/1/file.flac": p})
    tracks = [{"id": "1", "title": "Allegro", "artist": "O", "duration_ms": 1}]
    assert plexworks.annotate({"tracks": tracks}, files, client) == 0
    asked = len(client.asked)
    plexworks.annotate({"tracks": tracks}, files, client)
    assert "work" not in tracks[0] and len(client.asked) == asked


def test_id3_and_mp4_files_through_ranges(tmp_path):
    mp3 = tmp_path / "a.mp3"
    shutil.copy(AUDIO / "blank.mp3", mp3)
    t = ID3()
    for frame in (
        TIT2(encoding=3, text="Scherzo"),
        TXXX(encoding=3, desc="WORK", text=WORK),
        MVNM(encoding=3, text="Scherzo"),
        MVIN(encoding=3, text="3/4"),
    ):
        t.add(frame)
    t.save(mp3)
    m4a = tmp_path / "b.m4a"
    shutil.copy(AUDIO / "blank.m4a", m4a)
    f = MP4(m4a)
    f["©wrk"], f["©mvi"], f["©mvc"] = [WORK], [4], [4]
    f.save()
    for path, want in ((mp3, (3, 4)), (m4a, (4, 4))):
        part = {
            "key": "/library/parts/1/1/file",
            "size": path.stat().st_size,
            "file": f"C:\\Music\\{path.name}",
        }
        got = plexworks.read_file(Files({part["key"]: path}), part)
        assert (got["work"], got["movement_number"], got["movement_count"]) == (WORK, *want)


def test_range_file_reads_and_seeks_like_a_file(tmp_path):
    data = bytes(range(256)) * 1000
    asked = []

    def fetch(a, b):
        asked.append((a, b))
        return data[a : b + 1]

    f = plexworks.RangeFile(fetch, len(data), "x.flac")
    assert f.read(10) == data[:10] and f.tell() == 10
    f.seek(-128, 2)
    assert f.read() == data[-128:] and f.read(5) == b""
    f.seek(100)
    assert f.read(200_000) == data[100:200_100]
    assert len(asked) == 3  # blocks already fetched aren't fetched again; the rest in one request
    f.seek(0)
    with pytest.raises(plexworks.TooMuch):
        plexworks.RangeFile(fetch, plexworks.MAX_BYTES * 2, "x").read(plexworks.MAX_BYTES + 1)


def test_only_the_tracks_files_are_collected_and_none_are_sent():
    from test_plex import TRACKS, FakePlex

    state: dict = {}
    catalog, _ = plex.build_catalog(FakePlex(page_size=500), state=state)
    collected = state["files"]["tracks"]
    assert [m["ratingKey"] for m in collected] == [48211, 51007]  # usable tracks only
    assert collected[0]["Media"] == TRACKS[0]["Media"] and state["files"]["album_genres"] == {
        "900": ["Alternative"]
    }
    assert "/home/someone" not in json.dumps(catalog)


def serve(reply: bytes):
    class One(socketserver.StreamRequestHandler):
        def handle(self):
            self.server.request_head = b""
            while (line := self.rfile.readline()) not in (b"\r\n", b""):
                self.server.request_head += line
            self.wfile.write(reply)

    server = socketserver.TCPServer(("127.0.0.1", 0), One)
    threading.Thread(target=server.handle_request, daemon=True).start()
    return server


def test_read_range_asks_plex_for_part_of_a_file():
    with serve(
        b"HTTP/1.1 206 Partial Content\r\nContent-Length: 4\r\nConnection: close\r\n\r\nabcd"
    ) as server:
        client = plex.PlexClient(f"http://127.0.0.1:{server.server_address[1]}", "t", timeout=5)
        assert client.read_range("/library/parts/1/1/file.flac", 10, 13) == b"abcd"
        assert b"Range: bytes=10-13" in server.request_head


def test_read_range_refuses_a_whole_file():
    body = b"x" * 100
    with serve(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\nConnection: close\r\n\r\n" + body) as server:
        client = plex.PlexClient(f"http://127.0.0.1:{server.server_address[1]}", "t", timeout=5)
        with pytest.raises(plex.PlexError, match="whole file"):
            client.read_range("/library/parts/1/1/file.flac", 0, 3)
    with pytest.raises(plex.PlexError, match="Not a Plex media file"):
        client.read_range("/etc/passwd", 0, 3)


def test_files_plex_refuses_go_last_and_are_left_alone_after_a_few_tries(tmp_path):
    files, client, tracks = symphony(tmp_path, 8)
    client.gone = {f"/library/parts/{i}/1/file.flac" for i in range(1, 6)}  # moved away: Plex says 404
    for _ in range(plexworks.TRIES):
        plexworks.annotate({"tracks": tracks}, files, client)
        assert [t.get("movement_number") for t in tracks[5:]] == [6, 7, 8]  # never held up by the gone ones
    client.asked.clear()
    assert plexworks.annotate({"tracks": tracks}, files, client) == 0 and client.asked == []


def test_plex_failing_partway_through_an_m4a_is_not_a_damaged_file(tmp_path, monkeypatch):
    monkeypatch.setattr(plexworks, "BLOCK", 512)
    m4a = tmp_path / "b.m4a"
    shutil.copy(AUDIO / "blank.m4a", m4a)
    f = MP4(m4a)
    f["©wrk"] = [WORK]
    f.save()
    part = {"key": "/library/parts/1/1/file", "size": m4a.stat().st_size, "file": "/x/b.m4a"}
    client = Files({part["key"]: m4a})
    good = client.read_range
    client.read_range = lambda key, a, b, timeout=None: (
        good(key, a, b) if a == 0 else (_ for _ in ()).throw(plex.PlexUnreachable("gone"))
    )
    with pytest.raises(plex.PlexUnreachable):
        plexworks.read_file(client, part)


def test_time_running_out_partway_through_a_file_stops_there(tmp_path):
    files, client, tracks = symphony(tmp_path, 1)
    with pytest.raises(plexworks.OutOfTime):
        plexworks.read_file(client, plexworks.wanted(files)["1"], deadline=time.monotonic() - 1)
    assert client.asked == []


def test_a_damaged_entry_in_the_kept_file_is_read_again(tmp_path, home):
    files, client, tracks = symphony(tmp_path, 2)
    home.mkdir(parents=True)
    (home / "work-tags.json").write_text(json.dumps({"1": [], "2": {"stamp": 5}}))
    plexworks.annotate({"tracks": tracks}, files, client)
    assert [t["movement_number"] for t in tracks] == [1, 2]


def test_saving_keeps_what_another_radio_booth_wrote_meanwhile(tmp_path, home):
    files, client, tracks = symphony(tmp_path, 2)
    plexworks.annotate({"tracks": tracks[:1]}, {**files, "tracks": files["tracks"][:1]}, client)
    other = plexworks.WorkTags(home / "work-tags.json")  # `booth index`, say
    other.annotate(tracks[1:], plexworks.wanted({**files, "tracks": files["tracks"][1:]}), client)
    plexworks.shared().save()
    assert set(json.loads((home / "work-tags.json").read_text())) == {"1", "2"}


def test_plex_busy_or_refusing_is_never_taken_for_files_gone(tmp_path):
    files, client, tracks = symphony(tmp_path, 3)
    good = client.read_range

    def busy(key, a, b, timeout=None):
        client.asked.append((key, a, b))
        raise plex.PlexError("HTTP 503", 503)

    client.read_range = busy
    for _ in range(plexworks.TRIES + 1):
        assert plexworks.annotate({"tracks": tracks}, files, client) == 3
    client.read_range = good
    plexworks.annotate({"tracks": tracks}, files, client)
    assert [t["movement_number"] for t in tracks] == [1, 2, 3]


def test_a_file_shorter_than_plex_says_goes_last(tmp_path):
    files, client, tracks = symphony(tmp_path, 7)
    for m in files["tracks"][:5]:  # retagged smaller, and Plex hasn't scanned them again yet
        m["Media"][0]["Part"][0]["size"] += 100_000
    plexworks.annotate({"tracks": tracks}, files, client)
    assert [t.get("movement_number") for t in tracks[5:]] == [6, 7]


def test_damaged_details_in_the_kept_file_are_left_out(tmp_path, home):
    files, client, tracks = symphony(tmp_path, 2)
    stamp = plexworks.wanted(files)["1"]["stamp"]
    home.mkdir(parents=True)
    kept = {
        "1": {
            "stamp": stamp,
            "seen": "2026-12-06",
            "fields": {"title": "X", "work": "W", "movement_number": "2"},
        }
    }
    kept["2"] = {"stamp": stamp, "seen": 5, "fields": {}}
    (home / "work-tags.json").write_text(json.dumps(kept))
    plexworks.annotate({"tracks": tracks}, files, client)
    assert tracks[0]["title"] == "Allegro" and tracks[0]["work"] == "W" and "movement_number" not in tracks[0]
    assert tracks[1]["movement_number"] == 2

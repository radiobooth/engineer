"""A show can name the music library it's made from (dj #93): this computer says which libraries it has at
check-in, makes each show from the one it asked for, and Booth's page changes the usual one without a new
Plex sign-in."""

import threading
import time

import pytest
from test_link import SONG, dj  # noqa: F401 - the fixture
from test_web import plex_home  # noqa: F401 - the fixture

from radiobooth import config, engine, onboard, websetup
from radiobooth.link import Link, Station, check_in
from radiobooth.sources import plex as plex_source


def wait_for(check, timeout=5):
    end = time.monotonic() + timeout
    while not check():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.01)


def test_library_names_leave_out_the_breaks_library():
    class Plex:
        def get(self, path, params=None):
            return {
                "MediaContainer": {
                    "Directory": [
                        {"type": "artist", "title": "Music- Jazz"},
                        {"type": "artist", "title": "Radio Booth"},
                        {"type": "movie", "title": "Movies"},
                        {"type": "artist", "title": "Music- Classical"},
                    ]
                }
            }

    assert plex_source.library_names(Plex(), exclude="Radio Booth") == ["Music- Jazz", "Music- Classical"]


def test_check_ins_say_the_libraries_and_shows_are_made_from_the_one_asked(dj):  # noqa: F811
    asked = []

    def catalog(during_scan=False, library_asked=None):
        asked.append(library_asked)
        return {"protocol": "radiobooth/catalog@0", "tracks": [SONG]}

    said = {"libraries": ["Music- Jazz", "Music- Classical"], "library": "Music- Classical"}
    st = Station(catalog=catalog, deliver=lambda d: "x", log=lambda m: None, libraries=lambda: said)
    dj.queue = [
        [
            {
                "show_id": "s1",
                "status": "queued",
                "action": "send_catalog",
                "catalog_url": "/v0/shows/s1/catalog",
                "library": "Music- Jazz",
            }
        ],
        [
            {
                "show_id": "s2",
                "status": "queued",
                "action": "send_catalog",
                "catalog_url": "/v0/shows/s2/catalog",
            }
        ],
    ]
    link = Link(dj.url, "be_secret")
    check_in(link, st)
    check_in(link, st)
    assert dj.checkins[0]["libraries"] == said["libraries"]
    assert dj.checkins[0]["library"] == "Music- Classical"
    assert asked == ["Music- Jazz", None] and len(dj.catalogs) == 2


def test_a_station_without_libraries_says_nothing_and_ignores_a_library(dj):  # noqa: F811
    st = Station(
        catalog=lambda during_scan=False: {"protocol": "radiobooth/catalog@0", "tracks": [SONG]},
        deliver=lambda d: "x",
        log=lambda m: None,
    )
    dj.queue = [
        [
            {
                "show_id": "s",
                "status": "queued",
                "action": "send_catalog",
                "catalog_url": "/v0/shows/s/catalog",
                "library": "Music- Jazz",
            }
        ]
    ]
    check_in(Link(dj.url, "be_secret"), st)
    assert "libraries" not in dj.checkins[0] and len(dj.catalogs) == 1


def test_libraries_are_read_in_the_background_now_and_then_and_kept_through_trouble():
    now, reads, gate = [0.0], [], threading.Event()
    answers = [{"libraries": ["A", "B"], "library": "A"}, RuntimeError("Plex is off")]

    def read():
        gate.wait(5)
        reads.append(1)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    libs = engine.Libraries(read, clock=lambda: now[0])
    assert libs() is None  # the first check-in doesn't wait for Plex
    gate.set()
    wait_for(lambda: libs.said is not None)
    assert libs() == {"libraries": ["A", "B"], "library": "A"} and reads == [1]
    now[0] += engine.Libraries.EVERY_S
    libs()
    wait_for(lambda: len(reads) == 2)
    libs._reading.join(5)
    assert libs() == {"libraries": ["A", "B"], "library": "A"}  # what was read before stays
    # After a read that failed, it's tried again within a minute, not ten.
    answers.append({"libraries": ["A"], "library": "A"})
    now[0] += engine.Libraries.RETRY_S
    libs()
    wait_for(lambda: len(reads) == 3)
    libs._reading.join(5)
    assert libs() == {"libraries": ["A"], "library": "A"}


@pytest.fixture
def plex_setup(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOTH_CONFIG", str(tmp_path / "config.json"))
    for k in ("PLEX_URL", "PLEX_TOKEN", "BOOTH_BREAKS_LIBRARY", "BOOTH_BREAKS_DIR", "BOOTH_MUSIC_LIBRARY"):
        monkeypatch.delenv(k, raising=False)
    settings = {
        "plex_url": "http://plex:32400",
        "plex_token": "t",
        "music_library": "Music- Classical",
        "breaks_library": "Radio Booth",
        "breaks_dir": str(tmp_path),
    }
    config.save(settings)
    return settings


def test_the_plex_station_reads_the_library_a_show_asked_for(plex_setup, monkeypatch):
    read, logs = [], []

    def build_catalog(client, library, exclude=None, during_scan=False, state=None):
        read.append(library)
        if library == "Gone":
            raise plex_source.NoSuchLibrary(f"No music library named {library!r} on this Plex server.")
        catalog = {
            "protocol": "radiobooth/catalog@0",
            "source": {"kind": "plex", "library": library},
            "tracks": [dict(SONG)],
        }
        return catalog, 0

    monkeypatch.setattr(plex_source, "build_catalog", build_catalog)
    monkeypatch.setattr(engine.plexworks, "annotate", lambda *a: None)
    monkeypatch.setattr(engine.history, "annotate", lambda c, *a, **k: c)
    st = engine.station(plex_setup, logs.append)
    assert st.catalog(library_asked="Music- Jazz")["source"]["library"] == "Music- Jazz"
    assert st.catalog()["source"]["library"] == "Music- Classical"
    # Never the breaks library, whatever is asked.
    assert st.catalog(library_asked="Radio Booth")["source"]["library"] == "Music- Classical"
    # Renamed or removed since: not another library, but a lasting problem that fails the show, saying why.
    with pytest.raises(plex_source.LibraryGone) as gone:
        st.catalog(library_asked="Gone")
    assert gone.value.lasting and gone.value.report == plex_source.LIBRARY_GONE
    assert read == ["Music- Jazz", "Music- Classical", "Music- Classical", "Gone"]
    # Picked by name, even when it's also the usual one: gone fails the show.
    st = engine.station(plex_setup | {"music_library": "Gone"}, logs.append)
    with pytest.raises(plex_source.LibraryGone):
        st.catalog(library_asked="Gone")
    # The usual library gone (renamed in Plex) is no pick of the listener's: retried, as before.
    st = engine.station(plex_setup | {"music_library": "Gone"}, logs.append)
    with pytest.raises(plex_source.NoSuchLibrary) as usual:
        st.catalog()
    assert not getattr(usual.value, "lasting", False)


def test_a_show_whose_library_is_gone_fails_saying_so(dj):  # noqa: F811
    def catalog(during_scan=False, library_asked=None):
        raise plex_source.LibraryGone("No music library named 'Gone' on this Plex server.")

    st = Station(catalog=catalog, deliver=lambda d: "x", log=lambda m: None, libraries=lambda: None)
    ask = {
        "show_id": "s",
        "status": "queued",
        "action": "send_catalog",
        "catalog_url": "/v0/shows/s/catalog",
        "library": "Gone",
    }
    link = Link(dj.url, "be_secret")
    for _ in range(3):
        dj.queue.append([ask])
        check_in(link, st)
    assert dj.results == [("s", {"ok": False, "error": plex_source.LIBRARY_GONE})]


def test_the_plex_station_says_its_libraries(plex_setup, monkeypatch):
    monkeypatch.setattr(
        plex_source, "library_names", lambda client, exclude=None: ["Music- Jazz", "Music- Classical"]
    )
    st = engine.station(plex_setup, lambda m: None)
    st.libraries()
    wait_for(lambda: st.libraries.said is not None)
    assert st.libraries() == {"libraries": ["Music- Jazz", "Music- Classical"], "library": "Music- Classical"}


def test_the_page_changes_the_library_without_a_new_plex_sign_in(plex_home, monkeypatch):  # noqa: F811
    tmp_path, plex, signed = plex_home
    plex.sections[:] = [
        {"title": "Music- Jazz", "type": "artist"},
        {"title": "Radio Booth", "type": "artist"},
        {"title": "Music- Classical", "type": "artist"},
    ]
    config.save(
        {
            "plex_url": "http://plex:32400",
            "plex_token": "saved",
            "music_library": "Music- Classical",
            "breaks_library": "Radio Booth",
            "breaks_dir": str(tmp_path / "breaks"),
        }
    )
    monkeypatch.setattr(onboard, "start_sign_in", lambda cid: pytest.fail("signed in again"))
    saved = []
    setup = websetup.WebSetup(lambda: "https://booth.example", "pc", on_saved=lambda: saved.append(1))
    setup.change_library()
    wait_for(lambda: setup.step == "library")
    assert setup.choices == ["Music- Jazz", "Music- Classical"]
    assert setup.state()["current"] == "Music- Classical"
    setup.choose(0)
    wait_for(lambda: setup.step == "done")
    settings = config.load()
    assert settings["music_library"] == "Music- Jazz" and settings["plex_token"] == "saved"
    assert settings["breaks_dir"] == str(tmp_path / "breaks") and saved == [1]


def test_changing_the_library_needs_plex_set_up(plex_home):  # noqa: F811
    setup = websetup.WebSetup(lambda: "https://booth.example", "pc", on_saved=lambda: None)
    with pytest.raises(onboard.SetupError, match="isn't set up with Plex"):
        setup.change_library()


def test_changing_the_library_follows_the_environment(plex_home, monkeypatch):  # noqa: F811
    tmp_path, plex, signed = plex_home
    plex.sections[:] = [{"title": "A", "type": "artist"}, {"title": "B", "type": "artist"}]
    config.save({"breaks_library": "Radio Booth", "breaks_dir": str(tmp_path)})
    monkeypatch.setenv("PLEX_URL", "http://plex:32400")
    monkeypatch.setenv("PLEX_TOKEN", "from-env")
    setup = websetup.WebSetup(lambda: "https://booth.example", "pc", on_saved=lambda: None)
    setup.change_library()  # a Docker setup: the sign-in is in the environment
    wait_for(lambda: setup.step == "library")
    assert setup.choices == ["A", "B"]
    monkeypatch.setenv("BOOTH_MUSIC_LIBRARY", "A")
    with pytest.raises(onboard.SetupError, match="BOOTH_MUSIC_LIBRARY is set"):
        setup.change_library()


def test_a_plex_station_with_one_library_still_says_so(plex_setup, monkeypatch):
    monkeypatch.setattr(plex_source, "library_names", lambda client, exclude=None: ["Music"])
    st = engine.station(plex_setup, lambda m: None)
    st.libraries()
    wait_for(lambda: st.libraries.said is not None)
    assert st.libraries() == {
        "libraries": ["Music"],
        "library": "Music- Classical",
    }  # Booth DJ forgets a choice

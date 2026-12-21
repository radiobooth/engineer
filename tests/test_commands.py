"""The `booth` commands that do what Radio Booth's page does: status, shows, people, setup with a folder."""

import io
import threading

import pytest

from radiobooth import cli, commands, config, engine, history, setup_flow, web
from radiobooth.link import LinkError


@pytest.fixture
def home(tmp_path, monkeypatch):
    for k in (
        "PLEX_URL",
        "PLEX_TOKEN",
        "BOOTH_BREAKS_LIBRARY",
        "BOOTH_BREAKS_DIR",
        "BOOTH_SOURCE",
        "BOOTH_MUSIC_FOLDER",
        "BOOTH_SHOWS_FOLDER",
        "BOOTH_MUSIC_LIBRARY",
        "BOOTH_SERVER",
        "BOOTH_IN_CONTAINER",
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOOTH_CONFIG", str(tmp_path / "cfg" / "config.json"))
    return tmp_path


def folder_booth(tmp_path):
    from test_deliver import make_show
    from test_folder import tagged

    from radiobooth.targets import playlist

    music, shows = tmp_path / "Music", tmp_path / "Booth shows"
    tagged(music, "a/1.flac", TITLE="One", ARTIST="A")
    shows.mkdir()
    playlist.deliver(make_show(tmp_path), shows, music, lambda _: ("a/1.flac", {}))
    config.save(
        {
            "music_source": "folder",
            "music_folder": str(music),
            "shows_folder": str(shows),
            "device_token": "be_own",
            "server": "https://booth.example",
            "name": "nash",
        }
    )
    return music, shows


SHOWS = [
    {
        "show_id": "show_abcdef123456",
        "title": "Wipers On",
        "status": "delivered",
        "playlist": "Wipers On, Long Way Home",
        "minutes": 60,
        "created_at": "2026-11-30T12:00:00Z",
    },
    {"show_id": "show_gone", "title": "Old one", "status": "delivered", "minutes": 30},
    {"show_id": "show_making", "title": "Soon", "status": "making", "minutes": 60},
]


def test_shows_are_listed_copied_made_into_one_file_and_removed(home, monkeypatch, capsys):
    from radiobooth.targets import playlist

    music, shows = folder_booth(home)
    monkeypatch.setattr(
        web.Link, "get", lambda self, path: {"name": "Thomas"} if path == "/v0/me" else {"shows": SHOWS}
    )
    assert cli.main(["shows"]) == 0
    out = capsys.readouterr().out
    assert "1. Wipers On" in out and "In your shows folder: Wipers On, Long Way Home" in out
    assert "Removed from your shows folder" in out  # show_gone's files aren't here
    assert "Your DJ is putting it together" in out and "booth shows remove N" in out

    assert cli.main(["shows", "copy", "1"]) == 0
    copy = shows.resolve() / "Copies" / "Wipers On, Long Way Home"
    assert copy.is_dir() and f"Copied to {copy}" in capsys.readouterr().out
    assert cli.main(["shows", "file", "show_abcdef123456"]) == 0
    one = shows.resolve() / "Copies" / "Wipers On, Long Way Home.mp3"
    assert one.exists() and f"Made {one}" in capsys.readouterr().out

    # Only shows that are here can be taken along or removed; nothing else is touched.
    assert cli.main(["shows", "copy", "3"]) == 1
    assert "isn't here to do that with" in capsys.readouterr().err
    assert cli.main(["shows", "remove", "9"]) == 1
    assert "no show number 9" in capsys.readouterr().err
    assert cli.main(["shows", "remove", "1", "--yes"]) == 1  # a number may be another show's by now
    assert "name the show by its id" in capsys.readouterr().err
    assert cli.main(["shows", "remove", "../../x", "--yes"]) == 1

    # Asks first; without a terminal to ask in, only with --yes.
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert cli.main(["shows", "remove", "1"]) == 1 and playlist.shows(shows)
    assert "--yes" in capsys.readouterr().err
    assert cli.main(["shows", "remove", "show_abcdef123456", "--yes"]) == 0
    assert playlist.shows(shows) == [] and not copy.exists() and not one.exists()
    assert (music / "a" / "1.flac").exists()
    assert "Removed 'Wipers On, Long Way Home' from your shows folder." in capsys.readouterr().out


def test_shows_are_archived_from_the_command(home, monkeypatch, capsys):
    from test_render import tone

    from radiobooth import archive
    from radiobooth.targets import playlist

    music, shows = folder_booth(home)
    tone(music / "a" / "1.flac", "flac", 3, 440, 0.3)  # audio every file of it, so it's archived whole
    for n, f in enumerate(sorted((shows / "breaks").rglob("*.mp3"))):
        tone(f, "libmp3lame", 2, 220 + 110 * n, 0.3, rate=24000)
    monkeypatch.setattr(
        web.Link, "get", lambda self, path: {"name": "Thomas"} if path == "/v0/me" else {"shows": SHOWS}
    )
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert cli.main(["shows", "archive", "1"]) == 1 and "--yes" in capsys.readouterr().err
    assert cli.main(["shows", "archive", "1", "--yes"]) == 1  # a number may be another show's by now
    assert cli.main(["shows", "archive", "show_abcdef123456", "--yes"]) == 0
    made = shows.resolve() / archive.ARCHIVE / "Wipers On, Long Way Home.mp3"
    assert made.exists() and f"Archived as {made}" in capsys.readouterr().out
    assert playlist.shows(shows) == [] and (music / "a" / "1.flac").exists()
    assert cli.main(["shows"]) == 0 and "Archived as one file" in capsys.readouterr().out


def test_removing_a_show_asks_first(home, monkeypatch):
    from radiobooth.targets import playlist

    _, shows = folder_booth(home)
    monkeypatch.setattr(web.Link, "get", lambda self, path: {"shows": SHOWS})
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    app = commands.make_app()
    show = commands.pick_show(app, None, "1")
    asked = []
    assert commands.remove_show(app, show, False, ask=lambda q: asked.append(q) or "") == 0
    assert playlist.shows(shows) and "Your music stays where it is" in asked[0]
    assert commands.remove_show(app, show, False, ask=lambda q: "y") == 0
    assert playlist.shows(shows) == []


def test_removing_a_show_offers_to_archive_it_instead(home, monkeypatch):
    from test_render import tone

    from radiobooth import archive
    from radiobooth.targets import playlist

    music, shows = folder_booth(home)
    tone(music / "a" / "1.flac", "flac", 3, 440, 0.3)
    for n, f in enumerate(sorted((shows / "breaks").rglob("*.mp3"))):
        tone(f, "libmp3lame", 2, 220 + 110 * n, 0.3, rate=24000)
    monkeypatch.setattr(web.Link, "get", lambda self, path: {"shows": SHOWS})
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    app = commands.make_app()
    show = commands.pick_show(app, None, "1")
    asked = []
    assert commands.remove_show(app, show, False, ask=lambda q: asked.append(q) or "a") == 0
    assert "a = archive" in asked[0]
    assert (shows.resolve() / archive.ARCHIVE / "Wipers On, Long Way Home.mp3").exists()
    assert playlist.shows(shows) == [] and (music / "a" / "1.flac").exists()


def test_a_copy_of_a_plex_show_in_a_container_needs_a_mounted_folder(home, monkeypatch, capsys):
    (home / "breaks").mkdir()
    config.save(
        {
            "plex_url": "http://plex",
            "plex_token": "t",
            "breaks_library": "Radio Booth",
            "breaks_dir": str(home / "breaks"),
            "device_token": "be_own",
            "server": "https://booth.example",
        }
    )
    monkeypatch.setenv("BOOTH_IN_CONTAINER", "1")
    app = commands.make_app()
    with pytest.raises(web.SetupError, match="BOOTH_SHOWS_FOLDER"):
        app.copy_job("show_abcdef123456", "file")


def test_people_are_added_shared_with_their_plex_user_and_removed(home, monkeypatch, capsys):
    (home / "breaks").mkdir()
    config.save(
        {
            "device_token": "be_own",
            "server": "https://booth.example",
            "name": "nash",
            "plex_url": "http://plex",
            "plex_token": "owner",
            "plex_client_id": "radiobooth-x",
            "breaks_library": "Radio Booth",
            "breaks_dir": str(home / "breaks"),
        }
    )
    names = {"be_own": "Thomas", "be_jen": "Jennifer"}
    redeemed = []

    def redeem(self, code, name):
        redeemed.append((code, name))
        if code != "JENN-0001":
            raise LinkError("Radio Booth: That code didn't work.", 404)
        return "be_jen"

    monkeypatch.setattr(web.Link, "redeem", redeem)
    monkeypatch.setattr(web.Link, "get", lambda self, path: {"name": names[self.token]})
    started = []
    monkeypatch.setattr(engine.Engine, "_loop", lambda *a: started.append(a))  # never runs here

    assert cli.main(["people", "add", "NOPE-0000"]) == 1
    assert "didn't work" in capsys.readouterr().err
    assert cli.main(["people", "add", "JENN-0001"]) == 0
    assert redeemed[-1] == ("JENN-0001", "nash (shared)")
    out = capsys.readouterr().out
    assert "makes shows for Jennifer too" in out and "booth people plex 'Jennifer'" in out
    [jen] = config.people(config.load())
    assert jen["device_token"] == "be_jen" and config.load()["account_name"] == "Thomas"

    assert cli.main(["people"]) == 0
    out = capsys.readouterr().out
    assert "Thomas (its own account)" in out and f"Jennifer ({jen['id']})" in out

    users = [{"id": 3427736, "title": "evoljennifer", "home": True}, {"id": 9, "title": "pat", "home": False}]
    monkeypatch.setattr(web.plexshare, "users", lambda token, client_id: users)
    monkeypatch.setattr(web.plexshare, "sees_library", lambda *a: a[3] == 3427736)
    monkeypatch.setattr(web.PlexClient, "get", lambda self, p: {"MediaContainer": {"machineIdentifier": "m"}})
    assert cli.main(["people", "plex", "jennifer"]) == 0
    out = capsys.readouterr().out
    assert "shared with nobody" in out and "1. evoljennifer" in out and "2. pat" in out
    assert cli.main(["people", "plex", "Jennifer", "1"]) == 0
    assert config.people(config.load())[0]["plex_user"] == {"id": 3427736, "title": "evoljennifer"}
    assert cli.main(["people", "plex", "Jennifer", "PAT"]) == 0
    assert "doesn't share the 'Radio Booth' library with pat" in capsys.readouterr().out
    assert cli.main(["people", "plex", "Jennifer", "nobody-here"]) == 1
    assert "isn't one of your Plex users" in capsys.readouterr().err
    assert cli.main(["people", "plex", "Jennifer", "--nobody"]) == 0
    assert config.people(config.load())[0]["plex_user"] is None

    assert cli.main(["shows", "--for", "Pat"]) == 1
    assert "anyone called 'Pat'" in capsys.readouterr().err
    history.record(["101"], person=jen["id"])
    assert cli.main(["people", "remove", "Jennifer"]) == 0
    assert config.people(config.load()) == [] and not history.path(jen["id"]).exists()
    assert started == []  # changes are left for the `booth run` already running to notice


def test_a_removed_person_is_explained_in_terminal_words(home):
    config.save(
        {
            "device_token": "be_own",
            "server": "https://booth.example",
            "people": [
                {
                    "id": "p_jen",
                    "device_token": "be_jen",
                    "name": "Jennifer",
                    "server": "https://booth.example",
                }
            ],
        }
    )
    said = commands.make_app()._said(LinkError("Radio Booth: Unknown computer", 401), who="p_jen").args[0]
    assert "booth people add" in said and "Settings" not in said


def test_status_says_how_booth_is_set_up(home, monkeypatch, capsys):
    music, shows = folder_booth(home)
    config.update(
        {
            "account_name": "Thomas",
            "people": [
                {
                    "id": "p_jen",
                    "device_token": "be_jen",
                    "name": "Jennifer",
                    "server": "https://booth.example",
                    "plex_user": {"id": 1, "title": "evoljennifer"},
                }
            ],
        }
    )
    assert cli.main(["status", "--qr"]) == 0
    out = capsys.readouterr().out
    assert f"Music: the folder {music}" in out and f"Shows go into: {shows}" in out
    assert "connected as 'nash' to Thomas's Radio Booth (https://booth.example)" in out
    assert "Jennifer (shared with Plex user evoljennifer)" in out
    assert "Running: no" in out and "https://booth.example/" in out and "█" in out

    lock = cli.single_instance(config.path().parent / "run.lock")
    try:
        assert commands.running()
    finally:
        lock.close()
    assert "is out" not in out  # GitHub didn't answer (tests never reach it): nothing said
    config.save({})
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "not set up yet" in out and "not connected yet" in out


def test_status_says_when_a_new_version_is_out(home, monkeypatch, capsys):
    from radiobooth import update

    monkeypatch.setattr(update, "latest_quickly", lambda: "99.0")
    monkeypatch.setattr(update, "how_to_update", lambda: "Update it with `uv tool upgrade radiobooth`.")
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "Update: version 99.0 is out (this is " in out and "`uv tool upgrade radiobooth`." in out
    assert out.index("Ask for shows") < out.index("Update:")  # last: a slow network holds up nothing else
    monkeypatch.setattr(update, "latest_quickly", lambda: "0.0.1")
    assert cli.main(["status"]) == 0
    assert "is out" not in capsys.readouterr().out


def test_qr_text_is_the_qr_code():
    from radiobooth import qr

    m = qr.matrix("https://my.radiobooth.fm/")
    lines = commands.qr_text("https://my.radiobooth.fm/").splitlines()
    assert len(lines) == (len(m) + 8 + 1) // 2 and all(len(x) == len(m) + 8 for x in lines)
    assert lines[0] == lines[1] == "█" * (len(m) + 8)  # the light quiet zone, 4 modules
    assert m[0][0] and m[1][0] and lines[2][4] == " "  # the corner finder pattern is dark: no block


# booth setup with music in a folder


def test_setup_with_a_music_folder_from_the_command_line(home, monkeypatch, capsys):
    from test_folder import tagged

    music, shows = home / "Music", home / "shows"
    tagged(music, "a/1.flac", TITLE="One", ARTIST="A")
    monkeypatch.setattr(setup_flow.Link, "redeem", lambda self, code, name: "be_device")
    monkeypatch.setattr(cli, "run", lambda args: 7)
    monkeypatch.setattr("sys.stdin", io.StringIO("ABCD-2345\nn\n"))  # the pairing code; not at sign-in
    assert cli.main(["setup", "--folder", str(music), "--shows", str(shows), "--name", "nash"]) == 7
    saved = config.load()
    assert saved["music_source"] == "folder" and saved["music_folder"] == str(music.resolve())
    assert saved["shows_folder"] == str(shows.resolve()) and saved["name"] == "nash"


def test_setup_asks_where_the_music_is_and_takes_a_folder(home, monkeypatch, capsys):
    from test_folder import tagged

    music, shows = home / "Music", home / "shows"
    tagged(music, "a/1.flac", TITLE="One", ARTIST="A")
    monkeypatch.setattr(setup_flow.Link, "redeem", lambda self, code, name: "be_device")
    monkeypatch.setattr(cli, "run", lambda args: 7)
    answers = iter(["2", str(home / "nope"), "", str(music), str(shows), "ABCD-2345", "n"])
    code = setup_flow.guided("https://booth.example", "nash", ask=lambda q: next(answers), open_browser=None)
    assert code == 7
    saved = config.load()
    assert saved["music_source"] == "folder" and saved["music_folder"] == str(music.resolve())
    assert saved["shows_folder"] == str(shows.resolve()) and shows.is_dir()
    assert saved["device_token"] == "be_device"
    out = capsys.readouterr().out
    assert "can't find that music folder" in out and "1 tracks ready for shows, from 1 music files" in out


def test_setup_from_the_command_line_says_what_is_wrong_and_stops(home, monkeypatch, capsys):
    asked = []
    code = setup_flow.guided(
        "https://booth.example",
        "nash",
        ask=lambda q: asked.append(q) or "",
        open_browser=None,
        source="folder",
        music=str(home / "nope"),
        shows=str(home / "shows"),
    )
    assert code == 1 and asked == [] and "can't find the music folder" in capsys.readouterr().out
    # A wrong music folder on the command line stops setup even when the shows folder is to be asked for.
    code = setup_flow.guided(
        "https://booth.example",
        "nash",
        ask=lambda q: asked.append(q) or str(home / "shows"),
        open_browser=None,
        source="folder",
        music="Music",  # not a full path
    )
    assert code == 1 and asked == []
    assert cli.main(["setup", "--shows", "/x"]) == 2


def test_setup_while_booth_runs_leaves_running_to_it(home, monkeypatch, capsys):
    from test_folder import tagged

    music = home / "Music"
    tagged(music, "a/1.flac", TITLE="One", ARTIST="A")
    monkeypatch.setattr(setup_flow.Link, "redeem", lambda self, code, name: "be_device")
    monkeypatch.setattr(cli, "run", lambda args: pytest.fail("ran a second Radio Booth"))
    config.save({})
    lock = cli.single_instance(config.path().parent / "run.lock")
    answers = iter(["ABCD-2345"])  # and no question about starting automatically
    try:
        code = setup_flow.guided(
            "https://booth.example",
            "nash",
            ask=lambda q: next(answers),
            open_browser=None,
            source="folder",
            music=str(music),
            shows=str(home / "shows"),
        )
    finally:
        lock.close()
    assert code == 0 and "picks up these settings by itself" in capsys.readouterr().out


def test_setup_in_a_container_doesnt_offer_to_start_automatically(home, monkeypatch):
    from test_folder import tagged

    music = home / "Music"
    tagged(music, "a/1.flac", TITLE="One", ARTIST="A")
    monkeypatch.setenv("BOOTH_IN_CONTAINER", "1")
    monkeypatch.setattr(setup_flow.Link, "redeem", lambda self, code, name: "be_device")
    monkeypatch.setattr(cli, "run", lambda args: 7)
    asked = []
    folders = iter(["", str(home / "shows")])  # no default shows folder inside a container: asked again

    def ask(q):
        asked.append(q)
        return next(folders) if "shows go into" in q else "ABCD-2345"

    code = setup_flow.guided(
        "https://booth.example", "nash", ask=ask, open_browser=None, source="folder", music=str(music)
    )
    assert code == 7 and not any("automatically" in q for q in asked)
    assert asked[0] == "Which folder should your shows go into? "


# A running Radio Booth notices settings changed elsewhere


def test_a_waiting_booth_notices_changed_settings(home):
    base = {
        "device_token": "be_own",
        "server": "https://booth.example",
        "music_source": "folder",
        "music_folder": "/m",
        "shows_folder": "/s",
    }
    config.save(base)
    waits = []

    def wait(seconds):
        waits.append(seconds)
        return False

    sleep = engine.watched_sleep(config.load(), wait, every=1)
    config.update({"account_name": "Thomas", "plex_removed": ["show_x"]})  # nothing check-ins are built from
    sleep(3)
    assert len(waits) >= 1
    config.update({"music_folder": None})  # a setup half done elsewhere: nothing to connect with yet
    sleep(1)
    person = {"id": "p_jen", "device_token": "be_jen", "name": "Jennifer", "server": "https://booth.example"}
    config.update({"music_folder": "/m", "people": [person]})
    with pytest.raises(engine.SettingsChanged):
        sleep(1)
    stopped = engine.watched_sleep(config.load(), lambda s: True)
    config.update({"device_token": "be_new"})
    stopped(10)  # a wait cut short returns at once, changed or not


def test_booth_run_connects_again_when_settings_change(home, monkeypatch, capsys):
    music, shows = folder_booth(home)
    built, runs = [], []

    def desks(settings, log, link_for, skip=frozenset(), **k):
        built.append((len(config.people(settings)), set(skip)))
        return [], config.people(settings)

    def run_desks(found, *, once, unpaired, sleep):
        runs.append(sleep)
        if len(runs) == 1:
            person = {
                "id": "p_jen",
                "device_token": "be_jen",
                "name": "Jen",
                "server": "https://booth.example",
            }
            config.update({"people": [person]})
            raise engine.SettingsChanged

    monkeypatch.setattr(engine, "desks", desks)
    monkeypatch.setattr("radiobooth.link.run_all", run_desks)
    assert cli.main(["run"]) == 0
    assert built == [(0, set()), (1, set())] and all(runs)
    err = capsys.readouterr().err
    assert "settings changed: connecting again" in err and "Also making shows for Jen." in err


def test_the_apps_engine_connects_again_when_settings_change(home, monkeypatch):
    folder_booth(home)
    rounds = []
    done = threading.Event()

    def run_desks(found, *, sleep, unpaired):
        rounds.append(len(found))
        if len(rounds) == 1:
            person = {
                "id": "p_jen",
                "device_token": "be_jen",
                "name": "Jen",
                "server": "https://booth.example",
            }
            config.update({"people": [person]})
            raise engine.SettingsChanged
        done.set()
        raise engine._Stopped

    monkeypatch.setattr(engine, "run_desks", run_desks)
    e = engine.Engine(echo=False)
    e.start()
    assert done.wait(5)
    e.stop()
    assert rounds == [1, 2] and any("settings changed" in line for line in e.lines)


def test_for_works_before_or_after_the_action():
    parse = cli.build_parser().parse_args
    assert parse(["shows", "--for", "Sam", "remove", "1"]).person == "Sam"
    assert parse(["shows", "remove", "1", "--for", "Sam"]).person == "Sam"
    assert parse(["shows", "remove", "1"]).person is None


def test_a_copy_waits_for_a_mix_in_another_radio_booth(home, monkeypatch, capsys):
    from radiobooth.targets import playlist

    folder_booth(home)
    monkeypatch.setattr(web.Link, "get", lambda self, path: {"shows": SHOWS})
    other = playlist.Mixing()  # the lock file is shared: as another process's Radio Booth would hold it
    assert other.acquire(blocking=False)
    try:
        assert not playlist.MIXING.acquire(blocking=False)  # a show can't be removed meanwhile either
        assert cli.main(["shows", "file", "1"]) == 1
        assert "right now" in capsys.readouterr().err
    finally:
        other.release()
    assert playlist.MIXING.acquire(blocking=False)
    playlist.MIXING.release()


def test_a_copy_that_fails_says_why_without_a_traceback(home, monkeypatch, capsys):
    from radiobooth.targets import playlist

    folder_booth(home)
    monkeypatch.setattr(web.Link, "get", lambda self, path: {"shows": SHOWS})

    def broken(*a, **k):
        raise ValueError("bad audio")

    monkeypatch.setattr(playlist, "one_file", broken)
    assert cli.main(["shows", "file", "1"]) == 1
    assert "couldn't make that show into one file (bad audio)" in capsys.readouterr().err
    assert playlist.MIXING.acquire(blocking=False)  # let go
    playlist.MIXING.release()


def test_a_removed_show_is_explained_in_folder_words(home, monkeypatch, capsys):
    folder_booth(home)
    monkeypatch.setattr(web.Link, "get", lambda self, path: {"shows": SHOWS})
    assert cli.main(["shows", "copy", "2"]) == 1
    assert "removed from your shows folder" in capsys.readouterr().err


def test_a_breaks_folder_booth_corrected_itself_is_no_change(home, monkeypatch):
    base = {"device_token": "be", "server": "https://b", "plex_url": "http://p", "plex_token": "t"}
    config.save(base | {"breaks_library": "Radio Booth", "breaks_dir": "/share"})
    monkeypatch.setattr(engine, "OWN_WRITES", {})
    sleep = engine.watched_sleep(config.load(), lambda s: False, every=1)
    config.update({"breaks_dir": "/share/Radio Booth"})
    engine.OWN_WRITES["breaks_dir"] = "/share/Radio Booth"
    sleep(1)
    config.update({"breaks_dir": "/elsewhere"})  # set up again elsewhere: that is a change
    with pytest.raises(engine.SettingsChanged):
        sleep(1)


def test_people_still_forgotten_stay_forgotten_when_settings_change(home, monkeypatch):
    music, shows = folder_booth(home)
    jen = {"id": "p_jen", "device_token": "be_jen", "name": "Jen", "server": "https://booth.example"}
    sam = {"id": "p_sam", "device_token": "be_sam", "name": "Sam", "server": "https://booth.example"}
    config.update({"people": [jen, sam]})
    skipped, done = [], threading.Event()

    def desks(settings, log, link_for, skip=frozenset(), **k):
        skipped.append(set(skip))
        return [], config.people(settings)

    def run_desks(found, *, sleep, unpaired):
        if len(skipped) == 1:
            e.unpaired = {"p_jen", "p_sam"}
            config.update({"people": [jen, sam | {"device_token": "be_sam2"}]})  # Sam added again
            raise engine.SettingsChanged
        done.set()
        raise engine._Stopped

    monkeypatch.setattr(engine, "desks", desks)
    monkeypatch.setattr(engine, "run_desks", run_desks)
    e = engine.Engine(echo=False)
    e.start()
    assert done.wait(5)
    e.stop()
    assert skipped == [set(), {"p_jen"}]


def test_booth_run_waits_a_moment_for_a_look_at_the_lock(home):
    path = config.path().parent / "run.lock"
    held = cli.single_instance(path)
    threading.Timer(0.3, held.close).start()
    again = cli.single_instance(path, tries=10, pause=0.1)
    assert again is not None
    again.close()


def test_setup_keeps_settings_saved_meanwhile(home, monkeypatch):
    from test_folder import tagged

    music = home / "Music"
    tagged(music, "a/1.flac", TITLE="One", ARTIST="A")
    monkeypatch.setattr(cli, "run", lambda args: 0)

    def redeem(self, code, name):
        config.update({"account_name": "Thomas", "plex_removed": ["show_x"]})  # the running one, meanwhile
        return "be_device"

    monkeypatch.setattr(setup_flow.Link, "redeem", redeem)
    answers = iter(["ABCD-2345", "n"])
    setup_flow.guided(
        "https://booth.example",
        "nash",
        ask=lambda q: next(answers),
        open_browser=None,
        source="folder",
        music=str(music),
        shows=str(home / "shows"),
    )
    saved = config.load()
    assert saved["account_name"] == "Thomas" and saved["plex_removed"] == ["show_x"]
    assert saved["device_token"] == "be_device" and saved["music_source"] == "folder"


def test_list_takes_for_too():
    assert cli.build_parser().parse_args(["shows", "list", "--for", "Sam"]).person == "Sam"
    assert cli.build_parser().parse_args(["shows", "list", "--all"]).every is True
    assert cli.build_parser().parse_args(["shows", "--all", "list"]).every is True


def test_all_shows_are_listed_and_numbered_alike(home, monkeypatch, capsys):
    """`booth shows` lists the latest 6 and says there are more; --all lists every one, and a number from
    either list names the same show."""
    folder_booth(home)
    older = [
        {"show_id": f"show_old{i}", "title": f"Old {i}", "status": "failed", "minutes": 30} for i in range(6)
    ]
    asked = []

    def get(self, path):
        asked.append(path)
        return {"name": "Thomas"} if path == "/v0/me" else {"shows": SHOWS + older}

    monkeypatch.setattr(web.Link, "get", get)
    assert cli.main(["shows"]) == 0
    out = capsys.readouterr().out
    assert "6. Old 2" in out and "Old 3" not in out and "Older shows too: booth shows --all" in out
    assert cli.main(["shows", "--all"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("All the shows:") and "9. Old 5" in out and "show_old5" in out
    assert "Older shows too" not in out and f"/v0/shows?limit={web.EVERY_SHOW + 1}" in asked
    asked.clear()
    assert cli.main(["shows", "copy", "3"]) == 1  # among the latest: they're all it asks for
    assert "/v0/shows" in asked and not any("limit" in p for p in asked)
    capsys.readouterr()
    assert cli.main(["shows", "copy", "9"]) == 1  # show 9 is found (not "no show number 9"), but failed
    assert "isn't here to do that with" in capsys.readouterr().err
    assert cli.main(["shows", "copy", "10"]) == 1
    assert "`booth shows --all` lists 9" in capsys.readouterr().err
    assert cli.main(["shows", "remove", "²", "--yes"]) == 1  # not a number: nor a settings problem
    assert "isn't a show number or id" in capsys.readouterr().err
    monkeypatch.setattr(web, "EVERY_SHOW", 8)
    assert cli.main(["shows", "--all"]) == 0
    assert "These are the latest 8; older shows aren't listed." in capsys.readouterr().out


def test_settings_saved_by_two_processes_at_once_are_both_kept(home):
    import multiprocessing

    config.save({"people": []})
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_save_many, args=(str(config.path()), k)) for k in ("a", "b")]
    for p in procs:
        p.start()
    for p in procs:
        p.join(30)
    saved = config.load()
    assert all(saved.get(f"{k}{i}") == i for k in ("a", "b") for i in range(20))


def _save_many(where: str, key: str) -> None:
    import os

    os.environ["BOOTH_CONFIG"] = where
    for i in range(20):
        config.update({f"{key}{i}": i})


def test_a_breaks_folder_set_back_after_a_change_is_noticed(home, monkeypatch):
    base = {"device_token": "be", "server": "https://b", "plex_url": "http://p", "plex_token": "t"}
    config.save(base | {"breaks_library": "Radio Booth", "breaks_dir": "/c"})
    monkeypatch.setattr(engine, "OWN_WRITES", {"breaks_dir": "/b"})  # corrected once, before a rebuild
    sleep = engine.watched_sleep(config.load(), lambda s: False, every=1)
    config.update({"breaks_dir": "/b"})
    with pytest.raises(engine.SettingsChanged):
        sleep(1)


def test_booth_run_waits_for_a_folder_after_settings_change(home, monkeypatch):
    music, shows = folder_booth(home)
    config.update({"music_folder": str(home / "unplugged")})
    lines, waits = [], []

    def wait(s):
        waits.append(s)
        if len(waits) == 2:
            config.update({"music_folder": str(music)})

    got = cli.folders_there(config.load(), lines.append, wait)
    assert got["music_folder"] == str(music) and len(waits) == 2
    assert len(lines) == 1 and "unplugged isn't a folder here" in lines[0]


def test_setup_while_booth_runs_leaves_reading_the_music_to_it(home, monkeypatch):
    from test_folder import tagged

    music = home / "Music"
    tagged(music, "a/1.flac", TITLE="One", ARTIST="A")
    monkeypatch.setattr(setup_flow.Link, "redeem", lambda self, code, name: "be_device")
    monkeypatch.setattr(setup_flow, "read_music", lambda s: pytest.fail("read the music alongside"))
    config.save({})
    lock = cli.single_instance(config.path().parent / "run.lock")
    try:
        code = setup_flow.guided(
            "https://booth.example",
            "nash",
            ask=lambda q: "ABCD-2345",
            open_browser=None,
            source="folder",
            music=str(music),
            shows=str(home / "shows"),
        )
    finally:
        lock.close()
    assert code == 0


def test_booth_run_waits_to_be_paired_again(home, monkeypatch, capsys):
    folder_booth(home)
    tokens = []

    def desks(settings, log, link_for, skip=frozenset(), **k):
        tokens.append(settings["device_token"])
        return [], []

    def run_desks(found, *, once, unpaired, sleep):
        if len(tokens) == 1:
            raise LinkError("Radio Booth: Unknown computer", 401)

    def wait(s):
        config.update({"device_token": "be_again"})  # `booth pair`, in another window

    monkeypatch.setattr(engine, "desks", desks)
    monkeypatch.setattr("radiobooth.link.run_all", run_desks)
    monkeypatch.setattr(cli.time, "sleep", wait)
    assert cli.main(["run"]) == 0
    assert tokens == ["be_own", "be_again"] and "pair it again with `booth pair`" in capsys.readouterr().err


def test_booth_run_waits_for_complete_settings(home):
    music, _ = folder_booth(home)
    config.update({"device_token": None})
    lines = []

    def wait(s):
        config.update({"device_token": "be_new"})

    got = cli.folders_there({}, lines.append, wait)
    assert got["device_token"] == "be_new" and lines == [
        "Radio Booth isn't set up. Waiting for `booth setup`."
    ]


def test_people_add_needs_this_computer_paired_first(home, monkeypatch, capsys):
    config.save({})
    monkeypatch.setattr("builtins.input", lambda q: pytest.fail("asked for a code"))
    assert cli.main(["people", "add"]) == 1
    assert "booth pair" in capsys.readouterr().err


def test_a_copy_stopped_with_ctrl_c_says_so(home, monkeypatch, capsys):
    from radiobooth.targets import playlist

    folder_booth(home)
    monkeypatch.setattr(web.Link, "get", lambda self, path: {"shows": SHOWS})

    def stopped(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(playlist, "copy_out", stopped)
    assert cli.main(["shows", "copy", "1"]) == 1
    assert "stopped" in capsys.readouterr().err
    assert playlist.MIXING.acquire(blocking=False)
    playlist.MIXING.release()


def test_settings_held_elsewhere_too_long_are_an_error(home):
    config.save({})
    other = config.lock_file(config.path().parent / "config.lock")
    try:
        with pytest.raises(TimeoutError), config.changing(wait_s=0.1):
            pass
    finally:
        config.unlock_close(other)
    config.update({"x": 1})
    assert config.load()["x"] == 1


def test_the_engine_reads_a_new_music_folder_after_a_change_and_only_then(home, monkeypatch):
    folder_booth(home)
    (home / "Other music").mkdir()
    scans, rounds, done = [], [], threading.Event()
    monkeypatch.setattr(engine.Engine, "scan_music", lambda self, again=False: scans.append(again))

    def run_desks(found, *, sleep, unpaired):
        rounds.append(len(scans))
        if len(rounds) == 1:  # someone added: the same music, nothing to read
            person = {
                "id": "p_jen",
                "device_token": "be_jen",
                "name": "Jen",
                "server": "https://booth.example",
            }
            config.update({"people": [person]})
            raise engine.SettingsChanged
        if len(rounds) == 2:  # another music folder: read it
            config.update({"music_folder": str(home / "Other music")})
            raise engine.SettingsChanged
        done.set()
        raise engine._Stopped

    monkeypatch.setattr(engine, "run_desks", run_desks)
    e = engine.Engine(echo=False)
    e.start()
    assert done.wait(5)
    e.stop()
    assert rounds == [0, 0, 1] and scans == [True]


def test_setup_says_when_settings_cant_be_saved(home, monkeypatch, capsys):
    def busy(changes):
        raise TimeoutError("Radio Booth's settings are busy being changed elsewhere. Try again.")

    monkeypatch.setattr(config, "update", busy)
    code = setup_flow.guided(
        "https://booth.example",
        "nash",
        ask=lambda q: "",
        open_browser=None,
        source="folder",
        music=str(home),
        shows=str(home / "shows"),
    )
    assert code == 1 and "couldn't save its settings" in capsys.readouterr().out


def test_a_lock_file_that_cant_be_made_means_nothing_runs(home, monkeypatch):
    def refuse(path):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(config, "lock_file", refuse)
    assert config.is_locked(home / "run.lock") is False


def test_the_app_starts_its_engine_before_setup_so_setup_elsewhere_reaches_it(home, monkeypatch):
    started = []
    monkeypatch.setattr(engine.Engine, "start", lambda self: started.append(True))
    monkeypatch.setattr(web, "serve", lambda app, sock, key: app.quit.set() or (_Server(), "http://x/"))
    monkeypatch.setattr(web, "bind", lambda *a: None)
    monkeypatch.setattr(web, "write_page_file", lambda link: None)
    config.save({})
    web.main("nash", background=True, lock_path=home / "run.lock")
    assert started == [True]


class _Server:
    def serve_forever(self, *a, **k):
        pass

    def shutdown(self):
        pass

    def server_close(self):
        pass


def test_the_qr_code_is_left_out_where_it_cant_be_drawn(home, monkeypatch, capsys):
    folder_booth(home)

    class Latin1(io.StringIO):
        encoding = "cp1252"

    monkeypatch.setattr("sys.stdout", Latin1())
    assert cli.main(["status", "--qr"]) == 0
    out = commands.sys.stdout.getvalue()
    assert "can't draw the QR code" in out and "█" not in out


def test_setup_with_plex_named_still_offers_to_keep_a_working_plex(home, monkeypatch):
    asked = []
    monkeypatch.setattr(
        setup_flow, "plex_step", lambda settings, **k: asked.append(k["offer_keep"]) or settings
    )
    setup_flow.music_step({}, ask=lambda q: "1", open_browser=None, source="plex")
    setup_flow.music_step({}, ask=lambda q: "1", open_browser=None)
    assert asked == [True, False]  # asked already, in the second: not twice


def test_pairing_in_setup_saves_only_what_pairing_changed(home, monkeypatch):
    from test_folder import tagged

    music = home / "Music"
    tagged(music, "a/1.flac", TITLE="One", ARTIST="A")
    monkeypatch.setattr(cli, "run", lambda args: 0)

    def redeem(self, code, name):
        config.update({"shows_folder": str(home / "corrected")})  # the running one, meanwhile
        return "be_device"

    monkeypatch.setattr(setup_flow.Link, "redeem", redeem)
    answers = iter(["ABCD-2345", "n"])
    setup_flow.guided(
        "https://booth.example",
        "nash",
        ask=lambda q: next(answers),
        open_browser=None,
        source="folder",
        music=str(music),
        shows=str(home / "shows"),
    )
    assert config.load()["shows_folder"] == str(home / "corrected")


def test_the_page_hears_of_a_plex_show_removed_in_another_window(home, monkeypatch):
    (home / "breaks").mkdir()
    config.save(
        {
            "plex_url": "http://plex",
            "plex_token": "t",
            "breaks_library": "Radio Booth",
            "breaks_dir": str(home / "breaks"),
            "device_token": "be_own",
            "server": "https://booth.example",
        }
    )
    app = commands.make_app()  # the running app's, made before the removal
    config.update({"plex_removed": ["show_abcdef123456"]})
    monkeypatch.setattr(web.Link, "get", lambda self, path: {"shows": SHOWS[:1]})
    assert app.shows()["shows"][0]["on_disk"] is False


def test_the_app_reads_a_music_folder_set_up_in_another_window(home, monkeypatch):
    monkeypatch.setattr(engine, "WATCH_S", 0.01)
    config.save({})
    scans, done = [], threading.Event()
    monkeypatch.setattr(engine.Engine, "scan_music", lambda self, again=False: scans.append(again))

    def run_desks(found, *, sleep, unpaired):
        done.set()
        raise engine._Stopped

    monkeypatch.setattr(engine, "run_desks", run_desks)
    e = engine.Engine(echo=False)
    e.start()
    wait_until = threading.Event()
    wait_until.wait(0.1)
    assert e.state == engine.NOT_SET_UP
    folder_booth(home)  # `booth setup --folder ...` in a terminal
    assert done.wait(5)
    e.stop()
    assert scans == [True]


def test_a_config_that_cant_be_read_for_a_moment_doesnt_stop_the_engine(home, monkeypatch):
    monkeypatch.setattr(engine, "WATCH_S", 0.01)
    reads = []

    def load():
        reads.append(1)
        if len(reads) < 3:
            raise PermissionError(13, "busy")
        return {}

    e = engine.Engine(load=load, echo=False)
    e.start()
    for _ in range(500):
        if len(reads) > 4:
            break
        threading.Event().wait(0.01)
    assert e._thread.is_alive() and e.state == engine.NOT_SET_UP
    e.stop()


def test_people_and_shows_say_when_settings_cant_be_saved(home, monkeypatch, capsys):
    config.save(
        {
            "device_token": "be_own",
            "server": "https://booth.example",
            "people": [
                {"id": "p_jen", "device_token": "be_jen", "name": "Jen", "server": "https://booth.example"}
            ],
        }
    )

    def busy(change):
        raise TimeoutError("Radio Booth's settings are busy being changed elsewhere. Try again.")

    monkeypatch.setattr(config, "change_people", busy)
    assert cli.main(["people", "remove", "Jen"]) == 1
    assert "busy being changed elsewhere" in capsys.readouterr().err


def test_pairing_beside_a_running_booth_says_it_takes_it_up(home, monkeypatch, capsys):
    config.save({})
    monkeypatch.setattr(web.Link, "redeem", lambda self, code, name: "be_new")
    lock = cli.single_instance(config.path().parent / "run.lock")
    try:
        assert cli.main(["pair", "ABCD-2345", "--server", "https://booth.example"]) == 0
    finally:
        lock.close()
    assert "uses it within a few seconds" in capsys.readouterr().err


def test_a_damaged_config_is_explained(home, capsys):
    config.path().parent.mkdir(parents=True, exist_ok=True)
    config.path().write_text("{not json", encoding="utf-8")
    for command in (["status"], ["shows"], ["people"]):
        assert cli.main(command) == 1
        assert "Radio Booth's settings" in capsys.readouterr().err


def test_a_pairing_that_cant_be_saved_says_the_code_is_used(home, monkeypatch, capsys):
    config.save({})
    monkeypatch.setattr(web.Link, "redeem", lambda self, code, name: "be_new")

    def busy(**k):
        raise TimeoutError("busy")

    monkeypatch.setattr(config, "changing", busy)
    assert cli.main(["pair", "ABCD-2345", "--server", "https://booth.example"]) == 1
    assert "get a new one" in capsys.readouterr().err


def test_booth_run_waits_at_start_for_a_folder_not_there_yet(home, monkeypatch, capsys):
    music, _ = folder_booth(home)
    config.update({"music_folder": str(home / "not mounted yet")})
    waited = []

    def there(settings, log):
        waited.append(settings["music_folder"])
        return config.update({"music_folder": str(music)})

    monkeypatch.setattr(cli, "folders_there", there)
    monkeypatch.setattr(engine, "desks", lambda *a, **k: ([], []))
    monkeypatch.setattr("radiobooth.link.run_all", lambda *a, **k: None)
    assert cli.main(["run"]) == 0 and waited == [str(home / "not mounted yet")]
    config.update({"music_folder": str(home / "not mounted yet")})
    assert cli.main(["run", "--once"]) == cli.NEEDS_SETUP  # a single check-in doesn't wait
    assert "isn't a folder here" in capsys.readouterr().err


def test_pairing_in_setup_forgets_the_old_accounts_name(home, monkeypatch):
    monkeypatch.setattr(setup_flow.Link, "redeem", lambda self, code, name: "be_jen")
    out = setup_flow.pair_step(
        {"device_token": "be_own", "account_name": "Thomas"},
        "https://booth.example",
        "nash",
        ask=lambda q: "n" if "Keep" in q else "JENN-0001",
    )
    assert out["device_token"] == "be_jen" and out["account_name"] is None


def test_booth_rename(home, monkeypatch, capsys):
    config.save({})
    assert cli.main(["rename", "nash"]) == 1
    assert "booth pair" in capsys.readouterr().err
    config.save({"device_token": "be_own", "server": "https://booth.example", "name": "Gardner"})
    monkeypatch.setattr(web.Link, "rename", lambda self, name: name)
    assert cli.main(["rename", "nash"]) == 0
    assert capsys.readouterr().out == "This computer is called 'nash' on Radio Booth now.\n"
    assert config.load()["name"] == "nash"
    assert cli.main(["rename", " "]) == 1
    assert "Type a name" in capsys.readouterr().err
    jen = {"id": "p_jen", "device_token": "be_jen", "name": "Jennifer", "server": "https://booth.example"}
    config.update({"people": [jen]})
    assert cli.main(["rename", "Den PC"]) == 0
    assert (
        "renames it 'Den PC (shared)' for the people sharing it too once it runs here"
        in capsys.readouterr().out
    )
    monkeypatch.setattr(commands, "running", lambda: True)
    assert cli.main(["rename", "nash"]) == 0
    assert "for the people sharing it too.\n" in capsys.readouterr().out


def test_shows_say_how_a_file_for_the_phone_is_getting_on(home, monkeypatch, capsys):
    folder_booth(home)
    files = [
        {**SHOWS[0], "file": {"status": "making"}},
        {**SHOWS[1], "file": {"status": "ready", "until": "2026-11-30T18:05:00Z", "bytes": 87_400_000}},
        {**SHOWS[2], "file": {"status": "failed", "error": "Your computer didn't finish the file in time."}},
    ]
    monkeypatch.setattr(
        web.Link, "get", lambda self, path: {"name": "Thomas"} if path == "/v0/me" else {"shows": files}
    )
    monkeypatch.setattr(commands, "clock", lambda iso, now=None: "12:05 PM" if iso else "")
    assert cli.main(["shows"]) == 0
    out = capsys.readouterr().out
    assert "File for your phone: being made..." in out
    assert "File for your phone (87 MB): ready to download on your phone until 12:05 PM." in out
    assert "File for your phone: didn't work. Your computer didn't finish the file in time." in out


def test_shows_say_which_assistant_made_them(home, monkeypatch, capsys):
    folder_booth(home)
    listed = [
        {**SHOWS[0], "by_assistant": True, "made_with": "Claude"},
        {**SHOWS[1], "by_assistant": True},  # its assistant was disconnected before Radio Booth kept names
        SHOWS[2],
    ]
    monkeypatch.setattr(
        web.Link, "get", lambda self, path: {"name": "Thomas"} if path == "/v0/me" else {"shows": listed}
    )
    assert cli.main(["shows"]) == 0
    out = capsys.readouterr().out
    assert out.count("Made with Claude") == 1 and out.count("Made by your assistant") == 1
    assert commands.made_by(SHOWS[2]) == ""


def test_phone_file_lines():
    assert commands.phone_file({"status": "delivered"}) is None
    assert commands.phone_file({"file": {"status": "expired"}}) is None
    assert commands.phone_file({"file": "nonsense"}) is None
    asked = commands.phone_file({"file": {"status": "asked"}})
    assert asked == "File for your phone: waiting to be picked up..."
    assert commands.phone_file({"file": {"status": ["ready"]}}) is None
    small = commands.phone_file({"file": {"status": "ready", "bytes": 300_000}})
    assert small == "File for your phone (1 MB): ready to download on your phone."
    assert "(3 MB)" in commands.phone_file({"file": {"status": "ready", "bytes": 2_500_000}})
    done = commands.phone_file({"file": {"status": "ready", "downloaded": True}})
    assert done == "File for your phone: downloaded. Radio Booth deletes its copy soon."


def test_clock_says_the_day_when_it_isnt_today():
    from datetime import datetime, timedelta

    noon = datetime(2026, 12, 12, 12, 0).astimezone()  # this computer's own clock, whatever its time zone
    assert commands.clock((noon + timedelta(hours=4, minutes=5)).isoformat(), noon.timestamp()) == "4:05 PM"
    assert commands.clock((noon + timedelta(hours=12, minutes=30)).isoformat(), noon.timestamp()) == (
        "Sunday 12:30 AM"
    )
    assert commands.clock("not a time", noon.timestamp()) == ""


def test_the_check_in_archiver_archives_here_and_knows_one_archived_already(home):
    from test_render import tone

    from radiobooth import archive
    from radiobooth.targets import playlist

    music, shows = folder_booth(home)
    tone(music / "a" / "1.flac", "flac", 3, 440, 0.3)
    for n, f in enumerate(sorted((shows / "breaks").rglob("*.mp3"))):
        tone(f, "libmp3lame", 2, 220 + 110 * n, 0.3, rate=24000)
    archive_it = engine.archiver(config.load())
    with playlist.MIXING:
        made = archive_it("show_abcdef123456", "Wipers On, Long Way Home")
        assert made.path.parent == shows.resolve() / archive.ARCHIVE and playlist.shows(shows) == []
        assert archive_it("show_abcdef123456", "Wipers On, Long Way Home") is None  # asked again
        with pytest.raises(archive.ArchiveGone):  # removed here, never archived
            archive_it("show_000000000000", "Gone")

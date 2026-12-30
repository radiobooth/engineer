"""Booth in the background on Linux: a systemd user service that runs the app, its page included."""

import subprocess
import sys
from pathlib import Path

import pytest

from radiobooth import autostart, cli, config, engine, onboard, setup_flow, update, web

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")

UNIT = ".config/systemd/user/radiobooth.service"
OLD = """[Unit]
Description=Radio Booth (Booth Engineer)
After=network-online.target

[Service]
ExecStart=/home/al/.local/bin/booth run
Restart=on-failure
RestartSec=30

[Install]
WantedBy=default.target
"""


@pytest.fixture
def ran(monkeypatch):
    """systemctl, noted instead of run; enabling makes the link systemd would."""
    calls = []

    def run(args, **kwargs):
        calls.append(args[2:])
        if args[2] == "enable":
            wants = Path.home() / ".config/systemd/user/default.target.wants"
            wants.mkdir(exist_ok=True)
            (wants / args[3]).unlink(missing_ok=True)
            (wants / args[3]).symlink_to(Path.home() / UNIT)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(autostart, "available", lambda platform=None: True)
    monkeypatch.setattr(autostart, "command", lambda: ["/home/al/.local/bin/booth"])
    for f in (autostart.install, autostart.remove, autostart.start_service, autostart.update_service):
        at = f.__code__.co_varnames.index("run")
        defaults = list(f.__defaults__)
        defaults[at - (f.__code__.co_argcount - len(defaults))] = run
        monkeypatch.setattr(f, "__defaults__", tuple(defaults))
    return calls


def old_service():
    unit = Path.home() / UNIT
    unit.parent.mkdir(parents=True)
    unit.write_text(OLD)
    return unit


def test_the_service_keeps_a_settings_file_of_its_own(monkeypatch, tmp_path, ran):
    monkeypatch.setenv("BOOTH_CONFIG", str(tmp_path / "100% mine" / "c.json"))
    autostart.install("linux")
    text = (Path.home() / UNIT).read_text()
    assert f'Environment="BOOTH_CONFIG={tmp_path}/100%% mine/c.json"\n' in text
    assert autostart.service_here() and autostart.installed("linux")
    monkeypatch.setenv("BOOTH_CONFIG", str(tmp_path / "other.json"))
    assert not autostart.service_here()
    monkeypatch.delenv("BOOTH_CONFIG")
    assert not autostart.service_here()


def test_a_service_that_cant_be_set_up_leaves_nothing_behind():
    def no_systemctl(args, **kwargs):
        raise FileNotFoundError("systemctl")

    with pytest.raises(OSError):
        autostart.install("linux", run=no_systemctl)
    assert not (Path.home() / UNIT).exists()


def test_the_applications_menu_opens_the_page(monkeypatch):
    monkeypatch.delenv("BOOTH_CONFIG")
    autostart.menu_entry(cmd=["/home/al/my $apps/booth"])
    entry = (Path.home() / ".local/share/applications/radiobooth.desktop").read_text()
    assert "TryExec=/home/al/my $apps/booth\n" in entry  # gone from the menu once uninstalled
    assert 'Exec="/home/al/my \\\\$apps/booth" "app"\n' in entry
    icon = Path(entry.split("Icon=")[1].splitlines()[0])
    assert icon.read_text().startswith("<svg")


def test_only_the_service_itself_counts_as_in_it(tmp_path, monkeypatch):
    monkeypatch.undo()  # the real in_service
    cgroup = tmp_path / "cgroup"
    cgroup.write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/radiobooth.service\n")
    assert autostart.in_service(cgroup)
    cgroup.write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/gnome-terminal.service\n")
    assert not autostart.in_service(cgroup)
    assert not autostart.in_service(tmp_path / "none")


def test_only_a_service_radio_booth_wrote_is_brought_up_to_date(ran):
    assert not autostart.outdated("linux")
    unit = old_service()
    assert autostart.outdated("linux")
    unit.write_text(OLD.replace("RestartSec=30", "RestartSec=30\nEnvironment=PLEX_URL=http://plex"))
    assert not autostart.outdated("linux")  # changed by hand
    unit.write_text(OLD)
    autostart.update_service()
    assert unit.read_text() == OLD.replace("booth run", "booth app --background")
    assert not autostart.outdated("linux") and ran == [["daemon-reload"]]


def test_an_updated_service_runs_the_app_from_its_next_start(monkeypatch, ran):
    monkeypatch.setattr(cli.sys, "platform", "linux")
    unit = old_service()
    opened = []
    monkeypatch.setattr(web, "main", lambda name, **kwargs: opened.append(kwargs) or 0)
    run = cli.build_parser().parse_args(["run"])
    cli.run(run)  # in a terminal: as ever (here, not paired yet)
    assert opened == [] and unit.read_text() == OLD
    monkeypatch.setattr(autostart, "in_service", lambda *a: True)
    assert cli.run(run) == 0
    assert opened == [{"background": True}] and "app --background" in unit.read_text()


def set_up(tmp_path):
    (tmp_path / "music").mkdir()
    (tmp_path / "shows").mkdir()
    config.save(
        {
            "server": "https://booth.example",
            "device_token": "be",
            "music_source": "folder",
            "music_folder": str(tmp_path / "music"),
            "shows_folder": str(tmp_path / "shows"),
        }
    )


def test_finishing_setup_hands_over_to_the_service(tmp_path, monkeypatch, ran):
    started = []
    monkeypatch.setattr(engine.Engine, "start", lambda self: started.append(True))
    monkeypatch.setattr(engine.Engine, "scan_music", lambda self, again=False: False)
    set_up(tmp_path)
    set_aside = config.load()
    config.save({})
    app = web.App("pc", platform="linux")
    config.save(set_aside)  # set up on its page
    app.engine._mark(True)  # a first read of the music, say
    app._saved()
    assert started == [True] and ["enable", "radiobooth.service"] in ran
    assert not app.quit.wait(1.5) and not app.restarting  # carries on until that's done
    app.engine._mark(False)
    assert app.quit.wait(5) and app.restarting == "background"
    assert ["restart", "radiobooth.service"] not in ran  # by `main`, once this one has let go of the lock


def test_the_service_never_restarts_itself(monkeypatch, ran):
    monkeypatch.setattr(autostart, "in_service", lambda *a: True)
    app = web.App("pc", platform="linux")
    app.act("autostart", {"on": False})
    app.act("autostart", {"on": True})
    assert not app.hand_over and not app.quit.is_set()
    assert ["restart", "radiobooth.service"] not in ran and autostart.installed("linux")


def test_opening_the_page_starts_the_service_when_its_off(monkeypatch, ran):
    monkeypatch.delenv("BOOTH_CONFIG")  # the usual settings, in this test's own home folder
    opened = []
    monkeypatch.setattr(web, "open_running", lambda open_browser: opened.append(1) or True)
    assert not web.open_service(None) and ran == []  # no service: `booth app` runs here
    old_service()
    lock = config.lock_file(config.path().parent / "run.lock")
    assert not web.open_service(None) and ran == [["daemon-reload"]]  # never cut off a show on its way
    config.unlock_close(lock)
    ran.clear()
    assert web.open_service(None) and ran == [["restart", "radiobooth.service"]]
    lock = config.lock_file(config.path().parent / "run.lock")
    ran.clear()
    assert not web.open_service(None) and ran == []  # running already
    config.unlock_close(lock)


def test_without_a_desktop_the_app_points_to_the_commands(monkeypatch, capsys):
    monkeypatch.setattr(web, "desktop", lambda: False)
    assert web.main("pc") == 1
    assert "booth setup" in capsys.readouterr().out


def test_folders_open_on_the_desktop_the_service_started_before(monkeypatch, tmp_path):
    monkeypatch.setattr(autostart, "in_service", lambda *a: True)
    monkeypatch.setattr(autostart, "desktop_env", lambda: {"DISPLAY": ":7"})
    calls = []
    web.open_folder(tmp_path, "linux", popen=lambda args, **k: calls.append((args, k["env"]["DISPLAY"])))
    scope = ["systemd-run", "--user", "--scope", "--quiet"]  # outlives the service
    assert calls == [([*scope, "xdg-open", str(tmp_path)], ":7")]
    monkeypatch.undo()
    out = subprocess.CompletedProcess([], 0, "HOME=/home/al\nDISPLAY=:7\n", "")
    assert autostart.desktop_env(run=lambda *a, **k: out) == {"DISPLAY": ":7"}


def test_updating_says_to_restart_the_service(monkeypatch, ran):
    monkeypatch.setattr("radiobooth.onboard.in_container", lambda: False)
    assert "systemctl" not in update.how_to_update("linux")
    autostart.install("linux")
    assert "systemctl --user restart radiobooth" in update.how_to_update("linux")


def test_settings_elsewhere_reach_the_service_and_the_menu(monkeypatch, tmp_path, ran):
    monkeypatch.delenv("BOOTH_CONFIG")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "my cfg"))
    autostart.install("linux")
    named = f"BOOTH_CONFIG={tmp_path}/my cfg/radiobooth/config.json"
    assert f'Environment="{named}"\n' in (Path.home() / UNIT).read_text()
    entry = (Path.home() / ".local/share/applications/radiobooth.desktop").read_text()
    assert f'Exec="env" "{named}" "' in entry


def test_program_paths_are_quoted_for_systemd():
    assert 'ExecStart="/data/o\'brien/100%% me/booth" app --background\n' in autostart.systemd_unit(
        ["/data/o'brien/100% me/booth"]
    )


def test_another_booths_service_is_left_alone(monkeypatch, tmp_path, ran):
    autostart.install("linux")
    text = (Path.home() / UNIT).read_text()
    monkeypatch.setenv("BOOTH_CONFIG", str(tmp_path / "second" / "config.json"))
    app = web.App("pc", platform="linux")
    assert not app.state()["autostart"]["on"]
    for on in (True, False):
        with pytest.raises(web.SetupError, match="another Radio Booth"):
            app.act("autostart", {"on": on})
    assert (Path.home() / UNIT).read_text() == text and not app.hand_over


def test_a_service_that_was_there_survives_a_failure(monkeypatch, ran):
    monkeypatch.delenv("BOOTH_CONFIG")
    unit = old_service()

    def no_bus(args, **kwargs):
        return subprocess.CompletedProcess(args, 1, "", "Failed to connect to bus")

    with pytest.raises(OSError, match="connect to bus"):
        autostart.install("linux", run=no_bus)
    assert unit.read_text() == OLD


def test_settings_only_the_terminal_has_keep_booth_there(tmp_path, monkeypatch, ran):
    set_up(tmp_path)
    monkeypatch.setenv("BOOTH_SHOWS_FOLDER", str(tmp_path))
    app = web.App("pc", platform="linux")
    with pytest.raises(web.SetupError, match="BOOTH_SHOWS_FOLDER"):
        app.act("autostart", {"on": True})
    assert ran == []


def test_a_no_in_the_terminal_setup_stays_a_no(tmp_path, monkeypatch, ran):
    monkeypatch.setattr(engine.Engine, "start", lambda self: None)
    monkeypatch.setattr(engine.Engine, "scan_music", lambda self, again=False: False)
    set_up(tmp_path)
    app = web.App("pc", platform="linux")
    app._saved()  # something changed on the page later
    assert ran == [] and not app.hand_over


def test_turning_off_or_changing_your_mind_ends_the_hand_over(monkeypatch, ran):
    monkeypatch.setattr(engine.Engine, "start", lambda self: None)
    for action, body in (("quit", {}), ("autostart", {"on": False})):
        app = web.App("pc", platform="linux")
        app.engine._mark(True)
        app.act("autostart", {"on": True})
        assert app.hand_over
        app.act(action, body)
        assert not app.hand_over
        app._leave(object(), pause=0)
        assert not app.restarting


def test_the_service_tries_again_while_another_booth_runs(monkeypatch, tmp_path):
    lock = config.lock_file(tmp_path / "run.lock")
    assert web.main("pc", background=True, lock_path=tmp_path / "run.lock") == 0
    monkeypatch.setattr(autostart, "in_service", lambda *a: True)
    assert web.main("pc", background=True, lock_path=tmp_path / "run.lock") == 5
    config.unlock_close(lock)


def test_a_service_from_before_settings_elsewhere_worked_is_taken_over(monkeypatch, tmp_path, ran):
    monkeypatch.delenv("BOOTH_CONFIG")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    unit = old_service()  # it ran a Booth nobody had set up
    autostart.install("linux")
    assert f"BOOTH_CONFIG={tmp_path}/cfg/radiobooth/config.json" in unit.read_text()


def test_a_service_changed_by_hand_is_switched_but_never_rewritten(monkeypatch, ran):
    monkeypatch.delenv("BOOTH_CONFIG")
    monkeypatch.setattr(autostart, "in_service", lambda *a: True)
    monkeypatch.setenv("PLEX_TOKEN", "from-the-unit")
    unit = old_service()
    mine = OLD.replace("booth run", "booth app --background\nEnvironment=PLEX_TOKEN=from-the-unit")
    unit.write_text(mine)
    app = web.App("pc", platform="linux")
    app.act("autostart", {"on": False})
    app.act("autostart", {"on": True})
    assert unit.read_text() == mine and ran[-1] == ["enable", "radiobooth.service"]


def test_only_the_variables_a_setup_reads_matter(tmp_path, monkeypatch):
    set_up(tmp_path)
    monkeypatch.setenv("PLEX_TOKEN", "for another tool")
    assert engine.only_in_env(config.load()) == []
    assert engine.only_in_env({"plex_token": "saved"}) == ["PLEX_TOKEN"]


def test_a_breaks_folder_booth_cant_write_in_is_said_at_setup(monkeypatch):
    monkeypatch.setattr(onboard, "writable", lambda folder: False)
    with pytest.raises(onboard.SetupError, match="can't write"):
        onboard.check_writable("/srv/radiobooth")


def test_a_share_that_cant_be_mounted_counts_as_not_there(tmp_path, monkeypatch, capsys):
    set_up(tmp_path)

    def no_device(path, *a, **k):
        raise OSError(19, "No such device")

    monkeypatch.setattr(Path, "is_dir", no_device)
    monkeypatch.setattr("os.path.isdir", lambda p: False)
    assert cli.run(cli.build_parser().parse_args(["run", "--once"])) == cli.NEEDS_SETUP
    assert "is the drive or share connected?" in capsys.readouterr().err


def test_a_hand_changed_service_without_a_page_isnt_started_for_one(monkeypatch, ran):
    monkeypatch.delenv("BOOTH_CONFIG")
    old_service().write_text(OLD.replace("Restart=", "Environment=PLEX_URL=http://plex\nRestart="))
    assert not web.open_service(None) and ran == []  # `booth app` runs here instead, with the page


def test_the_page_says_to_wait_for_the_move(monkeypatch, ran):
    app = web.App("pc", platform="linux")
    app.engine._mark(True)
    app.act("autostart", {"on": True})
    assert app.state()["autostart"]["moving"] and "leave the terminal open" in app.engine.lines[-1]
    app.act("quit", {})


def test_a_breaks_folder_typed_from_home_is_saved_in_full(monkeypatch):
    folder = Path.home() / "nas" / "Radio Booth"
    folder.mkdir(parents=True)
    breaks = {"title": "Radio Booth", "Location": [{"path": "/srv/Radio Booth"}]}
    assert setup_flow.remote_breaks_dir(breaks, "nas", lambda q: "~/nas/Radio Booth") == str(folder)

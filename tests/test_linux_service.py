"""Booth in the background on Linux: a systemd user service that runs the app, its page included."""

import subprocess
import sys
from pathlib import Path

import pytest

from radiobooth import autostart, cli, config, engine, update, web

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


def test_the_applications_menu_opens_the_page():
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
    app = web.App("pc", platform="linux")
    app._saved()
    assert app.state()["restarting"] == "background" and started == []
    assert app.quit.wait(5)
    assert ["enable", "radiobooth.service"] in ran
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
    assert web.open_service(None) and ran == [["daemon-reload"], ["restart", "radiobooth.service"]]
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
    web.open_folder(tmp_path, "linux", popen=lambda args, **k: calls.append((args[0], k["env"]["DISPLAY"])))
    assert calls == [("xdg-open", ":7")]
    monkeypatch.undo()
    out = subprocess.CompletedProcess([], 0, "HOME=/home/al\nDISPLAY=:7\n", "")
    assert autostart.desktop_env(run=lambda *a, **k: out) == {"DISPLAY": ":7"}


def test_updating_says_to_restart_the_service(monkeypatch, ran):
    monkeypatch.setattr("radiobooth.onboard.in_container", lambda: False)
    assert "systemctl" not in update.how_to_update("linux")
    autostart.install("linux")
    assert "systemctl --user restart radiobooth" in update.how_to_update("linux")

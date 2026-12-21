import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from radiobooth import update

D = update.DOWNLOADS + "v0.2.1/"
REAL_FETCH = update.fetch  # (tests swap it for one that never reaches GitHub)


def release_json(tag="v0.2.1", extra=()):
    assets = [
        {"name": "RadioBooth-Windows.exe", "browser_download_url": D + "RadioBooth-Windows.exe"},
        {"name": "RadioBooth-macOS.zip", "browser_download_url": D + "RadioBooth-macOS.zip"},
        {"name": "SHA256SUMS", "browser_download_url": D + "SHA256SUMS"},
        *extra,
    ]
    return json.dumps({"tag_name": tag, "assets": assets}).encode()


def test_versions_compare_as_numbers():
    assert update.newer("0.10.0", "0.9.9") and update.newer("v0.2.0", "0.1.4")
    assert not update.newer("0.1.4", "0.1.4") and not update.newer("0.1.3", "0.1.4")
    assert not update.newer("0.2.0-rc1", "0.1.4") and not update.newer("nonsense", "0.1.4")


def test_only_this_projects_own_downloads_are_used():
    evil = {"name": "RadioBooth-Windows.exe", "browser_download_url": "https://evil.example/booth.exe"}
    got = update.latest_release(lambda url: release_json(extra=[evil]))
    assert got["version"] == "0.2.1"
    assert got["assets"]["RadioBooth-Windows.exe"] == D + "RadioBooth-Windows.exe"
    with pytest.raises(update.UpdateError):
        update.latest_release(lambda url: b"<html>captive portal</html>")


def test_downloads_under_the_repos_old_name_still_count():
    old = update.OLD_DOWNLOADS + "v0.2.1/RadioBooth-macOS.zip"
    mac = {"name": "RadioBooth-macOS.zip", "browser_download_url": old}
    got = update.latest_release(lambda url: release_json(extra=[mac]))
    assert got["assets"]["RadioBooth-macOS.zip"] == old
    assert "booth-engineer" not in update.LATEST  # asks under the new name


def test_checksums_are_read_like_sha256sum_writes_them():
    sums = update.parse_sums(
        "a" * 64 + "  RadioBooth-Windows.exe\n" + "b" * 64 + " *RadioBooth-macOS.zip\njunk\n"
    )
    assert sums == {"RadioBooth-Windows.exe": "a" * 64, "RadioBooth-macOS.zip": "b" * 64}


def frozen_windows_app(tmp_path, monkeypatch, body=b"MZ old"):
    exe = tmp_path / "Radio Booth" / "RadioBooth.exe"
    exe.parent.mkdir()
    exe.write_bytes(body)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    return exe


def test_a_windows_update_swaps_the_app_file(tmp_path, monkeypatch):
    exe = frozen_windows_app(tmp_path, monkeypatch)
    new = b"MZ new"
    sums = f"{hashlib.sha256(new).hexdigest()}  RadioBooth-Windows.exe\n".encode()
    release = update.latest_release(lambda url: release_json())

    def fetch_file(url, dest, expected):
        assert url == D + "RadioBooth-Windows.exe"
        dest.write_bytes(new)
        assert hashlib.sha256(new).hexdigest() == expected

    assert update.apply(release, "win32", get=lambda url: sums, fetch_file=fetch_file) == "0.2.1"
    assert exe.read_bytes() == new
    old = exe.with_name("RadioBooth.old.exe")
    assert old.read_bytes() == b"MZ old"
    update.tidy("win32")
    assert not old.exists()


def test_a_windows_update_waits_while_windows_holds_the_new_file(tmp_path, monkeypatch):
    exe = frozen_windows_app(tmp_path, monkeypatch)
    new = tmp_path / "new.exe"
    new.write_bytes(b"MZ new")
    real, refused = update.os.replace, []

    def replace(src, dst):
        if Path(src) == new and len(refused) < 3:  # the virus scan is still reading it
            refused.append(src)
            raise PermissionError(32, "The process cannot access the file")
        real(src, dst)

    monkeypatch.setattr(update.os, "replace", replace)
    update.swap_windows(new, exe, sleep=lambda s: None)
    assert exe.read_bytes() == b"MZ new" and len(refused) == 3


def test_a_windows_update_steps_round_an_old_copy_still_in_use(tmp_path, monkeypatch):
    exe = frozen_windows_app(tmp_path, monkeypatch)
    stuck = exe.with_name("RadioBooth.old.exe")
    stuck.write_bytes(b"MZ older, still running")
    real = Path.unlink

    def unlink(self, missing_ok=False):
        if self == stuck:
            raise PermissionError(5, "Access is denied")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    new = tmp_path / "new.exe"
    new.write_bytes(b"MZ new")
    update.swap_windows(new, exe, sleep=lambda s: None)
    assert exe.read_bytes() == b"MZ new"
    assert exe.with_name("RadioBooth.old1.exe").read_bytes() == b"MZ old"
    monkeypatch.setattr(Path, "unlink", real)
    update.tidy("win32")
    assert not stuck.exists() and not exe.with_name("RadioBooth.old1.exe").exists() and exe.exists()


def test_a_read_only_old_copy_is_removed_all_the_same(tmp_path, monkeypatch):
    exe = frozen_windows_app(tmp_path, monkeypatch)
    stuck = exe.with_name("RadioBooth.old.exe")
    stuck.write_bytes(b"MZ 0.1, marked read-only")
    writable = []
    real_unlink, real_chmod = Path.unlink, update.os.chmod

    def unlink(self, missing_ok=False):
        if self == stuck and not writable:  # how Windows treats a read-only file
            raise PermissionError(5, "Access is denied")
        real_unlink(self, missing_ok=missing_ok)

    def chmod(path, mode):
        writable.append(Path(path))
        real_chmod(path, mode)

    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(update.os, "chmod", chmod)
    new = tmp_path / "new.exe"
    new.write_bytes(b"MZ new")
    update.swap_windows(new, exe, sleep=lambda s: None)
    assert writable == [stuck] and exe.read_bytes() == b"MZ new" and stuck.read_bytes() == b"MZ old"


def test_a_release_without_a_checksum_is_not_installed(tmp_path, monkeypatch):
    exe = frozen_windows_app(tmp_path, monkeypatch)
    release = update.latest_release(lambda url: release_json())
    with pytest.raises(update.UpdateError, match="no checksum"):
        update.apply(release, "win32", get=lambda url: b"", fetch_file=pytest.fail)
    release["assets"].pop("SHA256SUMS")
    with pytest.raises(update.UpdateError, match="no checked download"):
        update.apply(release, "win32", get=pytest.fail, fetch_file=pytest.fail)
    assert exe.read_bytes() == b"MZ old"


def test_a_download_that_doesnt_match_is_thrown_away(tmp_path, monkeypatch):
    payload = b"tampered"

    class Resp:
        def __init__(self):
            self.chunks = [payload, b""]

        def read(self, n):
            return self.chunks.pop(0)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(update.urllib.request, "urlopen", lambda req, timeout: Resp())
    dest = tmp_path / "RadioBooth-Windows.exe"
    with pytest.raises(update.UpdateError, match="checksum"):
        update.download(D + "RadioBooth-Windows.exe", dest, "0" * 64)
    assert not dest.exists()
    update.download(D + "RadioBooth-Windows.exe", dest, hashlib.sha256(payload).hexdigest())
    assert dest.read_bytes() == payload


def test_a_mac_update_swaps_the_whole_app(tmp_path, monkeypatch):
    from test_macapp import make_app

    app = make_app(tmp_path / "Applications", b"old")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app / "Contents" / "MacOS" / "booth-arm64"))
    zip_file = tmp_path / "RadioBooth-macOS.zip"
    zip_file.write_bytes(b"zip")

    def ditto(args, **k):  # stands in for unpacking the zip
        assert args[:3] == ["ditto", "-x", "-k"]
        make_app(Path(args[-1]), b"new")
        return SimpleNamespace(returncode=0)

    update.swap_mac(zip_file, app, run=ditto)
    assert (app / "Contents" / "MacOS" / "booth-arm64").read_bytes() == b"new"
    assert sorted(p.name for p in app.parent.iterdir()) == ["Radio Booth.app"]  # nothing left behind


def test_only_the_apps_update_themselves(monkeypatch):
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert update.installed("win32") is None
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert update.installed("linux") is None


def test_restarting_starts_the_new_version_in_the_background(monkeypatch, tmp_path):
    started = []
    monkeypatch.delenv("XPC_SERVICE_NAME", raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Radio Booth\RadioBooth.exe")
    update.relaunch("win32", popen=lambda args, **k: started.append((args, k)))
    ((args, kwargs),) = started
    assert args == [r"C:\Radio Booth\RadioBooth.exe", "app", "--background", "--wait"]
    assert kwargs["creationflags"]
    # Its own unpacked files, not the old version's (which go when the old version exits).
    assert kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1" and kwargs["env"][update.FRESH] == "1"

    ran = []
    monkeypatch.setenv("XPC_SERVICE_NAME", "com.radiobooth.engineer")
    monkeypatch.setattr(update.os, "getuid", lambda: 501, raising=False)
    update.relaunch("darwin", popen=pytest.fail, run=lambda args: ran.append(args))
    assert ran == [["launchctl", "kickstart", "-k", "gui/501/com.radiobooth.engineer"]]


def test_a_version_started_by_an_older_update_starts_again_afresh(monkeypatch):
    from radiobooth import cli

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv(update.FRESH, raising=False)
    argv = ["RadioBooth.exe", "app", "--background", "--wait"]
    assert update.started_by_old_update(argv)
    assert not update.started_by_old_update(["RadioBooth.exe", "app", "--background"])  # sign-in start
    relaunched = []
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(update, "relaunch", lambda *a, **k: relaunched.append(1))
    assert cli.app(cli.build_parser().parse_args(argv[1:])) == 0 and relaunched == [1]
    monkeypatch.setenv(update.FRESH, "1")  # started by relaunch() from now on: carries on
    assert not update.started_by_old_update(argv)


RELEASE_BODY = """- **Updates tell you when they fail.** If "Update now" can't finish, the page says why and
  offers "Try again".
- Help is on [Discord](https://discord.gg/example).

---

Download the file for your computer. [Setup steps](https://example.com)

- not a change
"""


def test_whats_new_comes_from_the_release_notes():
    assert update.notes(RELEASE_BODY) == [
        '**Updates tell you when they fail.** If "Update now" can\'t finish, the page says why and '
        'offers "Try again".',
        "Help is on Discord.",
    ]
    # Releases from before CHANGELOG.md have only the download footer: nothing to show.
    assert update.notes("Download the file for your computer. [Setup steps](https://example.com)") == []
    assert update.notes("- " + "x" * 5000 + "\n---\n")[0] == "x" * update.MAX_NOTE_CHARS


def test_the_updater_offers_whats_new_only_for_a_newer_version(monkeypatch):
    data = json.loads(release_json(tag="v99.0"))
    got = update.latest_release(lambda url: json.dumps(data | {"body": RELEASE_BODY}).encode())
    assert got["notes"][1] == "Help is on Discord."
    assert update.latest_release(lambda url: release_json())["notes"] == []  # no body at all

    up = update.Updater(busy=lambda: False, restart=lambda: None, auto=lambda: False)
    monkeypatch.setattr(update, "latest_release", lambda: got)
    up.check()
    assert up.status()["notes"] == got["notes"]
    monkeypatch.setattr(update, "latest_release", lambda: got | {"version": "0.0.1"})
    up.check()
    assert up.status()["notes"] == []


def test_a_long_whats_new_line_is_cut_without_a_dangling_bold():
    cut = update.notes("- " + "x" * (update.MAX_NOTE_CHARS - 2) + " **Bold part** after\n---\n")[0]
    assert "**" not in cut and len(cut) == update.MAX_NOTE_CHARS


def test_checks_leave_an_install_alone(monkeypatch):
    up = update.Updater(busy=lambda: False, restart=lambda: None, auto=lambda: False)
    first = {"version": "99.0", "assets": {}, "notes": []}
    monkeypatch.setattr(update, "latest_release", lambda: first)
    up.check()
    # "Update now" is waiting for a show: a check meanwhile changes nothing.
    up._lock.acquire()
    up.state = "installing"
    monkeypatch.setattr(update, "latest_release", lambda: first | {"version": "100.0"})
    up.check()
    assert up.state == "installing" and up._release is first
    up._lock.release()

    # A check that fails while a version is ready to install isn't a failed install.
    def offline():
        raise update.UpdateError("couldn't reach GitHub")

    monkeypatch.setattr(update, "latest_release", offline)
    up.check()
    assert up.state == "available" and up.message == ""


def test_leftover_downloads_are_tidied(tmp_path, monkeypatch):
    exe = tmp_path / "RadioBooth.exe"
    exe.write_bytes(b"app")
    (tmp_path / ".booth-download-abc").mkdir()
    (tmp_path / ".booth-download-abc" / "RadioBooth-Windows.exe").write_bytes(b"new")
    monkeypatch.setattr(update, "installed", lambda platform=None: exe)
    update.tidy("win32")
    assert not (tmp_path / ".booth-download-abc").exists() and exe.exists()


def test_installs_that_cant_update_themselves_say_how(monkeypatch):
    from radiobooth import onboard

    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(onboard, "in_container", lambda: False)
    assert "uv tool upgrade radiobooth" in update.how_to_update("linux")

    monkeypatch.setattr(onboard, "in_container", lambda: True)
    assert "docker compose pull" in update.how_to_update("linux")
    assert "ghcr.io/radiobooth/engineer" in update.how_to_update("linux")
    monkeypatch.setattr(update, "installed", lambda platform: Path("RadioBooth.exe"))
    assert "by itself" in update.how_to_update("win32")


def test_the_command_says_once_in_its_log_that_a_new_version_is_out(monkeypatch):
    from radiobooth import onboard

    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(onboard, "in_container", lambda: True)
    logged = []
    up = update.Updater(
        busy=lambda: False, restart=lambda: pytest.fail("restarted"), auto=lambda: True, log=logged.append
    )
    assert not up.can_install
    monkeypatch.setattr(update, "latest_release", lambda: {"version": "99.0", "assets": {}, "notes": []})
    up.check()
    up.check()  # every few hours: said once a version
    assert len(logged) == 1 and "Radio Booth 99.0 is out" in logged[0] and "docker compose pull" in logged[0]
    assert "docker compose pull" in up.status()["how"]
    monkeypatch.setattr(update, "latest_release", lambda: {"version": "100.0", "assets": {}, "notes": []})
    up.check()
    assert len(logged) == 2 and "100.0" in logged[1]

    monkeypatch.setattr(update, "latest_release", lambda: {"version": "0.0.1", "assets": {}, "notes": []})
    quiet = update.Updater(busy=lambda: False, restart=lambda: None, auto=lambda: False, log=logged.append)
    quiet.check()
    assert len(logged) == 2  # up to date: nothing to say


def test_status_asks_github_only_briefly_and_remembers(monkeypatch, tmp_path):
    asked = []

    def fetch(url, timeout=30):
        asked.append(timeout)
        return release_json(tag="v99.0")

    monkeypatch.setattr(update, "fetch", fetch)
    assert update.latest_quickly() == "99.0" and asked == [5]
    assert update.latest_quickly() == "99.0" and asked == [5]  # remembered: GitHub isn't asked again

    (tmp_path / "latest.json").write_text(json.dumps({"version": "99.0", "at": 0}))  # long ago
    monkeypatch.setattr(update, "fetch", lambda url, timeout=30: release_json(tag="v100.0"))
    assert update.latest_quickly() == "100.0"


def test_status_shrugs_off_github_failing_or_dawdling(monkeypatch):
    import http.client
    import threading

    def cut_short(req, timeout):
        raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(update.urllib.request, "urlopen", cut_short)
    with pytest.raises(update.UpdateError):
        REAL_FETCH(update.LATEST)  # a reply cut short is GitHub not answering, as for the app's checks
    monkeypatch.setattr(update, "fetch", REAL_FETCH)
    assert update.latest_quickly() is None

    hold = threading.Event()
    monkeypatch.setattr(update, "fetch", lambda url, timeout=30: hold.wait() or b"")
    assert update.latest_quickly(timeout=0.1) is None  # a name lookup that never ends doesn't hold it up
    hold.set()


def test_a_check_notes_whats_out_for_status(monkeypatch, tmp_path):
    up = update.Updater(busy=lambda: False, restart=lambda: None, auto=lambda: False)
    monkeypatch.setattr(update, "latest_release", lambda: {"version": "99.0", "assets": {}, "notes": []})
    up.check()
    assert update.remembered_latest(60) == "99.0"

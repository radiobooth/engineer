import os
import tempfile
from pathlib import Path

import pytest

from radiobooth import autostart, update

# No test sees the Radio Booth set up on the computer running it (its saved settings, or the ones in its
# environment): with those, a test could read, or change, someone's real music library. For the whole run, not
# only each test: a thread that outlives its test, or a test that undoes its monkeypatches, lands here too.
for _var in list(os.environ):
    if _var.startswith(("BOOTH_", "PLEX_", "SUBSONIC_")):
        del os.environ[_var]
_run = tempfile.TemporaryDirectory(prefix="radiobooth-tests-", ignore_cleanup_errors=True)
os.environ["BOOTH_CONFIG"] = str(Path(_run.name) / "config.json")


@pytest.fixture(autouse=True)
def no_github(monkeypatch, tmp_path):
    """No test asks GitHub what's out (`booth status`, update checks): one that wants an answer stubs it. The
    every-few-hours checks `booth run` and `booth app` start don't run either (tests may patch time.sleep),
    and what's out is noted in this test's own folder."""

    def offline(url, timeout=30):
        raise update.UpdateError("tests don't reach GitHub")

    monkeypatch.setattr(update, "fetch", offline)
    monkeypatch.setattr(update.Updater, "start", lambda self: None)
    monkeypatch.setattr(update, "_latest_file", lambda: tmp_path / "latest.json")


@pytest.fixture(autouse=True)
def no_saved_settings(monkeypatch, tmp_path):
    """Each test starts with no settings, in its own folder. A test that wants some makes them."""
    monkeypatch.setenv("BOOTH_CONFIG", str(tmp_path / "unset" / "config.json"))


@pytest.fixture(autouse=True)
def no_real_service(monkeypatch, tmp_path):
    """No test touches the systemd service or menu entry of the person running it: a home folder of its own,
    and no systemd there. One about the service says there is."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(autostart, "available", lambda platform=None: platform in ("win32", "darwin"))
    monkeypatch.setattr(autostart, "in_service", lambda *a: False)

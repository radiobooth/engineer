import pytest

from radiobooth import update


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

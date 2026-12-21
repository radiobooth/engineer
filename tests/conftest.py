import pytest

from radiobooth import update


@pytest.fixture(autouse=True)
def no_github(monkeypatch):
    """No test asks GitHub what's out (`booth status`, update checks): one that wants an answer stubs it."""

    def offline(url, timeout=30):
        raise update.UpdateError("tests don't reach GitHub")

    monkeypatch.setattr(update, "fetch", offline)

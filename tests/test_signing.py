import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "packaging"))
import signing  # noqa: E402

ROOT = Path(__file__).parent.parent


def full(app: str) -> dict[str, str]:
    return {name: "x" for name in signing.SETTINGS[app]}


@pytest.mark.parametrize("app", ["macOS", "Windows"])
def test_signs_once_every_setting_is_there(app):
    assert signing.decide(app, full(app)) is True


@pytest.mark.parametrize("app", ["macOS", "Windows"])
def test_builds_unsigned_while_nothing_is_set_up(app):
    assert signing.decide(app, {}) is False
    assert signing.decide(app, {"RELEASE": "v1.0.0"}) is False  # releases too, until signing is required
    assert signing.decide(app, full("Windows" if app == "macOS" else "macOS")) is False  # the other app's


@pytest.mark.parametrize("app", ["macOS", "Windows"])
def test_half_set_up_stops_the_build(app):
    env = full(app)
    gone = signing.SETTINGS[app][-1]
    env[gone] = "  "  # an empty secret counts as missing
    with pytest.raises(signing.SigningError, match=gone):
        signing.decide(app, env)


def test_once_required_a_release_must_be_signed():
    env = {"RELEASE": "v1.0.0", "SIGNING_REQUIRED": "true"}
    with pytest.raises(signing.SigningError, match="unsigned macOS"):
        signing.decide("macOS", env)
    assert signing.decide("macOS", {"SIGNING_REQUIRED": "true"}) is False  # a build that isn't a release
    assert signing.decide("macOS", {**env, **full("macOS")}) is True


def test_main_writes_the_decision(tmp_path, monkeypatch, capsys):
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["signing.py", "Windows"])
    monkeypatch.setattr(signing.os, "environ", {"GITHUB_OUTPUT": str(out), **full("Windows")})
    signing.main()
    assert out.read_text() == "sign=true\n"
    monkeypatch.setattr(signing.os, "environ", {"GITHUB_OUTPUT": str(out)})
    signing.main()
    assert out.read_text().splitlines()[-1] == "sign=false"
    assert "not signed" in capsys.readouterr().out


def test_the_workflow_passes_every_setting():
    # A setting the workflow forgets to pass would look missing forever, and the app would never be signed.
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    for names in signing.SETTINGS.values():
        for name in names:
            source = "secrets" if name.startswith("MACOS_") else "vars"
            assert f"{name}: ${{{{ {source}.{name} }}}}" in workflow, name

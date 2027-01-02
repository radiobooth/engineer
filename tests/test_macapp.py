import plistlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import radiobooth
from radiobooth import autostart, cli, macapp


def make_app(where: Path, body: bytes = b"booth") -> Path:
    app = where / "Radio Booth.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    for name in ("Radio Booth", "booth-arm64"):
        exe = app / "Contents" / "MacOS" / name
        exe.write_bytes(body)
        exe.chmod(0o755)
    (app / "Contents" / "Info.plist").write_bytes(b"<plist/>")
    return app


def test_the_app_knows_its_bundle(tmp_path):
    app = make_app(tmp_path)
    assert macapp.bundle(app / "Contents" / "MacOS" / "booth-arm64") == app
    assert macapp.bundle(tmp_path / "Downloads" / "booth") is None


def test_a_downloaded_app_moves_into_applications(tmp_path):
    app = make_app(tmp_path / "Downloads")
    shared, own = tmp_path / "Applications", tmp_path / "home" / "Applications"
    shared.mkdir()
    placed = macapp.install(app, tmp_path / "home", [shared, own])
    assert placed == shared / "Radio Booth.app"
    exe = placed / "Contents" / "MacOS" / "Radio Booth"
    assert exe.read_bytes() == b"booth"
    assert sys.platform == "win32" or exe.stat().st_mode & 0o111  # still runs
    assert sorted(p.name for p in shared.iterdir()) == ["Radio Booth.app"]  # nothing left over


def test_without_a_shared_applications_folder_it_uses_the_users_own(tmp_path):
    app = make_app(tmp_path / "Downloads")
    own = tmp_path / "home" / "Applications"
    assert macapp.install(app, tmp_path / "home", [tmp_path / "nope", own]) == own / "Radio Booth.app"


def test_a_newer_download_replaces_the_app(tmp_path):
    apps = tmp_path / "Applications"
    make_app(apps, b"old")
    new = make_app(tmp_path / "Downloads", b"new")
    placed = macapp.install(new, tmp_path, [apps])
    assert (placed / "Contents" / "MacOS" / "Radio Booth").read_bytes() == b"new"
    assert sorted(p.name for p in apps.iterdir()) == ["Radio Booth.app"]


def test_an_app_already_in_applications_stays_put(tmp_path):
    apps = tmp_path / "Applications"
    app = make_app(apps)
    assert macapp.install(app, tmp_path, [apps]) == app


def test_opened_from_finder_it_starts_the_installed_app(tmp_path, monkeypatch):
    app = make_app(tmp_path / "Downloads")
    monkeypatch.setattr(macapp, "folders", lambda home: [tmp_path / "Applications"])
    started = []
    code = macapp.open_app(
        app / "Contents" / "MacOS" / "booth-arm64",
        tmp_path,
        run=lambda *a, **k: pytest.fail("nothing to restart"),
        popen=lambda args, **k: started.append(args),
    )
    assert code == 0
    assert started == [[str(tmp_path / "Applications/Radio Booth.app/Contents/MacOS/Radio Booth"), "app"]]


def test_an_app_already_in_applications_carries_on_itself(tmp_path, monkeypatch):
    app = make_app(tmp_path / "Applications")
    monkeypatch.setattr(macapp, "folders", lambda home: [tmp_path / "Applications"])
    assert macapp.open_app(app / "Contents" / "MacOS" / "booth-arm64", tmp_path, popen=pytest.fail) is None


def test_only_the_mac_app_opened_without_a_window_hands_over(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app / "Contents" / "MacOS" / "booth-arm64"))
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))
    assert macapp.opened_from_finder([], "darwin")
    assert not macapp.opened_from_finder(["run"], "darwin")  # started at sign-in
    assert not macapp.opened_from_finder([], "win32")
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    assert not macapp.opened_from_finder([], "darwin")  # already in Terminal


def test_the_main_entry_hands_over_to_the_app_in_applications(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "argv", ["booth-arm64"])
    monkeypatch.setattr(macapp, "opened_from_finder", lambda argv: True)
    monkeypatch.setattr(macapp, "open_app", lambda exe: 7)
    assert cli.main() == 7


def test_starting_at_sign_in_uses_the_app_in_applications(tmp_path, monkeypatch):
    app = make_app(tmp_path / "Downloads")
    apps = tmp_path / "Applications"
    apps.mkdir()
    monkeypatch.setattr(macapp, "folders", lambda home: [apps])
    monkeypatch.setattr(autostart.sys, "frozen", True, raising=False)
    monkeypatch.setattr(autostart, "command", lambda: [str(app / "Contents" / "MacOS" / "booth-arm64")])
    legacy = tmp_path / "Library" / "Application Support" / "Radio Booth" / "Radio Booth"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"the old .command download")
    (legacy.parent / "breaks").mkdir()

    said = autostart.install("darwin", tmp_path, run=lambda *a, **k: None)
    assert "Applications" in said
    plist = plistlib.loads((tmp_path / "Library/LaunchAgents/com.radiobooth.engineer.plist").read_bytes())
    launcher = str(apps / "Radio Booth.app/Contents/MacOS/Radio Booth")
    assert plist["ProgramArguments"] == [launcher, "app", "--background"]
    assert plist["KeepAlive"] == {"SuccessfulExit": False}  # turned off on its page, it stays off
    assert plist["AssociatedBundleIdentifiers"] == ["com.radiobooth.engineer"]
    assert not legacy.exists() and (legacy.parent / "breaks").is_dir()  # only the old program goes


def test_the_app_bundle_is_put_together(tmp_path):
    sys.path.insert(0, str(Path(__file__).parent.parent / "packaging"))
    try:
        import mac_app
    finally:
        sys.path.pop(0)
    parts = []
    for name in ("launcher", "arm64", "x86_64"):
        (tmp_path / name).write_bytes(name.encode())
        parts.append(tmp_path / name)
    (tmp_path / "NOTICES.txt").write_text("notices")
    app = mac_app.build(tmp_path / "dist", *parts, tmp_path / "NOTICES.txt", "0.1.3")
    info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    assert info["CFBundleExecutable"] == macapp.LAUNCHER and info["CFBundleIdentifier"] == macapp.BUNDLE_ID
    assert info["CFBundleShortVersionString"] == "0.1.3"
    assert "Music app" in info["NSAppleEventsUsageDescription"]  # else macOS refuses Apple Music unasked
    macos = app / "Contents" / "MacOS"
    assert (macos / "Radio Booth").read_bytes() == b"launcher"
    assert sys.platform == "win32" or (macos / "booth-x86_64").stat().st_mode & 0o111
    assert (app / "Contents" / "Resources" / "booth.icns").read_bytes()[:4] == b"icns"
    resources = app / "Contents" / "Resources"
    assert (resources / "LICENSE").read_text().lstrip().startswith("GNU GENERAL PUBLIC LICENSE")
    assert (resources / "NOTICES.txt").read_text() == "notices"
    assert info["NSHumanReadableCopyright"] == f"{radiobooth.__copyright__} GNU GPL v3 or later."


def load_notices():
    sys.path.insert(0, str(Path(__file__).parent.parent / "packaging"))
    try:
        import notices
        import version_info
    finally:
        sys.path.pop(0)
    return notices, version_info


# What PyAV 19.0.2's wheels bundle (its library folder, and FFmpeg's --enable- options that bring in code).
WINDOWS_LIBS = [
    "avcodec-63-27.dll",
    "avdevice-63-2b.dll",
    "avfilter-12-87.dll",
    "avformat-63-e8.dll",
    "avutil-61-e5.dll",
    "libSvtAv1Enc-7a.dll",
    "libdav1d-54.dll",
    "libgcc_s_seh-1-3e.dll",
    "libiconv-2-5e.dll",
    "libopus-0-27.dll",
    "libsharpyuv-90.dll",
    "libstdc++-6-7a.dll",
    "libvmaf-e1.dll",
    "libvpl-45.dll",
    "libvpx-1-dd.dll",
    "libwebp-ab.dll",
    "libwebpmux-0b.dll",
    "libwinpthread-1-3e.dll",
    "libx264-165-0f.dll",
    "libx265-ee.dll",
    "swresample-7-4f.dll",
    "swscale-10-9a.dll",
    "zlib1-4d.dll",
]
MAC_LIBS = [
    "libSvtAv1Enc.4.2.0.dylib",
    "libavcodec.63.1.102.dylib",
    "libavdevice.63.1.102.dylib",
    "libavfilter.12.1.102.dylib",
    "libavformat.63.1.102.dylib",
    "libavutil.61.1.102.dylib",
    "libdav1d.7.dylib",
    "libopus.0.dylib",
    "libsharpyuv.0.1.2.dylib",
    "libswresample.7.1.102.dylib",
    "libswscale.10.1.102.dylib",
    "libvmaf.3.dylib",
    "libvpx.12.dylib",
    "libwebp.7.2.0.dylib",
    "libwebpmux.3.1.2.dylib",
    "libx264.165.dylib",
    "libx265.217.dylib",
]
CODECS = [
    "version3",
    "shared",
    "libdav1d",
    "libmp3lame",
    "libopus",
    "libsvtav1",
    "libvmaf",
    "libvpx",
    "libwebp",
    "zlib",
    "libx265",
    "libx264",
]
WINDOWS_FLAGS = [*CODECS, "mediafoundation", "nvenc", "nvdec", "amf", "libvpl"]
MAC_FLAGS = [*CODECS, "videotoolbox", "audiotoolbox"]


@pytest.fixture
def notices(monkeypatch):
    notices, _ = load_notices()
    monkeypatch.setattr(notices, "python_license", lambda: "PSF LICENSE AGREEMENT\n")
    monkeypatch.setattr(notices, "installed_version", lambda package: "1.0")
    monkeypatch.setattr(notices, "package_license", lambda package, name: f"{package}'s {name}\n")
    return notices


def ffmpeg(notices, libs, flags, license="LGPL version 3 or later"):
    return notices.FFmpeg("9.0.2", license, frozenset(flags), tuple(libs))


def test_the_readme_has_the_apps_copyright_line():
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    assert f"\n{radiobooth.__copyright__}\n" in readme


def test_notices_name_the_holder_the_version_source_and_python(notices):
    _, version_info = load_notices()
    ff = ffmpeg(notices, MAC_LIBS, MAC_FLAGS)
    text = notices.render("0.3.0", ffmpeg=ff, python_version="3.13.9", plat="darwin")
    assert text.startswith(f"Radio Booth 0.3.0\n{radiobooth.__copyright__}")
    assert (
        "radiobooth/engineer/tree/v0.3.0" in text and "== Python 3.13.9 ==" in text and "PSF LICENSE" in text
    )
    assert f"{radiobooth.__copyright__}\n" in text
    assert "/engineer/tree/abc123\n" in notices.render(
        "0.3.0", "abc123", ff, "3.13.9"
    )  # a build, not a release
    assert "Thomas Bohmbach, Jr. GNU GPL v3 or later." in version_info.render("0.3.0")
    notices.python_license = lambda: (_ for _ in ()).throw(SystemExit("no license"))
    with pytest.raises(SystemExit):
        notices.render("0.3.0", ffmpeg=ff, python_version="3.13.9")


@pytest.mark.parametrize(
    ("libs", "flags", "plat", "only_here"),
    [
        (WINDOWS_LIBS, WINDOWS_FLAGS, "win32", ["Intel VPL", "GCC runtime libraries", "winpthreads"]),
        (MAC_LIBS, MAC_FLAGS, "darwin", ["libedit"]),
    ],
)
def test_notices_carry_every_bundled_librarys_license_text(notices, libs, flags, plat, only_here):
    text = notices.render("0.3.0", ffmpeg=ffmpeg(notices, libs, flags), python_version="3.13.9", plat=plat)
    for name in ("FFmpeg 9.0.2", "LAME", "x264", "x265", "Opus", "libvpx", "SVT-AV1", "OpenSSL", *only_here):
        assert f"== {name} ==" in text or f"\n{name}\n" in text, name
    # The texts themselves, not just names: LAME's notice and the full LGPL it points to, Opus's BSD terms.
    assert "Copyright (c) 1999 Mark Taylor" in text and "GNU LESSER GENERAL PUBLIC LICENSE" in text
    assert "Redistributions in binary form must reproduce the above copyright" in text
    assert "pyinstaller's COPYING.txt" in text and "av's LICENSE.txt" in text
    assert text.count("== GNU General Public License, version 2 ==") == 1  # each full text once


def test_both_macs_get_the_same_notices(notices):
    # The Mac app holds both chips' programs and one NOTICES.txt; the Intel FFmpeg is built with one more
    # option, which must not change the notices.
    arm = "--disable-static --enable-shared --enable-version3 --disable-alsa " + " ".join(
        f"--enable-{f}" for f in MAC_FLAGS
    )
    intel = arm + " --disable-avx512"
    assert notices.enabled(arm) == notices.enabled(intel) == frozenset(MAC_FLAGS)
    a, i = (
        notices.FFmpeg("9.0.2", "LGPL version 3 or later", notices.enabled(c), tuple(MAC_LIBS))
        for c in (arm, intel)
    )
    assert notices.render("0.3.0", ffmpeg=a, python_version="3.13.9") == notices.render(
        "0.3.0", ffmpeg=i, python_version="3.13.9"
    )


@pytest.mark.parametrize(
    ("libs", "flags", "license", "says"),
    [
        ([*MAC_LIBS, "libfreetype.6.dylib"], MAC_FLAGS, "LGPL version 3 or later", "libfreetype.6.dylib"),
        (MAC_LIBS, [*MAC_FLAGS, "libass"], "LGPL version 3 or later", "--enable-libass"),
        (MAC_LIBS, [*MAC_FLAGS, "nonfree"], "nonfree and unredistributable", "can't be shared"),
    ],
)
def test_a_library_without_a_known_license_stops_the_build(notices, libs, flags, license, says):
    with pytest.raises(SystemExit, match=says):
        notices.render("0.3.0", ffmpeg=ffmpeg(notices, libs, flags, license), python_version="3.13.9")


def test_another_python_needs_its_license_file_refreshed(notices):
    with pytest.raises(SystemExit, match="refresh it"):
        notices.render("0.3.0", ffmpeg=ffmpeg(notices, MAC_LIBS, MAC_FLAGS), python_version="3.14.1")


def test_every_license_text_named_is_on_file():
    notices, _ = load_notices()
    named = {t for p in (*notices.PYTHON_PARTS, *notices.CODEC_PARTS) for t in p.texts}
    named |= {f"{f}.txt" for f in notices.FULL_TEXTS} | {"ffmpeg.txt"}
    on_file = {p.name for p in notices.LICENSES.glob("*.txt")}
    assert named == on_file  # and nothing on file goes unused
    for name in on_file:
        assert len((notices.LICENSES / name).read_text(encoding="utf-8")) > 200, name


def test_a_newer_download_restarts_the_booth_that_starts_at_sign_in(tmp_path, monkeypatch):
    app = make_app(tmp_path / "Downloads", b"new")
    make_app(tmp_path / "Applications", b"old")
    agents = tmp_path / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    (agents / "com.radiobooth.engineer.plist").write_text("<plist>an older version's: booth run</plist>")
    monkeypatch.setattr(macapp, "folders", lambda home: [tmp_path / "Applications"])
    monkeypatch.setattr(autostart.sys, "frozen", True, raising=False)
    ran, started = [], []
    macapp.open_app(
        app / "Contents" / "MacOS" / "booth-arm64",
        tmp_path,
        run=lambda a, **k: ran.append(a) or SimpleNamespace(returncode=0),
        popen=lambda args, **k: started.append(args),
    )
    assert [a[:2] for a in ran] == [["launchctl", "unload"], ["launchctl", "load"]]
    plist = plistlib.loads((agents / "com.radiobooth.engineer.plist").read_bytes())
    assert plist["ProgramArguments"][1:] == ["app", "--background"]  # the new way to start
    assert started[0][1:] == ["app"]


def test_turning_start_at_sign_in_back_on_doesnt_stop_the_booth_launchd_started(tmp_path, monkeypatch):
    monkeypatch.setenv("XPC_SERVICE_NAME", macapp.BUNDLE_ID)
    ran = []
    autostart.install("darwin", tmp_path, run=lambda a, **k: ran.append(a), cmd=["/x/Radio Booth"])
    assert ran == [] and macapp.agent_plist(tmp_path).is_file()

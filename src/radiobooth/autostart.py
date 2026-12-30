"""Start Booth Engineer when you sign in to this computer, so shows arrive without opening anything.

The packaged app is first copied to a folder of its own, so tidying Downloads never breaks it (and on macOS,
a background app may not read files in Downloads at all): on Windows a folder in AppData, on a Mac the
Applications folder (see `macapp`).
Windows: a shortcut in the Startup folder starts Booth in the background (no window), and a Start-menu
shortcut opens Booth's page. macOS: a LaunchAgent, which System Settings lists under Login Items. Linux: a
systemd user service, and an entry in the applications menu that opens Booth's page. On all three, Booth runs
as the app (`booth app --background`: no window, its page a click away), as you, with your settings; nothing
is installed system-wide.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from radiobooth import macapp, update

NAME = "radiobooth"


def command() -> list[str]:
    """How to start this same Booth Engineer again: the app itself, or the installed `booth` command."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    found = shutil.which("booth")
    return [found] if found else [sys.executable, "-m", "radiobooth"]


def app_home(platform: str, home: Path) -> Path:
    """Where the packaged app keeps its own copy. (The Mac app goes to Applications instead; this is where the
    Mac download kept itself before it was an app, as a bare program.)"""
    if platform == "win32":
        return (
            Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
            / "Radio Booth"
            / "RadioBooth.exe"
        )
    return home / "Library" / "Application Support" / "Radio Booth" / "Radio Booth"


def keep_app(cmd: list[str], home: Path, platform: str) -> list[str]:
    """The downloaded app copied to a folder of its own, so starting at sign-in still works after the
    Downloads folder is tidied. Only for the packaged app; an installed `booth` command stays put."""
    if not getattr(sys, "frozen", False):
        return cmd
    if platform == "darwin" and (app := macapp.bundle(cmd[0])):
        return [str(macapp.launcher(macapp.install(app, home)))]
    target = app_home(platform, home)
    if not same_file(cmd[0], target):
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(target.stem + ".new" + target.suffix)
        shutil.copy2(cmd[0], staged)  # a full copy first, so a failure never leaves a broken app behind
        try:
            put_in_place(staged, target, platform)
        except OSError as e:
            staged.unlink(missing_ok=True)
            raise OSError(
                f"Radio Booth couldn't copy itself to its own folder ({e.strerror or e}). Restart the "
                "computer, then try again."
            ) from None
    return [str(target)]


def same_file(path: str | Path, other: Path) -> bool:
    """Whether two paths name one file. Windows can spell one path several ways (short 8.3 names, letter
    case, a folder moved elsewhere by a link), so the file itself is asked, not just the spelling."""
    try:
        return os.path.samefile(path, other)
    except OSError:  # one of them isn't there (yet)
        return os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(other))


def put_in_place(new: Path, target: Path, platform: str) -> None:
    """Move `new` over `target`. On Windows a program that is running can't be replaced, only renamed, so if
    the copy in its own folder is still in use (an older Booth on its way out, say), it is moved aside first,
    the way an update does it; the next start of the app tidies it away."""
    try:
        os.replace(new, target)
    except OSError:
        if platform != "win32" or not target.exists():
            raise
        update.swap_windows(new, target)


def _com_shortcut(link: Path, target: str, args: str, workdir: str) -> None:
    """Make a Windows shortcut (.lnk) through the shell's own IShellLink, the way installers do, called
    directly rather than by starting PowerShell: a program with no window that starts PowerShell is just what
    antivirus software looks for."""
    import ctypes
    from ctypes import POINTER, WINFUNCTYPE, byref, c_ulong, c_void_p, c_wchar_p

    ole32 = ctypes.OleDLL("ole32")  # an HRESULT failure raises OSError

    class GUID(ctypes.Structure):
        _fields_ = [
            ("a", ctypes.c_ulong),
            ("b", ctypes.c_ushort),
            ("c", ctypes.c_ushort),
            ("d", ctypes.c_ubyte * 8),
        ]

    def guid(text: str) -> GUID:
        g = GUID()
        ole32.CLSIDFromString(c_wchar_p(text), byref(g))
        return g

    def method(obj: c_void_p, index: int, *argtypes, restype=ctypes.HRESULT):
        table = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        fn = WINFUNCTYPE(restype, c_void_p, *argtypes)(table[index])
        return lambda *a: fn(obj, *a)

    try:
        ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED, for this thread
        started = True
    except OSError:  # already initialised differently on this thread: fine to use as it is
        started = False
    link_obj, file_obj = c_void_p(), c_void_p()
    try:
        ole32.CoCreateInstance(
            byref(guid("{00021401-0000-0000-C000-000000000046}")),  # ShellLink
            None,
            1,  # CLSCTX_INPROC_SERVER
            byref(guid("{000214F9-0000-0000-C000-000000000046}")),  # IShellLinkW
            byref(link_obj),
        )
        method(link_obj, 20, c_wchar_p)(target)  # SetPath
        method(link_obj, 11, c_wchar_p)(args)  # SetArguments
        method(link_obj, 9, c_wchar_p)(workdir)  # SetWorkingDirectory
        method(link_obj, 0, POINTER(GUID), POINTER(c_void_p))(  # QueryInterface
            byref(guid("{0000010B-0000-0000-C000-000000000046}")),
            byref(file_obj),  # IPersistFile
        )
        method(file_obj, 6, c_wchar_p, ctypes.c_int)(str(link), 1)  # Save
    finally:
        for obj in (file_obj, link_obj):
            if obj.value:
                method(obj, 2, restype=c_ulong)()  # Release
        if started:
            ole32.CoUninitialize()


def write_shortcut(link: Path, cmd: list[str], action: str, make=None) -> None:
    """A shortcut at `link` that runs `cmd` with `action`, for the Start menu or the Startup folder."""
    import ntpath

    args = " ".join([*(f'"{c}"' for c in cmd[1:]), *([action] if action else [])])
    link.parent.mkdir(parents=True, exist_ok=True)
    (make or _com_shortcut)(link, cmd[0], args, ntpath.dirname(cmd[0]))


APP_ARGS = ["app", "--background"]


def mac_plist(cmd: list[str], log: Path) -> str:
    args = "".join(f"\n    <string>{_xml(c)}</string>" for c in [*cmd, *APP_ARGS])
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>{macapp.BUNDLE_ID}</string>
  <key>AssociatedBundleIdentifiers</key>
  <array>
    <string>{macapp.BUNDLE_ID}</string>
  </array>
  <key>ProgramArguments</key>
  <array>{args}
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <dict>
    <key>SuccessfulExit</key>
    <false/>
  </dict>
  <key>ThrottleInterval</key>
  <integer>300</integer>
  <key>StandardErrorPath</key>
  <string>{_xml(str(log))}</string>
  <key>StandardOutPath</key>
  <string>{_xml(str(log))}</string>
</dict>
</plist>
"""


def _config_file(home: Path) -> str | None:
    """This Booth's settings file when it isn't the usual one ($BOOTH_CONFIG, $XDG_CONFIG_HOME): a service or
    a menu entry has to be told, since neither sees what a terminal's shell sets."""
    from radiobooth import config

    ours = config.path().expanduser().absolute()
    return None if ours == home / ".config" / "radiobooth" / "config.json" else str(ours)


def other_settings(home: Path | None = None) -> bool:
    """Whether this is a Booth beside the usual one: settings of its own, and not what the service runs."""
    home = home or Path.home()
    return _config_file(home) is not None and not service_here(home)


def _systemd_quoted(text: str) -> str:
    text = text.replace("%", "%%")
    if re.fullmatch(r"[\w./@:+=%-]+", text):
        return text
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _config_line(home: Path) -> str:
    file = _config_file(home)
    return f"Environment={_systemd_quoted(f'BOOTH_CONFIG={file}')}\n" if file else ""


def systemd_unit(cmd: list[str], env: str = "") -> str:
    """The service that runs Booth; `env`: a line for its environment (`_config_line`)."""
    exe = " ".join(_systemd_quoted(c) for c in [*cmd, *APP_ARGS])
    return f"""[Unit]
Description=Radio Booth (Booth Engineer)
After=network-online.target

[Service]
{env}ExecStart={exe}
Restart=on-failure
RestartSec=30

[Install]
WantedBy=default.target
"""


def _unit_path(home: Path) -> Path:
    return home / ".config" / "systemd" / "user" / f"{NAME}.service"


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


def available(platform: str = sys.platform) -> bool:
    """Whether Booth can start at sign-in here: on Linux that takes systemd, and not being a container."""
    if platform in ("win32", "darwin"):
        return True
    from radiobooth import onboard

    return Path("/run/systemd/system").is_dir() and not onboard.in_container()


def in_service(cgroup: Path = Path("/proc/self/cgroup")) -> bool:
    """Linux: whether this very process is the systemd service, not one started in a terminal or a menu.
    (Not told by $INVOCATION_ID: a desktop's terminals can be services too, and hand theirs on.)"""
    return any(line.endswith(f"/{NAME}.service") for line in _read(cgroup).splitlines())


def service_here(home: Path | None = None) -> bool:
    """Linux: whether there's a service, and it runs Booth with the same settings file as this process."""
    home = home or Path.home()
    lines = _read(_unit_path(home)).splitlines()
    ours = _config_line(home).strip()
    if in_service():
        return bool(lines)
    return ours in lines if ours else bool(lines) and not any("BOOTH_CONFIG=" in line for line in lines)


def _changed_by_hand(unit: str) -> bool:
    """Whether a service isn't as Radio Booth writes it: one somebody changed is theirs, and is kept."""

    def rest(text: str) -> list[str]:
        ours = ("ExecStart=", "Environment=BOOTH_CONFIG=", 'Environment="BOOTH_CONFIG=')
        return [line for line in text.splitlines() if line and not line.startswith(ours)]

    return bool(unit) and rest(unit) != rest(systemd_unit(["booth"]))


def _ours_to_change(home: Path) -> None:
    """There's one service; it may run another Booth here, with settings of its own. That one's stays."""
    if not _unit_path(home).exists() or service_here(home):
        return
    # Older versions' services weren't told about settings kept elsewhere, and ran a Booth never set up.
    usual = home / ".config" / "radiobooth" / "config.json"
    if "BOOTH_CONFIG=" in _read(_unit_path(home)) or '"device_token"' in _read(usual):
        raise OSError("another Radio Booth on this computer, with settings of its own, starts at sign-in")


def service_has_page(home: Path | None = None) -> bool:
    """Whether the service runs the app: one changed by hand may still say `booth run`, which has no page."""
    lines = _read(_unit_path(home or Path.home())).splitlines()
    return any(line.startswith("ExecStart=") and " app" in line for line in lines)


def service_running(run=subprocess.run) -> bool:
    try:
        done = run(["systemctl", "--user", "is-active", "--quiet", f"{NAME}.service"], capture_output=True)
    except OSError:
        return False
    return done.returncode == 0


def start_service(run=subprocess.run) -> None:
    """Linux: start the service, or restart it if it's running. OSError when that fails."""
    checked(run, ["systemctl", "--user", "restart", f"{NAME}.service"])


def update_service(home: Path | None = None, run=subprocess.run) -> None:
    """Linux: make an `outdated` service run the app, with its page, from its next start on."""
    path = _unit_path(home or Path.home())
    lines = [
        line.removesuffix(" run") + " " + " ".join(APP_ARGS) if line.startswith("ExecStart=") else line
        for line in _read(path).splitlines()
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    checked(run, ["systemctl", "--user", "daemon-reload"])


def menu_entry(home: Path | None = None, cmd: list[str] | None = None) -> None:
    """Linux: Radio Booth in the desktop's applications menu, which opens its page."""
    from urllib.parse import unquote

    from radiobooth.page import FAVICON

    home, cmd = home or Path.home(), cmd or command()
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    icon = data / "icons" / "hicolor" / "scalable" / "apps" / f"{NAME}.svg"
    icon.parent.mkdir(parents=True, exist_ok=True)
    icon.write_text(unquote(FAVICON.split(",", 1)[1]), encoding="utf-8")

    def quoted(arg: str) -> str:  # the desktop entry format's own quoting, inside its string escapes
        for c in '\\"`$':
            arg = arg.replace(c, "\\" + c)
        return '"' + arg.replace("\\", "\\\\").replace("%", "%%") + '"'

    file = _config_file(home)
    run = [*(["env", f"BOOTH_CONFIG={file}"] if file else []), *cmd, "app"]
    entry = data / "applications" / f"{NAME}.desktop"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Radio Booth\n"
        "Comment=Radio shows from your own music\n"
        # TryExec: no entry in the menu once Radio Booth has been uninstalled
        f"TryExec={cmd[0]}\n"
        f"Exec={' '.join(quoted(c) for c in run)}\n"
        f"Icon={icon}\n"
        "Terminal=false\n"
        "Categories=AudioVideo;Audio;\n",
        encoding="utf-8",
    )


def desktop_env(run=subprocess.run) -> dict[str, str]:
    """Linux: the desktop's environment as systemd knows it now. The service can start before the desktop
    does, and then has no idea of the screen that opening a folder takes."""
    keys = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_CURRENT_DESKTOP")
    keys += ("KDE_SESSION_VERSION", "KDE_FULL_SESSION")  # xdg-open picks KDE's opener by these
    try:
        out = run(["systemctl", "--user", "show-environment"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return {}
    pairs = (line.partition("=") for line in (out.stdout or "").splitlines())
    return {k: v for k, _, v in pairs if k in keys}


def checked(run, args: list[str]) -> None:
    """Run a service command; a failure becomes an OSError, so setup falls back to running Booth itself."""
    done = run(args, capture_output=True, text=True)
    if getattr(done, "returncode", 0):
        why = (getattr(done, "stderr", "") or "").strip().splitlines()
        raise OSError(f"{' '.join(args[:2])} failed" + (f": {why[-1]}" if why else ""))


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _windows_paths(home: Path) -> tuple[Path, Path]:
    roaming = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    programs = roaming / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return programs, programs / "Startup"


def _mac_paths(home: Path) -> tuple[Path, Path]:
    return macapp.agent_plist(home), home / "Library" / "Logs"


def installed(platform: str = sys.platform, home: Path | None = None) -> bool:
    """Whether Booth is set to start at sign-in."""
    home = home or Path.home()
    if platform == "win32":
        startup = _windows_paths(home)[1]
        return (startup / "Radio Booth.lnk").exists() or (startup / "Radio Booth.cmd").exists()
    if platform == "darwin":
        return _mac_paths(home)[0].exists()
    unit = _unit_path(home)  # for this Booth, and enabled: `systemctl --user disable` leaves the file
    return service_here(home) and os.path.lexists(unit.parent / "default.target.wants" / unit.name)


def outdated(platform: str = sys.platform, home: Path | None = None) -> bool:
    """Set to start as `booth run`, not as the app: as older versions did."""
    home = home or Path.home()
    if platform == "win32":
        return (_windows_paths(home)[1] / "Radio Booth.cmd").exists()
    if platform == "darwin":
        plist = _mac_paths(home)[0]
        try:
            return plist.is_file() and "<string>app</string>" not in plist.read_text(encoding="utf-8")
        except OSError:
            return False

    unit = _read(_unit_path(home))
    exe = next((line for line in unit.splitlines() if line.startswith("ExecStart=")), "")
    return exe.endswith(" run") and not _changed_by_hand(unit)


def start_menu(home: Path | None = None, cmd: list[str] | None = None, make=None) -> None:
    """Windows: the Start-menu entry that opens Booth's page, whether or not Booth starts at sign-in. Made
    each time the app starts, so it's there for settings carried over from an older version too, and always
    points at the app as it is now."""
    home = home or Path.home()
    programs = _windows_paths(home)[0]
    programs.mkdir(parents=True, exist_ok=True)
    (programs / "Radio Booth setup.lnk").unlink(missing_ok=True)  # setup is on Booth's page now
    write_shortcut(programs / "Radio Booth.lnk", cmd or command(), "", make)


def install(
    platform: str = sys.platform,
    home: Path | None = None,
    run=subprocess.run,
    cmd: list[str] | None = None,
    make=None,  # how a Windows shortcut is made (tests use a stand-in)
    start: bool = True,  # Linux: start the service now too, not only at the next sign-in
) -> str:
    """Set Booth to start at sign-in; returns what was done, in words."""
    home = home or Path.home()
    cmd = cmd or command()
    if platform in ("win32", "darwin"):
        cmd = keep_app(cmd, home, platform)
    if platform == "win32":
        programs, startup = _windows_paths(home)
        startup.mkdir(parents=True, exist_ok=True)
        (startup / "Radio Booth.cmd").unlink(missing_ok=True)  # how versions before 0.2 started
        (programs / "Radio Booth setup.lnk").unlink(missing_ok=True)  # setup is on Booth's page now
        write_shortcut(startup / "Radio Booth.lnk", cmd, " ".join(APP_ARGS), make)
        write_shortcut(programs / "Radio Booth.lnk", cmd, "", make)
        return (
            "Radio Booth will start by itself, in the background, each time you sign in to Windows. To see "
            "its page, open Radio Booth from the Start menu."
        )
    if platform == "darwin":
        plist, logs = _mac_paths(home)
        plist.parent.mkdir(parents=True, exist_ok=True)
        logs.mkdir(parents=True, exist_ok=True)
        plist.write_text(mac_plist(cmd, logs / "radiobooth.log"), encoding="utf-8")
        if os.environ.get("XPC_SERVICE_NAME") != macapp.BUNDLE_ID:
            run(["launchctl", "unload", str(plist)], capture_output=True)  # an older copy, if any
            checked(run, ["launchctl", "load", str(plist)])
        # else this is that sign-in item, running now: unloading it would stop this very Booth. It's still
        # loaded, and the new file is what starts Booth next time.
        done = "Radio Booth now runs in the background and starts each time you sign in to this Mac."
        if macapp.bundle(cmd[0]):
            # The bare program the Mac download kept before it was an app; nothing starts it any more.
            app_home(platform, home).unlink(missing_ok=True)
            done += " To see its page, open Radio Booth from your Applications folder."
        return done
    _ours_to_change(home)
    unit = _unit_path(home)
    before = _read(unit)
    unit.parent.mkdir(parents=True, exist_ok=True)
    if not _changed_by_hand(before):
        unit.write_text(systemd_unit(cmd, _config_line(home)), encoding="utf-8")
    try:
        checked(run, ["systemctl", "--user", "daemon-reload"])
        checked(run, ["systemctl", "--user", "enable", f"{NAME}.service"])
        if start:
            start_service(run)  # picks up new settings too
    except OSError:  # no systemd for this user here, say: leave it as it was
        if before:
            unit.write_text(before, encoding="utf-8")
        else:
            remove(platform, home, run)
        raise
    with contextlib.suppress(OSError):
        menu_entry(home, cmd)
    return (
        "Radio Booth runs in the background and starts each time you sign in. To see its page, open Radio "
        "Booth from your applications menu, or run `booth app`."
    )


def remove(platform: str = sys.platform, home: Path | None = None, run=subprocess.run) -> str:
    """Stop starting Booth at sign-in. A Booth running now keeps running."""
    home = home or Path.home()
    if platform == "win32":
        startup = _windows_paths(home)[1]
        for name in ("Radio Booth.lnk", "Radio Booth.cmd"):
            (startup / name).unlink(missing_ok=True)
        return (
            "Radio Booth won't start by itself any more. Open Radio Booth from the Start menu when you"
            " want it."
        )
    if platform == "darwin":
        plist = _mac_paths(home)[0]
        # Not `launchctl unload`: that would stop this Booth too, if launchd started it.
        plist.unlink(missing_ok=True)
        return (
            "Radio Booth won't start by itself any more. Open Radio Booth from Applications when you want it."
        )
    _ours_to_change(home)
    with contextlib.suppress(OSError):
        run(["systemctl", "--user", "disable", f"{NAME}.service"], capture_output=True)
    if not _changed_by_hand(_read(_unit_path(home))):
        _unit_path(home).unlink(missing_ok=True)
    return (
        "Radio Booth won't start by itself any more. Open Radio Booth from your applications menu, or run "
        "`booth app`, when you want it."
    )

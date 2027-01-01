"""Keep the Booth app up to date by itself, from this project's GitHub releases.

Every few hours the app asks GitHub for the latest release (a plain request: nothing about you or your music
is sent). When there's a newer version, and Booth isn't in the middle of a show, it downloads the file for
this computer, checks it against the release's SHA256SUMS, swaps it in and starts again. A file Booth
downloads itself carries no "downloaded from the internet" mark, so Windows and macOS don't ask again.

Only the double-click apps update themselves. The `booth` command (uv) and the Docker image are updated the
way they were installed: for those Booth makes the same check, but only says that a new version is out (in its
log, on its page and in `booth status`), with how to update it.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from radiobooth import __version__, macapp

REPO = "radiobooth/engineer"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
# The repo was radiobooth/booth-engineer until 0.5.8; GitHub still redirects that name, so take either.
OLD_DOWNLOADS = "https://github.com/radiobooth/booth-engineer/releases/download/"
SUMS = "SHA256SUMS"
ASSETS = {"win32": "RadioBooth-Windows.exe", "darwin": "RadioBooth-macOS.zip"}
# The release workflow writes CHANGELOG.md's notes, then this line, then where to download and the license.
NOTES_END = "\n---"
MAX_NOTES = 12
MAX_NOTE_CHARS = 400
CHECK_EVERY_S = 6 * 3600
FIRST_CHECK_S = 60
USER_AGENT = f"radiobooth/{__version__}"


class UpdateError(Exception):
    pass


def how_to_update(platform: str = sys.platform) -> str:
    """How to update this Radio Booth, for listeners: the apps do it themselves, the rest as installed."""
    if installed(platform) is not None:
        return (
            "Radio Booth installs it by itself when no show is on its way, or click Update now on its page."
        )
    from radiobooth import onboard

    if onboard.in_container():
        return (
            "Update it by pulling the new image (ghcr.io/radiobooth/engineer) and starting the container "
            "again, for example `docker compose pull` then `docker compose up -d`."
        )
    from radiobooth import autostart

    if platform.startswith("linux") and autostart.installed(platform):
        return (
            "Update it with `uv tool upgrade radiobooth`, then `systemctl --user restart radiobooth`, in a "
            "terminal."
        )
    return "Update it with `uv tool upgrade radiobooth`, then start Radio Booth again."


def _latest_file() -> Path:
    from radiobooth import config

    return config.path().parent / "latest.json"


def remember_latest(version: str) -> None:
    """Note what GitHub said is out, next to the settings, so `booth status` needn't ask again for a while."""
    path = _latest_file()
    if path.parent.is_dir():  # (not set up yet: nothing to keep it beside)
        with contextlib.suppress(OSError):
            path.write_text(json.dumps({"version": version, "at": time.time()}))


def remembered_latest(fresh_s: float) -> str | None:
    """What a check up to `fresh_s` ago (this Booth running, or an earlier `booth status`) found was out."""
    try:
        data = json.loads(_latest_file().read_text())
        version, at = data["version"], float(data["at"])
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return version if isinstance(version, str) and 0 <= time.time() - at < fresh_s else None


def latest_quickly(timeout: float = 5) -> str | None:
    """The newest version, for `booth status`: what the running Booth (or a recent `booth status`) last found,
    else GitHub's answer if it comes within `timeout` seconds all told (name lookup included); None otherwise.
    """
    if known := remembered_latest(CHECK_EVERY_S + 3600):  # the running Booth checks every few hours
        return known
    found: list[str] = []

    def ask() -> None:
        with contextlib.suppress(Exception):  # offline, cut short, nonsense: status just doesn't say
            found.append(latest_release(lambda url: fetch(url, timeout=timeout))["version"])

    asking = threading.Thread(target=ask, name="booth-status-latest", daemon=True)
    asking.start()
    asking.join(timeout)
    if not found:
        return None
    remember_latest(found[0])
    return found[0]


def version_tuple(text: str) -> tuple[int, ...] | None:
    """(0, 2, 1) for "v0.2.1" or "0.2.1"; None for anything else (a pre-release, a typo)."""
    text = text.strip().removeprefix("v")
    parts = text.split(".")
    if not parts or not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def newer(latest: str, current: str = __version__) -> bool:
    a, b = version_tuple(latest), version_tuple(current)
    return a is not None and b is not None and a > b


def fetch(url: str, timeout: float = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:  # (cut short too)
        raise UpdateError(f"couldn't reach GitHub ({getattr(e, 'reason', e)!s})") from None


def latest_release(get: Callable[[str], bytes] | None = None) -> dict:
    """{"version", "assets": {name: download url}} for the newest published (not pre-) release."""
    get = get or fetch
    try:
        data = json.loads(get(LATEST))
    except ValueError:
        raise UpdateError("GitHub sent something that isn't a release") from None
    if not isinstance(data, dict) or not isinstance(data.get("tag_name"), str):
        raise UpdateError("GitHub sent something that isn't a release")
    assets = {}
    for a in data.get("assets") or []:
        url = a.get("browser_download_url") if isinstance(a, dict) else None
        # Only files on this project's own release pages, over https.
        if (
            isinstance(url, str)
            and url.startswith((DOWNLOADS, OLD_DOWNLOADS))
            and isinstance(a.get("name"), str)
        ):
            assets[a["name"]] = url
    body = data.get("body")
    return {
        "version": data["tag_name"].removeprefix("v"),
        "assets": assets,
        "notes": notes(body) if isinstance(body, str) else [],
    }


def notes(body: str) -> list[str]:
    """What's new, from a release's notes: one string per bullet, **bold** kept, links reduced to their text.
    [] for a release made before notes came from CHANGELOG.md (no `---` line), or one with no bullets."""
    if NOTES_END not in body:
        return []
    items: list[str] = []
    for line in body.split(NOTES_END, 1)[0].splitlines():
        if line.startswith(("- ", "* ")):
            items.append(line[2:].strip())
        elif items and line.startswith(" ") and line.strip():  # a bullet wrapped onto the next line
            items[-1] += " " + line.strip()
    items = [re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", i) for i in items]
    # A cut line loses its bold: a cut can fall inside a **pair**, and the page would bold the rest of it.
    cut = [i if len(i) <= MAX_NOTE_CHARS else i.replace("**", "")[:MAX_NOTE_CHARS] for i in items]
    return cut[:MAX_NOTES]


def parse_sums(text: str) -> dict[str, str]:
    """`sha256sum` output: {file name: hex digest}."""
    found = {}
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and len(parts[0]) == 64:
            found[parts[1].lstrip("*")] = parts[0].lower()
    return found


def download(url: str, dest: Path, expected: str, timeout: float = 120) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, dest.open("wb") as f:
            while chunk := resp.read(1 << 16):
                digest.update(chunk)
                f.write(chunk)
    except (urllib.error.URLError, TimeoutError) as e:
        dest.unlink(missing_ok=True)
        raise UpdateError(f"the download failed ({getattr(e, 'reason', e)})") from None
    if digest.hexdigest() != expected:
        dest.unlink(missing_ok=True)
        raise UpdateError("the download didn't match the release's checksum, so it wasn't used")


def installed(platform: str = sys.platform, exe: str | None = None) -> Path | None:
    """What an update replaces: the Windows app file, or the Mac app. None if this isn't the app."""
    if not getattr(sys, "frozen", False) or platform not in ASSETS:
        return None
    exe = exe or sys.executable
    if platform == "darwin":
        return macapp.bundle(exe)
    return Path(exe)


def remove(path: Path) -> None:
    """Delete a file, even one marked read-only (Windows refuses to delete those: "Access is denied")."""
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        try:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            raise PermissionError(f"can't remove {path.name}") from None
        path.unlink(missing_ok=True)


def set_aside(exe: Path) -> Path:
    """A free name to move the running app file to. Usually RadioBooth.old.exe; if that one can't be removed
    (an older Booth still running from it, say), a numbered one, so an update never stops there."""
    old = exe.with_name(exe.stem + ".old" + exe.suffix)
    for n in range(1, 50):
        try:
            remove(old)
            return old
        except OSError:
            old = exe.with_name(f"{exe.stem}.old{n}{exe.suffix}")
    raise UpdateError(
        "Radio Booth's folder is full of old copies still in use; restart the computer, then try again"
    )


def patiently(step: Callable[[], None], tries: int = 20, pause: float = 0.5, sleep=time.sleep) -> None:
    """Windows often holds a file it has just seen written for a moment (the virus scan, the search index),
    and refuses to move it meanwhile ("Access is denied", "used by another process"): try again a while."""
    for attempt in range(tries):
        try:
            step()
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            sleep(pause)


def swap_windows(new: Path, exe: Path, sleep=time.sleep) -> None:
    """Windows lets a running program's file be renamed, not replaced: move it aside, put the new one in."""
    old = set_aside(exe)
    patiently(lambda: os.replace(exe, old), sleep=sleep)
    try:
        patiently(lambda: os.replace(new, exe), sleep=sleep)
    except OSError:
        os.replace(old, exe)
        raise


def swap_mac(zip_file: Path, app: Path, run=subprocess.run) -> None:
    """Unpack the downloaded app next to the running one and swap it in."""
    with tempfile.TemporaryDirectory(dir=app.parent, prefix=".booth-update-") as tmp:
        done = run(["ditto", "-x", "-k", str(zip_file), tmp], capture_output=True)
        unpacked = Path(tmp) / macapp.APP
        if getattr(done, "returncode", 1) or not macapp.launcher(unpacked).is_file():
            raise UpdateError("the downloaded app couldn't be unpacked")
        macapp.swap(unpacked, app)


def tidy(platform: str = sys.platform) -> None:
    """Remove what the last update moved aside (Windows can't delete a running program's file), and any
    download an update couldn't clean up after itself (Windows still held it)."""
    target = installed(platform)
    if target and platform == "win32":
        for old in target.parent.glob(f"{target.stem}.old*{target.suffix}"):
            with contextlib.suppress(OSError):
                remove(old)
    if target:
        for left in target.parent.glob(".booth-download-*"):
            shutil.rmtree(left, ignore_errors=True)


def apply(
    release: dict,
    platform: str = sys.platform,
    get=fetch,
    fetch_file=download,
    run=subprocess.run,
    sleep=time.sleep,
) -> str:
    """Download, check and install `release`; returns the new version. Raises UpdateError."""
    target = installed(platform)
    name = ASSETS.get(platform)
    if target is None or name is None:
        raise UpdateError("this copy of Radio Booth doesn't update itself")
    url, sums_url = release["assets"].get(name), release["assets"].get(SUMS)
    if not url or not sums_url:
        raise UpdateError(f"version {release['version']} has no checked download for this computer")
    expected = parse_sums(get(sums_url).decode("utf-8", "replace")).get(name)
    if not expected:
        raise UpdateError(f"version {release['version']} has no checksum for {name}")
    # A download Windows still holds when this ends is left for tidy() at the next start, not a failed update.
    with tempfile.TemporaryDirectory(
        dir=target.parent, prefix=".booth-download-", ignore_cleanup_errors=True
    ) as tmp:
        dest = Path(tmp) / name
        fetch_file(url, dest, expected)
        if platform == "win32":
            swap_windows(dest, target, sleep)
        else:
            swap_mac(dest, target, run)
    return release["version"]


def restart_command(platform: str = sys.platform, exe: str | None = None) -> list[str]:
    """How to start the updated app again, in the background (the Booth page reconnects by itself)."""
    exe = exe or sys.executable
    if platform == "darwin" and (app := macapp.bundle(exe)):
        exe = str(macapp.launcher(app))
    return [exe, "app", "--background", "--wait"]


# Set when this app starts itself the way relaunch() does from 0.2.2 on.
FRESH = "BOOTH_FRESH_START"


def fresh_env() -> dict:
    """The environment for starting Booth's app from Booth's app. A one-file app started by itself (same path)
    otherwise reuses the starting process's unpacked files, and those are deleted as that process exits:
    the new one then fails as soon as it loads anything more ("No such file ... base_library.zip")."""
    return {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1", FRESH: "1"}


def started_by_old_update(argv: list[str]) -> bool:
    """Started by an update from a version whose relaunch() didn't use fresh_env() (0.2.1 and before)."""
    return bool(getattr(sys, "frozen", False)) and "--wait" in argv and os.environ.get(FRESH) != "1"


def relaunch(platform: str = sys.platform, popen=subprocess.Popen, run=subprocess.run) -> None:
    """Start the new version; the caller then exits. Under launchd, launchd restarts Booth itself."""
    if platform == "darwin" and os.environ.get("XPC_SERVICE_NAME") == macapp.BUNDLE_ID:
        run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{macapp.BUNDLE_ID}"])
        return
    kwargs: dict = {"close_fds": True, "env": fresh_env()}
    if platform == "win32":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    popen(restart_command(platform), **kwargs)


class Updater:
    """Checks now and then; installs when Booth is idle. What it's doing is in `status()` for the page."""

    def __init__(
        self,
        busy: Callable[[], bool],
        restart: Callable[[], None],
        auto: Callable[[], bool],
        log: Callable[[str], None] = lambda msg: None,
    ):
        self._busy, self._restart, self._auto, self._log = busy, restart, auto, log
        self._lock = threading.Lock()
        self.can_install = installed() is not None
        self.latest: str | None = None
        self.notes: list[str] = []
        self.checked_at: float | None = None
        self.state = "idle"  # idle | checking | available | installing | installed | failed
        self.message = ""
        self._release: dict | None = None
        self._told: str | None = None  # the newest version the log has said is out

    def status(self) -> dict:
        return {
            "current": __version__,
            "latest": self.latest,
            "notes": self.notes if self.latest and newer(self.latest) else [],
            "available": bool(self.latest and newer(self.latest)),
            "can_install": self.can_install,
            "state": self.state,
            "message": self.message,
            "checked_at": self.checked_at,
            "how": "" if self.can_install else how_to_update(),
        }

    def start(self) -> None:
        threading.Thread(target=self._loop, name="booth-updates", daemon=True).start()

    def check_now(self) -> None:
        """The page's "Check now". Works without the background checks too (the `booth` command)."""
        threading.Thread(target=self.check, name="booth-update-check", daemon=True).start()

    def check(self) -> None:
        """Ask GitHub what's out. Skipped while an install is under way or waiting for a show: it would change
        what the page says, and which version gets installed, under the install's feet."""
        if self._lock.locked():
            return
        self._check()

    def _check(self) -> None:
        self.state, self.message = "checking", ""
        try:
            release = latest_release()
        except Exception as e:  # noqa: BLE001 - a cut-short reply too: say so, and try again later
            if self._release is not None and newer(self._release["version"]):
                self.state = "available"  # still ready to install: a failed check isn't a failed update
            else:
                self.state, self.message = "failed", f"Couldn't check for updates: {e}."
            return
        self.checked_at = time.time()
        self.latest = release["version"]
        remember_latest(self.latest)
        self.notes = release.get("notes", [])
        if newer(self.latest):
            self._release = release
            self.state = "available"
            if not self.can_install and self._told != self.latest:  # once a version, not every few hours
                self._told = self.latest
                self._log(f"Radio Booth {self.latest} is out (this is {__version__}). {how_to_update()}")
        else:
            self.state = "idle"

    def install_now(self) -> None:
        """The page's "Update now": installs as soon as Booth is free, however long that takes."""
        threading.Thread(target=self._install, args=(True,), name="booth-update-now", daemon=True).start()

    def _install(self, wait: bool = False, pause: float = 5) -> None:
        if not self._lock.acquire(blocking=False):
            return
        try:
            if self._release is None:
                self._check()
            release = self._release  # this one is installed, whatever a later check finds meanwhile
            if release is None or not newer(release["version"]):
                return
            version = release["version"]
            self.state, self.message = "installing", f"Installing version {version}..."
            if self._busy():
                if not wait:  # the background checks come back for it in a minute
                    self.state, self.message = "available", ""
                    return
                self.message = "The update installs once the show on its way is in Plex."
                while self._busy():
                    time.sleep(pause)
                self.state, self.message = "installing", f"Installing version {version}..."
            self._log(f"Installing Radio Booth {version}...")
            try:
                apply(release)
            except Exception as e:  # noqa: BLE001 - say what; the old version keeps running
                self.state, self.message = "failed", f"Couldn't install the update: {e}."
                self._log(f"Couldn't install Radio Booth {version}: {e!r}")
                return
            self.state = "installed"
            self.message = f"Version {version} installed; Radio Booth is starting again."
            self._log(f"Radio Booth {version} installed; starting again.")
            self._restart()
        finally:
            self._lock.release()

    def _loop(self) -> None:
        tidy()
        wait = FIRST_CHECK_S
        while True:
            time.sleep(wait)
            self.check()
            wait = CHECK_EVERY_S
            # Install when nothing's on its way into Plex; check again in a minute if something is. (A show
            # that starts during the download is still finished first: restarting waits for it.)
            while self.state == "available" and self.can_install and self._auto():
                if not self._busy():
                    self._install()
                    if self.state != "available":
                        break
                time.sleep(60)

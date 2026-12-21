"""`booth status`, `booth shows`, `booth people` and `booth rename`: what Radio Booth's page shows and does,
in a terminal, for computers without a browser (a NAS, a server, a container). They do it through the page's
own `App`, so the two can't drift apart, and leave check-ins to the `booth run` (or app) running here, which
notices changed settings by itself."""

from __future__ import annotations

import argparse
import re
import shlex
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from radiobooth import __version__, config, engine, onboard, qr, update
from radiobooth.onboard import SetupError

SHOW_STATUS = {  # as the page says them
    "queued": "Waiting for Radio Booth",
    "making": "Your DJ is putting it together",
    "ready": "Sending to Plex",
    "delivered": "In Plex",
    "failed": "Didn't work",
    "expired": "Expired before Radio Booth could deliver it",
}
FOLDER_STATUS = {"ready": "Saving the playlist", "delivered": "In your shows folder"}
# A show's one file for the phone (Get the file on the phone page), as the page says it. Made by the computer
# that delivered the show, which may not be this one, so not "your computer" as the phone page says.
FILE_STATUS = {"asked": "waiting to be picked up", "making": "being made", "uploading": "being sent"}


def say(msg: str = "") -> None:
    print(msg, flush=True)


def fail(command: str, msg: str) -> int:
    print(f"booth {command}: {msg}", file=sys.stderr)
    return 1


def make_app(name: str | None = None):
    from radiobooth import web

    name = name or config.saved_name()  # as `booth setup` names it
    return web.App(name, terminal=True, engine_=engine.Idle())


def make_server(settings: dict) -> str:
    """The Radio Booth this computer talks to (as the page's: once paired, the one it paired with)."""
    import os

    from radiobooth.cli import DEFAULT_SERVER

    if settings.get("device_token") and settings.get("server"):
        return settings["server"]
    return os.environ.get("BOOTH_SERVER") or settings.get("server") or DEFAULT_SERVER


def running() -> bool:
    """Whether `booth run` or the app is running on this computer (it holds the run lock)."""
    return config.is_locked(config.path().parent / "run.lock")


def qr_text(text: str) -> str:
    """`text` as a QR code drawn with block characters, two rows to a line, for a phone to scan."""
    m = qr.matrix(text)
    size, quiet = len(m), 4  # the quiet zone QR codes need around them
    dark = lambda r, c: 0 <= r < size and 0 <= c < size and m[r][c]  # noqa: E731
    lines = []
    for r in range(-quiet, size + quiet, 2):
        row = ""
        for c in range(-quiet, size + quiet):
            top, bottom = dark(r, c), dark(r + 1, c)
            # Blocks are the light modules (and the quiet zone around), so it reads right on the usual dark
            # terminal; on a light one it comes out inverted, which most phone cameras still read.
            row += {(False, False): "█", (True, False): "▄", (False, True): "▀", (True, True): " "}[
                (top, bottom)
            ]
        lines.append(row)
    return "\n".join(lines)


# booth status


def status(args: argparse.Namespace) -> int:
    try:
        settings = config.load()
    except (OSError, ValueError) as e:
        return fail("status", f"couldn't read Radio Booth's settings ({getattr(e, 'strerror', None) or e}).")
    say(f"Radio Booth {__version__}")
    if engine.folder_mode(settings):
        found, missing = engine.folder_settings(settings)
        if missing:
            say(f"Music: a folder, not set up yet (missing {', '.join(missing)}). Run `booth setup`.")
        else:
            say(f"Music: the folder {found['music']}")
            say(f"Shows go into: {found['shows']}, as playlists")
    elif engine.subsonic_mode(settings):
        found, missing = engine.subsonic_settings(settings)
        name = engine.server_name(settings)
        if missing:
            say(f"Music: {name}, not set up yet (missing {', '.join(missing)}). Run `booth setup`.")
        else:
            library = f", library {found['music']!r}" if found["music"] else ""
            say(f"Music: {name} at {found['url']} as {found['user']!r}{library}")
            breaks = f"its {found['library']!r} library" if found["library"] else "a folder it reads"
            say(f"Shows go into: {name}, with the DJ's breaks in {breaks} ({found['dest']})")
    elif engine.applemusic_mode(settings):
        found, missing = engine.applemusic_settings(settings)
        if missing:
            say(f"Music: Apple Music, not set up yet (missing {', '.join(missing)}). Run `booth setup`.")
        else:
            say("Music: Apple Music, the Music app on this Mac")
            say(f"Shows go into: Apple Music, with the DJ's breaks in {found['dest']}")
    else:
        found, missing = engine.delivery_settings(settings)
        library = engine.setting(settings, "BOOTH_MUSIC_LIBRARY", "music_library")
        if missing:
            say(f"Music: not set up yet (missing {', '.join(missing)}). Run `booth setup`.")
        else:
            say(f"Music: Plex at {found['url']}" + (f", library {library!r}" if library else ""))
            say(f"Shows go into: Plex, with the DJ's breaks in {found['library']!r} ({found['dest']})")
    _, _, folders = engine.needs(settings)
    for f in folders:
        if f and not Path(f).expanduser().is_dir():
            say(f"  {f} isn't a folder here (is the drive or share connected?)")
    server = make_server(settings)
    if settings.get("device_token"):
        whose = settings.get("account_name")
        say(
            f"Account: connected as {settings.get('name') or 'this computer'!r}"
            + (f" to {whose}'s Radio Booth" if whose else "")
            + f" ({server})"
        )
    else:
        say("Account: not connected yet. Run `booth pair` with a code from your phone.")
    people = config.people(settings)
    plex_shares = not (engine.subsonic_mode(settings) or engine.applemusic_mode(settings))
    for p in people:
        user = p.get("plex_user") if plex_shares else None
        say(
            f"Also makes shows for: {p['name']}"
            + (f" (shared with Plex user {user['title']})" if user else "")
        )
    if running():
        say("Running: yes")
    else:
        say(
            "Running: no. Start it with `booth run`"
            + (" (or start the container)" if onboard.in_container() else "")
            + "."
        )
    phone = server.rstrip("/") + "/"
    say(f"Ask for shows on your phone: {phone}")
    if args.qr:
        try:
            drawn = qr_text(phone)
            drawn.encode(sys.stdout.encoding or "utf-8")
        except (UnicodeEncodeError, LookupError):  # (before ValueError, which UnicodeEncodeError is)
            say("(This terminal can't draw the QR code.)")
        except ValueError:  # an address too long for the small QR maker
            pass
        else:
            say(drawn)
    # Last, so a slow or offline network never holds up the rest.
    latest = update.latest_quickly()
    if latest and update.newer(latest):
        say(f"Update: version {latest} is out (this is {__version__}). {update.how_to_update()}")
    return 0


# booth shows


def ago(created: str | None, now: float | None = None) -> str:
    try:
        when = datetime.fromisoformat(str(created).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return ""
    s = (time.time() if now is None else now) - when
    if s < 90:
        return "just now"
    if s < 5400:
        return f"{round(s / 60)} min ago"
    if s < 36 * 3600:
        return f"{round(s / 3600)} h ago"
    return f"{round(s / 86400)} days ago"


def clock(iso: str, now: float | None = None) -> str:
    """A time as the phone page says it, on this computer's clock: "4:05 PM", or "Sunday 4:05 PM" when it
    isn't today ("" if it can't be read)."""
    try:
        when = datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return ""
    today = datetime.fromtimestamp(time.time() if now is None else now).astimezone().date()
    # Not strftime's %I: it pads with a zero, and the flag that doesn't (%-I) isn't on Windows.
    hm = f"{when.hour % 12 or 12}:{when.minute:02d} {'AM' if when.hour < 12 else 'PM'}"
    return hm if when.date() == today else f"{when:%A} {hm}"


def phone_file(show: dict, now: float | None = None) -> str | None:
    """How the show's one file for the phone is getting on, as the page says it, if one was asked for."""
    f = show.get("file")
    status = f.get("status") if isinstance(f, dict) and isinstance(f.get("status"), str) else None
    if status in FILE_STATUS:
        return f"File for your phone: {FILE_STATUS[status]}..."
    if status == "ready":
        size = f.get("bytes")
        # Rounded as the page's Math.round does (Python's round() goes to even at a half).
        sized = isinstance(size, (int, float)) and not isinstance(size, bool) and size > 0
        mb = f" ({max(1, int(size / 1e6 + 0.5))} MB)" if sized else ""
        until = clock(f.get("until") or "", now)
        if f.get("downloaded"):
            gone = f" at {until}" if until else " soon"
            return f"File for your phone{mb}: downloaded. Radio Booth deletes its copy{gone}."
        by = f" until {until}" if until else ""
        return f"File for your phone{mb}: ready to download on your phone{by}."
    if status == "failed":
        return f"File for your phone: didn't work. {f.get('error') or ''}".rstrip()
    return None


def can_act(show: dict) -> bool:
    """Whether Remove, Copy to a folder and Make one file apply to it here (as the page offers them)."""
    return not show.get("for_computer") and show.get("status") == "delivered" and bool(show.get("on_disk"))


def describe(show: dict, folder: bool, server: str = "Plex") -> str:
    """How a show stands, as the page says it. `server`: where shows go when not to a folder (Plex,
    Navidrome...)."""
    here = folder and not show.get("for_computer")
    status = show.get("status")
    text = (here and FOLDER_STATUS.get(status)) or SHOW_STATUS.get(status) or str(status)
    text = text.replace("Plex", server) if not show.get("for_computer") else text
    if show.get("waiting_for_earlier"):
        text = "Up next, after your earlier show"
    if not show.get("for_computer") and status == "delivered" and show.get("archived"):
        text = "Archived as one file, in the Archive folder"
    elif not show.get("for_computer") and status == "delivered" and show.get("on_disk") is False:
        text = "Removed from your shows folder" if here else f"Removed from {server}"
    elif status == "delivered" and show.get("playlist"):
        text += f": {show['playlist']}"
    if status == "failed" and show.get("error"):
        text += f". {show['error']}"
    if show.get("for_computer"):
        text += f" (made on {show['for_computer']})"
    return text


def person_for(name: str | None) -> tuple[str | None, str]:
    """(id, name) of the person sharing this Radio Booth called `name` (None: this computer's own account)."""
    settings = config.load()
    if not name:
        return None, settings.get("account_name") or "you"
    wanted = name.strip().casefold()
    people = config.people(settings)
    found = [p for p in people if p["id"] == name.strip() or p["name"].casefold() == wanted]
    if len(found) != 1:
        names = ", ".join(p["name"] for p in people) or "nobody else yet"
        raise SetupError(
            f"Radio Booth doesn't make shows for anyone called {name!r} here (it does for: {names})."
            if not found
            else f"More than one person here is called {name!r}: use their id from `booth people`."
        )
    return found[0]["id"], found[0]["name"]


def pick_show(app, who: str | None, which: str, sure: bool = False) -> dict:
    """The show `which` names: its number in `booth shows` (or `booth shows --all`: the same numbers), or its
    id."""
    from radiobooth.web import SHOW_ID

    which = which.strip()
    number = re.fullmatch(r"[0-9]+", which) is not None  # not str.isdigit: that takes "²", which int() won't
    if number and sure:  # nobody's asked which show it is: a newer show may have taken its number since
        raise SetupError(
            "With --yes, name the show by its id (from booth shows), so a newer show can't take its number."
        )
    if not number and not SHOW_ID.fullmatch(which):
        raise SetupError(f"{which!r} isn't a show number or id from `booth shows`.")
    n = int(which) if number else 0
    got = app.shows(who)
    latest = got["shows"]
    past = not 1 <= n <= len(latest) if number else all(s.get("show_id") != which for s in latest)
    if past and got.get("more"):  # past the latest: look in all of them (only then, as that's slower)
        got = app.shows(who, every=True)
    listed = got["shows"]
    if number:
        if not 1 <= n <= len(listed):
            where = "`booth shows --all`" if len(listed) > len(latest) else "`booth shows`"
            raise SetupError(f"There's no show number {n}: {where} lists {len(listed)}.")
        show = listed[n - 1]
    else:
        show = next((s for s in listed if s.get("show_id") == which), None)
        if show is None:
            # Older than the list goes: its breaks may still be here, so let the action look for them.
            return {"show_id": which, "title": "", "status": "delivered", "on_disk": True}
    if not can_act(show):
        settings = config.load()
        what = describe(show, engine.folder_mode(settings), engine.server_name(settings))
        raise SetupError(f"That show isn't here to do that with ({what[:1].lower() + what[1:]}).")
    return show


def shows(args: argparse.Namespace) -> int:
    action = args.action or "list"
    try:
        app = make_app()
        who, whose = person_for(args.person)
        if action == "list":
            return list_shows(app, who, whose, every=args.every, person=args.person)
        show = pick_show(app, who, args.show, sure=action in ("remove", "archive") and args.yes)
        if action == "remove":
            return remove_show(app, show, args.yes)
        if action == "archive":
            return archive_show(app, show, args.yes)
        return copy_show(app, show, "file" if action == "file" else "folder")
    except SetupError as e:
        return fail("shows", str(e))
    except (OSError, ValueError) as e:  # the settings couldn't be read (damaged) or saved
        return fail("shows", f"couldn't use Radio Booth's settings ({getattr(e, 'strerror', None) or e}).")


def made_by(show: dict) -> str:
    """Which assistant made a show through the connector, for the line under it ("" for any other)."""
    if not show.get("by_assistant"):
        return ""
    name = show.get("made_with")
    return f" · Made with {name}" if isinstance(name, str) and name else " · Made by your assistant"


def list_shows(app, who: str | None, whose: str, every: bool = False, person: str | None = None) -> int:
    settings = config.load()
    folder, server = engine.folder_mode(settings), engine.server_name(settings)
    got = app.shows(who, every)
    listed = got["shows"]
    if not listed:
        say("No shows yet. Ask for one on your phone.")
        return 0
    which = "All the shows" if every else "The latest shows"
    say(f"{which} for {whose}:" if who else f"{which}:")
    for i, s in enumerate(listed, 1):
        say(f"{i}. {s.get('title') or s.get('prompt') or 'A show'}")
        minutes = f"{s['minutes']} min · " if s.get("minutes") else ""
        say(f"   {describe(s, folder, server)}")
        if file := phone_file(s):
            say(f"   {file}")
        say(f"   {minutes}{ago(s.get('created_at'))}{made_by(s)} · {s.get('show_id')}")
    if any(can_act(s) for s in listed) and engine.playlist_only(settings):
        say("\nRemove one when you're done: booth shows remove N")
    elif any(can_act(s) for s in listed):
        say(
            "\nTake one with you, archive it or remove it when you're done: booth shows copy N, booth shows"
            " file N, booth shows archive N, booth shows remove N"
        )
    if got.get("more") and every:
        say(f"\nThese are the latest {len(listed)}; older shows aren't listed.")
    elif got.get("more"):
        say("\nOlder shows too: booth shows --all" + (f" --for {shlex.quote(person)}" if person else ""))
    return 0


def remove_show(app, show: dict, sure: bool, ask: Callable[[str], str] = input) -> int:
    settings = config.load()
    where = "your shows folder" if engine.folder_mode(settings) else engine.server_name(settings)
    name = show.get("playlist") or show.get("title") or show["show_id"]
    if not sure:
        if not sys.stdin.isatty():
            return fail(
                "shows",
                "to remove a show without being asked, add --yes and name it by its id from booth shows.",
            )
        question = (
            f"Remove {name!r} from {where}? Its playlist, DJ breaks and any copy or one file Radio Booth made"
            " of it are deleted. Your music stays where it is. Want to keep it? Archive it instead: it"
            " becomes one MP3 in the Archive folder, out of your playlists. [y = remove, a = archive, N] "
        )
        if engine.playlist_only(settings):
            question = (
                f"Remove {name!r} from {where}? Its playlist and DJ breaks are deleted. Your music stays"
                " where it is. [y/N] "
            )
        try:
            said = ask(question).strip().lower()
        except (EOFError, KeyboardInterrupt):
            say("\nNothing removed.")
            return 1
        if said in ("a", "archive") and not engine.playlist_only(settings):
            return archive_show(app, show)
        if said not in ("y", "yes"):
            say("Nothing removed.")
            return 0
    app.remove_show(show["show_id"], str(show.get("title") or "")[:200])
    say(f"Removed {name!r} from {where}.")
    return 0


def archive_show(app, show: dict, sure: bool = True, ask: Callable[[str], str] = input) -> int:
    settings = config.load()
    where = (
        "your shows folder"
        if engine.folder_mode(settings)
        else f"your Radio Booth library in {engine.server_name(settings)}"
    )
    name = show.get("playlist") or show.get("title") or show["show_id"]
    if not sure:
        if not sys.stdin.isatty():
            return fail(
                "shows",
                "to archive a show without being asked, add --yes and name it by its id from booth shows.",
            )
        question = (
            f"Archive {name!r}? It becomes one MP3, with a chapter for each song and break, in the Archive"
            f" folder of {where}. Its playlist and DJ breaks are then removed. Your music stays where it is."
            " [y/N] "
        )
        try:
            if ask(question).strip().lower() not in ("y", "yes"):
                say("Nothing archived.")
                return 0
        except (EOFError, KeyboardInterrupt):
            say("\nNothing archived.")
            return 1
    run = app.copy_job(show["show_id"], "archive", str(show.get("title") or "")[:200])
    tty = sys.stdout.isatty()

    def progress(done: int, total: int) -> None:
        if tty and total:
            print(f"\rArchiving the show: {100 * done // total}%", end="", flush=True)

    from radiobooth import archive
    from radiobooth.sources.plex import PlexError
    from radiobooth.targets import playlist as playlist_target

    if not playlist_target.MIXING.acquire(blocking=False):
        return fail(
            "shows",
            "Radio Booth is copying, archiving or making a show into a file right now. Try again when that's"
            " done.",
        )
    say("Archiving the show: making it into one file, then taking it out of your playlists...")
    try:
        made = run(progress)
    except KeyboardInterrupt:
        said = "stopped. Run `booth shows` to see whether it's still a playlist."
    except (playlist_target.PlaylistError, PlexError, archive.ArchiveError) as e:
        said = str(e)
    except Exception as e:  # noqa: BLE001 - say what, as the page does, rather than a traceback
        said = f"couldn't archive that show ({getattr(e, 'strerror', None) or e})."
    else:
        said = ""
    finally:
        playlist_target.MIXING.release()
        if tty:
            print()
    if said:
        return fail("shows", said)
    missing = (
        f" {made.missing} {'file was' if made.missing == 1 else 'files were'}n't there to use."
        if made.missing
        else ""
    )
    say(
        f"Archived as {made.path} ({round(made.seconds / 60)} min). Its playlist and breaks are"
        f" gone.{missing}"
    )
    return 0


def copy_show(app, show: dict, kind: str) -> int:
    run = app.copy_job(show["show_id"], kind, str(show.get("title") or "")[:200])
    tty = sys.stdout.isatty()

    def progress(done: int, total: int) -> None:
        if not (tty and total):
            return
        if kind == "file":
            print(f"\rMaking the show into one file: {100 * done // total}%", end="", flush=True)
        else:
            print(f"\rCopying the show: {done} of {total} files", end="", flush=True)

    from radiobooth.sources.plex import PlexError
    from radiobooth.targets import playlist as playlist_target

    # One copy or mix at a time, here and in the Radio Booth running alongside (a file for a phone, say).
    if not playlist_target.MIXING.acquire(blocking=False):
        return fail(
            "shows",
            "Radio Booth is copying, archiving or making a show into one file right now. Try again when"
            " that's done.",
        )
    say("Making the show into one file..." if kind == "file" else "Copying the show...")
    try:
        made = run(progress)
    except KeyboardInterrupt:
        said = (
            "stopped; no file was made."
            if kind == "file"
            else "stopped. What was copied so far stays in Copies/; remove it or run this again."
        )
    except (playlist_target.PlaylistError, PlexError) as e:
        said = str(e)
    except Exception as e:  # noqa: BLE001 - say what, as the page does, rather than a traceback
        what = "make that show into one file" if kind == "file" else "copy that show"
        said = f"couldn't {what} ({getattr(e, 'strerror', None) or e})."
    else:
        said = ""
    finally:
        playlist_target.MIXING.release()
        if tty:
            print()  # after the progress line
    if said:
        return fail("shows", said)
    what = "use" if kind == "file" else "copy"
    missing = (
        f" {made.missing} {'file was' if made.missing == 1 else 'files were'}n't there to {what}."
        if made.missing
        else ""
    )
    if kind == "file":
        say(
            f"Made {made.path} ({round(made.seconds / 60)} min). Players that read chapters can skip from"
            f" song to song.{missing}"
        )
    else:
        say(
            f"Copied to {made.folder}. The files are numbered, so they play in order on a phone, a USB stick"
            f" or a car's drive.{missing}"
        )
    return 0


# booth people


def people(args: argparse.Namespace) -> int:
    action = args.action or "list"
    try:
        app = make_app()
        if action == "list":
            return list_people(app)
        if action == "add":
            return add_person(app, args.code)
        who, name = person_for(args.name)
        if action == "remove":
            app.remove_person(who)
            say(
                f"Radio Booth no longer makes shows for {name} here. Their shows already made stay where"
                " they are."
            )
            return 0
        settings = config.load()
        if not engine.plex_mode(settings):
            say(
                "Sharing playlists with someone's own user is only for Plex."
                + (
                    f" In {engine.server_name(settings)}, {name}'s playlists are public, for everyone with an"
                    " account there."
                    if engine.subsonic_mode(settings)
                    else f" In Apple Music, {name}'s playlists are in this Mac's Music library."
                    if engine.applemusic_mode(settings)
                    else ""
                )
            )
            return 1
        return plex_user(app, who, name, args.user, args.nobody)
    except SetupError as e:
        return fail("people", str(e))
    except (OSError, ValueError) as e:  # the settings couldn't be read (damaged) or saved
        return fail("people", f"couldn't use Radio Booth's settings ({getattr(e, 'strerror', None) or e}).")


def list_people(app) -> int:
    settings = config.load()
    if not settings.get("device_token"):
        say("This computer isn't connected to a Radio Booth account yet. Run `booth pair` first.")
        return 0
    own = settings.get("account_name")
    say(f"Radio Booth here makes shows for {own + ' (its own account)' if own else 'its own account'}")
    found = config.people(settings)
    plex_shares = not (engine.subsonic_mode(settings) or engine.applemusic_mode(settings))
    for p in found:
        user = p.get("plex_user") if plex_shares else None
        shared = f", shared with Plex user {user['title']}" if user else ""
        if engine.subsonic_mode(settings):
            shared = f", playlists public in {engine.server_name(settings)}"
        say(f"  and {p['name']} ({p['id']}{shared})")
    if not found:
        say("Add someone with their own Radio Booth account: booth people add, with a code from their phone.")
    return 0


def add_person(app, code: str | None, ask: Callable[[str], str] = input) -> int:
    if not config.load().get("device_token"):  # before anyone fetches a code for nothing
        raise SetupError("Connect this computer to your own Radio Booth account first: booth pair")
    if not code:
        server = make_server(config.load())
        say(
            f"On their phone, signed in to their own account, open {server.rstrip('/')}/ and get a"
            " pairing code."
        )
        try:
            code = ask("Their pairing code: ")
        except (EOFError, KeyboardInterrupt):
            return fail("people", "no code entered.")
    name = app.add_person(code)["name"]
    say(
        f"Radio Booth makes shows for {name} too now, from the same music, with their name before each title."
    )
    settings = config.load()
    if engine.plex_mode(settings):
        say(f"To share their playlists with their Plex user: booth people plex {name!r}")
    return 0


def plex_user(app, who: str, name: str, user: str | None, nobody: bool) -> int:
    if nobody:
        app.person_plex(who, None)
        say(f"{name}'s new playlists stay in your Plex, shared with nobody.")
        return 0
    users = app.plex_users()["users"]
    if not user:
        current = next((p.get("plex_user") for p in config.people(config.load()) if p["id"] == who), None)
        say(
            f"{name}'s playlists are shared with Plex user {current['title']}."
            if current
            else f"{name}'s playlists stay in your Plex, shared with nobody."
        )
        if not users:
            say("Your Plex account has no other users to share with.")
            return 0
        say("Your Plex users:")
        for i, u in enumerate(users, 1):
            say(f"  {i}. {u['title']}")
        say(f"Share with one: booth people plex {name!r} NUMBER (or --nobody to stop sharing)")
        return 0
    wanted = user.strip()
    if wanted.isdigit() and 1 <= int(wanted) <= len(users):
        chosen = users[int(wanted) - 1]
    else:
        chosen = next((u for u in users if u["title"].casefold() == wanted.casefold()), None)
    if chosen is None:
        raise SetupError(f"{user!r} isn't one of your Plex users. `booth people plex {name!r}` lists them.")
    said = app.person_plex(who, chosen["id"])["said"]
    say(f"From now on, Radio Booth shares {name}'s new playlists with Plex user {chosen['title']}.")
    if said:
        say(said)
    return 0


# booth rename


def rename(args: argparse.Namespace) -> int:
    try:
        if not config.load().get("device_token"):
            return fail(
                "rename",
                "this computer isn't connected to a Radio Booth account yet. Run `booth pair` first.",
            )
        done = make_app().rename(args.name)
    except SetupError as e:
        return fail("rename", str(e))
    except (OSError, ValueError) as e:  # the settings couldn't be read (damaged) or saved
        return fail("rename", f"couldn't use Radio Booth's settings ({getattr(e, 'strerror', None) or e}).")
    say(f"This computer is called {done['name']!r} on Radio Booth now.")
    if done["shared"]:
        when = "" if running() else " once it runs here again (`booth run`)"
        say(f"Radio Booth renames it {done['shared']!r} for the people sharing it too{when}.")
    return 0

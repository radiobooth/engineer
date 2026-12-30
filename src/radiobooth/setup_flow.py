"""`booth setup`: the guided setup, step by step in plain words (the pieces are in onboard.py)."""

from __future__ import annotations

import contextlib
import os
import sys
import webbrowser
from pathlib import Path

from radiobooth import autostart, config, engine, onboard
from radiobooth.link import Link, LinkError
from radiobooth.onboard import SetupError
from radiobooth.sources import subsonic as subsonic_source
from radiobooth.sources.plex import PlexAuthError, PlexClient, PlexError, music_sections
from radiobooth.sources.subsonic import SubsonicClient
from radiobooth.targets.plex import watched_folder


def say(msg: str = "") -> None:
    print(msg, flush=True)


def yes(question: str, ask=input) -> bool:
    return ask(f"{question} [Y/n] ").strip().lower() in ("", "y", "yes")


SOURCES = {
    "plex": "In Plex",
    "folder": "In a folder of music files (MP3, FLAC and the like)",
    "subsonic": "In Navidrome, or another Subsonic server (gonic, Airsonic...)",
    "applemusic": "In Apple Music, the Music app on this Mac",
}


def sources(platform: str = sys.platform) -> list[str]:
    """Where the music can be, on this computer: Apple Music only on a Mac."""
    return [k for k in SOURCES if k != "applemusic" or platform == "darwin"]


def guided(
    server: str,
    name: str,
    *,
    ask=input,
    open_browser=webbrowser.open,
    keep_pairing: bool = True,
    source: str | None = None,
    music: str | None = None,
    shows: str | None = None,
    secret=None,
) -> int:
    """The whole setup. keep_pairing=False when the saved pairing is known to be dead, so it isn't offered.
    `source` ("plex", "subsonic", "applemusic" or "folder") skips asking where the music is; `music` and
    `shows` name the folders for "folder" (asked for when left out). `secret` asks for a password without
    showing it."""
    say("Radio Booth setup\n")
    say("Radio Booth reads the titles and details of your music, in Plex, Navidrome, Apple Music or a")
    say("folder of music files, to plan shows, and puts each finished show where you listen: into Plex,")
    say("Navidrome or Apple Music, or into a folder as a playlist file. Your music files never leave this")
    say("computer.\n")
    try:
        before = config.load()
        settings = music_step(
            before,
            ask=ask,
            open_browser=open_browser,
            source=source,
            music=music,
            shows=shows,
            secret=secret,
        )
        save_changes(before, settings)
        before = settings  # what pairing changes, only: the running Radio Booth may have saved more since
        settings = pair_step(settings, server, name, ask=ask, offer_keep=keep_pairing)
        save_changes(before, settings)
    except SetupError as e:
        say(f"\n{e}")
        return 1
    except OSError as e:  # the settings couldn't be saved (a folder that can't be written, or busy elsewhere)
        say(f"\nRadio Booth couldn't save its settings ({getattr(e, 'strerror', None) or e}).")
        return 1
    except (EOFError, KeyboardInterrupt):
        say("\nSetup stopped. Run it again any time; what's done so far is kept.")
        return 1
    say("\nAll set.")
    folder = engine.folder_mode(settings)
    where = (
        "in your shows folder as a playlist" if folder else f"in {engine.server_name(settings)} as a playlist"
    )
    from radiobooth.cli import build_parser, run

    if config.is_locked(config.path().parent / "run.lock"):
        # `booth run` or the app runs here already (a container's, say): it takes these up, and reads the
        # music itself (one at a time: not here as well).
        say("Radio Booth is already running here, and picks up these settings by itself in a few seconds")
        say("(a Radio Booth from before 0.5.12 needs restarting for them).")
        if onboard.in_container():
            say(
                "If it runs in another container, that one needs any new folder mounted too: start it again"
                " with the same -v options you gave here."
            )
        say(f"\nNow ask for a show on your phone. It shows up {where} a few minutes later.")
        return 0
    if folder:
        read_music(settings)
    background = False
    wanted = not onboard.in_container() and yes(
        "Start Radio Booth automatically when you sign in to this computer? (Recommended)", ask
    )
    with contextlib.suppress(OSError, ValueError):  # asked: the page needn't turn it on by itself later
        config.update({"set_up_once": True})
    if wanted:
        try:
            say(autostart.install())
            background = sys.platform != "win32"  # Windows starts it at the next sign-in
        except OSError as e:
            say(f"Couldn't set that up ({e}). You can start Radio Booth yourself instead.")
    say(f"\nNow ask for a show on your phone. It shows up {where} a few minutes later.")
    if background:
        return 0
    say("Radio Booth is running in this window. Leave it open; close it to stop Radio Booth.\n")
    return run(build_parser().parse_args(["run"]))


def save_changes(before: dict, after: dict) -> None:
    """Save what setup changed, and only that: a Radio Booth running meanwhile may have saved other settings
    since setup read them (a corrected breaks folder, someone added), and those stay."""
    changed = {k: v for k, v in after.items() if before.get(k) != v}
    if changed:
        config.update(changed)


def music_step(
    settings: dict,
    *,
    ask,
    open_browser,
    source: str | None = None,
    music: str | None = None,
    shows: str | None = None,
    secret=None,
) -> dict:
    """Where the music is: Plex (`plex_step`), a Subsonic server (`subsonic_step`) or a folder of music
    files (`folder_step`)."""
    say("Step 1 of 3: your music")
    asked = source is None
    if asked:
        kept = current_music(settings)
        if kept and yes(f"{kept} Keep it?", ask):
            say("")
            return settings
        source = onboard.choose("Where's your music?", sources(), SOURCES.get, ask, say)
        say("")
    if source == "folder":
        return folder_step(settings, ask=ask, music=music, shows=shows)
    if source == "subsonic":
        return subsonic_step(settings, ask=ask, secret=secret, offer_keep=not asked)
    if source == "applemusic":
        return apple_music_step(settings, ask=ask, offer_keep=not asked)
    # Named on the command line: a Plex setup that works can still be kept (asked here, when not named).
    return plex_step(settings, ask=ask, open_browser=open_browser, offer_keep=not asked)


def current_music(settings: dict) -> str | None:
    """The music setup that's there and still works, in a few words, else None."""
    if engine.folder_mode(settings):
        found, missing = engine.folder_settings(settings)
        if missing or not all(os.path.isdir(os.path.expanduser(f)) for f in found.values()):
            return None
        return f"Your music is set up: the folder {found['music']}, with shows going to {found['shows']}."
    if engine.subsonic_mode(settings):
        return current_subsonic(settings)
    if engine.applemusic_mode(settings):
        return current_apple_music(settings)
    keys = ("plex_url", "plex_token", "music_library", "breaks_library", "breaks_dir")
    if not (all(settings.get(k) for k in keys) and os.path.isdir(settings["breaks_dir"])):
        return None
    if not still_signed_in(settings["plex_url"], settings["plex_token"]):
        return None
    return f"Plex is already set up (music from {settings['music_library']!r})."


def folder_step(settings: dict, *, ask, music: str | None = None, shows: str | None = None) -> dict:
    """Music from a folder of files; shows into a folder of their own, as playlist files. Folders named on
    the command line are used as they are; those asked for are asked again until they work."""
    from radiobooth.websetup import WebSetup, default_shows_folder

    say("Step 2 of 3: your music folder")
    in_box = onboard.in_container()  # a home folder there means nothing to anyone: always ask
    suggest = "" if in_box else str(default_shows_folder())
    setup = WebSetup(lambda: "", "", on_saved=lambda: None)
    if music:  # named on the command line: checked once, never asked again
        where = Path(music.strip().strip('"')).expanduser()
        if not where.is_absolute() or not os.path.isdir(where):
            raise SetupError(f"Radio Booth can't find the music folder {music}. Give its full path.")
    while True:
        music_now = music or ask("Where's your music? Type the folder's full path: ").strip()
        if shows is not None:
            shows_now = shows
        else:
            hint = f" [{suggest}]" if suggest else ""
            shows_now = ask(f"Which folder should your shows go into?{hint} ").strip() or suggest
        if not music_now.strip() or not shows_now.strip():
            if music and shows is not None:
                raise SetupError("Name both folders: your music, and one for your shows.")
            say("Radio Booth needs both folders.")
            continue
        try:
            setup.use_music_folder(music_now, shows_now)
        except SetupError as e:
            if music and shows is not None:  # all from the command line: nothing to ask again
                raise
            say(str(e))
            continue
        saved = config.load()
        found = engine.folder_settings(saved)[0]
        say(f"Using your music in {found['music']}. Shows go into {found['shows']} as playlists.\n")
        return settings | {k: saved[k] for k in ("music_source", "music_folder", "shows_folder")}


def read_music(settings: dict) -> None:
    """Read the music folder's tags now, so the first show doesn't wait for it (Ctrl+C skips it)."""
    say("Reading your music now. The first read of a big collection takes a while; Ctrl+C skips it, and")
    say("Radio Booth reads it when you ask for your first show instead.")
    tty = sys.stdout.isatty()

    def progress(*what) -> None:
        if len(what) == 2 and tty and (what[0] % 250 == 0 or what[0] == what[1]):
            print(f"\r  {what[0]} of {what[1]} files", end="", flush=True)
        elif len(what) == 1 and what[0] is not None:
            report = what[0]
            if tty:
                print()
            say(
                f"{report.used} tracks ready for shows, from {report.files} music files. `booth scan` lists"
                " what was left out and why."
            )

    try:
        engine.read_folder(settings, progress)
    except KeyboardInterrupt:
        say("\nSkipped. Radio Booth reads your music when you ask for your first show.")
    except Exception as e:  # noqa: BLE001 - it's tried again for each show; say what for now
        say(f"Couldn't read your music folder ({e}). Radio Booth tries again when you ask for a show.")


def current_subsonic(settings: dict) -> str | None:
    """A Subsonic setup that's there and still signs in, in a few words, else None."""
    found, missing = engine.subsonic_settings(settings)
    if missing or not os.path.isdir(os.path.expanduser(found["dest"])):
        return None
    name = engine.server_name(settings)
    try:
        subsonic_source.music_folders(
            SubsonicClient(found["url"], found["user"], found["password"], timeout=10)
        )
    except PlexAuthError:
        say(
            f"{subsonic_source.leading(name)} no longer accepts Radio Booth's saved user name and password,"
            " so let's sign in again."
        )
        return None
    except PlexError:
        return None
    return (
        f"{subsonic_source.leading(name)} is already set up (music at {found['url']}, as {found['user']!r})."
    )


def subsonic_step(settings: dict, *, ask, secret=None, offer_keep: bool = True) -> dict:
    """Music in Navidrome or another Subsonic server: its address, a user name and password, the music
    library if there's a choice, and the folder for the breaks as this computer sees it."""
    from getpass import getpass

    from radiobooth import websetup

    say("Step 2 of 3: Navidrome or your Subsonic server")
    kept = offer_keep and engine.subsonic_mode(settings) and current_subsonic(settings)
    if kept and yes(f"{kept} Keep it?", ask):
        say("")
        return settings
    secret = secret or getpass
    while True:
        url = ask("Its address, as you open it in your browser (e.g. http://192.168.1.20:4533): ").strip()
        user = ask("Your user name there (best an admin's, so Radio Booth can ask it to scan): ").strip()
        password = secret("Its password (stays on this computer): ")
        try:
            client, folders = websetup.connect_subsonic(url, user, password)
            break
        except SetupError as e:
            say(str(e))
    name = client.name
    say(f"Connected to {name} at {client.base_url}.\n")
    breaks = next((f for f in folders if f["name"] == websetup.BREAKS_LIBRARY), None)
    music = [f for f in folders if f is not breaks]
    chosen = music[0] if music else None
    if len(music) > 1:
        chosen = onboard.choose(
            "Which library is your music in?",
            [*music, None],
            lambda f: f["name"] if f else websetup.ALL_LIBRARIES,
            ask,
            say,
        )
    say(websetup.subsonic_breaks_hint(name, breaks))
    while True:
        try:
            dest = websetup.check_breaks_dir(ask("The folder: "), existing=breaks is not None)
            break
        except SetupError as e:
            say(str(e))
    say(f"The DJ's breaks go into {dest}.\n")
    return settings | {
        "subsonic_url": client.base_url,
        "subsonic_user": client.user,
        "subsonic_password": client.password,
        "subsonic_kind": client.about()["type"],
        "music_library": chosen["name"] if chosen else None,
        "breaks_library": breaks["name"] if breaks else None,
        "breaks_dir": str(dest),
        "music_source": "subsonic",
    }


def current_apple_music(settings: dict) -> str | None:
    """An Apple Music setup that's there, in a few words, else None."""
    found, missing = engine.applemusic_settings(settings)
    if missing or not os.path.isdir(os.path.expanduser(found["dest"])):
        return None
    return f"Apple Music is already set up (the DJ's breaks go into {found['dest']})."


def apple_music_step(settings: dict, *, ask, offer_keep: bool = True, app=None) -> dict:
    """Music in the Music app on this Mac: check Radio Booth may control it, and the folder for the breaks
    (its own folder in the Music folder unless the listener names another)."""
    from radiobooth import websetup

    say("Step 2 of 3: Apple Music")
    kept = offer_keep and engine.applemusic_mode(settings) and current_apple_music(settings)
    if kept and yes(f"{kept} Keep it?", ask):
        say("")
        return settings
    say("Radio Booth reads your library from the Music app and makes each show a playlist there. If macOS")
    say("asks whether Radio Booth (or Terminal) may control Music, click OK.")
    while True:
        try:
            websetup.connect_music(app)
            break
        except SetupError as e:
            say(str(e))
            if not yes("Try again?", ask):
                raise
    suggest = websetup.apple_music_breaks(settings)
    say("The DJ's breaks go into a folder of their own and into your Music library from there.")
    while True:
        typed = ask(f"Which folder? [{suggest}] ").strip() or str(suggest)
        try:
            dest = websetup.check_breaks_dir(typed, existing=False)
            break
        except SetupError as e:
            say(str(e))
    say(f"The DJ's breaks go into {dest}. With iCloud Music Library on, the Music app syncs them and")
    say("the show playlists to your other devices too. Songs bought from the iTunes Store play in shows")
    say("only if this Mac is authorized for your Apple Account (in Music: Account > Authorizations >")
    say("Authorize This Computer).\n")
    return settings | websetup.apple_music_settings(dest)


def plex_step(settings: dict, *, ask, open_browser, offer_keep: bool = True) -> dict:
    settings = dict(settings)
    client_id = settings.setdefault("plex_client_id", onboard.new_client_id())

    say("Step 2 of 3: Plex")
    keys = ("plex_url", "plex_token", "music_library", "breaks_library", "breaks_dir")
    ready = all(settings.get(k) for k in keys) and os.path.isdir(settings["breaks_dir"])
    if (
        offer_keep
        and ready
        and engine.plex_mode(settings)
        and still_signed_in(settings["plex_url"], settings["plex_token"])
        and yes(f"Plex is already set up (music from {settings['music_library']!r}). Keep it?", ask)
    ):
        say("")
        return settings
    token = onboard.sign_in(client_id, open_browser=open_browser, say=say)
    servers = onboard.owned_servers(token, client_id)
    if not servers:
        raise SetupError(
            "That Plex account has no server of its own. Sign in with the account that owns your Plex server."
        )
    server = onboard.choose(
        "Which Plex server has your music?", servers, lambda s: s.get("name", "?"), ask, say
    )
    url, here = onboard.reach(server, token)
    token = server.get("accessToken") or token
    plex = PlexClient(url, token)
    say(f"Connected to Plex server {server.get('name')!r}.\n")
    try:
        sections = music_sections(plex)
    except PlexError as e:
        raise SetupError(f"Couldn't read the libraries on that Plex server ({e}).") from None
    breaks = next((s for s in sections if s.get("title") == onboard.BREAKS_LIBRARY), None)
    music = [s for s in sections if s is not breaks]
    if not music:
        raise SetupError(
            "That Plex server has no music library. Add your music to Plex, then run setup again."
        )
    chosen = onboard.choose(
        "Which Plex library is your music in?", music, lambda s: s.get("title", "?"), ask, say
    )
    say(f"Using {chosen.get('title')!r}.")

    if breaks is None and here:
        folder = onboard.default_breaks_dir(onboard.library_folders(plex), onboard.plex_user_id())
        breaks = onboard.make_breaks_library(plex, folder)
        say(f"Made a Plex library called {onboard.BREAKS_LIBRARY!r} for the DJ's breaks, in {folder}.")
        say("It keeps the DJ out of your own music.")
        breaks_dir = str(folder)
    elif here and breaks is not None and (path := onboard.section_path(breaks)):
        try:  # its folder may have been tidied away; Plex on this computer sees it again once it's back
            Path(path).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise SetupError(
                f"Your {onboard.BREAKS_LIBRARY!r} Plex library uses {path}, and Radio Booth can't make that"
                f" folder ({e.strerror or e}). In Plex, point the library at a folder that exists, then"
                " run setup again."
            ) from None
        onboard.check_writable(path)
        breaks_dir = path
    else:
        breaks_dir = remote_breaks_dir(breaks, server.get("name"), ask)
    say("")
    return settings | {
        "plex_url": url,
        "plex_token": token,
        "music_library": chosen.get("title"),
        "breaks_library": onboard.BREAKS_LIBRARY,
        "breaks_dir": breaks_dir,
        "music_source": "plex",  # not a folder of music any more, if it was before
    }


def still_signed_in(url: str, token: str) -> bool:
    """Whether the saved Plex sign-in still works. Plex answers who it is without one, so this reads the
    library list, which needs it."""
    try:
        PlexClient(url, token, timeout=10).get("/library/sections")
    except PlexAuthError:
        say("Plex no longer accepts Radio Booth's saved sign-in, so let's sign in again.")
        return False
    except PlexError:
        return False
    return True


def remote_breaks_dir(breaks: dict | None, server_name: str | None, ask) -> str:
    """Plex runs on another computer: the breaks folder has to be one both can reach."""
    say(f"\nYour Plex server {server_name!r} runs on another computer, so Radio Booth needs a shared folder")
    say("for the DJ's breaks that Plex sees too:")
    if breaks is None:
        say("  1. Make a folder on the Plex computer (or a drive it uses), e.g. 'Radio Booth'.")
        say(f"  2. In Plex, add a Music library named {onboard.BREAKS_LIBRARY!r} for that folder.")
        say("  3. Share that folder so this computer can open it, then run setup again.")
        raise SetupError("Run setup again once the library is there.")
    say(
        f"Your {onboard.BREAKS_LIBRARY!r} Plex library uses {onboard.section_path(breaks)!r}"
        " on that computer."
    )
    while True:
        path = os.path.expanduser(ask("Where is that same folder from this computer? ").strip().strip('"'))
        if path and os.path.isdir(path):
            return str(watched_folder(Path(path), [onboard.section_path(breaks) or ""]))
        say("That folder isn't reachable from here. Check that it's shared and connected, then try again.")


def pair_step(settings: dict, server: str, name: str, *, ask, offer_keep: bool = True) -> dict:
    say("Step 3 of 3: your Radio Booth account")
    if (
        offer_keep
        and settings.get("device_token")
        and yes("This computer is already connected to your Radio Booth account. Keep that connection?", ask)
    ):
        return settings
    try:
        link = Link(server)
    except LinkError as e:
        raise SetupError(str(e)) from None
    say(f"On your phone, open your Radio Booth page ({link.server}) and tap 'Get a pairing code'.")
    while True:
        code = ask("Type the code here: ").strip()
        if not code:
            continue
        try:
            token = link.redeem(code, name)
        except LinkError as e:
            if e.status == 404:
                say(
                    "That code didn't work. Codes last 10 minutes and work once; get a new one and try again."
                )
                continue
            raise SetupError(str(e)) from None
        say(f"Connected this computer to your Radio Booth account as {name!r}.")
        # The account's name is asked for again: the code may have been another account's.
        return settings | {"server": server, "device_token": token, "name": name, "account_name": None}

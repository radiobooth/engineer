"""The `booth` command."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

from radiobooth import LICENSE_URL, __copyright__, __version__

DEFAULT_SERVER = "https://my.radiobooth.fm"
# What `booth run` exits with when only setup can fix it, so the double-clicked app can offer setup.
NEEDS_SETUP, NEEDS_PAIRING, ALREADY_RUNNING = 3, 4, 5

COMMANDS = {
    "setup": (
        "Set up Radio Booth step by step: choose your music (in Plex, Navidrome, Apple Music on a Mac or a"
        " folder), connect to your Radio Booth account."
    ),
    "index": "Read your music library and write a catalog file (nothing leaves this machine).",
    "scan": (
        "Read a folder of music files and report on their tags: what Radio Booth can use, what it leaves out "
        "and why (nothing leaves this machine)."
    ),
    "deliver": "Put a finished show's breaks where your music server sees them and build the playlist.",
    "pair": "Connect this machine to your Radio Booth account with a pairing code.",
}
COMMANDS["run"] = (
    "Stay connected to Radio Booth: send the catalog when you ask for a show, deliver it when ready."
)
COMMANDS["license"] = (
    "Show Radio Booth's license (GNU GPL v3 or later) and the notices for what the app bundles."
)
COMMANDS["render"] = "Make one MP3 of a show, with a chapter per song and break, from its playlist."
COMMANDS["status"] = (
    "Say how Radio Booth is set up here: your music, where shows go, your account, who else it serves."
)
COMMANDS["shows"] = (
    "List your latest shows; copy one to a folder, make it into one MP3, archive it or remove it (as on Radio"
    " Booth's page)."
)
COMMANDS["people"] = (
    "Make shows for other people with their own Radio Booth account too, from the same music (Add another"
    " person on Radio Booth's page)."
)
COMMANDS["rename"] = (
    "Call this computer something else on Radio Booth (as your phone lists it), for you and everyone sharing"
    " it."
)
COMMANDS["app"] = (
    "Run Radio Booth with its page in your browser (setup, status, settings), or open the page of the Radio "
    "Booth already running here."
)


NAME_HELP = "what to call this machine (default: what it's called now, else its host name)"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="booth", description="Radio Booth on your computer.")
    parser.add_argument("--version", action="version", version=f"booth {__version__} (GNU GPL v3 or later)")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    for name, help_text in COMMANDS.items():
        p = sub.add_parser(name, help=help_text, description=help_text)
        if name == "index":
            p.add_argument("-o", "--output", default="catalog.json", help="where to write the catalog")
            p.add_argument(
                "--library",
                default=os.environ.get("BOOTH_MUSIC_LIBRARY") or None,
                help="music library, if the server has more than one (default $BOOTH_MUSIC_LIBRARY)",
            )
        if name == "scan":
            p.add_argument(
                "folder", nargs="?", help="the music folder (default $BOOTH_MUSIC_FOLDER, then the saved one)"
            )
            p.add_argument("--name", default="Music", help="what to call this library on the DJ's side")
            p.add_argument(
                "--catalog", metavar="FILE", help="also write the exact catalog Radio Booth would send"
            )
            p.add_argument("--examples", type=int, default=3, help="example files to list per issue")
        if name == "render":
            p.add_argument("playlist", help="the show's .m3u8 playlist in the shows folder")
            p.add_argument(
                "-o",
                "--output",
                help="the MP3 to write (default: Copies/<show title>.mp3 beside it)",
            )
        if name == "deliver":
            p.add_argument("show", help="show folder from Radio Booth (with show.json and breaks/)")
            p.add_argument(
                "--library", help="your music server's library for breaks (default $BOOTH_BREAKS_LIBRARY)"
            )
            p.add_argument(
                "--dest", help="that library's folder as seen from here (default $BOOTH_BREAKS_DIR)"
            )
        if name == "pair":
            p.add_argument(
                "code",
                nargs="?",
                help="the code from the Radio Booth page on your phone (asked for if left out)",
            )
            p.add_argument(
                "--server", help="Radio Booth's address (default $BOOTH_SERVER, then the saved one)"
            )
            p.add_argument("--name", help=NAME_HELP)
            p.add_argument(
                "--replace",
                action="store_true",
                help="drop the Radio Booth account this computer is connected to now (to share it, use "
                "booth people add instead)",
            )
        if name == "setup":
            p.add_argument("--server", help=argparse.SUPPRESS)
            p.add_argument("--name", help=NAME_HELP)
            where = p.add_mutually_exclusive_group()
            where.add_argument(
                "--plex", action="store_const", const="plex", dest="source", help="your music is in Plex"
            )
            where.add_argument(
                "--navidrome",
                "--subsonic",
                action="store_const",
                const="subsonic",
                dest="source",
                help="your music is in Navidrome or another Subsonic server (gonic, Airsonic...)",
            )
            where.add_argument(
                "--apple-music",
                action="store_const",
                const="applemusic",
                dest="source",
                help="your music is in the Music app on this Mac (Apple Music)",
            )
            where.add_argument(
                "--folder",
                metavar="MUSIC",
                help="your music is in this folder of music files (not in a music server)",
            )
            p.add_argument("--shows", metavar="FOLDER", help="with --folder: the folder your shows go into")
        if name == "status":
            p.add_argument(
                "--qr", action="store_true", help="also draw your phone page's address as a QR code"
            )
        if name == "shows":
            p.add_argument(
                "--for", dest="person", metavar="NAME", help="another person's shows (see booth people)"
            )
            p.add_argument(
                "--all",
                dest="every",
                action="store_true",
                help="list every show (up to 500), not just the latest 6",
            )
            acts = p.add_subparsers(dest="action", metavar="ACTION")
            a = acts.add_parser("list", help="list the latest shows (the default)")
            a.add_argument(
                "--for", dest="person", metavar="NAME", default=argparse.SUPPRESS, help=argparse.SUPPRESS
            )
            a.add_argument(
                "--all", dest="every", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS
            )
            for act, text in (
                ("copy", "copy a show whole into a folder: its songs and breaks as numbered files, in order"),
                ("file", "mix a show into one MP3, with a chapter for each song and break"),
                (
                    "archive",
                    "make a show into one MP3 in the Archive folder, then take it out of your playlists",
                ),
                ("remove", "delete a show's playlist and breaks (never your music)"),
            ):
                a = acts.add_parser(act, help=text, description=text)
                a.add_argument(
                    "show", help="the show's number in booth shows (or booth shows --all), or its id"
                )
                # SUPPRESS: left out here, it mustn't undo a --for given before the action
                a.add_argument(
                    "--for",
                    dest="person",
                    metavar="NAME",
                    default=argparse.SUPPRESS,
                    help="another person's show",
                )
                if act in ("remove", "archive"):
                    a.add_argument("-y", "--yes", action="store_true", help="don't ask first")
        if name == "people":
            acts = p.add_subparsers(dest="action", metavar="ACTION")
            acts.add_parser("list", help="who Radio Booth here makes shows for (the default)")
            a = acts.add_parser("add", help="add someone, with a pairing code from their phone")
            a.add_argument("code", nargs="?", help="the code (asked for if left out)")
            a = acts.add_parser("remove", help="stop making shows for someone")
            a.add_argument("name", help="their name (or id) in booth people")
            a = acts.add_parser(
                "plex",
                help="share someone's playlists with their Plex user (lists your Plex users without one)",
            )
            a.add_argument("name", help="their name (or id) in booth people")
            a.add_argument("user", nargs="?", help="the Plex user: their number in the list, or their name")
            a.add_argument(
                "--nobody", action="store_true", help="stop sharing; their playlists stay in yours"
            )
        if name == "rename":
            p.add_argument("name", help="the new name (in quotes if it has spaces)")
        if name == "run":
            p.add_argument(
                "--library",
                default=os.environ.get("BOOTH_MUSIC_LIBRARY") or None,
                help="music library, if the server has more than one (default $BOOTH_MUSIC_LIBRARY)",
            )
            p.add_argument("--once", action="store_true", help="check in once and exit")
        if name == "app":
            p.add_argument("--background", action="store_true", help="don't open the page in the browser")
            p.add_argument(
                "--wait", action="store_true", help=argparse.SUPPRESS
            )  # restarting after an update
            p.add_argument("--name", help=NAME_HELP)
    return parser


def setting(env: str, key: str) -> str | None:
    """A setting from the environment, else from the config file `booth setup` wrote."""
    from radiobooth import config, engine

    return engine.setting(config.load(), env, key)


def plex_login() -> tuple[str | None, str | None]:
    return setting("PLEX_URL", "plex_url"), setting("PLEX_TOKEN", "plex_token")


def coverage(tracks: list[dict]) -> str:
    counts = Counter(k for t in tracks for k in t)
    fields = ["album", "year", "genres", "rating", "musicbrainz_id"]
    fields += ["in_shows", "joined_by"]
    total = len(tracks) or 1
    return ", ".join(f"{f} {100 * counts[f] // total}%" for f in fields)


def remember(show_dir: Path, log) -> None:
    from radiobooth.engine import remember as note

    note(show_dir, log)


def index(args: argparse.Namespace) -> int:
    from radiobooth import catalog as catalogs
    from radiobooth import config, engine, history

    if engine.subsonic_mode(config.load()):
        return index_subsonic(args)
    if engine.applemusic_mode(config.load()):
        return index_applemusic(args)
    from radiobooth.sources import plexworks
    from radiobooth.sources.plex import PlexClient, PlexError, build_catalog, music_sections, scanning

    url, token = plex_login()
    if not (url and token):
        print("booth index: run `booth setup`, or set PLEX_URL and PLEX_TOKEN.", file=sys.stderr)
        return 1
    try:
        exclude = setting("BOOTH_BREAKS_LIBRARY", "breaks_library")
        library = args.library or setting("BOOTH_MUSIC_LIBRARY", "music_library")
        client = PlexClient(url, token)
        state: dict = {}
        catalog, skipped = build_catalog(client, library, exclude=exclude, during_scan=True, state=state)
        # Every work tag not read yet, read now (a show's catalog doesn't wait for them: they're read in the
        # background, and this reads them all at once).
        plexworks.annotate(
            catalog,
            state.get("files", {}),
            client,
            budget=None,
            progress=lambda n: print(
                f"Reading classical work tags from {n} files (once; they're kept)...", file=sys.stderr
            ),
        )
        name = catalog["source"]["library"]
        if any(s.get("title") == name and scanning(s) for s in music_sections(client)):
            print(
                f"booth index: Plex is still scanning {name!r}; these are the songs so far.", file=sys.stderr
            )
        # Checked as `booth run` checks it, so this file is exactly what would be sent.
        catalog, left_out, _ = catalogs.check(history.annotate(catalog, fresh=False, where=client.base_url))
        skipped += left_out
    except PlexError as e:
        print(f"booth index: {e}", file=sys.stderr)
        return 1
    out = Path(args.output)
    out.write_text(json.dumps(catalog, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tracks = catalog["tracks"]
    print(
        f"Wrote {len(tracks)} tracks from {catalog['source']['library']!r} to {out}"
        f" ({skipped} left out: no title, artist or length, or details the catalog can't hold).",
        file=sys.stderr,
    )
    print(f"Field coverage: {coverage(tracks)}", file=sys.stderr)
    return 0


def index_subsonic(args: argparse.Namespace) -> int:
    """`booth index` for music in Navidrome or another Subsonic server."""
    from radiobooth import catalog as catalogs
    from radiobooth import config, engine, history
    from radiobooth.sources import subsonic

    found, missing = engine.subsonic_settings(config.load())
    if missing:
        print(f"booth index: missing {', '.join(missing)}. Run `booth setup` first.", file=sys.stderr)
        return 1
    try:
        client = subsonic.SubsonicClient(found["url"], found["user"], found["password"], kind=found["kind"])
        state: dict = {}
        dest = Path(found["dest"]).expanduser()
        catalog, skipped = subsonic.build_catalog(
            client,
            args.library or found["music"],
            found["library"],
            lambda: engine.break_sizes(dest),
            state=state,
            during_scan=True,
        )
        if state.get("scanning"):
            print(
                f"booth index: {client.name} is still scanning; these are the songs so far.", file=sys.stderr
            )
        catalog, left_out, _ = catalogs.check(history.annotate(catalog, fresh=False, where=client.base_url))
        skipped += left_out
    except subsonic.PlexError as e:
        print(f"booth index: {e}", file=sys.stderr)
        return 1
    out = Path(args.output)
    out.write_text(json.dumps(catalog, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tracks = catalog["tracks"]
    print(
        f"Wrote {len(tracks)} tracks from {catalog['source']['library']!r} to {out}"
        f" ({skipped} left out: no title, artist or length, or details the catalog can't hold).",
        file=sys.stderr,
    )
    print(f"Field coverage: {coverage(tracks)}", file=sys.stderr)
    return 0


def index_applemusic(args: argparse.Namespace) -> int:
    """`booth index` for music in the Music app on this Mac (Apple Music)."""
    from radiobooth import catalog as catalogs
    from radiobooth import config, engine, history
    from radiobooth.sources import applemusic
    from radiobooth.targets import applemusic as applemusic_target

    found, missing = engine.applemusic_settings(config.load())
    if missing:
        print(f"booth index: missing {', '.join(missing)}. Run `booth setup` first.", file=sys.stderr)
        return 1
    try:
        dest = Path(found["dest"]).expanduser()
        app = applemusic.MusicApp(dest)
        catalog, skipped = applemusic.build_catalog(app, args.library, lambda: applemusic_target.ours(dest))
        catalog, left_out, _ = catalogs.check(history.annotate(catalog, fresh=False, where=app.base_url))
        skipped += left_out
    except applemusic.PlexError as e:
        print(f"booth index: {e}", file=sys.stderr)
        return 1
    out = Path(args.output)
    out.write_text(json.dumps(catalog, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tracks = catalog["tracks"]
    print(
        f"Wrote {len(tracks)} tracks from Apple Music to {out} ({skipped} left out: not songs, songs the"
        " Music app can't play, or no title, artist or length).",
        file=sys.stderr,
    )
    print(f"Field coverage: {coverage(tracks)}", file=sys.stderr)
    return 0


def scan(args: argparse.Namespace) -> int:
    from radiobooth import catalog as catalogs
    from radiobooth import config, engine, history
    from radiobooth.sources import folder as folder_source

    where = args.folder or setting("BOOTH_MUSIC_FOLDER", "music_folder")
    if not where:
        print("booth scan: name your music folder, e.g. booth scan ~/Music", file=sys.stderr)
        return 1
    tty = sys.stderr.isatty()

    def progress(done: int, total: int) -> None:
        if tty and (done % 250 == 0 or done == total):
            print(f"\rReading tags: {done} of {total}", end="\n" if done == total else "", file=sys.stderr)

    try:
        shows = engine.folder_settings(config.load())[0][
            "shows"
        ]  # never Booth's own shows, as in `booth run`
        catalog, report = folder_source.build_catalog(
            where,
            args.name,
            config.folder_key(),
            config.path().parent,
            skip=[Path(shows).expanduser()] if shows else [],
            progress=progress,
            examples=max(0, args.examples),
        )
        # As `booth run` would send it (without noting this look as a read of the library)
        catalog, _, _ = catalogs.check(
            history.annotate(catalog, fresh=False, where=str(Path(where).expanduser()))
        )
        print("\n".join(report.lines()))
        if args.catalog:
            out = Path(args.catalog)
            out.write_text(json.dumps(catalog, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            print(
                f"Wrote the catalog Radio Booth would send ({len(catalog['tracks'])} tracks) to {out}.",
                file=sys.stderr,
            )
    except (OSError, ValueError, sqlite3.Error) as e:  # ValueError: a damaged config.json
        print(f"booth scan: {e}", file=sys.stderr)
        return 1
    return 0


def delivery_settings(command: str, library: str | None, dest: str | None):
    """(PLEX_URL, PLEX_TOKEN, breaks library, breaks folder), or None after explaining what's missing."""
    url, token = plex_login()
    library = library or setting("BOOTH_BREAKS_LIBRARY", "breaks_library")
    dest = dest or setting("BOOTH_BREAKS_DIR", "breaks_dir")
    pairs = [("PLEX_URL", url), ("PLEX_TOKEN", token), ("BOOTH_BREAKS_LIBRARY", library)]
    missing = [n for n, v in [*pairs, ("BOOTH_BREAKS_DIR", dest)] if not v]
    if missing:
        print(f"booth {command}: missing {', '.join(missing)}. Run `booth setup` first.", file=sys.stderr)
        return None
    if not os.path.isdir(dest):
        print(f"booth {command}: {dest} isn't a folder here (is the share mounted?).", file=sys.stderr)
        return None
    return url, token, library, dest


def deliver(args: argparse.Namespace) -> int:
    from radiobooth import config, engine
    from radiobooth.sources.plex import PlexClient, PlexError
    from radiobooth.targets.plex import deliver as deliver_to_plex

    saved = config.load()
    if engine.subsonic_mode(saved) or engine.applemusic_mode(saved):
        found, missing = (
            engine.subsonic_settings(saved)
            if engine.subsonic_mode(saved)
            else engine.applemusic_settings(saved)
        )
        if missing:
            print(f"booth deliver: missing {', '.join(missing)}. Run `booth setup` first.", file=sys.stderr)
            return 1
        server = engine.music_server(saved)
        dest = Path(args.dest or found["dest"]).expanduser()
        if not os.path.isdir(dest):
            print(f"booth deliver: {dest} isn't a folder here (is the share mounted?).", file=sys.stderr)
            return 1
        try:
            result = server.target.deliver(
                server.client, Path(args.show), args.library or server.library, dest
            )
        except PlexError as e:
            print(f"booth deliver: {e}", file=sys.stderr)
            return 1
        remember(Path(args.show), lambda msg: print(f"booth deliver: {msg}", file=sys.stderr))
        print(
            f"Playlist {result.title!r} is in {server.name}: {result.tracks} tracks and {result.breaks}"
            f" breaks (breaks in {result.folder}).",
            file=sys.stderr,
        )
        return 0
    settings = delivery_settings("deliver", args.library, args.dest)
    if settings is None:
        return 1
    url, token, library, dest = settings
    try:
        result = deliver_to_plex(PlexClient(url, token), Path(args.show), library, Path(dest))
    except PlexError as e:
        print(f"booth deliver: {e}", file=sys.stderr)
        return 1
    remember(Path(args.show), lambda msg: print(f"booth deliver: {msg}", file=sys.stderr))
    print(
        f"Playlist {result.title!r} is in Plex: {result.tracks} tracks and {result.breaks} breaks"
        f" (breaks in {result.folder}).",
        file=sys.stderr,
    )
    return 0


def pair(args: argparse.Namespace) -> int:
    from radiobooth import config
    from radiobooth.link import Link, LinkError

    server = args.server or os.environ.get("BOOTH_SERVER") or config.load().get("server") or DEFAULT_SERVER
    try:
        link = Link(server)
    except LinkError as e:
        print(f"booth pair: {e}", file=sys.stderr)
        return 1
    settings = config.load()
    if not args.replace and settings.get("device_token") and settings.get("server"):
        try:
            same = Link(settings["server"]).server == link.server
            me = Link(link.server, settings["device_token"], timeout=30).get("/v0/me") if same else None
        except LinkError:
            me = None  # forgotten (a 401) or out of reach: pairing again is what's wanted, or fails anyway
        if me is not None:
            name = me.get("name") if isinstance(me, dict) else None
            whose = (
                f"{name}'s Radio Booth account"
                if isinstance(name, str) and name.strip()
                else "a Radio Booth account"
            )
            print(
                f"booth pair: this computer is already connected to {whose}, and pairing again would drop it."
                "\n  To make shows for someone else too: booth people add, with a code from their phone."
                "\n  To switch this computer to another account for good: booth pair --replace",
                file=sys.stderr,
            )
            return 1
    code = args.code
    if not code:
        print(f"On your phone, open {link.server}/ and tap Get a pairing code.", file=sys.stderr)
        try:
            code = input("Pairing code: ")
        except (EOFError, KeyboardInterrupt):
            print("\nbooth pair: no code entered.", file=sys.stderr)
            return 1
    if not code.strip():
        print("booth pair: no code entered.", file=sys.stderr)
        return 1
    try:
        token = link.redeem(code.strip(), args.name)
    except LinkError as e:
        print(f"booth pair: {e}", file=sys.stderr)
        return 1
    try:
        with config.changing():
            kept = {k: v for k, v in config.load().items() if k != "account_name"}  # maybe another account's
            saved = config.save({**kept, "server": server, "device_token": token, "name": args.name})
    except (OSError, ValueError) as e:
        print(
            f"booth pair: couldn't save the pairing ({getattr(e, 'strerror', None) or e}). The code is used"
            " up: get a new one on your phone and try again.",
            file=sys.stderr,
        )
        return 1
    running = config.is_locked(saved.parent / "run.lock")
    nxt = "The Radio Booth running here uses it within a few seconds." if running else "Next: booth run"
    print(f"Paired as {args.name!r}. Settings saved in {saved}. {nxt}", file=sys.stderr)
    return 0


def run(args: argparse.Namespace) -> int:
    from radiobooth import config, engine, lookup
    from radiobooth.link import Link, LinkError, wait_sending
    from radiobooth.link import run_all as run_desks

    if not args.once and sys.platform.startswith("linux"):
        from radiobooth import autostart, web

        # The service as an older version set it up, just updated: it runs the app now, with its page.
        if autostart.in_service() and autostart.outdated():
            try:
                autostart.update_service()
            except OSError as e:
                print(f"booth run: couldn't change the service to run the page ({e}).", file=sys.stderr)
            else:
                return web.main(getattr(args, "name", None), background=True)

    lookup.ANSWERING = not args.once  # one check-in and out: no time to answer a collection check
    settings = config.load()
    if not settings.get("device_token"):
        print("booth run: not paired yet. Run `booth pair` first.", file=sys.stderr)
        return NEEDS_PAIRING
    _, missing, folders = engine.needs(settings)
    if missing:
        print(f"booth run: missing {', '.join(missing)}. Run `booth setup` first.", file=sys.stderr)
        return NEEDS_SETUP
    # A folder that isn't there yet (a share mounted a moment after a NAS starts its containers) is waited
    # for below, as it is while Booth runs; only a single check-in gives up at once.
    absent = next((f for f in folders if not os.path.isdir(os.path.expanduser(f))), None)
    if absent and args.once:
        print(f"booth run: {absent} isn't a folder here (is the drive or share connected?).", file=sys.stderr)
        return NEEDS_SETUP

    def log(msg: str) -> None:
        print(f"{time.strftime('%H:%M:%S')} {msg}", file=sys.stderr, flush=True)

    # A few tries: `booth status` or setup holds the lock for a moment to see whether Booth is running.
    lock = single_instance(config.path().parent / "run.lock", tries=5)
    if lock is None:
        print(
            "booth run: Radio Booth is already running on this computer. It picks up changes to its settings "
            "by itself within a few seconds.",
            file=sys.stderr,
        )
        return ALREADY_RUNNING
    gone: set[tuple[str, str]] = set()  # (person, token) whose Radio Booth account forgot this computer
    # Reads the music folder in the background, as the app does: when Booth starts and when the folder
    # changes, so a first read of a big folder doesn't hold up check-ins (the show waits for it instead).
    if absent:
        settings = folders_there(settings, log)
    scanner = engine.Engine()
    if not args.once:
        scanner.scan_music()
        # Every few hours, ask GitHub what's out (a plain request, nothing about you or your music) and say in
        # the log when there's a newer version, with how to update it. It never installs anything.
        from radiobooth import update

        update.Updater(busy=lambda: False, restart=lambda: None, auto=lambda: False, log=log).start()

    try:
        while True:
            skip = {p["id"] for p in config.people(settings) if (p["id"], p["device_token"]) in gone}
            desks, people = engine.desks(
                settings,
                log,
                Link,
                skip=skip,
                music=args.library,
                on_scan=scanner._scanned,
                reading=scanner.reading,
            )
            log(f"Connected to {settings['server']} as {settings.get('name', 'this machine')!r}.")
            if people:
                log(f"Also making shows for {', '.join(p['name'] for p in people)}.")

            def unpaired(i: int, people: list[dict] = people) -> None:
                gone.add((people[i - 1]["id"], people[i - 1]["device_token"]))
                log(f"This computer was removed from {people[i - 1]['name']}'s Radio Booth.")

            sleep = None if args.once else engine.watched_sleep(settings, nap)
            lookup.stop_all()  # listening for collection checks from earlier desks ends: these take over
            try:
                run_desks(desks, once=args.once, unpaired=unpaired, sleep=sleep)
            except engine.SettingsChanged:
                log("Radio Booth's settings changed: connecting again with them.")
            except LinkError as e:
                if e.status != 401 or args.once:
                    raise
                # Removed from the account on the phone: wait for `booth pair` (a `docker exec`, say) rather
                # than stop, so a container isn't restarted over and over meanwhile.
                log(f"{e}. This computer was removed from your Radio Booth: pair it again with `booth pair`.")
                settings = repaired(settings)
            else:
                break
            before, settings = settings, folders_there(settings, log)
            if engine.music_changed(before, settings):  # another music folder: read it in the background
                scanner.scan_music(again=True)
        if args.once:
            wait_sending()  # a file for a phone that check-in started finishes before Booth exits
            from radiobooth import archive

            archive.relabel_wait()  # and shows archived by an earlier version are tagged for the shelf
            engine.telling_wait()  # and the people sharing it are told its new name
    except LinkError as e:
        removed = " This computer was removed from your Radio Booth: run `booth pair` again."
        hint = removed if e.status == 401 else ""
        print(f"booth run: {e}.{hint}", file=sys.stderr)
        return NEEDS_PAIRING if e.status == 401 else 1
    except KeyboardInterrupt:
        return 0
    return 0


def folders_there(settings: dict, log, wait=None) -> dict:
    """The saved settings once they're complete and the folders they name are there (a drive or share
    connected), checked as when `booth run` starts; meanwhile it says so once and looks again now and then
    (set up again, say). `settings`: the ones read last."""
    from radiobooth import engine

    wait = wait or time.sleep
    said = None
    while True:
        settings = load_or(settings)
        folders = engine.needs(settings)[2]
        absent = next((f for f in folders if f and not os.path.isdir(os.path.expanduser(f))), None)
        if engine.ready(settings) and not absent:
            return settings
        what = (
            f"{absent} isn't a folder here (is the drive or share connected?). Waiting for it."
            if absent
            else "Radio Booth isn't set up. Waiting for `booth setup`."
        )
        if what != said:
            log(what)
            said = what
        wait(engine.WATCH_S)


def load_or(settings: dict) -> dict:
    """The saved settings, or `settings` while the file can't be read (being written, or damaged)."""
    from radiobooth import config

    try:
        return config.load()
    except (OSError, ValueError):
        return settings


def repaired(settings: dict, wait=None) -> dict:
    """The saved settings once this computer has been paired again (a new device token)."""
    from radiobooth import engine

    wait = wait or time.sleep
    while True:
        wait(engine.WATCH_S)
        now = load_or(settings)
        if now.get("device_token") and now.get("device_token") != settings.get("device_token"):
            return now


def nap(seconds: float) -> bool:
    """A plain wait, for `engine.watched_sleep` (never cut short)."""
    time.sleep(seconds)
    return False


def single_instance(path: Path, tries: int = 1, pause: float = 0.2):
    """An open, locked file while this is the only `booth run` here, else None. The lock goes when the
    process does, however it ends. `tries`: how many times to try, `pause` seconds apart."""
    from radiobooth import config

    for i in range(tries):
        if (f := config.lock_file(path)) is not None or i == tries - 1:
            return f
        time.sleep(pause)
    return None


def setup(args: argparse.Namespace) -> int:
    from radiobooth import config
    from radiobooth.setup_flow import guided

    server = args.server or os.environ.get("BOOTH_SERVER") or config.load().get("server") or DEFAULT_SERVER
    if args.shows and not args.folder:
        print("booth setup: --shows goes with --folder.", file=sys.stderr)
        return 2
    source = "folder" if args.folder else args.source
    return guided(server, args.name, source=source, music=args.folder, shows=args.shows)


def app(args: argparse.Namespace) -> int:
    from radiobooth import update, web

    if update.started_by_old_update(sys.argv):
        # Running on the old version's unpacked files, which vanish once it exits: start again, afresh.
        update.relaunch()
        return 0

    return web.main(args.name, background=args.background, wait=args.wait)


def without_console(platform: str = sys.platform) -> None:
    """The Windows app has no console window, so nothing to print to: Booth's messages go to a log file next
    to its config instead (the page shows the latest of them)."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    from radiobooth import config

    log = config.path().parent / "booth.log"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.is_file() and log.stat().st_size > 2_000_000:
            os.replace(log, log.with_suffix(".log.1"))
        stream = open(log, "a", encoding="utf-8", errors="replace", buffering=1)  # noqa: SIM115
    except OSError:
        stream = open(os.devnull, "w")  # noqa: SIM115
    sys.stdout = sys.stdout or stream
    sys.stderr = sys.stderr or stream
    global NO_CONSOLE
    NO_CONSOLE = True


NO_CONSOLE = False  # set when Booth's messages go to booth.log


MAC_CERTIFICATES = "/etc/ssl/cert.pem"  # the certificate authorities macOS trusts, kept up to date by Apple


def use_system_certificates(platform: str = sys.platform) -> None:
    """Let Booth check HTTPS certificates on a Mac. The Python inside the app looks for trusted certificates
    where its own install on the build machine kept them, a file most Macs don't have, so every HTTPS
    connection, starting with plex.tv, failed with CERTIFICATE_VERIFY_FAILED. Use macOS's own list then."""
    import ssl

    if platform != "darwin" or os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return
    found = ssl.get_default_verify_paths()
    if not (found.cafile or found.capath) and Path(MAC_CERTIFICATES).is_file():
        os.environ["SSL_CERT_FILE"] = MAC_CERTIFICATES


def main(argv: list[str] | None = None) -> int:
    without_console()
    use_system_certificates()
    for stream in (sys.stdout, sys.stderr):  # Windows consoles can't print every title; never crash on one
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(errors="replace")
    if argv is None and getattr(sys, "frozen", False) and not sys.argv[1:]:
        # The app, double-clicked or opened from the Start menu, Finder, Launchpad or Spotlight.
        from radiobooth import macapp

        if macapp.opened_from_finder([]) and (handed_over := macapp.open_app(sys.executable)) is not None:
            return handed_over
        if (moved := windows_home()) is not None:
            return moved
        return dispatch(["app"])
    return dispatch(argv)


def windows_home(platform: str = sys.platform, popen=None) -> int | None:
    """The Windows app runs from a folder of its own (AppData), so the download can go and updates have one
    place to go to. Opened from anywhere else, it copies itself there and starts that copy. Returns None to
    carry on in this process."""
    if platform != "win32" or not getattr(sys, "frozen", False):
        return None
    import subprocess
    import webbrowser

    from radiobooth import autostart, config, web

    home = autostart.app_home(platform, Path.home())
    if autostart.same_file(sys.executable, home):
        return None
    lock = single_instance(config.path().parent / "run.lock", tries=3)  # `booth status` may be looking
    if lock is None:  # Booth's already running: just open its page
        return 0 if web.open_running(webbrowser.open) else None
    config.unlock_close(lock)  # unlocked first: Windows can keep a lock a while after the file closes
    try:
        target = autostart.keep_app([sys.executable], Path.home(), platform)[0]
    except OSError:
        return None
    from radiobooth import update

    (popen or subprocess.Popen)([target], close_fds=True, env=update.fresh_env())
    return 0


def license_files() -> list[Path]:
    """NOTICES.txt and LICENSE where the packaged app keeps them (inside the program), else the source
    checkout's LICENSE."""
    folder = Path(sys._MEIPASS) if hasattr(sys, "_MEIPASS") else Path(__file__).parents[2]
    return [f for f in (folder / "NOTICES.txt", folder / "LICENSE") if f.is_file()]


def license_text() -> str:
    files = license_files()
    # NOTICES.txt opens with Booth's own notice; without it (a source checkout), say it here.
    head = ""
    if not files or files[0].name != "NOTICES.txt":
        head = (
            f"Radio Booth {__version__}. {__copyright__}\n"
            "Radio Booth is free software under the GNU General Public License, version 3 or later, and "
            "comes\nwith ABSOLUTELY NO WARRANTY. You may redistribute it under those terms.\n\n"
        )
    body = "\n".join(f.read_text(encoding="utf-8") for f in files)
    return head + (body or f"The license: {LICENSE_URL}\n")


def license_(args, opener=None) -> int:
    text = license_text()
    if not NO_CONSOLE:
        print(text)
        return 0
    # The Windows app has no console to print to: open the text in the computer's text viewer instead.
    from radiobooth import config

    path = config.path().parent / "Radio Booth license.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    (opener or getattr(os, "startfile", None) or (lambda p: None))(str(path))
    return 0


def render(args: argparse.Namespace) -> int:
    import time

    from radiobooth import render as renderer

    playlist = Path(args.playlist).expanduser()
    if not playlist.is_file():
        print(f"There's no playlist at {playlist}.", file=sys.stderr)
        return 1
    try:
        items, show = renderer.from_playlist(playlist)
    except OSError as e:
        print(f"Couldn't read {playlist} ({e.strerror or e}).", file=sys.stderr)
        return 1
    from radiobooth.targets import playlist as playlist_target

    if args.output:
        out = Path(args.output).expanduser()
    else:  # named the way Booth's page names it, never over another show's file
        try:
            out = playlist_target.one_file_path(
                playlist.parent / playlist_target.COPIES, show["title"], show["show_id"]
            )
        except playlist_target.PlaylistError as e:
            print(e, file=sys.stderr)
            return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()

    def progress(done: int, total: int) -> None:
        print(f"\r{'Measuring' if done < total // 2 else 'Mixing'} {done}/{total}", end="", flush=True)

    try:
        made = renderer.render(items, out, progress=progress, **show)
        renderer.write_cue(
            made.path,
            title=show["title"],
            artist=show["artist"],
            show_id=show["show_id"],
            chapters=made.chapters,
        )
    except renderer.RenderError as e:
        print(f"\n{e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"\nCouldn't write {out} ({e.strerror or e}).", file=sys.stderr)
        return 1
    print(
        f"\nWrote {made.path} ({made.seconds / 60:.1f} min, {made.items} items) in"
        f" {time.monotonic() - started:.0f} s."
    )
    for path in made.skipped:
        print(f"Left out (couldn't be read): {path}")
    return 0


def dispatch(argv: list[str] | None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "index":
        return index(args)
    if args.command in ("pair", "setup") and not args.name:  # (the app looks each time it pairs)
        from radiobooth import config

        args.name = config.saved_name()  # pairing again under it keeps its unfinished shows
    from radiobooth import commands as more

    commands = {
        "people": more.people,
        "rename": more.rename,
        "shows": more.shows,
        "status": more.status,
        "app": app,
        "deliver": deliver,
        "license": license_,
        "pair": pair,
        "render": render,
        "run": run,
        "scan": scan,
        "setup": setup,
    }
    return commands[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())

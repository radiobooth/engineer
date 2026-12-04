<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/logo-horizontal-on-dark.svg">
  <img alt="Radio Booth" src="images/logo-horizontal-on-light.svg" width="280">
</picture>

# Other ways to set up Radio Booth

[Getting started](getting-started.md) covers the usual setups: Radio Booth runs on a Windows PC or Mac, either the
one with your music or another one on your home network that reaches it (a NAS, a media PC). This page covers
the rest:

- [Linux](#linux)
- [Docker, for example on a NAS](#docker-for-example-on-a-nas)
- [Radio Booth as a command on a Mac](#booth-as-a-command-on-a-mac)
- [Without a browser: everything the page does, as commands](#without-a-browser)
- [What isn't supported yet](#what-isnt-supported-yet)

<a id="plex-runs-on-a-different-computer"></a><a id="what-you-set-up-on-the-plex-side-once"></a>

Plex or your music on a different computer from Radio Booth? That's in Getting started now:
[Music on another computer](getting-started.md#music-on-another-computer).

## Linux

There's no double-click app for Linux yet; Radio Booth installs as a command. You need
[uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```sh
uv tool install radiobooth
booth setup
```

`booth setup` is the same guided setup as the apps: it asks whether your music is in Plex or in a folder
of music files (for Plex it prints a sign-in link to open in any browser), asks a few questions, and pairs
with your Radio Booth account. To update Radio Booth later, run
`uv tool upgrade radiobooth`, then restart it (`systemctl --user restart radiobooth` if it starts
automatically).

If you say yes to starting automatically, Radio Booth installs a systemd user service called `radiobooth`.
Check it with `systemctl --user status radiobooth` and read its log with `journalctl --user -u radiobooth`.
A user service only runs while you're signed in. On a headless machine, let it run without a sign-in:

```sh
sudo loginctl enable-linger "$USER"
```

**Plex on the same Linux machine.** Setup makes the `Radio Booth` library in Plex for you. Plex installed
from its Linux package runs as its own `plex` user, which often can't look inside your home folder, so setup
checks that Plex can read the folder it picks: `~/Radio Booth` if it can, otherwise a `Radio Booth` folder
next to one of your Plex library folders (for example `/srv/Radio Booth` next to `/srv/music`). If neither
works (you can't write next to your music), setup says so; then make the library yourself, in a folder Plex
can read and you can write to, as in [the Plex side](getting-started.md#with-plex), and run
setup again.

**Plex on another machine.** Mount the shared folder first, permanently (an `/etc/fstab` entry for SMB or
NFS, not a desktop file-manager mount, which goes away when you sign out). Then follow
[Music on another computer](getting-started.md#with-plex) and give setup the mounted path.

## Docker, for example on a NAS

Running Radio Booth in a container on the NAS that runs Plex keeps it on all the time, with no other computer
involved. The image is `ghcr.io/radiobooth/engineer`, for Intel and ARM machines alike.

1. **Make the `Radio Booth` library in Plex first**, as in
   [the Plex side](getting-started.md#with-plex). Note the folder path Plex shows, for
   example `/volume1/audio/Radio Booth`. (If Plex itself runs in a container, use the path on the NAS, not
   the one inside Plex's container.)
2. **Run setup once**, giving the container that folder as `/breaks`:

   ```sh
   docker run -it --rm \
     -v booth-config:/config \
     -v "/volume1/audio/Radio Booth:/breaks" \
     ghcr.io/radiobooth/engineer setup
   ```

   Choose Plex, and open the Plex sign-in link it prints in a browser on any device. When it asks where the
   folder is from this computer, type `/breaks`. Setup ends by running Radio Booth in the window: press
   Ctrl+C to stop it.
3. **Start it for good:**

   ```sh
   docker run -d --name booth --restart unless-stopped \
     -e TZ=America/Chicago \
     -v booth-config:/config \
     -v "/volume1/audio/Radio Booth:/breaks" \
     ghcr.io/radiobooth/engineer
   ```

   Put your own time zone in `TZ`, so the days Radio Booth notes (when songs joined your library) are yours.

To update Radio Booth later, get the new image and start the container again from it:

```sh
docker pull ghcr.io/radiobooth/engineer
docker rm -f booth
```

then run the step 3 command again. Your settings and pairing stay in the `booth-config` volume.

Docker's normal network and host networking both work. Either way, Radio Booth in a container treats Plex as
being on another computer, since the two don't see the same folders, which is why it asks for `/breaks`.

Settings and the pairing live in the `booth-config` volume. You can also set everything by environment
instead of running setup (`PLEX_URL`, `PLEX_TOKEN`, `BOOTH_BREAKS_LIBRARY`, `BOOTH_BREAKS_DIR`, see the
[README](../README.md#settings-by-hand)), but you still need `booth pair` once, with `-it`, for the pairing code.

**Music in a folder instead of Plex?** Give the container your music folder and a folder for your shows,
and name them to setup. Shows arrive there as playlists that name your songs relative to the playlist, so keep
the shows folder next to your music folder (not inside it) on the NAS, as `/music` and `/shows` are in the
container, and the playlists play outside the container too:

```sh
docker run -it --rm -v booth-config:/config \
  -v /volume1/music:/music:ro -v "/volume1/Radio Booth shows:/shows" \
  ghcr.io/radiobooth/engineer setup --folder /music --shows /shows
```

Then start it for good as in step 3, with those two `-v` options instead of the `/breaks` one.

**Everything else runs in the container that's already going**, with `docker exec`: for example
`docker exec booth booth status`, or `docker exec -it booth booth people add` (`-it` when it asks you
something). See [Without a browser](#without-a-browser).

<a id="an-intel-mac"></a>

## Radio Booth as a command on a Mac

The Radio Booth app works on Apple silicon and Intel Macs alike (from version 0.1.3). If you'd rather have
Radio Booth as a command, for example on a Mac you reach over SSH, install it with
[uv](https://docs.astral.sh/uv/getting-started/installation/), in Terminal:

```sh
uv tool install radiobooth
booth setup
```

Setup is the same as the app's, and saying yes to starting automatically works the same way. To update it
later, run `uv tool upgrade radiobooth`.

<a id="without-a-browser"></a>

## Without a browser: everything the page does, as commands

On a computer without a browser (a NAS, a server, a container, a machine you reach over SSH), the `booth`
command does everything Radio Booth's page does. Changes take effect in the Radio Booth already running there
within a few seconds; there's nothing to restart.

| On the page | In a terminal |
| --- | --- |
| Setup: Plex, or **It's in a folder** | `booth setup` (or `booth setup --folder ~/Music --shows ~/Shows`) |
| Pairing with your account | `booth pair` |
| How Radio Booth is doing, and your phone page | `booth status` (`--qr` draws the phone page as a QR code) |
| What Radio Booth found in your music's tags | `booth scan` |
| **Your shows** | `booth shows` lists the latest, numbered |
| **Copy to a folder**, **Make one file**, **Remove** | `booth shows copy 1`, `booth shows file 1`, `booth shows remove 1` |
| **Archive**, **Keep** | `booth shows archive 1`, `booth shows keep 1` (`--off` to stop keeping it) |
| **Archive old shows** | `booth shows archive-after 60` (days, or `never`) |
| **Add another person** | `booth people add` (asks for the code from their phone) |
| Their shows | `booth shows --for Sam` |
| Their Plex user | `booth people plex Sam` lists your Plex users; `booth people plex Sam 2` picks one |
| Removing them | `booth people remove Sam` |

Updates and starting at sign-in are for the Windows and Mac apps: as a command, update with
`uv tool upgrade radiobooth` (or a new Docker image), and start it with your system (systemd, Docker).
`booth --help` lists every command, and `booth <command> --help` explains each one.

## What isn't supported yet

- **Plex servers we can't write a folder for.** Radio Booth delivers breaks as files Plex scans, so it needs a
  folder that Plex watches and that Radio Booth can write to. Shared Plex servers you don't own won't work, and
  neither will hosted Plex services that don't give you a folder.
- **A shared folder over the internet.** Radio Booth and the Plex computer need to be on the same home network,
  unless Radio Booth runs on the Plex computer itself.
- **Making the `Radio Booth` library from another computer.** Setup only makes it automatically when Plex
  runs on the same computer. Otherwise you make it in Plex, as above.
- **Music servers other than Plex.** Not yet.
- **A double-click app for Linux.** Install the `booth` command with uv instead, as above.

Stuck? Ask in the [Radio Booth Discord](https://discord.gg/aN2bNKB74y), or get in touch with the person who
invited you, and say which of these setups you're trying.

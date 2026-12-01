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
- [A Synology NAS](#a-synology-nas)
- [Radio Booth as a command on a Mac](#booth-as-a-command-on-a-mac)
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

`booth setup` is the same guided setup as the apps: it prints a Plex sign-in link to open in any browser,
asks a few questions, and pairs with your Radio Booth account. To update Radio Booth later, run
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

   Open the Plex sign-in link it prints in a browser on any device. When it asks where the folder is from
   this computer, type `/breaks`. Say **no** to starting automatically; Docker does that instead. Setup ends
   by running Radio Booth in the window: press Ctrl+C to stop it.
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

## A Synology NAS

On a Synology NAS that runs Plex (the Plex Media Server package), Radio Booth runs in Container Manager. It
needs no ports and has no page of its own there: you set it up once over SSH, then Container Manager keeps it
running.

1. **Make the `Radio Booth` library in Plex**, as in [the Plex side](getting-started.md#with-plex): for
   example a `Radio Booth` folder in your `audio` shared folder, added to Plex as a Music library named
   `Radio Booth`, with read permission for the user `PlexMediaServer`.
2. **Make a folder for Radio Booth's settings**: in File Station, a `radiobooth` folder inside the `docker`
   shared folder (Container Manager creates that shared folder when it's installed).
3. **Turn on SSH** (**Control Panel > Terminal & SNMP > Enable SSH service**), sign in from a computer
   (`ssh you@your-nas`) and run setup once:

   ```sh
   sudo docker run -it --rm \
     -v /volume1/docker/radiobooth:/config \
     -v "/volume1/audio/Radio Booth:/breaks" \
     ghcr.io/radiobooth/engineer setup
   ```

   Open the Plex sign-in link it prints, in a browser on any device. When it asks where the folder is from
   this computer, type `/breaks`. For the pairing code, tap **Get a pairing code** on your phone's Radio
   Booth page. Say **no** to starting automatically. When it says it's on air, press Ctrl+C. You can turn
   SSH off again afterwards.
4. **Keep it running with Container Manager**: open **Project > Create**, name it `radiobooth`, choose
   `/docker/radiobooth` as its path, pick **Create docker-compose.yml** and paste:

   ```yaml
   services:
     booth:
       image: ghcr.io/radiobooth/engineer:latest
       container_name: radiobooth
       restart: unless-stopped
       environment:
         TZ: America/Chicago
       volumes:
         - /volume1/docker/radiobooth:/config
         - /volume1/audio/Radio Booth:/breaks
   ```

   Put your own time zone in `TZ`, and your own volume and folder names if they differ (File Station's
   folder **Properties** shows the full path). Click **Next** and **Done**: the project starts.

What Radio Booth is doing shows under **Container > radiobooth > Log**. To update, open the project, click
**Action > Build** (it pulls the newest image) or stop it, pull `ghcr.io/radiobooth/engineer:latest` under
**Image**, and start it again. Your settings and pairing stay in `docker/radiobooth`.

If your music is a plain folder on the NAS instead of Plex, skip step 1 and the `/breaks` mount. Mount the
shared folder your music is in, for example `/volume1/music:/music`, and set `BOOTH_SOURCE: folder`,
`BOOTH_MUSIC_FOLDER: /music` and `BOOTH_SHOWS_FOLDER: "/music/Radio Booth shows"` under `environment`. Pair
once over SSH with the same mount and settings (`-e BOOTH_SOURCE=folder ...`), running `pair` instead of
`setup`. Keep the shows folder inside the same mount as your music: playlists name songs relative to
themselves, so they play from any computer that opens the shared folder.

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

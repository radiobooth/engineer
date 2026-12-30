<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/logo-horizontal-on-dark.svg">
  <img alt="Radio Booth" src="images/logo-horizontal-on-light.svg" width="300">
</picture>

# Other ways to set up Radio Booth

[Getting started](getting-started.md) covers the usual setups: Radio Booth runs on a Windows PC, Mac or Linux
computer, either the one with your music or another one on your home network that reaches it (a NAS, a media PC). This page covers
the rest:

- [More about Linux](#linux): running without a sign-in, the log, Plex on the same machine
- [Docker, for example on a NAS](#docker-for-example-on-a-nas), including
  [Synology](#on-a-synology-nas-with-container-manager) and
  [moving from another computer](#moving-radio-booth-from-another-computer)
- [Radio Booth as a command on a Mac](#booth-as-a-command-on-a-mac)
- [Without a browser: everything the page does, as commands](#without-a-browser)
- [What isn't supported yet](#what-isnt-supported-yet)

<a id="plex-runs-on-a-different-computer"></a><a id="what-you-set-up-on-the-plex-side-once"></a>

Plex or your music on a different computer from Radio Booth? That's in Getting started now:
[Music on another computer](getting-started.md#music-on-another-computer).

<a id="linux"></a>

## More about Linux

Installing and setting up Radio Booth on Linux is in
[Getting started](getting-started.md#2-get-radio-booth-on-the-computer-with-your-music), with Windows and Mac.
This is the rest.

On Linux, Radio Booth doesn't update itself (only the Windows and Mac apps do). Its log and
`booth status` say when a new version is out. To update it, run `uv tool upgrade radiobooth`, then restart it
(`systemctl --user restart radiobooth` if it starts automatically).

Radio Booth runs in the background as a systemd user service called `radiobooth`, which setup installs. Its page
is on that computer only: open Radio Booth from your applications menu, or run `booth app`.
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
can read and you can write to, as in [the Plex side](setup/plex.md#plex-on-a-nas-or-another-computer), and run
setup again.

**Plex in Docker on the same Linux machine.** Plex in a container only sees the folders you gave it, so make its
`Radio Booth` library yourself. Make a folder on the computer that you can write to
(say `sudo install -d -o "$USER" /srv/radiobooth`), give it to Plex's container
at that same path (`-v /srv/radiobooth:/srv/radiobooth`), and add it in Plex as a **Music** library named exactly
`Radio Booth`. Then set up Radio Booth.

**Plex on another machine.** [Mount the shared folder](getting-started.md#mount-a-shared-folder-on-linux) first,
permanently (SMB as described there, or NFS). Then follow
[Plex on another computer](setup/plex.md#plex-on-a-nas-or-another-computer) and give setup the mounted path.

## Docker, for example on a NAS

Running Radio Booth in a container on the NAS that runs Plex keeps it on all the time, with no other computer
involved. The image is `ghcr.io/radiobooth/engineer`, for Intel and ARM machines alike.

1. **Make the `Radio Booth` library in Plex first**, as in
   [the Plex side](setup/plex.md#plex-on-a-nas-or-another-computer). Note the folder path Plex shows, for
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

Radio Booth in a container doesn't update itself (only the Windows and Mac apps do). When a new version is
out, its log says so (`docker logs booth`), and so does `docker exec booth booth status`. To update it, get
the new image and start the container again from it:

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

**Music in Navidrome instead of Plex?** Give the container the folder of your `Radio Booth` library in
Navidrome (see [With Navidrome](setup/navidrome.md#set-up-the-breaks-folder-once)) as `/breaks`,
and choose Navidrome in setup:

```sh
docker run -it --rm -v booth-config:/config -v "/volume1/audio/radiobooth:/breaks" \
  ghcr.io/radiobooth/engineer setup --navidrome
```

Give Navidrome's address as the container reaches it (with host networking, `http://127.0.0.1:4533` when
Navidrome runs on the same NAS), and `/breaks` as the breaks folder. Then start it for good as in step 3.

**Everything else runs in the container that's already going**, with `docker exec`: for example
`docker exec booth booth status`, or `docker exec -it booth booth people add` (`-it` when it asks you
something). See [Without a browser](#without-a-browser).

### On a Synology NAS, with Container Manager

No terminal needed: Synology's **Container Manager** (Package Center) runs Radio Booth from a short settings
file. It's for Synology models that offer Container Manager, Intel or ARM (the DS920+, for example).

1. Install **Container Manager** from Package Center. It makes a shared folder named `docker`. In File
   Station, make `docker/radiobooth`, and a `config` folder inside it.
2. Make the `Radio Booth` library in Plex first, as in step 1 above, and note its folder (in the example
   below, `/volume1/audio/radiobooth`).
3. In Container Manager, open **Project**, then **Create**. Name it `radiobooth`, set its path to
   `docker/radiobooth`, choose **Create docker-compose.yml**, and paste this, with your own folder and time
   zone:

   ```yaml
   services:
     booth:
       image: ghcr.io/radiobooth/engineer:latest
       container_name: booth
       network_mode: host
       restart: unless-stopped
       environment:
         TZ: America/Chicago
         PLEX_URL: http://127.0.0.1:32400
         BOOTH_BREAKS_DIR: /breaks
       volumes:
         - ./config:/config
         - /volume1/audio/radiobooth:/breaks
   ```

   `PLEX_URL` reaches Plex on the NAS itself (host networking shares the NAS's network, so `127.0.0.1` is
   the NAS). Names like `nas.local` usually don't work from inside a container, so use `127.0.0.1` or the
   NAS's address. Leave web portal settings off and finish with **Start the project once it is created**.
4. **Setting up for the first time** (skip this if you're moving from another computer, below): select the
   `booth` container, open **Terminal**, click **Create** and choose `bash`, then run `booth setup` and
   answer as in step 2 above (the breaks folder is `/breaks`). Every other command works there too.

The container's **Log** tab shows what Radio Booth is doing.

#### Updating in Container Manager

Radio Booth in Docker doesn't update itself (only the Windows and Mac apps do). When a new version is out,
the container's **Log** tab says so (as does `booth status` in its terminal), and Container Manager doesn't
always mark the image. To update:

1. **Project** > `radiobooth` > **Action** > **Stop**.
2. **Container**: select `booth` and **Delete** it (Build makes it again).
3. **Image**: select `ghcr.io/radiobooth/engineer` and **Delete** it, so Build fetches the new one.
4. **Project** > `radiobooth` > **Build**. Container Manager pulls the new image and starts the container.

Your settings stay in `docker/radiobooth/config`. Check the version with `booth --version` in the container's
terminal. If you reach the NAS over SSH, two commands do the same:
`sudo docker compose -f /volume1/docker/radiobooth/docker-compose.yml pull`, then the same with `up -d`.

### Moving Radio Booth from another computer

Everything Radio Booth keeps is in one folder: `config.json` (your pairing, your Plex sign-in, the people
sharing it), each person's show history (`history.json`, `history-….json`) and `library-seen.json` (when songs
turned up in your library), and with Plex `work-tags.json` (classical work tags read from your files). Copy that folder and Radio Booth carries on on the new computer as the same
computer: no pairing again, nobody to add again, and the DJ remembers what was in your shows.

1. Turn Radio Booth off on the old computer while no show is being made: on Windows or a Mac, click
   **Turn off** on its page (under Settings, or at the bottom of Setup if it isn't set up).
2. Copy everything in its folder into the new one's config folder (`docker/radiobooth/config` above). The old
   folder is `%USERPROFILE%\.config\radiobooth` on Windows and `~/.config/radiobooth` on a Mac or Linux.
3. Rename the old folder (to `radiobooth-old`, say), so the old computer can never answer for you at the
   same time, and turn off starting at sign-in there (on Windows, delete the Radio Booth shortcut in
   `shell:startup`). Renaming it back undoes the move.
4. Start Radio Booth on the new computer and make a short show to check it.
5. Your phone still lists it under the old computer's name. To call it something else, tap **Rename** next to
   it on your phone, or run `docker exec booth booth rename "NAS"` (in quotes if it has spaces).

Settings that only made sense on the old computer, such as where it found the breaks folder or Plex, are
overridden by the environment settings above.

<a id="an-intel-mac"></a><a id="booth-as-a-command-on-a-mac"></a>

## Radio Booth as a command on a Mac

The Radio Booth app works on Apple silicon and Intel Macs alike (from version 0.1.3). If you'd rather have
Radio Booth as a command, for example on a Mac you reach over SSH, install it with
[uv](https://docs.astral.sh/uv/getting-started/installation/), in Terminal:

```sh
uv tool install radiobooth
booth setup
```

Setup is the same as the app's, and saying yes to starting automatically works the same way. It doesn't
update itself like the app: `booth status` says when a new version is out. To update it, run
`uv tool upgrade radiobooth`, then start it again.

### Two setups on one Mac

Radio Booth reads one setup at a time. If your music is in Apple Music and also in a folder (or Plex), you can
run a second Radio Booth beside the app, as a command with a config file of its own, paired as a computer of
its own:

```sh
export BOOTH_CONFIG=~/.config/radiobooth-folder/config.json
booth setup --folder ~/Music/Files --shows "$HOME/Radio Booth shows" --name "Mac folder"
booth run
```

Say no when setup offers to start it automatically (that's the app's), and leave `booth run` going in a
Terminal window. On your phone, pick which library a show comes from: each one goes to the computer that has
it.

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
| **Show all** | `booth shows --all` |
| **Copy to a folder**, **Make one file**, **Remove** | `booth shows copy 1`, `booth shows file 1`, `booth shows remove 1` |
| **Archive** | `booth shows archive 1` |
| **Add another person** | `booth people add` (asks for the code from their phone) |
| Their shows | `booth shows --for Sam` |
| Their Plex user | `booth people plex Sam` lists your Plex users; `booth people plex Sam 2` picks one |
| Removing them | `booth people remove Sam` |
| **This computer's name**, **Rename** | `booth rename "Den PC"` |

Updating itself is for the Windows and Mac apps. As a command, Radio Booth's log
and `booth status` say when a new version is out: update with `uv tool upgrade radiobooth` (or a new Docker
image, see [Updating Radio Booth](getting-started.md#updating-radio-booth)), and start it with your system
(systemd, Docker).
`booth --help` lists every command, and `booth <command> --help` explains each one.

## What isn't supported yet

- **Plex servers we can't write a folder for.** Radio Booth delivers breaks as files Plex scans, so it needs a
  folder that Plex watches and that Radio Booth can write to. Shared Plex servers you don't own won't work, and
  neither will hosted Plex services that don't give you a folder.
- **A shared folder over the internet.** Radio Booth and the Plex computer need to be on the same home network,
  unless Radio Booth runs on the Plex computer itself.
- **Making the `Radio Booth` library from another computer.** Setup only makes it automatically when Plex
  runs on the same computer. Otherwise you make it in Plex, as above.
- **Music servers other than Plex and Subsonic ones.** Jellyfin and Emby don't speak the Subsonic API by
  themselves, so they don't work yet.
- **Apple Music on Windows.** The Apple Music app for Windows has no way for other apps to read its
  library. Use a [music folder](setup/folder.md) with your Apple Music media folder instead.
- **A double-click app for Linux.** Install the `booth` command with uv instead, as above.

Stuck? Ask in the [Radio Booth Discord](https://discord.gg/aN2bNKB74y), or get in touch with the person who
invited you, and say which of these setups you're trying.

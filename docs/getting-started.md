<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/logo-horizontal-on-dark.svg">
  <img alt="Radio Booth" src="images/logo-horizontal-on-light.svg" width="300">
</picture>

# Getting started with Radio Booth

Radio Booth makes radio shows from your own music, with a DJ talking between songs. You ask for a show on
your phone ("Sunday morning coffee, an hour"), and a few minutes later it's a playlist where you already
listen to your music. If you use Claude, ChatGPT or Gemini, you can also ask it for shows in a chat: see
[Make shows with your own AI assistant](#make-shows-with-your-own-ai-assistant).

This takes about 10 minutes, once. Most of it is the same whatever you play your music with; where your
music lives decides one step, and each setup has a page of its own for that.

## Pick your setup

| Your music is in | Shows arrive as | Radio Booth runs on | Read |
| --- | --- | --- | --- |
| **Plex** | A playlist in Plex and Plexamp, at home or away | Any Windows PC, Mac or Linux computer at home (or Docker) | [Plex](setup/plex.md) |
| **Navidrome** (or another Subsonic server) | A playlist in Navidrome and Subsonic apps | Any Windows PC, Mac or Linux computer at home (or Docker) | [Navidrome](setup/navidrome.md) |
| **Apple Music** (the Music app on a Mac) | A playlist in Music, synced to your iPhone with iCloud Music Library | The Mac with your Music library | [Apple Music](setup/apple-music.md) |
| **A folder** of music files | A playlist file in a shows folder, for your music player | Any Windows PC, Mac or Linux computer at home (or Docker) | [A folder](setup/folder.md) |

Everything below is the same for all four. Navidrome needs a folder for the DJ's breaks before step 4, so
read [its page](setup/navidrome.md) first; the others only come in at step 4.

Do you listen with **Music Assistant**? Set up Navidrome or a folder, then see
[Playing shows in Music Assistant](setup/music-assistant.md).

## What you need

- **Your music**, in one of the setups above. Apart from Apple Music, it can be on any computer in your home:
  a NAS, a media PC, an old computer in a closet, or the one in front of you.
- **A Windows PC, a Mac or a Linux computer to run Radio Booth.** Either the computer your music is on, or any other one at home
  that can reach it over your home network. It needs to be on and awake when you ask for a show, and doesn't
  need to stay on otherwise.
- **Your phone**, with the sign-in link you were sent.

### Where should Radio Booth run?

- **On the computer with your music** (it runs Plex or Navidrome, has your Music library, or your music
  folder is on its own drive): everything is found for you. Follow the steps below as they are.
- **On another computer on your home network**, when your music lives on a NAS or another machine: this
  works just as well. You connect that computer to the shared folder once, and paste its path into Radio
  Booth. Read [Music on another computer](#music-on-another-computer) first, then follow the steps below.

If your NAS can run apps itself (Docker), Radio Booth can run there too: see
[Docker, for example on a NAS](other-setups.md#docker-for-example-on-a-nas).

## 1. Sign in on your phone

Open the sign-in link you were sent, on your phone. You'll see your Radio Booth page. Keep it handy: add it to
your home screen or bookmark it. The link is yours alone; please don't share it.

<a id="2-download-radio-booth-on-the-computer-with-your-music"></a>

## 2. Get Radio Booth on the computer with your music

**Windows and Mac:** go to the [latest release](https://github.com/radiobooth/engineer/releases/latest) and
download:

- **Windows:** `RadioBooth-Windows.exe`. Your browser may warn that the file "isn't commonly downloaded",
  because Radio Booth is new. It's safe to keep: in **Chrome**, click **Keep** (or **Download suspicious file**);
  in **Edge**, click the **...** next to the download, then **Keep**, **Show more** and **Keep anyway**.
- **Mac:** `RadioBooth-macOS.zip`. Safari unzips it for you; with another browser, double-click it in
  Downloads. You get the **Radio Booth** app. It works on any Mac from macOS 11 (Big Sur) on, Apple silicon
  or Intel.

**Linux:** Radio Booth installs from the terminal, with a small free tool called
[uv](https://docs.astral.sh/uv/getting-started/installation/). Any recent 64-bit Linux works, Intel/AMD or ARM
(Raspberry Pi 4 or 5 included): Ubuntu, Debian, Mint, Fedora, Arch and the like.

1. Get uv, unless you have it already. Open a terminal and run:

   ```sh
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

   No curl? Use `wget -qO- https://astral.sh/uv/install.sh | sh`.
2. Close the terminal, open a new one (so it finds uv), and install Radio Booth:

   ```sh
   uv tool install radiobooth
   ```

## 3. Open it

**Windows:** double-click `RadioBooth-Windows.exe`. Windows may show a blue box saying "Windows protected
your PC", because Radio Booth is new and not yet known to Microsoft. Click **More info**, then **Run anyway**.

**Mac:** double-click **Radio Booth** in Downloads. The first time, your Mac says it can't check Radio
Booth for malicious software, because Radio Booth is new and not yet registered with Apple. Click **Done**, then
open **System Settings > Privacy & Security**, scroll down, click **Open Anyway** next to "Radio Booth" and
confirm with your password. (On macOS 11 or 12 it's **System Preferences > Security & Privacy**.) Radio Booth then
moves itself into your Applications folder, so you can delete the download, and opens.

**Linux:** run `booth setup` in the terminal. (If it says `booth: command not found`, run
`uv tool update-shell` and open a new terminal.) It asks everything right there, so go to
[step 4 on Linux](#step-4-on-linux).

On Windows and Mac, your browser opens **Radio Booth's page** (this one is on the computer; the Radio Booth page on your phone is the other
one). That's Radio Booth. There's no other window: Radio Booth runs in the background.

## 4. Follow the two steps on Radio Booth's page

**Your music.** Click the button for your setup. Each setup's page has the details, and what to do when your
music is on another computer:

- **It's in Plex**: sign in to Plex in the tab that opens and allow Radio Booth (it never sees your
  password), then pick your music library. Radio Booth adds a small **Radio Booth** library to Plex for the
  DJ's breaks, so they never mix into your music. [More](setup/plex.md)
- **It's in Navidrome**: type its address, a user name and password, pick your music library, and say where
  the breaks folder is. [More](setup/navidrome.md)
- **It's in Apple Music** (only on a Mac): nothing to sign in to. macOS asks once whether Radio Booth may
  control Music: click **OK**. Bought songs from the iTunes Store? Authorize this Mac for your Apple Account
  first. [More](setup/apple-music.md)
- **It's in a folder**: type or paste your music folder and a folder for your shows (Radio Booth suggests
  both), click **Use these folders**, and Radio Booth reads your music's tags, with a progress bar. A big
  collection takes a while the first time; you can do the next step meanwhile. [More](setup/folder.md)

**Your Radio Booth account.** On your phone's Radio Booth page, tap **Get a pairing code**. Type the code into Radio Booth's
page on the computer and click **Connect**. The code works once and lasts 10 minutes.

When both are done, the light at the top of Radio Booth's page turns pink and says **On air**. Radio Booth also sets
itself to start by itself, in the background, whenever you sign in to the computer. (You can turn that off
on Radio Booth's page under **Settings**.)

You can close the browser tab: Radio Booth keeps running. To see Radio Booth's page again, open **Radio Booth** from the
Start menu (Windows) or from Applications, Launchpad or Spotlight (Mac). On a Mac you may see a note that a
background item was added; that's Radio Booth, and it's listed under **System Settings > General > Login Items**.

### Step 4 on Linux

`booth setup` asks for the same things, in the terminal:

1. **Where's your music?** Type the number of your setup.
   - **Plex**: it prints a sign-in link. Open it in a browser on any device, sign in and allow Radio Booth, then
     pick your music library. With Plex on the same machine, it makes the `Radio Booth` library for the DJ's
     breaks too ([more about that](other-setups.md#linux)). [More](setup/plex.md)
   - **A folder**: type your music folder's full path, like `/home/you/Music`, and press Enter to take the shows
     folder it suggests. [More](setup/folder.md)
   - **Navidrome**: type its address, a user name and password, and the breaks folder's path.
     [More](setup/navidrome.md)
2. **Your Radio Booth account.** On your phone's Radio Booth page, tap **Get a pairing code** and type the code
   into the terminal.
3. **Start Radio Booth automatically?** Say yes. Radio Booth then runs in the background, starts whenever you sign
   in, and you can close the terminal.

`booth status` says how Radio Booth is doing at any time. Where the rest of this guide uses Radio Booth's page on
the computer, use the `booth` command: [each button as a command](other-setups.md#without-a-browser).

That's it.

## 5. Ask for a show

On your phone's Radio Booth page, describe the show, pick a length and a DJ, and tap **Make the show**. (Radio
Booth's page on the computer shows that page's QR code under **Make a show on your phone**: scan it with your
phone's camera to open it. **Open it here** opens it on the computer instead.) The phone page tells you how
it's going, and says where the show is when it arrives:

| Your setup | The phone says | Open |
| --- | --- | --- |
| Plex | **In Plex** | Plex or Plexamp, under **Playlists** |
| Navidrome | **In your music server** | Navidrome or your Subsonic app, under **Playlists** |
| Apple Music | **In Apple Music** | Music, under **Playlists** (on your iPhone too, with iCloud Music Library) |
| A folder | **In your shows folder** | The new playlist in your shows folder, in your music player |

Radio Booth's page on the computer lists your latest shows too, under **Your shows**, with buttons under each. (On
Linux, `booth shows` lists them with a number each, and `booth shows remove 1`, `copy 1`, `file 1` and `archive 1`
do the same for show 1.)

- **Remove** deletes the show's playlist and its DJ breaks. Your own songs are never touched.
- **Copy to a folder** copies the show's songs and breaks into a folder of their own, numbered in order, and
  opens that folder. Drag it onto your phone, a USB stick or your car's drive, and it plays in order even in
  a player that ignores playlists.
- **Make one file** mixes the show into a single MP3, crossfaded like the radio, with a chapter for each song
  and break. Some players, VLC among them, don't show MP3 chapters: open the `.cue` file next to the MP3
  instead and they list every song and break. A 2-hour show takes a few minutes to make.
- **Archive** keeps your playlists short without losing a show: it becomes one MP3, made like **Make one
  file**, and leaves your playlists. With Plex or Navidrome it stays in your Radio Booth library, with every
  other archived show under the artist **Radio Booth**, newest first; with a folder, it's in an `Archive`
  folder in your shows folder.

Shows in Apple Music are playlists only: they have **Remove**, but no copy, one file, archive or phone
download ([why](setup/apple-music.md#where-your-shows-arrive)). Each setup's page says where copies go.

If your account has a limit, your phone's Radio Booth page shows what's left above the form.

## 6. Tell us what you think

Once a show has arrived, your phone's Radio Booth page shows **How was it?** under it. Tap it to give the show 1 to 5
stars and, if you like, a note. Below that are the show's breaks (the bits where the DJ talks), numbered the
same as in your playlist. If the DJ got something wrong, said a name wrong, sounded off, or went on too long, tap
**Flag this break** and pick what happened. That's the most useful thing you can do for us: every rating and
flag is read.

For anything bigger, questions, or ideas, come say hi in the [Radio Booth Discord](https://discord.gg/aN2bNKB74y), where testers and
the people making Radio Booth talk.

## Make shows with your own AI assistant

If you use Claude, ChatGPT or Gemini, you can connect it to Radio Booth and make shows by chatting with it.
Your assistant already knows you and what you've talked about, so you can ask for something like "a two-hour
show for our drive up north tomorrow, with the songs my dad loved". It picks the songs from your library and
writes what the DJ says. Radio Booth then voices the DJ, in the voice you chose, and puts the show where your shows go, like any
other show. Radio Booth needs to be set up on your computer first (steps 1 to 4 above).

### Connect it

Add Radio Booth to your assistant as a custom connector, with this address (your phone's Radio Booth page shows it
too, under **Your assistant**):

```
https://my.radiobooth.fm/mcp
```

- **Claude** (on claude.ai or in the Claude app): open **Settings > Connectors**, click **Add custom
  connector**, name it `Radio Booth` and paste the address.
- **ChatGPT** or **Gemini**: add a custom connector (or app) in its settings with the same address. If it
  asks for a client ID or a client secret, leave them empty.

Your assistant then opens a Radio Booth page asking whether to allow it. Click **Allow**. That page uses your
Radio Booth sign-in: if it asks you to sign in, open your sign-in link in that same browser, then come back and
reload the page.

### Ask for a show

Just ask in a chat: "Make me a Radio Booth show for Sunday morning, an hour." Your assistant asks what it
needs (the length, the DJ and their voice), waits for Radio Booth on your computer to send your library, chooses
the songs and writes the breaks. That takes a few minutes of work on its side. Before it sends the show off,
ask to read the script: it can show you the whole show, song by song and break by break, and change what you
don't like. A few minutes after it sends it, the show arrives like any other, and it's listed on
your phone's Radio Booth page with your other shows, where you can rate it and flag breaks as usual.

- On a paid plan, shows your assistant makes count toward your shows for the month. It can make up to 10 a day.
- As with any show, the computer running Radio Booth needs to be on and awake.
- A show your assistant leaves unfinished for 3 hours is dropped. You can also cancel it on your phone's
  Radio Booth page, or ask your assistant to.
- If your assistant says a Radio Booth tool is missing or doesn't work after Radio Booth has been updated, have it
  fetch Radio Booth's tools again, then ask in a new chat. In Claude, open **Customize > Connectors**, open the
  menu next to Radio Booth, and choose **Refresh tool list**. In ChatGPT, open Radio Booth in the settings where
  you added it, and choose **Refresh**. In Gemini, or if you don't see a refresh, turn the connector off and on.

### Ask about your collection

Your assistant can look through your library without making a show. Ask things like "Do I already have this
record?" (with a photo of the cover), "What jazz from the 60s do I own?", "Pick me three albums I might have
forgotten about" or "Is my copy of this any good, or should I buy a better one?" (it can see whether your
files are lossless, and the bitrate when they aren't). The computer running Radio Booth does the searching,
so it needs to be on. The first answer can take up to a minute, then a second or two.

### What your assistant can see

While it makes a show, your assistant can see your library's song list (titles, artists, albums, years,
genres, plays and the like, the same details Radio Booth sends for any show), the shows you've made, and the DJs.
Those details go to the AI service you use, under your own account with it. Radio Booth keeps your library's
details, encrypted, only while that show is being put together (at most 3 hours), and deletes them as soon as
the show is sent off, cancelled or dropped. When you ask about your collection without making a show, your
assistant sees only what matches (a page of albums, artists or songs at a time, or counts by decade, genre and
artist), and Radio Booth never saves it. Your music files stay on your computer, as always.

To disconnect your assistant, tap **Disconnect** next to it on your phone's Radio Booth page, under **Your
assistant**. It can't reach your Radio Booth from then on; to use it again, connect it again.

## Music on another computer

Your music is on a NAS, a media PC or another computer, and Radio Booth runs on a Windows PC, Mac or Linux
computer in the same home. Radio Booth reaches your music over your home network; nothing is opened to the internet. What it
needs from that computer depends on your setup:

- **Plex**: Plex itself is reached over the network. Radio Booth only needs a folder for the DJ's breaks that
  Plex watches and this computer can write to: [Plex on a NAS or another computer](setup/plex.md#plex-on-a-nas-or-another-computer).
- **Navidrome**: the same, a folder for the breaks that Navidrome reads:
  [Set up the breaks folder](setup/navidrome.md#set-up-the-breaks-folder-once).
- **A folder**: the shared folder your music is in, and optionally your shows folder next to it:
  [Music on a NAS or another computer](setup/folder.md#music-on-a-nas-or-another-computer).
- **Apple Music**: Radio Booth runs on the Mac with your Music library, so there's nothing to connect.

<a id="with-plex"></a><a id="with-navidrome-or-another-subsonic-server"></a><a id="with-apple-music-on-a-mac"></a><a id="with-a-folder"></a>

For each of these, you connect the computer running Radio Booth to the shared folder once, copy its path and
paste it into Radio Booth, and keep it connected:

### Copying a shared folder's path

- **Windows:** in File Explorer, go to **Network**, then your NAS or other computer, then the folder. Hold
  **Shift**, right-click the folder and choose **Copy as path**. It looks like `"\\MyNAS\audio\Radio Booth"`.
  Use this kind of address rather than a drive letter like `Z:`, which may not be connected yet when Radio Booth
  starts.
- **Mac:** in Finder, choose **Go > Connect to Server**, type `smb://` and the NAS or computer's name (for
  example `smb://mynas.local`), and pick the shared folder. Then find the folder, hold **Option**, right-click
  it and choose **Copy "…" as Pathname**. It looks like `/Volumes/audio/Radio Booth`.
- **Linux:** [mount the shared folder](#mount-a-shared-folder-on-linux). Its path is where you mounted it, for
  example `/mnt/audio/Radio Booth`. A folder opened in your file manager won't do: that connection goes away when
  you sign out.

### Keep the shared folder connected

Radio Booth uses that folder for every show, so it must be connected whenever Radio Booth makes one. If it isn't, the show
says **Didn't work** on your phone; reconnect the folder and ask again.

- **Windows:** a `\\MyNAS\...` address reconnects by itself once your computer is signed in and on the
  network. If your NAS asks for a password, tick **Remember my credentials** the first time.
- **Mac:** shared folders don't reconnect by themselves after a restart. To make them, open
  **System Settings > General > Login Items**, click **+** under "Open at Login", and choose the shared
  folder (it's under **Locations** in the Finder sidebar while connected). If your Mac asks whether Radio
  Booth may access files on a network volume, click **Allow**.
- **Linux:** a folder in `/etc/fstab`, as below, reconnects by itself.

### Mount a shared folder on Linux

This is for a Windows-style (SMB) share, which nearly every NAS has. Put your NAS's address, shared folder, user
name and password in place of the ones here.

1. Install the SMB tools: `sudo apt install cifs-utils` on Ubuntu, Debian or Mint, `sudo dnf install cifs-utils`
   on Fedora, `sudo pacman -S cifs-utils` on Arch.
2. Make the folder it will appear in: `sudo mkdir -p /mnt/audio`
3. Save your NAS sign-in where only the system can read it. Run `sudo install -m 600 /dev/null /etc/nas-login`,
   then `sudo nano /etc/nas-login`, and type these two lines:

   ```
   username=you
   password=your-nas-password
   ```
4. Run `sudo nano /etc/fstab` and add this as one line at the end. (`id -u` says your user number, if it isn't
   1000. A space in the shared folder's name is typed `\040`.)

   ```
   //192.168.1.20/audio /mnt/audio cifs credentials=/etc/nas-login,uid=1000,gid=1000,_netdev,nofail,x-systemd.automount 0 0
   ```
5. Connect it: `sudo systemctl daemon-reload`, then `sudo mount /mnt/audio`. Your files are there now, and after
   every restart: check with `ls /mnt/audio`.

Both computers need to be at home, on the same network. A shared folder across the internet isn't supported.

## Sharing Radio Booth with someone in your home

Someone else with their own Radio Booth account can use your Radio Booth too, so they don't need Radio Booth on a computer
of their own. On Radio Booth's page, under **Settings**, click **Add another person**. On their phone, signed in to
their own account, they tap **Get a pairing code**; type that code into Radio Booth's page and click **Add**.

Their shows are made from the same music and arrive in the same place as yours, with their name at the start
of each playlist (for example "Jennifer: Rainy drive home"). They count against their own show time, and Radio
Booth keeps a separate history for them, so their shows don't skip tracks just because they were in yours.
They ask for shows on their own phone, signed in as themselves. On Radio Booth's page, **Whose shows** under
**Your shows** picks whose shows are listed there. To stop, click **Remove** next to their name.

With Plex, Radio Booth can also share their playlists to their own Plex account, and with Navidrome their
playlists are public, so they see them signed in as themselves: see your setup's page
([Plex](setup/plex.md#sharing-with-someone-at-home), [Navidrome](setup/navidrome.md#sharing-with-someone-at-home)).

If they also run Radio Booth on a computer of their own, shows they ask for on their phone may go to either
one, so it's simplest to keep just one.

## Listening away from home

If it's switched on for you (testers, for now), each show that reached your computer has **Get the file** on
the phone page. Radio Booth, on the computer at home, mixes the show into one MP3 and sends it to your phone, which
takes a minute or two (the computer has to be on). Then tap **Download**. On an iPhone the file goes to
**Files › Downloads**; on Android, to **Downloads**. Radio Booth deletes its copy an hour after you download
it, or after a day if you don't.

With Plex, Navidrome and Apple Music, their own apps play your shows away from home too, wherever they play
your music. Shows in Apple Music have no **Get the file**: with iCloud Music Library they're on your iPhone
already.

## What Radio Booth sends, and what it doesn't

When you ask for a show, Radio Booth sends the details of your music library: titles, artists,
albums, years, genres, ratings, which of your Radio Booth shows had each song, and when songs turned up in
your library since you started using Radio Booth. That's what the DJ uses to pick songs and talk about them.
Radio Booth uses it to make that one show and doesn't keep it afterwards. (When your own AI assistant makes the show, your assistant sees those details
too, and Radio Booth keeps them, encrypted, until the show is finished: see
[What your assistant can see](#what-your-assistant-can-see).) While the show is made, the AI services that write and voice it (Claude, by
Anthropic, and Google Cloud's text-to-speech) process the parts they need, under business terms that don't
let them train on it.

The only other time is when your own AI assistant asks about your collection: Radio Booth then sends just what
answers the question, and keeps it only in memory, for a few minutes.

Radio Booth does keep a short record of each show: what you asked for, its title, whether it arrived,
and what it cost to make.

Your music files never leave your computer, unless you ask to download a show on your phone: then that one
show, mixed into one MP3, goes up to Radio Booth for your phone to fetch, and Radio Booth deletes it an hour
after you download it (or after a day, if you don't). Radio Booth only ever connects out: to Plex or Navidrome, to Radio Booth, and to
GitHub to check for updates. Nothing on the internet, or on your home network, can connect in to your
computer through it. Radio Booth's page is shown only on the computer Radio Booth runs on.

The full details are in [`protocol/`](../protocol/).

## If something goes wrong

Open **Radio Booth** (Start menu, or Applications on a Mac) to see Radio Booth's page. The box at the top says what
Radio Booth is doing and, if something needs you, what to do.

- **The show stays at "Waiting for your computer".** Radio Booth isn't running, or the computer is asleep.
  Open **Radio Booth**; that starts it. Radio Booth's page should then say **On air**.
- **"Didn't work".** The reason is shown under the show. Try again; if it keeps happening, tell us in the
  [Discord](https://discord.gg/aN2bNKB74y) what it says, and what Radio Booth's page shows under **What Radio Booth has been doing**.
- **You want shows from another library, changed your setup, or moved your music.** On Radio Booth's page,
  click **Change** next to **Change Radio Booth's setup**, then the button for your setup (**Change Plex
  library**, **Change Navidrome settings**, **Check Apple Music again** or **Change folders**), or another
  setup's button to switch. You don't need a new pairing code for this: your phone stays connected.
- **Something particular to your setup**: see the end of its page ([Plex](setup/plex.md#if-something-goes-wrong),
  [Navidrome](setup/navidrome.md#if-something-goes-wrong), [Apple Music](setup/apple-music.md#if-something-goes-wrong),
  [a folder](setup/folder.md#if-something-goes-wrong)).
- **Radio Booth's page says "Radio Booth isn't running".** Open **Radio Booth** again.

## Updating Radio Booth

With the Windows or Mac app, you don't need to: Radio Booth updates itself. Every few hours it checks for a new
version, and installs it when no show is on its way. Radio Booth's page shows which version you have, under
**Settings**.

On Linux (or anywhere you installed the command with `uv tool install`) and in Docker, Radio Booth does **not**
update itself. It checks just the same, and says when a new version is out: in its log, on its page and in
`booth status`. Update it the way you installed it:

- **Linux, or the command:** `uv tool upgrade radiobooth`, then start Radio Booth again
  (`systemctl --user restart radiobooth` if it starts by itself on Linux).
- **Docker:** pull the new image and start the container again on it, for example
  `docker compose pull` then `docker compose up -d`. Your settings stay in the config folder or volume.
  On a Synology NAS, see [Updating in Container Manager](other-setups.md#updating-in-container-manager).

Anything else: ask in the [Radio Booth Discord](https://discord.gg/aN2bNKB74y), or get in touch with the person
who invited you.

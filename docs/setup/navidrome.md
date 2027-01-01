<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/logo-horizontal-on-dark.svg">
  <img alt="Radio Booth" src="../images/logo-horizontal-on-light.svg" width="300">
</picture>

# Radio Booth with Navidrome

Your music is in **Navidrome**, or another server that speaks the Subsonic API (gonic, Airsonic). Radio Booth
reads your library from it and makes each show a playlist there, so it plays in Navidrome's web player or any
Subsonic app (Substreamer, Symfonium, play:Sub, Feishin and the like), at home or away.

This page covers what's particular to Navidrome. Install Radio Booth, pair it with your phone and ask for shows
as in [Getting started](../getting-started.md); read this page before
[step 4](../getting-started.md#4-follow-the-two-steps-on-radio-booths-page), because Navidrome needs a folder
for the DJ's breaks first.

Other setups: [Plex](plex.md) · [Apple Music](apple-music.md) · [A folder](folder.md)

Listening with Music Assistant? See [Playing shows in Music Assistant](music-assistant.md).

## What you need

- **Navidrome 0.58 or later** (older versions and other Subsonic servers work too, with the breaks among your
  albums: see below), and a user name and password you sign in to it with. An admin's is best, so Radio
  Booth can ask it to look for new files straight away.
- **A folder for the DJ's breaks** that Navidrome reads and the computer running Radio Booth can write to.
- **A Windows PC, Mac or Linux computer to run Radio Booth**, at home with the server. Radio Booth can also run in
  Docker, for example on the same NAS: see [Other setups](../other-setups.md#docker-for-example-on-a-nas).

## Set up the breaks folder, once

**On the Navidrome side:**

1. **Make a folder for the breaks**, outside your music folder: for example a `Radio Booth` folder next to
   it on your NAS. If Navidrome runs in Docker, give its container that folder too, as it has your music
   (for example `- /volume1/audio/radiobooth:/radiobooth:ro` under `volumes:`).
2. **Add it as a library named exactly `Radio Booth`.** Signed in as an admin, open **Settings > Libraries**,
   click **+**, name it `Radio Booth` and give the folder's path as Navidrome sees it (`/radiobooth` in the
   example). Admins see every library; for any other user, open **Settings > Users**, click them and tick
   `Radio Booth` under **Libraries**.

Without a library of its own (an older Navidrome, or gonic with one music folder), Radio Booth can put the
breaks in a `Radio Booth` folder inside your music folder instead. Shows work the same, but the DJ's breaks
then show up among your albums, under your DJ's station name.

**On the computer running Radio Booth:** connect to the shared folder and copy its path (see
[Copying a shared folder's path](../getting-started.md#copying-a-shared-folders-path)), and
[keep it connected](../getting-started.md#keep-the-shared-folder-connected).

## Connect it

On Radio Booth's page, click **It's in Navidrome**. Type the server's address as you open it in your browser
(for example `http://192.168.1.20:4533`), and the user name and password. Shows become playlists of that
user's. If your server has more than one library, click the one with your music. Then paste the breaks
folder's path when Radio Booth asks where it is from this computer.

On Linux, or in a terminal anywhere, `booth setup --navidrome` does the same.

Navidrome notices new files in its folders by itself within seconds, so a show arrives even if Radio Booth's
user isn't an admin; with an admin, Radio Booth also asks it to scan straight away.

## Where your shows arrive

When your phone says **In your music server**, open Navidrome or your Subsonic app and look under **Playlists**:
each show is a playlist named after it. The DJ's breaks are in the **Radio Booth** library, an album for each
show. (Navidrome lists them under **Recently Added** too.)

Under each show on Radio Booth's page:

- **Remove** deletes the show's playlist and its breaks. Your own songs are never touched.
- **Copy to a folder** copies the show's songs and breaks as numbered files in playing order, for a phone, a
  USB stick or a car's drive.
- **Make one file** mixes the show into one MP3, crossfaded like the radio, with a chapter for each song and
  break.
- **Archive** makes it one MP3 that stays in your **Radio Booth** library, with every other archived show
  under the artist **Radio Booth**, and takes its playlist away.

Copies and single files go into `Copies` in the `Radio Booth shows` folder in your home folder. Away from home, a Subsonic app plays shows wherever it reaches your server, and testers can also
[get a show on their phone](../getting-started.md#listening-away-from-home).

## What the DJ knows

Everything in your files' tags that Navidrome reads (titles, artists, albums, years, genres, record labels,
MusicBrainz ids), your **star ratings** from Navidrome, and classical works and movements when they're tagged.
It also knows what kind of file each song is (FLAC or MP3, say), so you can ask for a show of only your
lossless files. Like every setup, the DJ also knows which of your Radio Booth shows had a song and when songs
turned up in your library since you started using Radio Booth.

## Sharing with someone at home

Click **Add another person** under **Settings** (see
[Sharing](../getting-started.md#sharing-radio-booth-with-someone-in-your-home)). Their shows are playlists in
the same Navidrome account, with their name at the start of each, and made public, so they see them when they
sign in to Navidrome as themselves.

## If something goes wrong

- **You want shows from another library, or moved Navidrome.** On Radio Booth's page, click **Change** next to
  **Change Radio Booth's setup**, then **Change Navidrome settings**. Your phone stays connected.
- **A show says "Didn't work".** The breaks folder probably wasn't connected, or Navidrome couldn't see it:
  check that the `Radio Booth` library's folder is the one Radio Booth writes to.
- Everything else: [If something goes wrong](../getting-started.md#if-something-goes-wrong).

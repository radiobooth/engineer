<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/logo-horizontal-on-dark.svg">
  <img alt="Radio Booth" src="../images/logo-horizontal-on-light.svg" width="300">
</picture>

# Radio Booth with a music folder

Your music is a **folder of music files** you play in a music player, with no music server. Radio Booth reads
your files' tags and puts each show in a shows folder, as a playlist your player opens.

This page covers what's particular to a music folder. Install Radio Booth, pair it with your phone and ask for
shows as in [Getting started](../getting-started.md); come here at
[step 4](../getting-started.md#4-follow-the-two-steps-on-radio-booths-page).

Other setups: [Plex](plex.md) · [Navidrome](navidrome.md) · [Apple Music](apple-music.md)

Listening with Music Assistant? See [Playing shows in Music Assistant](music-assistant.md).

## What you need

- **A folder of music files**: MP3, FLAC, Ogg, Opus, M4A, WMA, WAV or AIFF, tagged with at least a title and
  an artist. It can be on this computer or shared from a NAS or another computer at home.
- **A music player that opens playlists**: foobar2000, MusicBee, VLC, Winamp, Strawberry, Music on a Mac, and most
  others.
- **A Windows PC, Mac or Linux computer to run Radio Booth.** Radio Booth can also run in Docker, for example on
  the NAS: see [Other setups](../other-setups.md#docker-for-example-on-a-nas).

Radio Booth only reads your music: it never changes, moves, renames or uploads it.

## Connect it

On Radio Booth's page, click **It's in a folder**. Type (or paste) the folder your music is in, and the folder
for your shows; Radio Booth suggests both (your Music folder, and a `Radio Booth shows` folder in your home
folder). To copy a folder's path, click the address bar in File Explorer, or in Finder select the folder,
hold **Option** and choose **Copy as Pathname**. Click **Use these folders**.

Radio Booth starts reading your music's tags, with a progress bar. A big collection takes a while the first
time (tens of minutes for tens of thousands of songs); after that Radio Booth only reads what's new or
changed. You can pair your phone meanwhile. Radio Booth's page then shows what it found: how much of your
music is tagged, how many songs it can use, and how many files it left out and why, with a few examples.

On Linux, or in a terminal anywhere, `booth setup --folder MUSIC --shows SHOWS` does the same, and `booth scan MUSIC` prints the
same report; add `--examples 100` to list more of the files.

## Music on a NAS or another computer

1. **Connect to the shared folder your music is in, and copy its path** (see
   [Copying a shared folder's path](../getting-started.md#copying-a-shared-folders-path)), and
   [keep it connected](../getting-started.md#keep-the-shared-folder-connected).
2. **Click It's in a folder** on Radio Booth's page and paste it as your music folder.
3. **For the shows folder**, either keep the one Radio Booth suggests on this computer, or put it on the NAS
   too (for example a `Radio Booth shows` folder next to your music), so other computers and players at home
   can open the shows. Radio Booth writes playlists that work from any computer that sees the same folder.

The first read of a big collection over the network takes longer than from a local drive; after that Radio
Booth only reads what's new.

## Where your shows arrive

When your phone says **In your shows folder**, open the new playlist (`.m3u8`) there in your music player.
Each show's DJ breaks are in `breaks/` beside it.

Under each show on Radio Booth's page:

- **Remove** deletes the show's playlist and its breaks. Your own songs are never touched.
- **Copy to a folder** copies the show's songs and breaks as numbered files in playing order, for a phone, a
  USB stick or a car's drive, so it plays in order even in a player that ignores playlists.
- **Make one file** mixes the show into one MP3, crossfaded like the radio, with a chapter for each song and
  break, and a `.cue` sheet beside it for players that don't read MP3 chapters (VLC among them).
- **Archive** makes it one MP3 in an `Archive` folder in your shows folder, and takes its playlist away.

Copies and single files go into `Copies` in your shows folder. Testers can also
[get a show on their phone](../getting-started.md#listening-away-from-home).

## What the DJ knows

What's in your files' tags: titles, artists, albums, years, genres, composers, record labels, MusicBrainz ids,
and classical works and movements. A folder has no star ratings. It also knows what kind of file each song is
(FLAC or MP3, say), so you can ask for a show of only your lossless files. Like every setup, the DJ also knows
which of your Radio Booth shows had a song and when songs turned up in your library since you started using
Radio Booth.

## Sharing with someone at home

Click **Add another person** under **Settings** (see
[Sharing](../getting-started.md#sharing-radio-booth-with-someone-in-your-home)). Their shows land in the same
shows folder, with their name at the start of each.

## If something goes wrong

- **You moved your music, or want another shows folder.** On Radio Booth's page, click **Change** next to
  **Change Radio Booth's setup**, then **Change folders**. Your phone stays connected.
- **Songs are missing from shows.** Radio Booth's page says how many files it left out and why (usually
  missing tags), with a few examples: fix their tags in your player or a tag editor, and Radio Booth reads
  them again.
- **A show says "Didn't work" and the music is on a NAS.** The shared folder probably wasn't connected:
  reconnect it and ask again.
- Everything else: [If something goes wrong](../getting-started.md#if-something-goes-wrong).

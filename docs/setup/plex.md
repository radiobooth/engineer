<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/logo-horizontal-on-dark.svg">
  <img alt="Radio Booth" src="../images/logo-horizontal-on-light.svg" width="300">
</picture>

# Radio Booth with Plex

Your music is in **Plex Media Server**. Radio Booth reads your library from Plex and makes each show a
playlist there, so it plays in Plex or Plexamp, at home or away.

This page covers what's particular to Plex. Install Radio Booth, pair it with your phone and ask for shows as
in [Getting started](../getting-started.md); come here at
[step 4](../getting-started.md#4-follow-the-two-steps-on-radio-booths-page).

Other setups: [Navidrome](navidrome.md) · [Apple Music](apple-music.md) · [A folder](folder.md)

## What you need

- **Plex Media Server**, on this computer or another one at home (a NAS, a media PC), signed in with the
  Plex account that **owns** it. A server someone else shares with you won't work: Radio Booth has to add a
  library to it.
- **A Windows PC, Mac or Linux computer to run Radio Booth**: the Plex computer itself, or any computer at home
  that can reach it. Radio Booth can also run in Docker, for example on the NAS:
  see [Other setups](../other-setups.md#docker-for-example-on-a-nas).

## Connect it

On Radio Booth's page, click **It's in Plex**. Plex's own sign-in page opens in a new tab: sign in and allow
Radio Booth. (Radio Booth never sees your Plex password.) Then come back to Radio Booth's tab. If you have more
than one Plex server or music library, click the one with your music.

Radio Booth then adds a small music library to Plex called **Radio Booth**. The DJ's breaks go there, so they
never mix into your own music. With Plex on another computer, Radio Booth can't add it from here: make it
yourself first, as below.

On Linux, or in a terminal anywhere, `booth setup --plex` does the same.

## Plex on a NAS or another computer

Radio Booth reads your library from Plex over the network by itself. The one thing it needs is a folder for
the DJ's breaks that **Plex watches and this computer can write to**, so you set that up once.

**On the Plex side:**

1. **Make a folder for the breaks** on the Plex computer, or on a drive it uses. Call it `Radio Booth`.
   Keep it outside your music folders, so the DJ never shows up among your own songs. For example, on a
   Synology NAS: a `Radio Booth` folder inside your shared folder for audio.
2. **Add it to Plex as a music library named exactly `Radio Booth`.** In Plex, click **+** next to your
   libraries (or **Settings > Manage > Libraries > Add Library**), choose **Music**, name it
   `Radio Booth`, and add the folder from step 1.
3. **Make sure your computer can write to it.** On a NAS, the folder is usually already in a shared folder;
   check that the account you use from your computer can write there. Plex itself only needs to read it. (On
   a Synology NAS, the Plex package needs read permission on that shared folder: **Control Panel > Shared
   Folder > Edit > Permissions**, then the user `PlexMediaServer`.)

**On the computer running Radio Booth:**

1. **Connect to the shared folder and copy its path** (see
   [Copying a shared folder's path](../getting-started.md#copying-a-shared-folders-path)), and
   [keep it connected](../getting-started.md#keep-the-shared-folder-connected).
2. **Click It's in Plex**, as above. Radio Booth notices that Plex runs on another computer, shows where the
   `Radio Booth` folder is there, and asks **where that same folder is from this computer**. Paste the path
   you copied.

If Radio Booth instead says to make a folder and a library, the `Radio Booth` library isn't in Plex yet (or
has a different name). Do the Plex side above, then try again.

## Where your shows arrive

When your phone says **In Plex**, open Plex or Plexamp and look under **Playlists**: each show is a playlist
named after it. The DJ's breaks are in the **Radio Booth** library, an album for each
show.

Under each show on Radio Booth's page:

- **Remove** deletes the show's playlist and its breaks. Your own songs are never touched.
- **Copy to a folder** copies the show's songs and breaks as numbered files in playing order, for a phone, a
  USB stick or a car's drive. Radio Booth fetches the songs from Plex first.
- **Make one file** mixes the show into one MP3, crossfaded like the radio, with a chapter for each song and
  break.
- **Archive** makes it one MP3 that stays in your **Radio Booth** library, with every other archived show
  under the artist **Radio Booth**, and takes its playlist away.

Copies and single files go into `Copies` in the `Radio Booth shows` folder in your home folder. Away from
home, Plex and Plexamp play shows wherever they play your music, Plex downloads included, and testers can
also [get a show on their phone](../getting-started.md#listening-away-from-home).

## What the DJ knows

Everything in your tags that Plex shows (titles, artists, albums, years, genres, record labels), your **star
ratings** from Plex, and the work and movement tags of classical recordings, which Radio Booth reads from the
files themselves. It also knows what kind of file each song is (FLAC or MP3, say), so you can ask for a show
of only your lossless files. Like every setup, the DJ also knows which of your Radio Booth shows had a song
and when songs turned up in your library since you started using Radio Booth.

## Sharing with someone at home

Click **Add another person** under **Settings** (see
[Sharing](../getting-started.md#sharing-radio-booth-with-someone-in-your-home)). Their shows go into the same
Plex, with their name at the start of each playlist. To have their shows show up in their own Plex, pick their
Plex user under **Share their playlists in Plex with** next to their name: Radio Booth shares each new playlist
of theirs with them, and they find it in Plexamp under **Shared Playlists**. They need to be able to see the
**Radio Booth** library in Plex too, or the DJ's breaks won't play for them; Radio Booth tells you if they
can't.

## If something goes wrong

- **You want shows from another Plex library, or changed your Plex setup.** On Radio Booth's page, click
  **Change** next to **Change Radio Booth's setup**, then **Change Plex library**, and pick the library. Your
  phone stays connected.
- **Radio Booth says to sign in to Plex again.** Click **Sign in to Plex again** on Radio Booth's page.
- **A show says "Didn't work" and Plex is on another computer.** The shared folder probably wasn't connected:
  reconnect it and ask again.
- Everything else: [If something goes wrong](../getting-started.md#if-something-goes-wrong).

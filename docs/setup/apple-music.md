<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/logo-horizontal-on-dark.svg">
  <img alt="Radio Booth" src="../images/logo-horizontal-on-light.svg" width="300">
</picture>

# Radio Booth with Apple Music

Your music is in the **Music app on a Mac** (Apple Music). Radio Booth reads your library from the Music app
and makes each show a playlist there, so it plays in Music on your Mac and, with iCloud Music Library, on your
iPhone and other Apple devices.

This page covers what's particular to Apple Music. Install Radio Booth, pair it with your phone and ask for
shows as in [Getting started](../getting-started.md); come here at
[step 4](../getting-started.md#4-follow-the-two-steps-on-radio-booths-page).

Other setups: [Plex](plex.md) · [Navidrome](navidrome.md) · [A folder](folder.md)

## What you need

- **The Mac whose Music app has your library.** Radio Booth runs on that Mac, and it needs to be awake when a
  show is made. Any Mac from macOS 11 (Big Sur) on.
- Nothing else: no account to sign in to, and no Apple Music subscription needed. Every song in your library
  counts, whether it's on this Mac, in iCloud Music Library, bought from the iTunes Store or added from an
  Apple Music subscription.

Windows has no way for Radio Booth to read the Apple Music app's library. On Windows, use the
[folder setup](folder.md) with your Apple Music media folder instead.

## Connect it

On Radio Booth's page, click **It's in Apple Music**. The first time, macOS asks whether Radio Booth may
control Music: click **OK**. Radio Booth then reads your library from the Music app.

If you clicked **Don't Allow**, open **System Settings > Privacy & Security > Automation**, find Radio Booth
(or the Terminal you run `booth` in) and turn on **Music**, then click **Check Apple Music again** on Radio
Booth's page.

**Bought songs from the iTunes Store?** Make sure this Mac is authorized for your Apple Account: in Music,
choose **Account > Authorizations > Authorize This Computer**. Without it, the Music app quietly takes bought
songs out of a show's playlist a few seconds after Radio Booth puts them in, and the show plays only its
breaks.

In a terminal, `booth setup --apple-music` does the same.

## Where your shows arrive

When your phone says **In Apple Music**, open Music and look under **Playlists**: each show is a playlist
named after it. The DJ's breaks are added to your library (as songs by your DJ, in an album named after the
show) from a `Radio Booth` folder in your Music folder. With iCloud Music Library on, the Music app syncs the
playlist and its breaks to your iPhone and other devices too, so the show plays there as well.

Radio Booth waits for iCloud to have the breaks before it makes the playlist, so a show can take a few
minutes longer to arrive, and a few more to reach your other devices.

Shows in Apple Music play there, as playlists. Under each show on Radio Booth's page there's **Remove**, which
takes its playlist and its breaks out of your library, never your own songs. There's no **Make one file**,
**Copy to a folder**, **Archive** or download to your phone for them: songs added from an Apple Music
subscription have no file Radio Booth may copy, and the playlist already plays on all your Apple devices.

## What the DJ knows

Everything the Music app knows about a song (titles, artists, albums, years, genres, composers, and classical
works and movements), and the **star ratings** you gave songs yourself. It also knows what kind of file each
song is (AAC or Apple Lossless, say), so you can ask for a show of only your lossless files. Like every setup,
the DJ also knows which of your Radio Booth shows had a song and when songs turned up in your library since
you started using Radio Booth. Radio Booth never changes your play counts, ratings or anything else in your
library besides its own playlists and breaks.

## Sharing with someone at home

Click **Add another person** under **Settings** (see
[Sharing](../getting-started.md#sharing-radio-booth-with-someone-in-your-home)). Their shows are playlists in
the same Music library on this Mac, with their name at the start of each.

## Music in Apple Music and in a folder?

Radio Booth reads one setup at a time. If some of your music is in a folder or Plex too, you can run a second
Radio Booth on the same Mac, as a command with its own config file (`BOOTH_CONFIG`) and paired as a computer of
its own: see [Radio Booth as a command on a Mac](../other-setups.md#booth-as-a-command-on-a-mac). Then pick
which library a show comes from on your phone.

## If something goes wrong

- **Radio Booth says your Mac stopped letting it use the Music app.** Turn **Music** back on for Radio Booth
  in **System Settings > Privacy & Security > Automation**, then click **Check Apple Music again**.
- **A show plays only the DJ's breaks.** Your songs were taken out of the playlist: authorize this Mac for
  your Apple Account (above), then ask for the show again.
- **A show is on your Mac but not on your iPhone.** Give it a few minutes. If it still isn't there, add any song to
  the show's playlist on your Mac (you can take it out again after): that gets the Music app to sync it.
- **The show stays at "Waiting for your computer".** The Mac is asleep or Radio Booth isn't running: wake it
  and open **Radio Booth** from Applications.
- Everything else: [If something goes wrong](../getting-started.md#if-something-goes-wrong).

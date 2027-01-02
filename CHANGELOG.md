# What's new in Radio Booth

Each release's notes come from its section here (the release workflow refuses a version without one). Write
for listeners: what they'll notice, in plain words. Newest first. Keep each change one `- ` bullet (wrapped
lines indented): that's what Radio Booth's page shows under "What's new".

## 0.6.6

- **Shows from only your best files.** Ask for a show of only your FLACs, only lossless files, or nothing under
  256 kbps, and the DJ picks from those. For that, Radio Booth now sends what kind of file each song is along
  with its title and artist when you ask for a show. Your music still never leaves your computer.

## 0.6.5

- **Radio Booth's page on Linux, all the time.** Radio Booth now has its page while it runs in the background on
  Linux, as on Windows and Mac: open Radio Booth from your applications menu, or run `booth app`. New to Linux?
  Setup happens on that page too. After updating, run `systemctl --user restart radiobooth` once.
- **A network folder that isn't connected no longer stops Radio Booth.** On some Linux computers, Radio Booth
  closed when the NAS was off. It now says the folder isn't connected, and carries on once it's back.

## 0.6.4

- **Apple Music shows reach your iPhone sooner.** A new show could take hours to turn up on your other devices.
  Radio Booth now waits for iCloud to have the DJ's breaks before it makes the playlist. The show arrives on your
  Mac a couple of minutes later than before, then should reach your other devices within minutes.

## 0.6.3

- **Ask whether your copy could be better.** When your AI assistant looks in your library, it now sees what kind
  of files you have: lossless (FLAC, say) or not, and the bitrate when they aren't. So you can ask "should I buy
  a better version of this?" about an album or a song. If your assistant doesn't seem to know how, turn its Radio
  Booth connector off and on again.
- **A shorter report on your music folder's tags.** It starts with how much of your music is tagged, and lists a
  few example files for each problem instead of twenty.

## 0.6.2

- **Let your AI assistant look around your library.** Ask Claude, ChatGPT or Gemini "which Weezer albums do I
  have?", "what jazz from the 60s do I own?" or "pick me an album at random", at home or out at the record shop,
  with no show to start first. This computer does the searching and sends back only what matches, so it needs
  to be on. If your assistant doesn't seem to know how, turn its Radio Booth connector off and on again.
- **Albums that share a name count as separate albums.** When your assistant checked your collection, a band's
  self-titled albums (Weezer has several) could come back as one.
- **Turn off Radio Booth before it's set up.** Setup now has its own **Turn off**.
- **Radio Booth's source code is a click away**, from the bottom of its page on this computer.

## 0.6.1

- **The Windows app is signed.** Radio Booth for Windows now carries Radio Booth LLC's digital signature, so
  Windows can tell it really comes from us. Windows may still say "Windows protected your PC" for a while,
  until it gets to know Radio Booth: click **More info**, then **Run anyway**.
- **Know when to update a command or Docker install.** Radio Booth installed with `uv tool` or as a Docker
  image doesn't update itself (the Windows and Mac apps do). It now says when a new version is out, in its
  log and in `booth status`, with how to update it.

## 0.6.0

- **Shows in Apple Music.** On a Mac, Radio Booth can now make shows from your library in the Music app,
  songs you bought and songs added from an Apple Music subscription alike, and deliver each show there as a
  playlist with the DJ's breaks. Choose **It's in Apple Music** in setup and click **OK** when macOS asks
  whether Radio Booth may control Music. Songs bought from the iTunes Store play in shows only on a Mac
  authorized for your Apple Account (in Music: **Account > Authorizations**). Shows in Apple Music are
  playlists only: no one file, copy, phone download or archive.

## 0.5.21

- **Keep a show you're removing.** Removing a show now offers to archive it instead: it becomes one MP3 in
  the Archive folder, out of your playlists. Removing a show on your phone offers the same, and this
  computer archives it before it leaves your Radio Booth. `booth shows remove` asks too.

## 0.5.20

- **See which assistant made a show.** Shows your AI assistant made through Radio Booth's connector now say
  so in Your shows, with the assistant's name when Radio Booth knows it: "Made with Claude". `booth shows`
  says it too.
- **Follow a show's file for your phone.** If you download shows to your phone, Your shows and
  `booth shows` now say how its file is getting on: being made, ready to download (and until when),
  downloaded, or why it didn't work.

## 0.5.19

- **A new look.** Radio Booth now looks like a photocopied flyer for a college radio show: yellow, pink
  and black. Radio Booth's page has the new look, in light or dark to match your computer, and the light at
  the top turns pink when you're on the air.
- **A new app icon.** The Windows and Mac apps have the new Radio Booth mark: a pair of music notes inside a
  speech bubble, your music talking to you.
- **Settings names your music server.** On a Navidrome (or other Subsonic) setup, Settings now shows that
  server and which of its libraries Radio Booth uses, instead of talking about Plex.

## 0.5.18

- **Do I already own this? Ask your AI assistant.** With Radio Booth connected to Claude, ChatGPT or
  Gemini, snap a photo of a CD or record in a shop and ask whether you have it. Your assistant asks Radio
  Booth, and this computer looks in your music library and answers with what you have: which edition, how
  many of its songs, and the artist's other albums if you don't have that one. Only what answers that
  question leaves this computer: the matching albums and songs, that artist's other albums, or for a
  misspelled name, similar artist names. The first check takes up to a minute; after that, a second or two.
  This computer has to be on.
- **Pick a music library for each show.** If your music is split across several Plex or Navidrome libraries
  (jazz in one, classical in another), your phone's new-show form now asks which one a show should come from, and your AI
  assistant can pick one too, so there's no more switching Radio Booth over between shows. Radio Booth's page
  also always shows which library it uses unless told otherwise, under Settings, and changing it no longer
  means signing in to Plex again. Only the libraries' names leave this computer, never what's in them.
- **Shows from Navidrome.** If your music is in Navidrome, choose **It's in Navidrome** on Radio Booth's page
  (or in `booth setup`), and sign in with its address, user name and password. Radio Booth reads your library
  from it (including classical work and movement tags, composers and your star ratings) and each show arrives
  as a playlist there, ready in any Subsonic app on your phone. gonic, Airsonic and other Subsonic servers
  work too. Copy, Make one file, Archive, Remove and downloading a show on your phone all work as with Plex.
  The DJ's breaks go in a `Radio Booth` library of their own: see "With Navidrome" in the getting started
  guide.

## 0.5.17

- **Symphonies and other classical works stay whole, more reliably.** If your classical files have work and
  movement tags (the Work and Movement fields that tools like MusicBrainz Picard and iTunes fill in), Radio
  Booth now reads them, so your DJ knows which tracks are movements of one work even when their titles are
  just "Allegro" or "Adagio", plays them together without talking in the middle, and can tell you which
  movement is which. With Plex, which doesn't keep these tags, Radio Booth reads them from the files of
  albums that look classical, a little at a time; it only reads, and never changes your files.

## 0.5.16

- **Rename a computer.** When Radio Booth moves to a new computer, or you'd just like another name for it,
  tap **Rename** next to it under Your computers on your phone, or **Rename** under Settings on Radio Booth's
  page. Everything else stays as it was, including your shows and the people sharing it, who see the new
  name too. In a terminal: `booth rename "Den PC"`.

## 0.5.15

- **See all your shows, not just the latest six.** **Show all** under Your shows on Radio Booth's page lists
  up to 500 of your shows, so you can copy, archive or remove older ones too. In a terminal:
  `booth shows --all`, and `booth shows archive N` (or copy, file, remove) takes the number from either list.

## 0.5.14

- **Archived shows are all in one place.** In Plex, every archived show is now under the artist **Radio
  Booth**, each one an album of its own named for the show, dated the day it arrived, newest first, with its
  DJ as the artist and the genre "Radio Booth Archive". Shows you archived before are moved there the first
  time Radio Booth starts after updating.

## 0.5.13

- **Archive a show instead of deleting it.** **Archive** under a show on Radio Booth's page takes it out of
  your playlists without losing it: it becomes one MP3, like **Make one file** makes, with a chapter for each
  song and break, in an Archive folder. With Plex it stays in your Radio Booth library, under the DJ's name.
  It happens on your computer and your own music server. In a terminal: `booth shows archive N`.

## 0.5.12

- **Everything on Radio Booth's page now works from the `booth` command too**, for a NAS, a server or a
  container with no browser. `booth status` says how Radio Booth is set up and where your phone page is.
  `booth shows` lists your latest shows, and `booth shows copy`, `booth shows file` and `booth shows remove`
  do what the buttons under each show do. `booth people add` shares Radio Booth with someone who has their
  own account, `booth people plex` picks their Plex user, and `booth people remove` stops making their shows.
- **`booth setup` works with music in a folder**, not only Plex: it asks where your music is, or take
  `booth setup --folder ~/Music --shows ~/Shows`.
- **Radio Booth picks up changed settings by itself.** Run setup, pair or add someone from another window
  (or with `docker exec`), and the Radio Booth already running uses the change within a few seconds, with
  no restart. `booth run` also reads a music folder in the background when it starts, as the app does, and
  waits to be paired again if the computer is removed from your account, instead of stopping.

## 0.5.11

- **Easier to install on Linux, a NAS or as a command.** `uv tool install radiobooth` installs Radio Booth
  and `uv tool upgrade radiobooth` updates it. For Docker there's a ready-made image,
  `ghcr.io/radiobooth/engineer`, for Intel and ARM machines, so there's nothing to build yourself. The
  double-click apps for Windows and macOS are unchanged.

## 0.5.10 (2026-11-30)

- **No more false "Plex stopped accepting" message during setup.** When your Plex server is on another
  computer (a NAS, say), setup's last step asks where the DJ's breaks folder is from this computer. That
  step used to say Plex had stopped accepting Radio Booth's sign-in, though nothing was wrong. It now says
  what it's asking for.

## 0.5.9 (2026-11-30)

- **Switching music libraries no longer asks for a pairing code.** When you click **Change** under
  Settings, your account stays connected and the code box stays out of the way. To switch Plex libraries,
  click **Change Plex library** and pick the one you want. **Connect a different account** is still there
  if you need it.
- **Radio Booth's privacy policy is a click away.** The link is at the bottom of Radio Booth's page.
- **See the licenses of everything inside the app.** Radio Booth is built with free software from many
  people (Python, FFmpeg, the LAME MP3 encoder and more). Click **Licenses** at the bottom of Radio Booth's
  page to read their licenses and copyright notices.

## 0.5.8 (2026-11-27)

- **It's called Radio Booth everywhere now.** The app's page, its messages, the setup guide and the help
  for the `booth` command say "Radio Booth" instead of just "Booth". Nothing else changes: your settings
  and your shows stay where they are.
- **Install this version once by hand.** Radio Booth's home on GitHub moved, so older versions can't install
  this one by themselves. Download it from the welcome page, then on Radio Booth's page open **Settings**,
  click **Turn off**, and open the download. Your settings and shows stay as they are, and later updates
  install themselves again.
- **New installs keep shows in a "Radio Booth shows" folder.** If you already have a "Booth shows" folder,
  Radio Booth keeps using it, so your copies and one-file shows stay put. Rename it yourself if you like:
  quit Radio Booth, rename the folder, and open Radio Booth again (with your music in a folder, also pick
  the renamed folder under Settings).
- **The DJ only says what Radio Booth saw happen.** Radio Booth now keeps its own record of every show a song
  was in (when, and which show) and of when songs turn up in your library, so the DJ can say "that's been in
  two of your shows" or "that turned up in your library about a month ago". It no longer uses Plex's play
  counts or "added" dates, which miss music you play elsewhere and often date your whole collection to the
  day Plex was installed. Songs already in your library get no date, and songs from your earlier shows
  count as having been in your shows "before" (the DJ won't give a number for those). This works the same
  for music in Plex and in a folder.

## 0.5.7 (2026-11-25)

- **You can remove a computer from your Radio Booth.** On your phone, your Booth page lists your computers
  with a **Remove** button, for a lost or sold computer or an old install. A removed computer's Booth page says
  "This computer was removed from your Radio Booth" and asks for a new pairing code, so you can connect it
  again whenever you like.
- **Booth waits while Plex is still reading your music.** If you ask for a show while Plex is still adding a new
  music library, Booth now waits for it instead of giving up after half a minute, and your phone says "Plex
  is still reading your music library". After 10 minutes it makes the show from the songs Plex has read so
  far. If Plex has none ready after 45 minutes, the show stops and says why, so you can ask again once Plex
  is done. Plex checking a library it already knows for new music doesn't hold shows up.

## 0.5.6 (2026-11-24)

- **Shows are made on your phone now, and only there.** Booth's page on the computer no longer has its own New
  show form, so there's one place to ask for a show. In its place is a big **Make a show on your phone** card
  with a QR code: scan it with your phone's camera to open your Booth page, or click **Open it here** to use it
  on the computer.
- **Rate shows and flag breaks on your phone.** "How was it?" has moved off Booth's page on the computer too.
- Your latest shows are still listed on Booth's page under **Your shows**, with **Make one file**, **Copy to a
  folder** and **Remove**.

## 0.5.5 (2026-11-24)

- **A music library Booth can't use no longer leaves shows waiting.** If Booth finds no songs it can use in your
  library (it's empty, Plex is still adding your music, or the songs lack a title, artist or length), the show
  now stops after a few tries and says so, instead of waiting an hour. Your next show isn't held up behind it.

## 0.5.4 (2026-11-22)

- **Updates on Windows tell you when they fail.** If "Update now" can't finish, Booth's page now says why and
  offers "Try again", instead of quietly staying on the old version. It also gets past a leftover old copy of
  Booth that Windows had marked read-only, which stopped some updates altogether.
- **What's new, before you update.** When a new version is out, Settings shows what changed in it next to
  "Update now". (You'll see this from the next version on.)
- **"Update now" during a show** waits for the show to finish, then installs.
- **Plex on another computer:** if setup was given the shared folder one level above the one Plex watches,
  Booth now finds the right folder for its breaks by itself.
- **Help is on Discord.** The setup guides now link to the Radio Booth Discord.
- Booth's log no longer fills with error text when its page gives up waiting on a slow answer.

## 0.5.3 (2026-11-21)

- **Big Plex libraries:** Booth now reads a library even when a few song tags are damaged (odd characters in a
  title, say). Before, one bad tag could stop a show at "Waiting for Booth".
- If a library really can't be read, the show now fails after three tries with a clear message, so your next
  show isn't held up behind it.

## 0.5.1 (2026-11-20)

- **Windows:** turning on "Start when I log in" works again. It had stopped with "Close the Booth window", when
  there was no window to close.

## 0.5.0 (2026-11-19)

- **Download a show to your phone.** On your phone's Booth page, "Get the file" asks Booth at home to make the
  show into one MP3 with chapters and send it to your phone, for listening offline or in the car. Only the
  show you asked for is sent, only when you ask, and it's deleted from our side soon after you download it.
  Your Booth DJ account needs this switched on.

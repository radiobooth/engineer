# Protocol

JSON schemas for everything Booth Engineer exchanges with the Booth DJ service, and the
[API](api.md) it uses to exchange them. They live in this public
repo so anyone can read exactly what leaves your machine. Version 0: expect changes until the pilot.

| Schema | Direction | What it is |
|---|---|---|
| [`catalog`](catalog.schema.json) | your machine → service | Track metadata: title, artist (and every credited artist when a tag lists several), album and album artist, year and original release year, whether it's a compilation, genres, composers, a classical work and movement (name, number and how many) when the files are tagged with them, record label, length, what kind of file it is (FLAC or MP3, say, whether it's lossless, and its bitrate when it isn't), MusicBrainz ids, when you added it (left out for tracks that came in with a bulk import, such as your server's first scan), play count and rating if your server has them, sonic analysis if your server has it, whether names came from folder and file names (no tags), and when each track was last in one of your Radio Booth shows. Never file paths: a music folder's tracks get ids that are keyed hashes of their paths. Names come from folder and file names only for a file with no title or artist tag, in a clean Artist/Album/01 Title layout, and such tracks say so (`from_path`). |
| [`show-request`](show-request.schema.json) | you → service | The prompt, show length, DJ (personality, voice, your name for them), your station name, and which of your music libraries to use when you pick one. |
| [`show-package`](show-package.schema.json) | service → your machine | The running order: your track ids and the DJ breaks between them, each break with its audio file, transcript and fact sources. |

The catalog is sent only when you ask for a show, and Booth DJ never keeps it: it's stored encrypted for that
show only while the show is made (or while your own AI assistant puts it together), and deleted when the show
is made, cancelled or times out (see [api.md](api.md#sending-the-catalog-for-a-show)).

When your own AI assistant asks whether you have a record, Booth Engineer searches your library on your
machine and sends only what answers that question (the matching albums and songs, the artist's other
albums, or similar artist names for a misspelling). When it browses your library without making a show, it
gets a page at a time of the albums, artists or songs that match, or counts by decade, genre and artist.
Booth DJ keeps the answer only in memory, for a few minutes (see
[api.md](api.md#is-this-in-my-collection)).

Everything in this folder is Apache-2.0 ([LICENSE](LICENSE)), unlike the rest of Booth Engineer (GPL-3.0-or-later),
so other clients and servers can implement the protocol under any license.

Your show history (which tracks were in which delivered shows: when, the show's title, where in the running
order) is kept by Booth Engineer on your machine, in `history.json` next to its config file (and
`history-<id>.json` for each other person sharing your Booth Engineer, so their shows keep their own
history). Beside it, `library-seen.json` records when each track first turned up in your library, as Booth
Engineer saw it: the first library read is a baseline whose tracks never get a date, and only tracks that
arrive later do. Both travel only inside the catalog, as each track's `in_shows`, `last_in_show_at`,
`recent_shows`, `joined_after` and `joined_by` (and the catalog's `history_since`), so Booth DJ forgets them
along with the catalog. They replace a music server's add dates and play counts, which aren't sent: those
say when the server first scanned a track and how often that one player played it. Delete either file to
start it over.

Check-ins also name your music server's music libraries (their names only, such as "Music- Jazz"), so you can
pick one for a show on your phone (see [api.md](api.md#check-in)).

What never leaves your machine: file paths, your music server's address or token, and audio, with one
exception: when you ask on your phone to download a show you've had delivered, Booth Engineer mixes that show
into one MP3 and uploads it for your phone to fetch, and Radio Booth deletes it an hour after you download it
(or after a day). See [api.md](api.md#downloading-a-show-on-your-phone). Track ids are opaque; Booth
Engineer maps them back to files locally.

Rules the schemas can't express:

- Track ids in a catalog are unique.
- Every `track_id` in a show package exists in the catalog the show was made from.
- Break ids and files in a show package are unique, and `sha256` is the hash of that file.

Examples are in [`examples/`](examples/) and are checked by the test suite.

## Plex sign-in during setup

`booth setup` also talks to Plex's own account service, plex.tv, and to nothing else beyond your Plex
server and Booth DJ. It asks plex.tv for a sign-in code (sending only Booth's name and a random id for this
install), waits while you sign in on Plex's page, and then lists the Plex servers your account owns, to find
yours. Your Plex token is saved only in Booth Engineer's local config file. Nothing from your library goes
to plex.tv, with one exception you choose:

When someone shares your Booth Engineer and you pick their Plex user on Booth's page, Booth Engineer asks
plex.tv for your Plex users (`GET /api/users`) and whether your server shares the Radio Booth library with
that user (`GET /api/servers/<server id>/shared_servers`). After each of that person's shows, it shares the
new playlist with them (`POST /api/v2/shared_items`), sending the user's id, your server's id, the playlist's
id and its title, as Plex Web's "Grant Access" does.

## Navidrome and other Subsonic servers

With music in Navidrome (or gonic, Airsonic and other Subsonic-API servers), Booth Engineer talks only to
that server, on your network, as a music app does: the Subsonic API with your user name and a salted hash of
your password in each request (`t` and `s`), never the password itself, unless the server can't check those
(an LDAP sign-in), when it sends the password hex-encoded as the API allows. The password is saved only in
Booth Engineer's local config file. It reads song details (the catalog above, without file paths), makes and
deletes the show playlists it delivered, asks the server to scan for new breaks, and fetches songs only to
this computer, for a copy or one file you asked for.

## Apple Music (the Music app on a Mac)

With music in Apple Music, Booth Engineer talks only to the Music app on the same Mac, through macOS's own
scripting (`osascript` running JavaScript for Automation), after macOS has asked you whether Radio Booth may
control Music. Nothing goes over the network for it, and nothing goes to Apple from Booth Engineer. It reads
song details (the catalog above, never where the files are), adds the DJ's breaks to your library from Radio
Booth's breaks folder, makes and deletes the show playlists it delivered, and takes its own breaks out of
your library when a show is removed. Shows in Apple Music are never copied, mixed into one file, archived or
sent to your phone. With iCloud Music Library on, the Music app syncs the
breaks and playlists to your other devices, as it does anything in your library: that's Apple's doing, not
Radio Booth's.

## Updates

The Booth app (Windows and Mac) asks GitHub every few hours for this repository's latest release:
`GET https://api.github.com/repos/radiobooth/engineer/releases/latest`, with a `User-Agent` of
`radiobooth/<version>` and nothing else. When there's a newer version it downloads the file for your
computer and the release's `SHA256SUMS` from this repository's release page, and installs it only if the
checksum matches. Turn installing off on Booth's page under **Update by itself** (it still checks, to say
what's new).

The `booth` command and the Docker image make the same request, but never download or install anything:
`booth run` and `booth app` ask every few hours and only say in their log (and on the page) that a new
version is out, and `booth status` asks once when no answer from the last few hours is noted. The answer's
version number is kept in `latest.json` beside Booth's settings, and nothing else is sent or kept.

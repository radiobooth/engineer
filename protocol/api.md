# Booth DJ API, version 0

Everything Booth Engineer says to the Booth DJ service, and everything it hears back. Booth Engineer only
makes outbound HTTPS requests (plain HTTP only to a DJ on localhost, for development); nothing on your
network can connect in. (The app's own page listens on 127.0.0.1 only: this computer, never the network.) Bodies are JSON unless noted.

After pairing, every call below carries `Authorization: Bearer <device token>`. The token is kept in
Booth Engineer's local config file, readable only by you. Errors come back as `{"error": "..."}` with an
HTTP status.

## Pairing

Pairing starts on your phone, where you're signed in. The Booth page gives you a code (`ABCD-2345`) that
works once, for 10 minutes; asking for a new one cancels the old one. You type it into `booth pair`, which
trades it for this machine's device token:

`POST /v0/pair` `{"code": "ABCD-2345", "name": "linus"}` (`name` is what to call this machine; it defaults
to the host name) → `200 {"device_token": "...", "name": "linus"}`, or `404` when the code is wrong, used or
expired.

This is the only call made without a token. It creates nothing unless the code is right, so nobody can
block pairing for others by sending made-up requests.

### Renaming

`POST /v0/rename` `{"name": "nash"}` (`booth rename`, or **Rename** on Booth's page) → `200 {"name": "nash"}`,
the name as Booth DJ kept it (spaces tidied), or `400` for an empty name or one over 60 characters, or `409`
when another of the listener's computers already has it. It renames only the pairing whose token it carries;
Booth Engineer then renames each other person's pairing on this computer to `"nash (shared)"` the same way.
The phone page can rename a computer too; Booth Engineer learns that from the check-in reply's `name` (below)
and renames the other people's pairings to match, the same way.

### Sharing one Booth Engineer

Someone with their own Radio Booth account can share your Booth Engineer (**Add another person** on Booth's
page). They get a pairing code on their phone, signed in as themselves, and Booth Engineer trades it with the
same `POST /v0/pair`, under this computer's name with " (shared)" after it. Booth Engineer then keeps one device token per account in
its config file, and makes every call below once per account, each with that account's token: separate
check-ins, catalogs, deliveries and show lists, so each account's shows and show time stay its own. It reads
`GET /v0/me` with the new token to learn the account's name. Booth DJ sees an ordinary paired Booth Engineer
on each account and needs nothing else.

All of their shows are made from this computer's library and go into the same Plex, with this computer's Plex
sign-in, so the playlist title starts with the person's name ("Jennifer: Rainy drive home"). That name is
added on this computer; the playlist title reported back in the delivery result includes it. If you pick
their Plex user on Booth's page, Booth Engineer then shares each of their new playlists with that user, as
"Grant Access" in Plex Web does; Booth DJ isn't involved. What that sends to plex.tv is in
[README.md](README.md#plex-sign-in-during-setup).

## Check-in

`POST /v0/checkin` `{"version": "0.0.1", "delivers_to": "plex"}` about once a minute: Booth Engineer's
version, and where it puts finished shows, `"plex"` (a Plex playlist), `"subsonic"` (a playlist in Navidrome
or another Subsonic-API server, from 0.5.18), `"applemusic"` (a playlist in the Music app on a Mac, from the
release after 0.5.21) or `"playlist"` (a playlist file in the Booth shows folder, for
music in a plain folder), so Booth DJ's pages can say where a show arrives. `delivers_to` is optional;
versions before 0.3.0 don't send it.

When a show asked for is held back on this computer, the check-in also says why, by show id:
`"waiting": {"show_...": "library_scanning"}` while Plex is still scanning the music library, or
`"reading_folder"` while Booth is still reading the music folder. Those two codes are all it ever says, and
only about a show Booth DJ asked for the catalog of, so the phone page can say what the show waits for. A show
missing from `waiting` isn't held back (or the Engineer is older than 0.5.7, which never sends it).

```json
{
  "next_checkin_s": 10,
  "shows": [
    {"show_id": "show_...", "status": "queued", "action": "send_catalog",
     "catalog_url": "/v0/shows/show_.../catalog"},
    {"show_id": "show_...", "status": "making"},
    {"show_id": "show_...", "status": "ready", "action": "deliver", "title": "...",
     "files": {"show.json": "https://signed-url", "breaks/01.mp3": "https://signed-url"}}
  ]
}
```

A `send_catalog` entry may also carry `library`: the name of the music library the show asked for, one of
the `libraries` this computer listed. Booth Engineer reads that library for this show only (the one picked in
setup stays the usual one). If it's gone (renamed or removed since), Booth Engineer fails the show after three
tries with the fixed sentence "The music library this show asked for isn't in Plex on this computer any more
...", rather than make it from another library. The catalog's `source.library` says which one was read.

A `send_catalog` entry may also carry `waited_s`: how long, in seconds, the show has waited for its catalog
on Booth DJ's clock: since its turn came, leaving out any time the computer was asleep, off or offline (Booth
DJ gives up on it after an hour of that). Booth Engineer counts its own waits below from it, so they carry on
when Booth restarts or the computer sleeps.

The reply also carries `"name"`: this computer's name as the listener's phone page lists it. Booth
Engineer keeps it for its own page (for its own account only; a person sharing it is under "NAME (shared)").
Booth DJ before December 2026 doesn't send it.

A computer whose music is in a music server with several music libraries (Plex, Navidrome) also says which ones a show
can be made from, by name, and which one it uses unless a show asks for another (the one picked in setup):
`"libraries": ["Music- Jazz", "Music- Classical"], "library": "Music- Classical"`. That's the libraries'
names only, never what's in them, and never the library that holds the DJ's breaks. Booth Engineer reads them
from the server every 10 minutes or so, and leaves them out until it first has. Booth DJ keeps the latest for
each computer so your phone's Booth page and your AI assistant can offer a choice; a computer with music in a
folder says nothing about libraries. Versions before 0.5.18 never send them.

`next_checkin_s` is 60 when nothing is going on and 10 while a show is in progress. The Engineer keeps it between 5 and 3600 s, and treats a reply whose `shows` isn't a list of objects with a `show_id` as a failed check-in.

## Sending the catalog for a show

`PUT <catalog_url>` with a [`catalog`](catalog.schema.json), gzip-compressed (`Content-Encoding: gzip`).
It is sent only when you have asked for a show, and Booth DJ keeps it just long enough to make that one
show: encrypted with a key of its own in Booth DJ's storage while the show is made (so whichever of its
servers is free can make it), and deleted as soon as the show is made or fails. It is never kept beyond
that; a storage rule also deletes any copy left after two days. → `202`, `409` if it was already sent, or
`503` if Booth DJ can't take it right now (send it again on the next check-in).

The one exception is a show your own AI assistant makes, if you connected one to Booth (Booth DJ's MCP
server). The assistant picks the songs and writes the DJ's breaks itself, so while it works on that show
(at most 3 hours from its last step) it can search the catalog, and Booth DJ keeps the catalog encrypted
for that show only. Booth DJ deletes it as soon as the show is made, or when the show is cancelled or
times out. Booth Engineer sends the same catalog either way, and the reply is `202` with
`{"status": "drafting"}`.

If this computer can't read its library for the show in a way that asking again won't fix (Plex answers with
a reply Booth can't read, every time), Booth Engineer gives up after three tries and says so:
`POST /v0/shows/{show_id}/result` with `{"ok": false, "error": "Booth couldn't read the music library on this
machine; ..."}` (a fixed sentence; the reason stays in Booth's log) → `204`, and the show fails, so the
listener's next show can go ahead. `409` if the show isn't waiting on this computer's catalog. Anything that
may pass (Plex off, or refusing the sign-in) is tried until the show times out, as below.

While Plex is scanning the music library for the first time (its sections list says `refreshing`, with no
`scannedAt` yet), Booth Engineer holds the show back until it has waited 10 minutes (counted from `waited_s`
when Booth DJ sends it), then makes it from the songs Plex has read so far. A rescan of a library already read
holds nothing back. If Plex is scanning and has no songs Booth can use yet, Booth Engineer keeps waiting, and
after 45 minutes in all fails the show the same way, with the fixed sentence "Plex was still reading the music
library on this computer, with no songs Booth could use yet. ...".

## Fetching and delivering a show

Booth Engineer downloads each file in `files` from its signed URL (these requests carry no token), checks
every break against its `sha256` in [`show.json`](show-package.schema.json), and delivers it to your music
server. Then it reports how that went:

`POST /v0/shows/{show_id}/result` with `{"ok": true, "playlist": "Playlist title", "delivers_to": "plex"}`
(`delivers_to`: where this show went, as in the check-in; Booth DJ keeps it with the show) or
`{"ok": false, "error": "Delivery failed on this machine; ..."}` → `204`. The error sent is always that fixed
sentence: the real reason can name local folders or your Plex address, so it stays in Booth Engineer's own
log. Booth DJ deletes its copy of the package after this. If the report itself doesn't get through, Booth
Engineer sends it again on the next check-in without delivering the show twice.

## Your shows on Booth's page

`GET /v0/shows` → `{"shows": [...], "allowance": {...}}`: your shows, newest first, with their status
(`queued`, `making`, `ready`, `delivered`, `failed`, `expired`): the latest 20, or with `?limit=N` up to 1,000
(the reply then says `"limit"`: the limit it used; a limit that isn't a whole number is a 400).
Booth's page lists the latest few under **Your shows**, so you can copy or remove the ones on this computer;
**Show all** (and `booth shows --all`) asks for `?limit=501`, to list 500 and know whether there are older ones. It asks every 30 seconds while it's open and
Booth is paired and running (every 5 while a show of yours, or its file for your phone, is on its way), and not while the page is hidden.
Now and then it also reads `GET /v0/me` for the account's name, shown under **People**.

When the listener asked for a show as one file on their phone (below), that show also has `"file"`, so
Booth's page and `booth shows` can say how it's getting on: `{"status": "asked" | "making" | "uploading" |
"ready" | "failed"}`, with `error` when it failed, and when it's ready `until` (when Radio Booth deletes it),
`downloaded` and `bytes`. Only the phone page can ask for a file or download one.

Booth's page doesn't ask for shows, rate them or flag breaks: you do that on your phone's Booth page, signed in
to your account. Booth Engineer's device token can't do any of those.

## Downloading a show on your phone

Off unless Radio Booth has switched it on for your account (for testers, for now). For a show delivered to
this computer, the phone page offers **Get the file**: Booth Engineer mixes the show into one MP3 (what
**Make one file** on Booth's page makes, in `Copies/`) and uploads it, so you can listen away from home. This
is the only time audio leaves this computer, and only the show you asked for goes. Nothing is uploaded until
you ask.

A check-in lists the show with `"action": "send_file"` (and its `title`) on the account's Booth Engineer that
delivered it, until the file is in. Booth Engineer then, on a thread of its own so check-ins carry on:

1. `POST /v0/shows/{show_id}/file/making` `{}` → `204`: it's on it.
2. Makes the file, or uses the one already in `Copies/` for that show.
3. `POST /v0/shows/{show_id}/file/upload` `{"bytes": 123456789}` → `{"url": "https://signed-url",
   "headers": {"Content-Type": "audio/mpeg"}}`, then `PUT`s the file to that signed link with those headers and
   no token. The link goes straight to Radio Booth's storage and works for three hours.
4. `POST /v0/shows/{show_id}/file/result` `{"ok": true}`, or `{"ok": false, "error": "Making the file failed
   on this machine; ..."}` (a fixed sentence, as for deliveries; the reason stays in Booth's log) → `204`.

Any of these answers `409` once nobody's waiting for the file any more (it timed out, say), and `result`
answers `422` when the upload didn't arrive whole (Booth DJ has failed the file); Booth Engineer then stops.
Another refusal makes it report the file as failed. If the network drops, it stops too, and starts over when
the next check-in asks again. A file it made only for the phone (not one made on Booth's page) is deleted
from this computer once it's sent.

Only you can download it, signed in on the phone page, through a link that works for 15 minutes. Radio Booth
deletes the file an hour after the first download, or after a day if it isn't downloaded. An ask fails if
this computer doesn't pick it up within 10 minutes, takes more than an hour to make the file, or doesn't finish the
upload before its link runs out. Booth DJ offers **Get the file** only for shows delivered by Booth Engineer
0.5.0 or later.

## Archiving a show you remove on your phone

When you remove a delivered show on your phone's Booth page, it offers to archive it first, as **Archive** on
Booth's page does: the show becomes one MP3 in the Archive folder, and its playlist and breaks go. It all
happens on this computer; nothing is uploaded. Booth DJ offers it only for shows delivered by Booth Engineer
0.5.21 or later.

A check-in lists the show with `"action": "archive"` (and its `title`) on the account's Booth Engineer that
delivered it, until it hears how it went. Booth Engineer then, on a thread of its own so check-ins carry on:

1. `POST /v0/shows/{show_id}/archive/making` `{}` → `204`: it's on it.
2. Archives the show (one show is copied, mixed or archived at a time, so it may wait for one on the page).
3. `POST /v0/shows/{show_id}/archive/result` `{"ok": true}` (archived, or archived already), or `{"ok": false,
   "why": "gone" | "failed"}` → `204`. `gone`: the show isn't on this computer any more (removed on Booth's
   page, say). The reason itself stays in Booth's log: it can name local folders.

Once it's archived, Booth DJ removes the show from your Radio Booth, as **Remove from Radio Booth** does.
When it couldn't be, the show stays, and the phone page says why. Either step answers `409` once nobody's
waiting for the archive any more (you removed the show without it meanwhile). If the network drops, Booth
Engineer stops, and starts over when the next check-in asks again.

## Is this in my collection?

When the listener's own AI assistant asks Radio Booth whether they have a record (`check_collection`, through
Booth DJ's MCP server), Booth DJ asks the listener's computers, since it never keeps their library. Each
computer searches its own library, the same catalog a show would read, on this computer, and sends back only
what matches. Booth DJ keeps the question and the answer in memory for a few minutes, while the assistant
collects it, and never saves either.

Booth Engineer says it can answer with `"lookups"` in each check-in: `1` for these questions, `2` for
[browsing](#browsing-the-library) too. A check-in reply then carries any
questions for it, and while its listener's lookups go on (10 minutes after the last question), `"listen":
true`:

```json
{"next_checkin_s": 60, "shows": [], "listen": true,
 "lookups": [{"id": "lk_...", "ask": {"artist": "Radiohead", "album": "OK Computer"}}]}
```

`ask` has one or more of `artist`, `album`, `title` (a song's or a work's) and `query` (any name or title, or
a label), each up to 200 characters. Every word of each has to start a word in the matching fields (accents
and punctuation aside). These words of a question may be left out when it has others: "the", "a", "an",
"and", "&", "+", "feat", "feat.", "ft", "ft.", "featuring", "with" and "by".

While it says `listen`, Booth Engineer also waits for questions on a thread of its own, so an answer takes a
second or two rather than a check-in's minute: `POST /v0/lookups/wait` `{}`, which Booth DJ holds up to 25
seconds, → `{"lookups": [...], "listen": true}` (the same items, as soon as there are any, or none). It asks
again, at most once a second (or after `wait_s` seconds, when the reply has it: Booth DJ is busy and holds
nothing, and check-ins hand questions over meanwhile), until `listen` is false, then goes back to check-ins only; it stops too when
Booth is switched off. A question handed over and not answered within 20 seconds is handed over again.

Booth Engineer answers each with `POST /v0/lookups/{id}` → `204`, or `404` once the question is gone (it waited
too long). The answer, at most 200 KB:

```json
{"matches": [{"album": "OK Computer", "artist": "Radiohead", "year": 1997, "original_year": 1997,
              "label": "Parlophone", "tracks": 12,
              "formats": [{"format": "MP3", "songs": 11, "lossless": false, "kbps_low": 192, "kbps_high": 256},
                          {"format": "FLAC", "songs": 1, "lossless": true}],
              "matched_tracks": 1, "matched": [{"title": "Airbag", "disc_number": 1, "track_number": 1,
                                                 "format": "MP3", "lossless": false, "kbps": 192}]}],
 "more": 0,
 "artist_albums": [{"album": "Kid A", "artist": "Radiohead", "year": 2000, "tracks": 10}],
 "artist_albums_more": 0,
 "close_artists": ["Radiohead"]}
```

`matches`: up to 20 albums with what matched, best first (`more`: how many more matched). `artist` is the
album artist ("Various Artists" for a compilation without one); `tracks` is how many of the album's songs
are in the library; `discs` how many discs they're on, when more than one; `compilation` is there (true) for a
various-artists album; `matched` lists up to 10 of the songs that matched, only when some of the album
didn't, each with its title, its artist when that isn't the album's, and its disc and track number.
`formats` says what kinds of file the album's songs are, so the assistant can tell whether a better copy is
worth buying: up to 5, most songs first, each with how many `songs`, whether it's `lossless`, and, when it isn't
known to be, the lowest and highest bitrate in kbps. A song says its own `format`, `lossless` and `kbps`. What
the music server, app or file doesn't tell is left out: an `.m4a` song whose encoding isn't clear is "AAC or
ALAC", with no `lossless`. A show's catalog has the
same about each song, as its `file_format`.
Optional fields are left out when the tags don't have them; a song with no album is an entry without
`album`. With an `artist` and something more, `artist_albums` lists up to 50 of that artist's other albums
here, oldest first. With an `artist` nobody in the library matches, `close_artists` names up to 5 that are
close (a misspelling). Or, instead: `{"error": "busy"}` while the library is still being read for the first
time, `{"error": "unreadable"}` when it can't be read (the reason stays in Booth Engineer's log), or
`{"error": "bad_ask"}` for a question with nothing to look for in it.

### Browsing the library

The listener's assistant can also look around the library without starting a show (`browse_library`): "what
jazz from the 60s do I have?" The question travels the same way, is answered on this computer the same way,
and is kept no longer; Booth DJ sends it only to a Booth Engineer that said `"lookups": 2`. Its `ask` has
`browse`:

```json
{"browse": "albums", "genre": "jazz", "year_from": 1960, "year_to": 1969, "sort": "year", "limit": 50, "offset": 0}
```

`browse` is `overview`, `albums`, `artists` or `songs`. All else is optional: `artist`, `album`, `title` and
`query` as above; `genre`, matched the same way against the genres tagged; `year_from` and `year_to`, when the
music came out (`original_year` where the tags have it, else `year`); `sort`, one of `name` (A to Z by
artist), `year` and `random` (a new pick each time, with no pages), and without it the closest names first,
then `name`; `limit`, 50 unless given and at most 100; and `offset`, for the next page. A filter that can't be
used is a `bad_ask`, never left out.

The answer for `albums`, `artists` and `songs` is one page:

```json
{"library": "Music", "total": 212, "offset": 0,
 "rows": [{"artist": "Miles Davis", "album": "Kind of Blue", "year": 1997, "original_year": 1959,
           "label": "Columbia", "tracks": 5, "genres": ["Jazz"],
           "formats": [{"format": "FLAC", "songs": 5, "lossless": true}]}]}
```

- An album's row has the fields of `matches` above but `matched`, plus up to 3 `genres`.
- An artist's row is `{"artist", "albums", "songs"}`: how many of each match. An album's tracks count under
  its album artist, and a various-artists album's under who plays them.
- A song's row is `{"id", "title", "artist", "album", "year", "original_year", "minutes", "genres",
  "format", "lossless", "kbps"}`. `id` is
  the track's id in the catalog, so a show made from this library can use it.

`total` is how many match in all, and a page may end before `limit` to stay within 200 KB. An `overview`
counts what matches instead, naming the 40 most common genres and artists:

```json
{"library": "Music", "songs": 14210, "albums": 1180, "artists": 640,
 "decades": [{"name": "1960s", "songs": 1020}], "genres": [{"name": "Jazz", "songs": 2100}],
 "top_artists": [{"name": "Miles Davis", "songs": 210}], "without_year": 12, "without_genre": 340}
```

`library` is the name of the library searched, where it has one. Errors are those above.

## What Booth DJ does with the rest

A show that gets no catalog within an hour fails, and a package nobody fetches is deleted after 7 days.

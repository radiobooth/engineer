"""Is this in my collection? The listener's own AI assistant asks Radio Booth whether they have a record
(say, flipping through bins in a record shop), and Booth DJ passes the question to this computer, which looks
in its own library and sends back only what matches (protocol/api.md, "Is this in my collection?").

The library itself never leaves: this searches the same catalog a show would read, here, and answers with at
most MAX_ALBUMS matching albums (and, for an artist, up to MAX_ARTIST_ALBUMS of the listener's other albums by
them). The assistant can also browse the library with no show needed (`browse`): its make-up, or a page of the
albums, artists or songs that match, at most MAX_ROWS.

Booth DJ hands a question over at a check-in, and while its listener's lookups go on it says `listen`: then a
thread of its own waits on Booth DJ for the next one (`listen`), so an answer takes a second or two rather
than a check-in's minute. The catalog read for it is kept in memory only while lookups go on (FRESH_S), never
on disk.
"""

from __future__ import annotations

import contextlib
import difflib
import json
import random
import re
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from radiobooth.sources.formats import FORMAT

FIELDS = ("artist", "album", "title", "query")
MAX_ASK = 200  # characters of each field of a question
MAX_ALBUMS = 20
MAX_ARTIST_ALBUMS = 50
MAX_MATCHED = 10  # matching songs listed for an album where only some of it matched
BROWSE = ("overview", "albums", "artists", "songs")  # what a question can browse
SORTS = ("name", "year", "random")
ROWS, MAX_ROWS = 50, 100  # albums, artists or songs on one page of browsing
TOP = 40  # genres and artists an overview names
ROW_GENRES = 3  # genres given for an album or song
LEVEL = 2  # what this version can answer, said in check-ins: 1 is a collection check, 2 browsing too
MAX_FORMATS = 5  # kinds of file listed for one album
MAX_TEXT = 300  # characters of any name or title sent back
MAX_ANSWER_BYTES = 200_000  # what Booth DJ takes (protocol/api.md); an answer past it drops its tail
FRESH_S = 10 * 60  # a catalog read for lookups is used this long, then read again
# False for `booth run --once`, which exits right after its check-in: it doesn't offer to answer, so Booth DJ
# tells the assistant this computer can't, rather than wait for an answer that never comes.
ANSWERING = True
GAP_S = 1.0  # at least this long between two waits on Booth DJ, whatever it answers
# Words a question may carry that a tag often doesn't ("The Beatles" for "Beatles", "Simon and Garfunkel"
# for "Simon & Garfunkel"): left out of a question that has other words.
SKIP = {"the", "a", "an", "and", "&", "+", "feat", "feat.", "ft", "ft.", "featuring", "with", "by"}


# Matching text, as Booth DJ's own search does it (catalog.WordStart there): casefolded and composed, a word
# of the question must start a word in the field (rain in "rainy day", not in "train"), except in scripts
# written without spaces. Each field is also matched "loose": accents and punctuation left out, so "Sigur
# Ros" finds "Sigur Rós", "ACDC" finds "AC/DC" and "guns n roses" finds "Guns N' Roses".

UNSPACED = "֐-׿؀-ۿݐ-ݿࢠ-ࣿיִ-﷿ﹰ-﻿฀-໿က-႟ក-៿⺀-⿟　-ヿ㄀-ㄯㆠ-ㇿ㐀-䶿一-鿿豈-﫿ｦ-ﾟ\U00020000-\U0003134f"
_UNSPACED = re.compile(f"[{UNSPACED}]")


def fold(text: str) -> str:
    """Casefolded, composed (NFC), with runs of spaces as one."""
    text = unicodedata.normalize("NFC", " ".join(text.split())).casefold()
    return text.replace("i̇", "i")  # casefold turns a Turkish İ into i and a combining dot


def loose(text: str) -> str:
    """fold(), with accents and punctuation left out ("Guns N' Roses" -> "guns n roses")."""
    out = []
    for ch in unicodedata.normalize("NFD", fold(text)):
        if "\u0300" <= ch <= "\u036f":  # an accent on a Latin, Greek or Cyrillic letter
            continue
        if _in_word(ch) or ch == " ":  # letters, digits and other scripts' marks (Indic vowel signs)
            out.append(ch)
    return unicodedata.normalize("NFC", " ".join("".join(out).split()))


def _in_word(ch: str) -> bool:
    return unicodedata.category(ch)[0] in "LNM"


def starts_word(word: str, text: str) -> bool:
    """`word` begins a word somewhere in `text` (both folded the same way), or appears anywhere in a script
    without spaces, or starts with a symbol."""
    if not word:
        return False
    at = text.find(word)
    anywhere = bool(_UNSPACED.match(word)) or not _in_word(word[0])
    while at >= 0:
        if anywhere or not at or not _in_word(text[at - 1]) or _UNSPACED.match(text[at - 1]):
            return True
        at = text.find(word, at + 1)
    return False


@dataclass
class Words:
    """A field of a question, word by word, in both forms."""

    words: list[tuple[str, str]]  # (folded, loose)
    whole: tuple[str, str]

    @classmethod
    def of(cls, text: str) -> Words | None:
        parts = [(w, loose(w)) for w in fold(text).split()]
        kept = [p for p in parts if p[0] not in SKIP] or parts
        kept = [p for p in kept if p[1] or not _in_word(p[0][0])]  # a symbol ("!!!", the band) stays
        if not kept:
            return None
        return cls(kept, (fold(text), loose(text)))

    def found_in(self, fields: list[tuple[str, str]]) -> bool:
        """Every word starts a word in one of the fields (folded or loose)."""
        return all(
            any(starts_word(w, f) or (lw and starts_word(lw, lf)) for f, lf in fields) for w, lw in self.words
        )

    def same(self, text: tuple[str, str]) -> int:
        """0: the field is the whole question; 1: it starts with it; 2: neither."""
        if text[1] == self.whole[1] or text[0] == self.whole[0]:
            return 0
        if self.whole[1] and text[1].startswith(self.whole[1]):
            return 1
        return 2


# An album: (album artist, title, what tells apart albums by one name: a release group id or a year), folded
Key = tuple[str, str, str]


def _both(text: str) -> tuple[str, str]:
    return fold(text), loose(text)


def _clip(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


def album_artist(t: dict) -> str:
    if t.get("album_artist"):
        return t["album_artist"]
    return "Various Artists" if t.get("compilation") else t["artist"]


def genres_of(t: dict) -> list[str]:
    genres = t.get("genres")
    return [g for g in genres if isinstance(g, str) and g.strip()] if isinstance(genres, list) else []


def came_out(t: dict) -> int | None:
    """When the music came out: the original release's year when the tags know it, else this release's."""
    return t.get("original_year") or t.get("year")


def formats_of(tracks: list[dict]) -> dict:
    """{"formats": [...]}: the kinds of file these songs are, most songs first, each with how many and, when
    it isn't lossless, its lowest and highest bitrate. {} when none of them say."""
    kinds: dict[tuple, list[int]] = {}
    counts: Counter = Counter()
    for t in tracks:
        if f := t.get(FORMAT):
            kind = (f["codec"], f.get("lossless"))
            counts[kind] += 1
            kinds.setdefault(kind, []).extend([f["kbps"]] if f.get("kbps") else [])
    out = []
    for (codec, lossless), n in counts.most_common(MAX_FORMATS):
        row: dict = {"format": _clip(codec), "songs": n}
        if lossless is not None:
            row["lossless"] = lossless
        if rates := kinds[codec, lossless]:
            row |= {"kbps_low": min(rates), "kbps_high": max(rates)}
        out.append(row)
    return {"formats": out} if out else {}


def _format_of(t: dict) -> dict:
    """One song's own format, as it's sent: {"format", "lossless", "kbps"}, those that are known."""
    return {("format" if k == "codec" else k): v for k, v in (t.get(FORMAT) or {}).items()}


class Index:
    """A catalog's tracks, ready to search: each track's fields folded once, and its album."""

    def __init__(self, catalog: dict):
        self.tracks: list[dict] = [t for t in catalog.get("tracks", []) if isinstance(t, dict)]
        self.fields: list[dict[str, list[tuple[str, str]]]] = []
        self.albums: dict[Key, list[int]] = {}
        self.album_of: list[Key] = []
        source = catalog.get("source")
        name = source.get("library") if isinstance(source, dict) else None
        self.library: str | None = name if isinstance(name, str) and name else None
        for i, t in enumerate(self.tracks):
            names = [t.get("artist", ""), *t.get("artists", []), t.get("album_artist", "")]
            names += t.get("composers", [])
            names = [_both(n) for n in names if isinstance(n, str) and n.strip()]
            album = [_both(t["album"])] if isinstance(t.get("album"), str) and t["album"].strip() else []
            title = [
                _both(x) for x in (t.get("title"), t.get("work"), t.get("movement")) if isinstance(x, str)
            ]
            label = [_both(t["label"])] if isinstance(t.get("label"), str) else []
            self.fields.append(
                {
                    "artist": names,
                    "album": album,
                    "title": title,
                    "query": names + album + title + label,
                    "genre": [_both(g) for g in genres_of(t)],
                }
            )
            # Folded, not loose: "+" and "÷" are two albums. A release group id, where tags have one,
            # tells apart albums with one name (Weezer's).
            key = (
                fold(album_artist(t)),
                fold(t.get("album") or ""),
                t.get("musicbrainz_release_group_id") or "",
            )
            self.album_of.append(key)
            self.albums.setdefault(key, []).append(i)
        for key in [k for k in self.albums if k[1] and not k[2]]:
            self._split(key)

    def _split(self, key: Key) -> None:
        """Albums by one artist with one name and no ids to tell them apart (Weezer has six called Weezer) are
        told apart by year, when two of the years have a song in the same place. One album whose songs have
        years of their own has one song in each place, so it stays whole."""
        years: dict[int | None, list[int]] = {}
        for i in self.albums[key]:
            years.setdefault(self.tracks[i].get("year"), []).append(i)
        if len(years) < 2:
            return
        taken: set[tuple] = set()
        for rows in years.values():
            tracks = [self.tracks[i] for i in rows]
            places = {(t.get("disc_number") or 1, t["track_number"]) for t in tracks if t.get("track_number")}
            if places & taken:
                break
            taken |= places
        else:
            return
        del self.albums[key]
        for year, rows in years.items():
            own = (key[0], key[1], str(year or ""))
            self.albums[own] = rows
            for i in rows:
                self.album_of[i] = own

    def __len__(self) -> int:
        return len(self.tracks)

    def first_year(self, key: Key) -> int:
        return min((self.tracks[i].get("year") or 9999 for i in self.albums[key]), default=9999)

    def matching(self, asked: dict[str, Words]) -> list[int]:
        return [i for i, f in enumerate(self.fields) if all(w.found_in(f[key]) for key, w in asked.items())]

    def album(self, key: Key, matched: list[int] | None = None) -> dict:
        """What's said about one album: its name, artist, year, label, how many of its songs are here, what
        kinds of file they are, and, when only some matched, which."""
        rows = [self.tracks[i] for i in self.albums[key]]
        first = min(rows, key=lambda t: (t.get("disc_number", 1), t.get("track_number", 0)))
        out: dict = {"artist": _clip(album_artist(first)), "tracks": len(rows)}
        if first.get("album"):
            out["album"] = _clip(first["album"])
        for name in ("year", "original_year", "label"):
            seen = [t[name] for t in rows if t.get(name)]
            if seen:
                out[name] = _clip(max(set(seen), key=seen.count)) if name == "label" else min(seen)
        if any(t.get("compilation") for t in rows):
            out["compilation"] = True
        discs = {t.get("disc_number", 1) for t in rows}
        if len(discs) > 1:
            out["discs"] = len(discs)
        out |= formats_of(rows)
        if matched is not None and len(matched) < len(rows):
            out["matched_tracks"] = len(matched)
            songs = sorted(
                (self.tracks[i] for i in matched),
                key=lambda t: (t.get("disc_number", 1), t.get("track_number", 0), t.get("title", "")),
            )
            out["matched"] = [_song(t, out["artist"]) for t in songs[:MAX_MATCHED]]
        return out


def _song(t: dict, artist: str) -> dict:
    out = {"title": _clip(t["title"])}
    if t.get("artist") and t["artist"] != artist:
        out["artist"] = _clip(t["artist"])
    for name in ("disc_number", "track_number"):
        if isinstance(t.get(name), int):
            out[name] = t[name]
    return out | _format_of(t)


def asked_of(ask) -> dict[str, Words] | None:
    """The question's fields, checked: only FIELDS, strings up to MAX_ASK. None if nothing usable."""
    if not isinstance(ask, dict):
        return None
    out = {}
    for key in FIELDS:
        v = ask.get(key)
        if isinstance(v, str) and v.strip():
            words = Words.of(v[:MAX_ASK])
            if words:
                out[key] = words
    return out or None


def search(index: Index, ask) -> dict:
    """The answer to one question: {"matches": [albums, best first], "more": albums left out}, plus, when it
    named an artist and something more, "artist_albums" (that artist's other albums here, oldest first, and
    "artist_albums_more"), and, when nothing here is by an artist of that name, "close_artists" (names that
    are close, for a misspelling)."""
    asked = asked_of(ask)
    if asked is None:
        return {"error": "bad_ask"}
    hits = index.matching(asked)
    by_album: dict[Key, list[int]] = {}
    for i in hits:
        by_album.setdefault(index.album_of[i], []).append(i)

    def rank(key: Key) -> tuple:
        rows = by_album[key]
        f = index.fields[rows[0]]
        name = _both(album_artist(index.tracks[rows[0]]))
        album = f["album"][0] if f["album"] else ("", "")
        artist = asked["artist"].same(name) if "artist" in asked else 2
        alb = asked["album"].same(album) if "album" in asked else 2
        if "query" in asked:
            alb = min(alb, asked["query"].same(album))
        title = 2
        for key_ in ("title", "query"):
            if key_ in asked:
                title = min(
                    [title] + [asked[key_].same(x) for i in rows for x in index.fields[i]["title"][:1]]
                )
        return (artist, alb, title, index.first_year(key), key[1])

    ordered = sorted(by_album, key=rank)
    out: dict = {
        "matches": [index.album(k, by_album[k]) for k in ordered[:MAX_ALBUMS]],
        "more": max(0, len(ordered) - MAX_ALBUMS),
    }
    if "artist" in asked and len(asked) > 1:
        theirs = {index.album_of[i] for i in index.matching({"artist": asked["artist"]})} - set(ordered)
        listed = sorted(
            theirs, key=lambda k: (min(index.tracks[i].get("year") or 9999 for i in index.albums[k]), k)
        )
        out["artist_albums"] = [
            {k: v for k, v in index.album(key).items() if k in ("album", "artist", "year", "tracks")}
            for key in listed[:MAX_ARTIST_ALBUMS]
        ]
        out["artist_albums_more"] = max(0, len(listed) - MAX_ARTIST_ALBUMS)
    if "artist" in asked and not index.matching({"artist": asked["artist"]}):
        names = {album_artist(t) for t in index.tracks} | {t.get("artist", "") for t in index.tracks}
        by_loose = {loose(n): n for n in names if n}
        close = difflib.get_close_matches(asked["artist"].whole[1], list(by_loose), n=5, cutoff=0.75)
        if close:
            out["close_artists"] = [_clip(by_loose[c]) for c in close]
    return out


# Browsing


def whose(t: dict) -> str:
    """The artist a track is filed under: the album's, or on a various-artists album, its own."""
    name = album_artist(t)
    various = t.get("compilation") or fold(name) in ("various artists", "va")
    return t["artist"] if various else name


def _filters(ask: dict) -> tuple[dict[str, Words], int | None, int | None] | None:
    """(what to match, year from, year to), or None when one of them can't be used: left out, it would answer
    with the whole library instead."""
    words = {}
    for key in (*FIELDS, "genre"):
        v = ask.get(key)
        if v is None:
            continue
        w = Words.of(v[:MAX_ASK]) if isinstance(v, str) else None
        if w is None:
            return None
        words[key] = w
    years = ask.get("year_from"), ask.get("year_to")
    if any(y is not None and type(y) is not int for y in years):
        return None
    return words, *years


def _whole(v, default: int, most: int | None = None) -> int:
    """A whole number from a question, 0 or more (at most `most`)."""
    v = v if type(v) is int and v >= 0 else default
    return v if most is None else min(v, most)


def browse(index: Index, ask: dict) -> dict:
    """A look around the library: ask["browse"] is one of BROWSE, narrowed by the same fields as a collection
    check, `genre`, and `year_from` and `year_to` (when the music came out). An overview counts what matches
    by decade, genre and artist; the rest is a page of `rows`, of `total` that match, from `offset`: closest
    names first, then A to Z by artist, unless `sort` says otherwise (random: a new pick each time)."""
    what, found = ask.get("browse"), _filters(ask)
    if what not in BROWSE or found is None:
        return {"error": "bad_ask"}
    words, first, last = found
    hits = index.matching(words)
    if first is not None or last is not None:

        def within(y: int | None) -> bool:
            return y is not None and (first is None or y >= first) and (last is None or y <= last)

        hits = [i for i in hits if within(came_out(index.tracks[i]))]
    out: dict = {"library": _clip(index.library)} if index.library else {}
    if what == "overview":
        return out | overview(index, hits)

    sort = ask.get("sort") if ask.get("sort") in SORTS else None
    names: dict[str, str] = {}  # each name as it sorts, worked out once

    def filed(name: str) -> str:
        if name not in names:
            names[name] = (loose(name) or fold(name)).removeprefix("the ")
        return names[name]

    def close(name: str, *keys: str) -> int:
        """How near a row's own name is to what was asked for (Words.same); all alike with a sort."""
        asked = [words[k] for k in keys if k in words] if sort is None else []
        return min((w.same(_both(name)) for w in asked), default=2)

    def year(rows: list[int]) -> int:
        return min((y for i in rows if (y := came_out(index.tracks[i]))), default=9999)

    groups: dict = {}
    for i in hits:
        t = index.tracks[i]
        key = {"albums": index.album_of[i], "artists": fold(whose(t)), "songs": i}[what]
        if what != "albums" or key[1]:  # (a song on no album isn't one)
            groups.setdefault(key, []).append(i)

    def order(key) -> tuple:
        rows = groups[key]
        t = index.tracks[rows[0]]
        if what == "artists":
            return (close(whose(t), "artist", "query"), filed(whose(t)), key)
        came = year(rows)
        by = came if sort == "year" else 0
        if what == "albums":
            return (close(t["album"], "album", "query"), by, filed(album_artist(t)), came, key)
        place = (t.get("disc_number") or 1, t.get("track_number") or 0)
        album = fold(t.get("album") or "")
        return (close(t["title"], "title", "query"), by, filed(whose(t)), came, album, *place, key)

    offset, limit = _whole(ask.get("offset"), 0), _whole(ask.get("limit"), ROWS, MAX_ROWS)
    if sort == "random":
        offset, page = 0, random.sample(list(groups), min(limit, len(groups)))
    else:
        page = sorted(groups, key=order)[offset : offset + limit]
    row = {"albums": _album_row, "artists": _artist_row, "songs": _song_row}[what]
    return out | {"total": len(groups), "offset": offset, "rows": [row(index, k, groups[k]) for k in page]}


def _top_genres(tracks: list[dict]) -> dict:
    """{"genres": the most common ones}, or {} when none are tagged."""
    counts = Counter(g for t in tracks for g in genres_of(t))
    return {"genres": [_clip(g) for g, _ in counts.most_common(ROW_GENRES)]} if counts else {}


def _album_row(index: Index, key: Key, hits: list[int]) -> dict:
    out = index.album(key, hits)
    out.pop("matched", None)  # matched_tracks says how many; the songs are a question of their own
    return out | _top_genres([index.tracks[i] for i in index.albums[key]])


def _artist_row(index: Index, key: str, hits: list[int]) -> dict:
    albums = {k for i in hits if (k := index.album_of[i])[1]}
    return {"artist": _clip(whose(index.tracks[hits[0]])), "albums": len(albums), "songs": len(hits)}


def _song_row(index: Index, key: int, hits: list[int]) -> dict:
    t = index.tracks[key]
    out = {"id": t["id"], "title": _clip(t["title"]), "artist": _clip(t["artist"])}
    if t.get("album"):
        out["album"] = _clip(t["album"])
    out |= {k: t[k] for k in ("year", "original_year") if t.get(k)}
    if isinstance(t.get("duration_ms"), int):
        out["minutes"] = round(t["duration_ms"] / 60000, 1)
    return out | _format_of(t) | _top_genres([t])


def overview(index: Index, hits: list[int]) -> dict:
    """The make-up of these tracks: how many songs, albums and artists, and the songs by decade, genre and
    artist (the TOP most common)."""
    tracks = [index.tracks[i] for i in hits]
    decades = Counter(y // 10 * 10 for t in tracks if (y := came_out(t)))
    genres = Counter(g for t in tracks for g in set(genres_of(t)))
    artists = Counter(fold(whose(t)) for t in tracks)
    named = {fold(whose(t)): whose(t) for t in tracks}

    def counted(pairs) -> list[dict]:
        return [{"name": _clip(str(name)), "songs": n} for name, n in pairs]

    return {
        "songs": len(tracks),
        "albums": len({k for i in hits if (k := index.album_of[i])[1]}),
        "artists": len(artists),
        "decades": counted((f"{d}s", n) for d, n in sorted(decades.items())),
        "genres": counted(genres.most_common(TOP)),
        "top_artists": counted((named[a], n) for a, n in artists.most_common(TOP)),
        "without_year": sum(came_out(t) is None for t in tracks),
        "without_genre": sum(not genres_of(t) for t in tracks),
    }


# Answering Booth DJ


def found_for(index: Index, ask) -> dict:
    """The answer to one question of either kind, as it's sent."""
    return fit(browse(index, ask) if isinstance(ask, dict) and "browse" in ask else search(index, ask))


@dataclass
class Looking:
    """One account's lookups on this computer: the catalog read for them (while fresh), and the thread
    waiting on Booth DJ for more, if it's running."""

    index: Index | None = None
    read_at: float = 0.0
    source: object = None  # the Station the index was read with (settings change: a new one)
    thread: threading.Thread | None = None
    round: int = -1  # the stop_all round the thread listens in
    lock: threading.Lock = field(default_factory=threading.Lock)  # one catalog read at a time


_looking: dict[str, Looking] = {}  # by device token: each account sharing this computer has its own
_looking_lock = threading.Lock()
_round = [0]  # bumped by stop_all: listening from an earlier round ends after its wait


def stop_all() -> None:
    """Booth is stopping or restarting with new settings: stop listening (each listener ends when its
    current wait does) and drop the libraries read for lookups."""
    with _looking_lock:
        _round[0] += 1
        for state in _looking.values():
            state.index = None


def looking(token: str) -> Looking:
    with _looking_lock:
        return _looking.setdefault(token, Looking())


def answer(station, state: Looking, ask, clock: Callable[[], float] = time.monotonic) -> dict:
    """Search this computer's library for one question. A library being read for the first time, or one
    that can't be read, says so with a code (the reason stays in the local log). The library is read with
    `station.look` (no show history noted: nothing is sent), or the show's catalog read where a station
    has no look of its own."""
    with state.lock:
        if state.index is None or state.source is not station or clock() - state.read_at > FRESH_S:
            round_ = _round[0]
            try:
                index = Index((station.look or station.catalog)())
                if round_ == _round[0]:  # not if Booth stopped meanwhile: stop_all let go of it
                    state.index, state.source, state.read_at = index, station, clock()
            except Exception as e:  # noqa: BLE001 - the reason stays here; Booth DJ gets a code
                if getattr(e, "waiting", None):
                    return {"error": "busy"}
                station.log(f"Couldn't read the library to check your collection: {e}")
                return {"error": "unreadable"}
            else:
                return found_for(index, ask)
        index = state.index
    return found_for(index, ask)


def fit(out: dict) -> dict:
    """The answer, within MAX_ANSWER_BYTES as sent: long names in a script that takes many bytes could pass
    it. The artist's other albums go first, then songs listed, then albums from the end (counted in more)."""

    def size() -> int:
        return len(json.dumps(out).encode())

    # A page of browsing ends sooner (its total says there's more); an overview names fewer.
    for part in ("rows", "top_artists", "genres"):
        while out.get(part) and size() > MAX_ANSWER_BYTES:
            out[part].pop()
    while size() > MAX_ANSWER_BYTES and out.get("artist_albums"):
        out["artist_albums"].pop()
        out["artist_albums_more"] = out.get("artist_albums_more", 0) + 1
    for album in reversed(out.get("matches", [])):
        if size() <= MAX_ANSWER_BYTES:
            break
        album.pop("matched", None)
    while size() > MAX_ANSWER_BYTES and out.get("matches"):
        out["matches"].pop()
        out["more"] = out.get("more", 0) + 1
    return out


def handle(link, station, items, state: Looking) -> None:
    """Answer each question Booth DJ handed over. One that's gone already (404: it waited too long) is let
    go; network trouble stops here (Booth DJ hands it over again)."""
    from radiobooth.link import LinkError

    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            continue
        found = answer(station, state, item.get("ask"))
        try:
            link.answer_lookup(item["id"], found)
        except LinkError as e:
            if e.network or e.status is None or e.status >= 500:
                raise
            # 404: it's gone (too late); anything else, Booth DJ won't take it: nothing to do but move on.
    if items:
        n = len(items)
        station.log(
            f"Checked your collection for your assistant ({n} {'question' if n == 1 else 'questions'})."
        )


def listen(
    link, station, state: Looking, round_: int | None = None, sleep=time.sleep, clock=time.monotonic
) -> None:
    """Wait on Booth DJ for questions and answer them, while it says `listen` (and Booth isn't stopped:
    `round_`, see stop_all). Network trouble or a refusal ends it: the next check-in starts it again if
    lookups still go on."""
    from radiobooth.link import LinkError

    try:
        while round_ is None or round_ == _round[0]:
            started = clock()
            try:
                got = link.wait_lookups()
                if round_ is not None and round_ != _round[0]:
                    return  # Booth stopped while it waited
                handle(link, station, got["lookups"], state)
            except LinkError as e:
                station.log(f"Stopped listening for collection checks: {e}")
                return
            except Exception as e:  # noqa: BLE001 - a thread of its own: say what, and let a check-in restart it
                station.log(f"Checking your collection failed: {e}")
                return
            if not got["listen"]:
                return
            # Booth DJ's busy: wait as long as it asks (check-ins hand questions over meanwhile)
            pause = got.get("wait_s") or 0.0
            sleep(max(pause, GAP_S - (clock() - started)))
    finally:
        if state.round == round_ or round_ is None:  # (not if a listener after a restart took over)
            with state.lock:
                state.index = None  # lookups are over: the library goes from memory too


def current_round() -> int:
    """Read before a check-in is sent, and handed to `start` with its reply, so a reply that comes back
    after Booth was stopped starts nothing (see stop_all)."""
    return _round[0]


def start(link, station, reply: dict, round_: int | None = None) -> threading.Thread | None:
    """What a check-in reply says about lookups: answer the questions it carries, and if Booth DJ says
    `listen`, wait on it for more on a thread of its own (unless one already does). The check-in goes on
    meanwhile. `round_`: current_round() from before the check-in was sent. Returns the thread started, if
    any."""
    items = reply.get("lookups") if isinstance(reply.get("lookups"), list) else []
    if not items and reply.get("listen") is not True:
        return None
    state = looking(getattr(link, "token", None) or "")
    with _looking_lock:
        if round_ is None:
            round_ = _round[0]
        elif round_ != _round[0]:
            return None  # Booth was stopped (or restarted) while this check-in was on its way
        # A thread from before Booth restarted ends after its wait: it doesn't count.
        listening = state.thread is not None and state.thread.is_alive() and state.round == round_

        def run() -> None:
            with contextlib.suppress(Exception):  # network trouble: Booth DJ hands them over again
                handle(link, station, items, state)
            if listening:
                with _looking_lock:
                    over = not (state.thread and state.thread.is_alive())
                if over:  # the listening thread ended meanwhile: the library goes from memory too
                    with state.lock:
                        state.index = None
                return
            if reply.get("listen") is True:
                listen(link, station, state, round_)
            else:
                with state.lock:
                    state.index = None

        if listening and not items:
            return None
        thread = threading.Thread(target=run, name="booth-lookups", daemon=True)
        if not listening:
            state.thread, state.round = thread, round_
        thread.start()
        return thread

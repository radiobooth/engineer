"""Is this in my collection? Searching this computer's library for the listener's assistant (lookup.py)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from radiobooth import lookup
from radiobooth.link import Link, LinkError, Station, check_in


def t(i, title, artist, album=None, **kw):
    out = {"id": str(i), "title": title, "artist": artist, "duration_ms": 1000, **kw}
    if album:
        out["album"] = album
    return out


TRACKS = [
    t(1, "Airbag", "Radiohead", "OK Computer", year=1997, track_number=1),
    t(2, "Paranoid Android", "Radiohead", "OK Computer", year=1997, track_number=2),
    t(3, "Karma Police", "Radiohead", "OK Computer", year=1997, track_number=6),
    t(4, "Everything in Its Right Place", "Radiohead", "Kid A", year=2000, track_number=1),
    t(5, "Airbag", "Radiohead", "OK Computer OKNOTOK 1997 2017", year=2017, original_year=1997),
    t(6, "Hoppípolla", "Sigur Rós", "Takk...", year=2005),
    t(7, "Thunderstruck", "AC/DC", "The Razors Edge", year=1990),
    t(8, "Sweet Child o' Mine", "Guns N' Roses", "Appetite for Destruction", year=1987),
    t(9, "Help!", "The Beatles", "Help!", year=1965),
    t(10, "Wipers", "Hüsker Dü", "Zen Arcade", year=1984, label="SST"),
    t(11, "Song A", "Someone", "Now That's Music", compilation=True, track_number=1),
    t(12, "Song B", "Someone Else", "Now That's Music", compilation=True, track_number=2),
    t(
        13,
        "I. Allegro",
        "Berliner Philharmoniker",
        "Symphony 5",
        composers=["Ludwig van Beethoven"],
        work="Symphony No. 5 in C minor, Op. 67",
        disc_number=1,
        track_number=1,
    ),
    t(14, "Tシャツ", "バンド", "アルバム"),
    t(15, "Single", "Loner"),
]


@pytest.fixture(autouse=True)
def answering(monkeypatch):
    monkeypatch.setattr(lookup, "ANSWERING", True)  # (a `booth run --once` test may have set it off)


@pytest.fixture
def index():
    return lookup.Index({"tracks": TRACKS})


def albums(out):
    return [m.get("album") for m in out["matches"]]


def test_artist_and_album(index):
    out = lookup.search(index, {"artist": "Radiohead", "album": "OK Computer"})
    assert albums(out) == ["OK Computer", "OK Computer OKNOTOK 1997 2017"]  # the exact title first
    first = out["matches"][0]
    assert first == {"artist": "Radiohead", "tracks": 3, "album": "OK Computer", "year": 1997}
    assert out["matches"][1]["original_year"] == 1997 and out["more"] == 0
    assert out["artist_albums"] == [{"artist": "Radiohead", "tracks": 1, "album": "Kid A", "year": 2000}]


def test_not_there_but_other_albums_by_them_are(index):
    out = lookup.search(index, {"artist": "radiohead", "album": "In Rainbows"})
    assert out["matches"] == []
    assert [a["album"] for a in out["artist_albums"]] == [
        "OK Computer",
        "Kid A",
        "OK Computer OKNOTOK 1997 2017",
    ]


def test_artist_alone_lists_their_albums_once(index):
    out = lookup.search(index, {"artist": "Radiohead"})
    assert len(out["matches"]) == 3 and "artist_albums" not in out
    assert all("matched" not in m for m in out["matches"])  # the whole album matched


def test_a_song_lists_where_it_is(index):
    out = lookup.search(index, {"title": "airbag"})
    assert albums(out) == ["OK Computer", "OK Computer OKNOTOK 1997 2017"]
    assert out["matches"][0]["matched"] == [{"title": "Airbag", "track_number": 1}]
    assert out["matches"][0]["matched_tracks"] == 1
    assert "matched" not in out["matches"][1]  # that album here is only that song


@pytest.mark.parametrize(
    "ask, album",
    [
        ({"artist": "Sigur Ros"}, "Takk..."),  # no accents typed
        ({"artist": "ACDC"}, "The Razors Edge"),  # no slash
        ({"artist": "guns n roses"}, "Appetite for Destruction"),  # no apostrophe
        ({"artist": "Beatles"}, "Help!"),
        ({"query": "the beatles help"}, "Help!"),
        ({"query": "husker du wipers"}, "Zen Arcade"),
        ({"query": "SST"}, "Zen Arcade"),  # the label
        ({"artist": "Beethoven"}, "Symphony 5"),  # the composer
        ({"title": "symphony no. 5"}, "Symphony 5"),  # the work
        ({"title": "シャツ"}, "アルバム"),  # no spaces: anywhere
    ],
)
def test_loose_matching(index, ask, album):
    assert album in albums(lookup.search(index, ask))


def test_word_starts_only(index):
    assert lookup.search(index, {"artist": "head"})["matches"] == []  # not inside "Radiohead"
    assert lookup.search(index, {"query": "the"})["matches"]  # a skipped word alone still counts


def test_compilations_and_loose_songs(index):
    out = lookup.search(index, {"album": "now that's music"})
    assert out["matches"] == [
        {"artist": "Various Artists", "tracks": 2, "album": "Now That's Music", "compilation": True}
    ]
    single = lookup.search(index, {"artist": "loner"})["matches"]
    assert single == [{"artist": "Loner", "tracks": 1}]


def test_misspelled_artist_gets_close_names(index):
    out = lookup.search(index, {"artist": "Radiohed", "album": "OK Computer"})
    assert out["matches"] == [] and out["close_artists"] == ["Radiohead"]


def test_caps(index, monkeypatch):
    many = [t(i, f"Song {i}", "Prolific", f"Album {i:03}", year=2000) for i in range(80)]
    idx = lookup.Index({"tracks": many})
    out = lookup.search(idx, {"artist": "prolific", "title": "song"})
    assert len(out["matches"]) == lookup.MAX_ALBUMS and out["more"] == 60
    long = lookup.Index({"tracks": [t(1, "x" * 1000, "y", "z" * 1000), t(2, "w", "y", "z" * 1000)]})
    found = lookup.search(long, {"title": "x"})["matches"][0]
    assert len(found["album"]) == len(found["matched"][0]["title"]) == lookup.MAX_TEXT


def test_bad_asks(index):
    for ask in (None, {}, {"artist": ""}, {"artist": 5}, {"other": "x"}, {"artist": "  "}):
        assert lookup.search(index, ask) == {"error": "bad_ask"}
    assert lookup.asked_of({"artist": "x" * 500})["artist"].whole[0] == "x" * lookup.MAX_ASK


# Answering Booth DJ


class FakeLink:
    def __init__(self, waits, token="be_a"):
        self.token, self.waits, self.answers = token, list(waits), []

    def wait_lookups(self):
        got = self.waits.pop(0)
        if isinstance(got, Exception):
            raise got
        return got

    def answer_lookup(self, lookup_id, found):
        self.answers.append((lookup_id, found))


def make_station(log, catalog=None, reads=None):
    def read():
        if reads is not None:
            reads.append(1)
        if isinstance(catalog, Exception):
            raise catalog
        return {"tracks": TRACKS} if catalog is None else catalog

    return Station(catalog=read, deliver=lambda p: "x", log=log.append)


def test_listen_answers_until_told_to_stop():
    log, reads = [], []
    link = FakeLink(
        [
            {"lookups": [{"id": "lk_1", "ask": {"artist": "Beatles"}}], "listen": True},
            {"lookups": [], "listen": True},
            {"lookups": [{"id": "lk_2", "ask": {"artist": "nobody"}}], "listen": False},
        ]
    )
    state = lookup.Looking()
    lookup.listen(link, make_station(log, reads=reads), state, sleep=lambda s: None)
    assert [a[0] for a in link.answers] == ["lk_1", "lk_2"]
    assert albums(link.answers[0][1]) == ["Help!"] and link.answers[1][1]["matches"] == []
    assert len(reads) == 1  # the library is read once while lookups go on...
    assert state.index is None  # ...and let go after
    assert log == ["Checked your collection for your assistant (1 question)."] * 2


def test_listen_stops_on_network_trouble():
    log = []
    link = FakeLink([LinkError("down", network=True)])
    lookup.listen(link, make_station(log), lookup.Looking(), sleep=lambda s: None)
    assert log == ["Stopped listening for collection checks: down"]


def test_library_trouble_is_a_code():
    log = []

    class Busy(Exception):
        waiting = "reading_folder"

    assert lookup.answer(make_station(log, Busy()), lookup.Looking(), {"artist": "x"}) == {"error": "busy"}
    assert lookup.answer(make_station(log, OSError("nas gone")), lookup.Looking(), {"artist": "x"}) == {
        "error": "unreadable"
    }
    assert log == ["Couldn't read the library to check your collection: nas gone"]


def test_catalog_is_read_again_when_stale():
    log, reads, now = [], [], [0.0]
    st, state = make_station(log, reads=reads), lookup.Looking()
    lookup.answer(st, state, {"artist": "x"}, clock=lambda: now[0])
    now[0] = lookup.FRESH_S - 1
    lookup.answer(st, state, {"artist": "x"}, clock=lambda: now[0])
    now[0] = lookup.FRESH_S * 2
    lookup.answer(st, state, {"artist": "x"}, clock=lambda: now[0])
    assert len(reads) == 2


def test_gone_question_is_let_go_but_network_trouble_stops():
    class Refusing(FakeLink):
        def answer_lookup(self, lookup_id, found):
            raise LinkError("gone", 404)

    lookup.handle(Refusing([]), make_station([]), [{"id": "lk_1", "ask": {"artist": "x"}}], lookup.Looking())

    class Down(FakeLink):
        def answer_lookup(self, lookup_id, found):
            raise LinkError("down", network=True)

    with pytest.raises(LinkError):
        lookup.handle(Down([]), make_station([]), [{"id": "lk_1", "ask": {"artist": "x"}}], lookup.Looking())
    # Odd items are skipped
    link = FakeLink([])
    lookup.handle(link, make_station([]), [None, {"id": ""}, {"ask": {}}], lookup.Looking())
    assert link.answers == []


def test_stopping_booth_ends_listening():
    log = []
    lookup.stop_all()
    round_ = lookup._round[0]

    class StopsMidWait(FakeLink):
        def wait_lookups(self):
            lookup.stop_all()
            return {"lookups": [{"id": "lk_1", "ask": {"artist": "x"}}], "listen": True}

    link = StopsMidWait([])
    lookup.listen(link, make_station(log), lookup.Looking(), round_, sleep=lambda s: None)
    assert link.answers == []  # not answered after Booth stopped


# Against a stand-in Booth DJ


class LookupDJ:
    def __init__(self, checkin_reply, waits):
        self.checkin_reply, self.waits, self.answers, self.checkins = checkin_reply, list(waits), [], []
        self.done = threading.Event()
        dj = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, status, data=None):
                body = json.dumps(data).encode() if data is not None else b""
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                assert self.headers.get("Authorization") == "Bearer be_secret"
                if self.path == "/v0/checkin":
                    dj.checkins.append(data)
                    return self.reply(200, dj.checkin_reply)
                if self.path == "/v0/lookups/wait":
                    if dj.waits:
                        return self.reply(200, dj.waits.pop(0))
                    dj.done.set()
                    return self.reply(200, {"lookups": [], "listen": False})
                if self.path.startswith("/v0/lookups/"):
                    dj.answers.append((self.path.rsplit("/", 1)[1], data))
                    return self.reply(204)
                self.reply(404, {"error": "no"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def test_check_in_hands_questions_to_a_listener():
    dj = LookupDJ(
        {
            "next_checkin_s": 60,
            "shows": [],
            "lookups": [{"id": "lk_1", "ask": {"artist": "Hüsker Dü"}}],
            "listen": True,
        },
        [{"lookups": [{"id": "lk_2", "ask": {"album": "kid a"}}], "listen": True}],
    )
    try:
        log = []
        link = Link(dj.url, "be_secret")
        assert check_in(link, make_station(log)) == (60.0, 0.0)
        assert dj.checkins[0]["lookups"] == lookup.LEVEL == 2  # says what it can answer
        assert dj.done.wait(10)
        state = lookup.looking("be_secret")
        state.thread.join(5)
        assert [a[0] for a in dj.answers] == ["lk_1", "lk_2"]
        assert albums(dj.answers[0][1]) == ["Zen Arcade"] and albums(dj.answers[1][1]) == ["Kid A"]
    finally:
        dj.server.shutdown()


def test_check_in_without_lookups_starts_nothing():
    assert lookup.start(FakeLink([]), make_station([]), {"shows": []}) is None


def test_answers_fit_what_booth_dj_takes():
    name = "\u4e00" * lookup.MAX_TEXT  # 6 bytes each, escaped
    many = [t(i, name + str(i), "A", name + f"{i:03}") for i in range(60)]
    many += [t(100 + i, f"s{i}", "A", f"other {i}") for i in range(60)]
    idx = lookup.Index({"tracks": many})
    out = lookup.fit(lookup.search(idx, {"artist": "a", "title": "\u4e00"}))
    assert len(json.dumps(out).encode()) <= lookup.MAX_ANSWER_BYTES
    assert out["matches"] and out["more"] + len(out["matches"]) == 60


def test_same_named_albums_stay_apart():
    idx = lookup.Index(
        {
            "tracks": [
                t(1, "Castle on the Hill", "Ed Sheeran", "÷", year=2017),
                t(2, "Sing", "Ed Sheeran", "×", year=2014),
                t(3, "Buddy Holly", "Weezer", "Weezer", year=1994, musicbrainz_release_group_id="b"),
                t(4, "Island in the Sun", "Weezer", "Weezer", year=2001, musicbrainz_release_group_id="g"),
            ]
        }
    )
    out = lookup.search(idx, {"artist": "Ed Sheeran", "album": "÷"})
    assert [m["album"] for m in out["matches"]] == ["÷"] and out["matches"][0]["tracks"] == 1
    assert [m["year"] for m in lookup.search(idx, {"artist": "weezer"})["matches"]] == [1994, 2001]


def test_a_look_reads_without_history():
    log, looks = [], []
    st = make_station(log)
    st.look = lambda: looks.append(1) or {"tracks": TRACKS}
    lookup.answer(st, lookup.Looking(), {"artist": "x"})
    assert looks == [1]


def test_questions_while_listening_are_answered_at_once():
    link, state = FakeLink([]), lookup.looking("be_busy")
    gate = threading.Event()
    state.thread = threading.Thread(target=gate.wait)  # listening (in a held wait)
    state.round = lookup.current_round()
    state.thread.start()
    try:
        reply = {"lookups": [{"id": "lk_1", "ask": {"artist": "Beatles"}}], "listen": True}
        thread = lookup.start(link_with("be_busy", link), make_station([]), reply)
        thread.join(5)
        assert [a[0] for a in link.answers] == ["lk_1"]
        assert lookup.start(link_with("be_busy", link), make_station([]), {"listen": True}) is None
    finally:
        gate.set()


def link_with(token, link):
    link.token = token
    return link


def test_a_reply_after_booth_stopped_starts_nothing():
    round_ = lookup.current_round()
    lookup.stop_all()
    reply = {"lookups": [{"id": "lk_1", "ask": {"artist": "x"}}], "listen": True}
    link = FakeLink([], token="be_stopped")
    assert lookup.start(link, make_station([]), reply, round_) is None and link.answers == []


def test_a_new_station_reads_its_own_library():
    reads, state = [], lookup.Looking()
    lookup.answer(make_station([], reads=reads), state, {"artist": "x"})
    lookup.answer(make_station([], reads=reads), state, {"artist": "x"})  # settings changed: a new station
    assert len(reads) == 2


def test_after_a_restart_a_new_listener_starts_beside_the_old_one():
    link = FakeLink([{"lookups": [], "listen": False}], token="be_restart")
    state = lookup.looking("be_restart")
    gate = threading.Event()
    state.thread, state.round = threading.Thread(target=gate.wait), lookup.current_round()
    state.thread.start()
    try:
        lookup.stop_all()  # Booth restarted: the old thread ends after its wait
        thread = lookup.start(link, make_station([]), {"listen": True}, lookup.current_round())
        assert thread is not None and state.thread is thread
        thread.join(5)
    finally:
        gate.set()


def test_a_busy_booth_dj_says_when_to_ask_again():
    slept = []
    link = FakeLink([{"lookups": [], "listen": True, "wait_s": 10.0}, {"lookups": [], "listen": False}])
    lookup.listen(link, make_station([]), lookup.Looking(), sleep=slept.append)
    assert slept == [10.0]


def test_damaged_tags_still_send(monkeypatch):
    dj = LookupDJ({"next_checkin_s": 60, "shows": []}, [])
    try:
        found = {"matches": [{"album": "bad \udc80 tag", "artist": "x"}]}
        Link(dj.url, "be_secret").answer_lookup("lk_1", found)
        assert dj.answers[0][1]["matches"][0]["album"].startswith("bad ")
    finally:
        dj.server.shutdown()


def test_once_doesnt_offer_to_answer(monkeypatch):
    dj = LookupDJ({"next_checkin_s": 60, "shows": []}, [])
    try:
        monkeypatch.setattr(lookup, "ANSWERING", False)
        Link(dj.url, "be_secret").checkin()
        assert "lookups" not in dj.checkins[0]
    finally:
        dj.server.shutdown()


# Browsing

SHELF = [
    t(1, "So What", "Miles Davis", "Kind of Blue", year=1997, original_year=1959, genres=["Jazz"]),
    t(2, "Blue in Green", "Miles Davis", "Kind of Blue", year=1997, original_year=1959, genres=["Jazz"]),
    t(3, "Naima", "John Coltrane", "Giant Steps", year=1960, genres=["Jazz", "Hard Bop"]),
    t(4, "Chameleon", "Herbie Hancock", "Head Hunters", year=1973, genres=["Jazz-Funk"]),
    t(5, "Airbag", "Radiohead", "OK Computer", year=1997, genres=["Rock"], duration_ms=284_000),
    t(6, "Blue", "The Jayhawks", "Tomorrow the Green Grass", year=1995),
    t(7, "Blue Train", "John Coltrane", "Jazz Hits", compilation=True, year=1990, genres=["Jazz"]),
    t(8, "Loose", "Loner"),
]


@pytest.fixture
def shelf():
    return lookup.Index({"source": {"kind": "plex", "library": "Music"}, "tracks": SHELF})


def names(out, key):
    return [r[key] for r in out["rows"]]


def test_browse_albums_by_genre_and_years(shelf):
    out = lookup.browse(shelf, {"browse": "albums", "genre": "jazz", "year_from": 1955, "year_to": 1965})
    assert out["library"] == "Music" and out["total"] == 2 and out["offset"] == 0
    assert names(out, "album") == ["Giant Steps", "Kind of Blue"]  # by artist; years are the original's
    assert out["rows"][1] == {
        "artist": "Miles Davis",
        "album": "Kind of Blue",
        "tracks": 2,
        "year": 1997,
        "original_year": 1959,
        "genres": ["Jazz"],
    }
    assert lookup.browse(shelf, {"browse": "albums", "year_to": 1900})["total"] == 0
    # No filters: every album, A to Z by artist ("The" aside); a song on no album isn't one
    every = lookup.browse(shelf, {"browse": "albums"})
    assert names(every, "artist") == [
        "Herbie Hancock",
        "The Jayhawks",
        "John Coltrane",
        "Miles Davis",
        "Radiohead",
        "Various Artists",
    ]


def test_browse_pages_and_sorts(shelf):
    by_year = {"browse": "albums", "sort": "year"}
    every = names(lookup.browse(shelf, by_year), "album")
    assert every[:3] == ["Kind of Blue", "Giant Steps", "Head Hunters"]
    page = lookup.browse(shelf, by_year | {"limit": 2, "offset": 2})
    assert names(page, "album") == every[2:4] and page["total"] == 6 and page["offset"] == 2
    picked = lookup.browse(shelf, {"browse": "songs", "sort": "random", "limit": 3, "offset": 5})
    assert len(set(names(picked, "id"))) == 3 and picked["offset"] == 0 and picked["total"] == 8
    assert len(lookup.browse(shelf, {"browse": "songs", "limit": 10_000})["rows"]) == 8


def test_browse_songs_closest_first(shelf):
    out = lookup.browse(shelf, {"browse": "songs", "title": "blue"})
    assert names(out, "title") == ["Blue", "Blue Train", "Blue in Green"]
    [song] = lookup.browse(shelf, {"browse": "songs", "artist": "radiohead"})["rows"]
    assert song == {
        "id": "5",
        "title": "Airbag",
        "artist": "Radiohead",
        "album": "OK Computer",
        "year": 1997,
        "minutes": 4.7,
        "genres": ["Rock"],
    }


def test_browse_artists_files_compilation_tracks_under_who_plays(shelf):
    out = lookup.browse(shelf, {"browse": "artists", "genre": "jazz"})
    assert out["rows"] == [
        {"artist": "Herbie Hancock", "albums": 1, "songs": 1},
        {"artist": "John Coltrane", "albums": 2, "songs": 2},
        {"artist": "Miles Davis", "albums": 1, "songs": 2},
    ]


def test_browse_overview(shelf):
    out = lookup.browse(shelf, {"browse": "overview"})
    assert (out["songs"], out["albums"], out["artists"]) == (8, 6, 6)
    assert out["decades"][0] == {"name": "1950s", "songs": 2}
    assert out["genres"][0] == {"name": "Jazz", "songs": 4}
    assert out["without_year"] == 1 and out["without_genre"] == 2
    jazz = lookup.browse(shelf, {"browse": "overview", "genre": "hard bop"})
    assert jazz["songs"] == 1 and jazz["top_artists"] == [{"name": "John Coltrane", "songs": 1}]
    assert lookup.browse(lookup.Index({"tracks": []}), {"browse": "overview"})["songs"] == 0


def test_a_filter_it_cant_use_is_refused_not_dropped(shelf):
    for bad in (
        {"browse": "shelves"},
        {"genre": 5},
        {"artist": " "},
        {"year_from": "1959"},
        {"year_to": True},
    ):
        assert lookup.browse(shelf, {"browse": "albums"} | bad) == {"error": "bad_ask"}


def test_browsing_is_answered_like_a_check():
    log = []
    found = lookup.answer(make_station(log), lookup.Looking(), {"browse": "albums", "artist": "radiohead"})
    assert found["total"] == 3 and "matches" not in found


def test_a_long_page_fits_what_booth_dj_takes():
    name = "\u4e00" * lookup.MAX_TEXT
    idx = lookup.Index({"tracks": [t(i, name, name, name + str(i), genres=[name]) for i in range(100)]})
    out = lookup.found_for(idx, {"browse": "songs", "limit": 100})
    assert len(json.dumps(out).encode()) <= lookup.MAX_ANSWER_BYTES
    assert 0 < len(out["rows"]) < out["total"] == 100


def test_same_named_albums_without_ids_are_told_apart_by_year():
    def album(first, year, n=3, numbered=True, **kw):
        place = (lambda k: {"track_number": k + 1}) if numbered else (lambda k: {})
        return [
            t(first + k, f"s{first + k}", "Weezer", "Weezer", year=year, **place(k), **kw) for k in range(n)
        ]

    idx = lookup.Index({"tracks": album(10, 1994) + album(20, 2001) + album(30, 2008, n=5)})
    found = lookup.search(idx, {"artist": "weezer"})["matches"]
    assert [(m["year"], m["tracks"]) for m in found] == [(1994, 3), (2001, 3), (2008, 5)]
    assert lookup.browse(idx, {"browse": "albums", "artist": "weezer"})["total"] == 3
    # One album whose songs have years of their own (a collection of singles) stays whole
    hits = [t(k, f"h{k}", "Weezer", "Hits", year=1994 + k, track_number=k) for k in range(1, 6)]
    [one] = lookup.search(lookup.Index({"tracks": hits}), {"album": "hits"})["matches"]
    assert one["tracks"] == 5
    # So does one without track numbers: nothing says they're two
    assert (
        len(lookup.Index({"tracks": album(1, 1994, numbered=False) + album(9, 2001, numbered=False)}).albums)
        == 1
    )


# What kind of files they are


def test_formats_of_albums_and_songs():
    def f(codec, lossless=None, kbps=None):
        said = {"codec": codec, "lossless": lossless, "kbps": kbps}
        return {k: v for k, v in said.items() if v is not None}

    idx = lookup.Index(
        {
            "tracks": [
                t(1, "One", "Band", "Mixed", file_format=f("MP3", False, 128)),
                t(2, "Two", "Band", "Mixed", file_format=f("MP3", False, 192)),
                t(3, "Three", "Band", "Mixed", file_format=f("FLAC", True)),
                t(4, "Four", "Band", "Mixed"),
                t(5, "Five", "Band", "Unsaid"),
            ]
        }
    )
    kinds = [
        {"format": "MP3", "songs": 2, "lossless": False, "kbps_low": 128, "kbps_high": 192},
        {"format": "FLAC", "songs": 1, "lossless": True},
    ]
    [album] = lookup.search(idx, {"title": "One"})["matches"]
    assert album["formats"] == kinds
    assert album["matched"] == [{"title": "One", "format": "MP3", "lossless": False, "kbps": 128}]
    rows = lookup.browse(idx, {"browse": "albums"})["rows"]
    assert rows[0]["formats"] == kinds and "formats" not in rows[1]
    songs = lookup.browse(idx, {"browse": "songs", "title": "three"})["rows"]
    assert songs[0]["format"] == "FLAC" and songs[0]["lossless"] is True and "kbps" not in songs[0]

"""What kind of audio a song's file is, for the listener's assistant ("should I buy a better copy of this?",
lookup.py): {"codec": "MP3", "lossless": False, "kbps": 192}. Each source says what it knows; a detail it
can't tell is left out, never guessed. Only a look at the library (`formats=True`) reads this: a show's
catalog has no place for it (protocol/catalog.schema.json).
"""

from __future__ import annotations

FORMAT = "file_format"  # where a look's tracks carry it

# What sources call an encoding (Plex's audioCodec, a file's ending): its name here, and whether it's
# lossless (None: it can be either).
CODECS: dict[str, tuple[str, bool | None]] = {
    "mp3": ("MP3", False),
    "mp2": ("MP2", False),
    "aac": ("AAC", False),
    "vorbis": ("Ogg Vorbis", False),
    "ogg": ("Ogg", False),
    "oga": ("Ogg", False),
    "opus": ("Opus", False),
    "mpc": ("Musepack", False),
    "ac3": ("AC-3", False),
    "flac": ("FLAC", True),
    "alac": ("ALAC", True),
    "wav": ("WAV", True),
    "aif": ("AIFF", True),
    "aiff": ("AIFF", True),
    "pcm": ("PCM", True),
    "ape": ("Monkey's Audio", True),
    "wv": ("WavPack", None),  # it has a lossy kind too
    "wavpack": ("WavPack", None),
    "tta": ("TTA", True),
    "shn": ("Shorten", True),
    "tak": ("TAK", True),
    "dsf": ("DSD", True),
    "dff": ("DSD", True),
    "wma": ("WMA", None),
    "wmav1": ("WMA", False),
    "wmav2": ("WMA", False),
    "wmapro": ("WMA Pro", False),
    "wmalossless": ("WMA Lossless", True),
}
# An .m4a or .wma ending covers a lossy and a lossless encoding; the bitrate tells which, except in between.
LOSSY_UP_TO, LOSSLESS_FROM = 330, 500  # kbps


def describe(codec, kbps=None, lossless: bool | None = None) -> dict | None:
    """A song's format, from what a source calls its encoding, its bitrate in kbps, and whether it's lossless
    where the source knows. None when the encoding isn't known. A lossless file's bitrate is left out: it says
    how much there is to pack, not how good it sounds."""
    if not isinstance(codec, str) or not (codec := codec.strip().lower().lstrip(".")):
        return None
    rate = round(kbps) if isinstance(kbps, int | float) and not isinstance(kbps, bool) else 0
    rate = rate if 0 < rate < 100_000 else 0
    if codec.startswith("dsd"):
        codec = "dsf"  # Plex's dsd_lsbf and its kin
    elif codec.startswith("pcm"):
        codec = "pcm"
    if codec in ("m4a", "wma") and lossless is None and rate:
        lossless = False if rate <= LOSSY_UP_TO else True if rate >= LOSSLESS_FROM else None
    if codec == "m4a":
        name, known = {True: "ALAC", False: "AAC"}.get(lossless, "AAC or ALAC"), None
    else:
        name, known = CODECS.get(codec, (codec.upper()[:20], None))
        if codec == "wma" and lossless:
            name = "WMA Lossless"
    if lossless is None:
        lossless = known
    out: dict = {"codec": name}
    if lossless is not None:
        out["lossless"] = lossless
    if rate and not lossless:
        out["kbps"] = rate
    return out


def put(track: dict | None, found: dict | None) -> None:
    """Note a track's format on it, when both are there."""
    if track is not None and found:
        track[FORMAT] = found

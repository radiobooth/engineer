"""Write NOTICES.txt for the packaged apps: what's inside besides Radio Booth, and the license texts.

Run by the release workflow (python packaging/notices.py [tag or commit] > NOTICES.txt) with the Python the
app is built from, since PyInstaller bundles that Python and its packages. LICENSE (the GPL) ships next to it.

Most texts come from what's installed: Python's LICENSE.txt and each package's own license files. FFmpeg and
the libraries PyAV bundles with it ship no license texts in PyAV's wheel, so theirs are kept in
`packaging/licenses/` (where each came from: its README.md). The build stops when the bundle holds a library
or FFmpeg feature this file doesn't know the license of, so a PyAV update can't quietly drop a notice.
"""

import platform
import re
import sys
import sysconfig
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))
from version_info import COPYRIGHT, SOURCE_URL, version  # noqa: E402

LICENSES = Path(__file__).parent / "licenses"
# The Python minor version python-incorporated.txt was taken from (CPython's Doc/license.rst). Another minor
# version may bundle other code: refresh the file (licenses/README.md says how), then this.
PYTHON_LICENSES_FOR = "3.13"


@dataclass(frozen=True)
class Part:
    name: str
    what: str
    license: str
    source: str
    texts: tuple[str, ...] = ()  # files in licenses/, printed in this part's section
    full: tuple[str, ...] = ()  # full license texts it refers to, printed once at the end
    libs: str = ""  # regex: the bundled library files (in PyAV's library folder) that are this part
    flags: tuple[str, ...] = ()  # FFmpeg's --enable-<flag> options that build this part in
    platforms: tuple[str, ...] = ()  # sys.platform values it's in (the Python it's built into), or all


# The libraries the Python from python-build-standalone (what uv installs, and so what the apps bundle) is
# built with, beyond what CPython's own license file covers.
PYTHON_PARTS = (
    Part(
        "Libraries in Python",
        "Code CPython includes (OpenSSL, expat, libffi, zlib, libmpdec and more).",
        "Various, below",
        "https://github.com/python/cpython",
        ("python-incorporated.txt",),
    ),
    Part(
        "HACL*",
        "Python's hashing (MD5, SHA-1, SHA-2, SHA-3).",
        "MIT",
        "https://github.com/hacl-star/hacl-star",
        ("hacl.txt",),
    ),
    Part("bzip2", "Python's bz2 module.", "bzip2-1.0.6", "https://sourceware.org/bzip2/", ("bzip2.txt",)),
    Part("XZ Utils (liblzma)", "Python's lzma module.", "0BSD", "https://tukaani.org/xz/", ("liblzma.txt",)),
    Part("SQLite", "Python's sqlite3 module.", "Public domain", "https://sqlite.org/", ("sqlite.txt",)),
    Part(
        "libedit",
        "Python's readline module on macOS.",
        "BSD-3-Clause",
        "https://thrysoee.dk/editline/",
        ("libedit.txt",),
        platforms=("darwin",),
    ),
    Part(
        "ncurses",
        "Terminal support for Python on macOS.",
        "X11",
        "https://invisible-island.net/ncurses/",
        ("ncurses.txt",),
        platforms=("darwin",),
    ),
)

FFMPEG_LIBS = r"(lib)?(avcodec|avdevice|avfilter|avformat|avutil|swresample|swscale)\b"

# What PyAV's FFmpeg build (https://github.com/PyAV-Org/pyav-ffmpeg) brings with it: each library as a file
# next to FFmpeg's, or built into FFmpeg (found by its --enable- option).
CODEC_PARTS = (
    Part(
        "LAME",
        "Encodes MP3 (one-file shows).",
        "LGPL-2.0-or-later",
        "https://github.com/basswood-io/lamer",
        ("lame.txt",),
        ("LGPL-2.1",),
        flags=("libmp3lame",),
    ),
    Part(
        "Opus",
        "Audio codec.",
        "BSD-3-Clause",
        "https://opus-codec.org/",
        ("opus.txt",),
        libs=r"libopus\b",
        flags=("libopus",),
    ),
    Part(
        "dav1d",
        "AV1 video decoder.",
        "BSD-2-Clause",
        "https://code.videolan.org/videolan/dav1d",
        ("dav1d.txt",),
        libs=r"libdav1d\b",
        flags=("libdav1d",),
    ),
    Part(
        "SVT-AV1",
        "AV1 video encoder.",
        "BSD-3-Clause-Clear, with the AOMedia Patent License 1.0",
        "https://gitlab.com/AOMediaCodec/SVT-AV1",
        ("svt-av1.txt",),
        libs=r"libSvtAv1Enc\b",
        flags=("libsvtav1",),
    ),
    Part(
        "libvpx",
        "VP8 and VP9 video codecs.",
        "BSD-3-Clause, with WebM's patent grant",
        "https://chromium.googlesource.com/webm/libvpx",
        ("libvpx.txt",),
        libs=r"libvpx\b",
        flags=("libvpx",),
    ),
    Part(
        "libwebp",
        "WebP images (with libsharpyuv).",
        "BSD-3-Clause, with WebM's patent grant",
        "https://chromium.googlesource.com/webm/libwebp",
        ("libwebp.txt",),
        libs=r"lib(webp|webpmux|sharpyuv)\b",
        flags=("libwebp",),
    ),
    Part(
        "VMAF",
        "Video quality measure.",
        "BSD-2-Clause-Patent",
        "https://github.com/Netflix/vmaf",
        ("vmaf.txt",),
        libs=r"libvmaf\b",
        flags=("libvmaf",),
    ),
    Part(
        "x264",
        "H.264 video encoder.",
        "GPL-2.0-or-later",
        "https://code.videolan.org/videolan/x264",
        ("x264.txt",),
        ("GPL-2.0",),
        libs=r"libx264\b",
        flags=("libx264",),
    ),
    Part(
        "x265",
        "H.265 video encoder.",
        "GPL-2.0-or-later",
        "https://bitbucket.org/multicoreware/x265_git",
        ("x265.txt",),
        ("GPL-2.0",),
        libs=r"libx265\b",
        flags=("libx265",),
    ),
    Part(
        "Intel VPL",
        "Intel video hardware support.",
        "MIT",
        "https://github.com/intel/libvpl",
        ("libvpl.txt",),
        libs=r"libvpl\b",
        flags=("libvpl",),
    ),
    Part(
        "NVIDIA codec headers",
        "NVIDIA video hardware support.",
        "MIT",
        "https://github.com/FFmpeg/nv-codec-headers",
        ("nv-codec-headers.txt",),
        flags=("nvenc", "nvdec"),
    ),
    Part(
        "AMD AMF headers",
        "AMD video hardware support.",
        "MIT",
        "https://github.com/GPUOpen-LibrariesAndSDKs/AMF",
        ("amf.txt",),
        flags=("amf",),
    ),
    Part(
        "zlib", "Compression.", "Zlib", "https://zlib.net/", ("zlib.txt",), libs=r"zlib1\b", flags=("zlib",)
    ),
    Part(
        "GNU libiconv",
        "Text encoding conversion (Windows).",
        "LGPL-2.1-or-later",
        "https://www.gnu.org/software/libiconv/",
        ("libiconv.txt",),
        ("LGPL-2.1",),
        libs=r"libiconv\b",
    ),
    Part(
        "GCC runtime libraries",
        "C and C++ runtime the Windows libraries are built with (libgcc, libstdc++).",
        "GPL-3.0-or-later with the GCC Runtime Library Exception 3.1",
        "https://gcc.gnu.org/",
        ("gcc-runtime.txt",),
        libs=r"lib(gcc_s_seh|stdc\+\+)(?=[-.])",
    ),
    Part(
        "winpthreads",
        "POSIX threads for Windows (mingw-w64).",
        "MIT and BSD-3-Clause",
        "https://www.mingw-w64.org/",
        ("winpthreads.txt",),
        libs=r"libwinpthread\b",
    ),
)

# FFmpeg --enable- options that don't build in anyone else's code: settings, or the operating system's own
# frameworks (not shipped in the app).
FFMPEG_OWN_FLAGS = {
    "shared", "static", "version3", "gpl", "cross-compile", "pic", "lto",
    "videotoolbox", "audiotoolbox", "mediafoundation",
}  # fmt: skip

# FFmpeg's license as it reports it, and the full text that goes with it (the GPL v3 is LICENSE already).
FFMPEG_LICENSES = {
    "LGPL version 3 or later": ("LGPL-3.0-or-later", ("LGPL-3.0",)),
    "LGPL version 2.1 or later": ("LGPL-2.1-or-later", ("LGPL-2.1",)),
    "GPL version 3 or later": ("GPL-3.0-or-later (see LICENSE)", ()),
    "GPL version 2 or later": ("GPL-2.0-or-later", ("GPL-2.0",)),
}

FULL_TEXTS = {
    "GPL-2.0": "GNU General Public License, version 2",
    "LGPL-2.1": "GNU Lesser General Public License, version 2.1 (also covers the Library GPL, version 2)",
    "LGPL-3.0": "GNU Lesser General Public License, version 3 (it adds to the GPL v3 in LICENSE)",
}


def python_license() -> str:
    """The license text that comes with this Python, wherever its build put it. A release can't ship
    without it, so its absence stops the build."""
    for p in (Path(sysconfig.get_path("stdlib")) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE.txt"):
        if p.is_file():
            return p.read_text(encoding="utf-8")  # a misencoded license stops the build too
    raise SystemExit(f"No LICENSE.txt for Python {platform.python_version()} at {sys.base_prefix}.")


def package_license(package: str, name: str) -> str:
    """A license file the installed package ships in its metadata (dist-info/licenses/)."""
    try:
        text = metadata.distribution(package).read_text(f"licenses/{name}")
    except metadata.PackageNotFoundError:
        text = None
    if not text:
        raise SystemExit(f"{package} isn't installed with its licenses/{name}: install the build group.")
    return text


def installed_version(package: str) -> str:
    """The version bundled: the one installed with the Python the app is built from."""
    return metadata.version(package)


@dataclass(frozen=True)
class FFmpeg:
    version: str
    license: str  # as FFmpeg reports it, e.g. "LGPL version 3 or later"
    flags: frozenset[str]  # its --enable- options
    libs: tuple[str, ...]  # the library files PyAV bundles (FFmpeg's and the rest)


def enabled(configuration: str) -> frozenset[str]:
    """FFmpeg's --enable- options, from its configuration line."""
    return frozenset(re.findall(r"--enable-([\w-]+)", configuration))


def bundled_ffmpeg() -> FFmpeg:
    """The FFmpeg in the installed PyAV, and the library files its wheel carries: av/.dylibs on macOS,
    av.libs next to av elsewhere."""
    import av
    from av import _core

    meta = _core.library_meta["libavcodec"]
    here = Path(av.__file__).parent
    libs = [p.name for d in (here / ".dylibs", here.parent / "av.libs") if d.is_dir() for p in d.iterdir()]
    return FFmpeg(
        _core.ffmpeg_version_info,
        meta["license"],
        enabled(meta["configuration"]),
        tuple(sorted(libs)),
    )


def codec_parts(ff: FFmpeg) -> list[Part]:
    """The parts this FFmpeg build brings with it. Stops the build on a library file or --enable- option
    nobody here knows the license of, or on a build that can't be shared at all."""
    if "nonfree" in ff.flags or ff.license not in FFMPEG_LICENSES:
        raise SystemExit(f"FFmpeg says its license is {ff.license!r}: an app with it can't be shared.")
    unknown = sorted(
        {lib for lib in ff.libs if not re.match(FFMPEG_LIBS, lib)}
        - {lib for p in CODEC_PARTS if p.libs for lib in ff.libs if re.match(p.libs, lib)}
    )
    known_flags = FFMPEG_OWN_FLAGS | {f for p in CODEC_PARTS for f in p.flags}
    unknown += sorted(f"--enable-{f}" for f in ff.flags - known_flags)
    if unknown:
        raise SystemExit(
            "PyAV bundles these, and packaging/notices.py doesn't know their licenses: "
            + ", ".join(unknown)
            + ". Add each to CODEC_PARTS with its license text in packaging/licenses/."
        )
    return [
        p
        for p in CODEC_PARTS
        if (p.libs and any(re.match(p.libs, lib) for lib in ff.libs)) or ff.flags & set(p.flags)
    ]


def section(title: str, body: str) -> str:
    return f"\n== {title} ==\n\n{body.rstrip()}\n"


def part_section(p: Part) -> str:
    head = f"{p.what}\nLicense: {p.license}. Source: {p.source}\n"
    if p.full:
        head += "Full license text: " + ", ".join(FULL_TEXTS[f] for f in p.full) + ", at the end.\n"
    texts = "".join("\n" + (LICENSES / t).read_text(encoding="utf-8") for t in p.texts)
    return section(p.name, head + texts)


def render(
    v: str | None = None,
    ref: str | None = None,
    ffmpeg: FFmpeg | None = None,
    python_version: str | None = None,
    plat: str = sys.platform,
) -> str:
    """`ref` is the tag or commit the app is built from (the tag v<version> unless given): a build that
    isn't a release names its commit, since no tag holds its code."""
    v = v or version()
    ref = ref or f"v{v}"
    python_version = python_version or platform.python_version()
    if not python_version.startswith(PYTHON_LICENSES_FOR + "."):
        raise SystemExit(
            f"The app bundles Python {python_version}, but packaging/licenses/python-incorporated.txt is "
            f"from Python {PYTHON_LICENSES_FOR}: refresh it (see packaging/licenses/README.md)."
        )
    ff = ffmpeg or bundled_ffmpeg()
    parts = codec_parts(ff)
    ff_license, ff_full = FFMPEG_LICENSES[ff.license]
    full = dict.fromkeys(["GPL-2.0", *ff_full, *(f for p in parts for f in p.full)])  # mutagen: GPL-2.0

    out = [
        f"Radio Booth {v}\n{COPYRIGHT}\n\n"
        "Radio Booth is free software: you can redistribute it and/or modify it under the terms of the\n"
        "GNU General Public License, version 3 or (at your option) any later version. It comes with\n"
        "ABSOLUTELY NO WARRANTY. See LICENSE.\n"
        f"Source code for this version: {SOURCE_URL}/tree/{ref}\n\n"
        "This app also contains the following, under their own licenses. The full texts of the GNU\n"
        "licenses they refer to are at the end (the GPL version 3 is LICENSE).\n",
        section(f"Python {python_version}", "The language Radio Booth is written in.\n\n" + python_license()),
    ]
    out += [part_section(p) for p in PYTHON_PARTS if not p.platforms or plat in p.platforms]
    out.append(
        section(
            f"PyInstaller {installed_version('pyinstaller')} bootloader",
            "Starts the app. GPL-2.0-or-later with the PyInstaller Bootloader Exception.\n\n"
            + package_license("pyinstaller", "COPYING.txt"),
        )
    )
    out.append(
        section(
            f"mutagen {installed_version('mutagen')}",
            "Reads music files' tags. Copyright the mutagen authors. GPL-2.0-or-later, used here under\n"
            "GPL-3.0-or-later (see LICENSE). Full license text: "
            f"{FULL_TEXTS['GPL-2.0']}, at the end.\nSource: https://github.com/quodlibet/mutagen",
        )
    )
    out.append(
        section(
            f"PyAV {installed_version('av')}",
            "Decodes and mixes music into one-file shows. BSD-3-Clause.\n"
            "Source: https://github.com/PyAV-Org/PyAV\n\n" + package_license("av", "LICENSE.txt"),
        )
    )
    ff_head = (
        f"Decodes and encodes audio, with the libraries below. License: {ff_license}.\n"
        "Source: https://ffmpeg.org/ (built by https://github.com/PyAV-Org/pyav-ffmpeg)\n"
    )
    if ff_full:
        ff_head += "Full license text: " + ", ".join(FULL_TEXTS[f] for f in ff_full) + ", at the end.\n"
    out.append(section(f"FFmpeg {ff.version}", ff_head + "\n" + (LICENSES / "ffmpeg.txt").read_text("utf-8")))
    out += [part_section(p) for p in parts]
    out += [section(FULL_TEXTS[f], (LICENSES / f"{f}.txt").read_text(encoding="utf-8")) for f in full]
    return "".join(out)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")  # the same file on Windows as elsewhere
    sys.stdout.write(render(ref=sys.argv[1] if len(sys.argv) > 1 else None))

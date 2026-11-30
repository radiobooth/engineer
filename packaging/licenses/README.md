# License texts for NOTICES.txt

`packaging/notices.py` builds each app's `NOTICES.txt` from what's installed (Python's `LICENSE.txt`, and the
license files PyAV and PyInstaller ship in their metadata) plus the texts here, for what ships without one:
FFmpeg and the libraries PyAV's wheels bundle with it, and the libraries the Python from
[python-build-standalone](https://github.com/astral-sh/python-build-standalone) is built with.

Where each came from (taken 2026-11-30, for PyAV 19.0.2, whose FFmpeg is pyav-ffmpeg 9.0.2-1, and Python 3.13):

| File | From |
| --- | --- |
| `ffmpeg.txt` | FFmpeg `LICENSE.md`, tag n9.0.2 |
| `GPL-2.0.txt`, `LGPL-2.1.txt`, `LGPL-3.0.txt` | FFmpeg `COPYING.GPLv2`, `COPYING.LGPLv2.1`, `COPYING.LGPLv3`, tag n9.0.2 |
| `lame.txt` | written from LAMER's `include/lame.h` header (tag v3.101.0; its `LICENSE` is the LGPL 2.1) |
| `opus.txt` | Opus `COPYING`, tag v1.6.1 |
| `dav1d.txt` | dav1d `COPYING`, tag 1.5.4 |
| `svt-av1.txt` | SVT-AV1 `LICENSE.md` and `PATENTS.md`, tag v4.2.0 |
| `libvpx.txt` | libvpx `LICENSE` and `PATENTS`, tag v1.17.0 |
| `libwebp.txt` | libwebp `COPYING` and `PATENTS`, tag v1.6.0 (libsharpyuv is part of libwebp) |
| `vmaf.txt` | VMAF `LICENSE`, tag v3.2.1 |
| `x264.txt`, `x265.txt` | written from the header of `x264.h` and `x265.h` (x265 tag 4.3); their `COPYING` is the GPL 2 |
| `libvpl.txt` | Intel VPL `LICENSE`, tag v2.16.0 |
| `nv-codec-headers.txt` | the license header of `include/ffnvcodec/nvEncodeAPI.h`, tag n13.0.19.0 |
| `amf.txt` | AMF `LICENSE.txt`, tag v1.5.2 |
| `zlib.txt` | zlib `LICENSE`, tag v1.3.1 |
| `libiconv.txt` | written from GNU libiconv's library license notice (LGPL 2.1 or later) |
| `gcc-runtime.txt` | GCC `COPYING.RUNTIME` (GCC Runtime Library Exception 3.1) |
| `winpthreads.txt` | mingw-w64 `mingw-w64-libraries/winpthreads/COPYING` |
| `python-incorporated.txt` | CPython `Doc/license.rst` from "Licenses and Acknowledgements for Incorporated Software" on, branch 3.13 |
| `hacl.txt` | the license header of CPython's `Modules/_hacl/Hacl_Hash_SHA2.c`, branch 3.13 |
| `bzip2.txt`, `liblzma.txt`, `sqlite.txt`, `libedit.txt`, `ncurses.txt` | python-build-standalone `LICENSE.<name>.txt` |

## When the build stops

- **"PyAV bundles these, and packaging/notices.py doesn't know their licenses"**: a PyAV update brought a new
  library file or FFmpeg `--enable-` option. Find it in pyav-ffmpeg's `scripts/pkg.py` (for the release PyAV's
  `scripts/ffmpeg-*.json` names), add its license text here and a `Part` for it in `CODEC_PARTS`.
- **"refresh it"**: the apps moved to another Python minor version. Take `python-incorporated.txt` again from
  that version's `Doc/license.rst`, check python-build-standalone's `LICENSE.*.txt` for new libraries, and
  update `PYTHON_LICENSES_FOR` in `notices.py`.

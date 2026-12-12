# Packaging

Files the release workflow uses to build the double-click apps.

- `booth.ico`: the Windows app icon, from the Radio Booth brand (the college radio flyer): the mark (a pair of
  beamed eighth notes inside a speech bubble) on flyer yellow, with rounded corners. It simplifies as it
  shrinks, as the brand says: no pink misprint below 128 px, heavier lines at 24 to 40 px, and at 16 and 20 px
  a solid bubble with the notes cut out.
- `version_info.py`: writes the Windows file details (name "Radio Booth", version from `radiobooth`), and
  holds the copyright line the apps use.
- `notices.py`: writes `NOTICES.txt`: the copyright, where the source is, and the license texts of everything
  bundled in the apps (Python and the libraries it's built with, the PyInstaller bootloader, mutagen, PyAV, and
  FFmpeg with the libraries PyAV builds it with). It goes inside each program with `LICENSE`, in the Mac app's
  Resources, and next to the downloads; Radio Booth's page serves it at `/licenses` (the **Licenses** link) and
  `booth license` prints it. Texts the installed packages don't carry are in `licenses/` (sources in its
  README). The build stops when PyAV bundles a library or FFmpeg option it has no license for.
- `booth.icns`: the Mac app icon, from the same brand: the 1024 icon drawn on Apple's icon grid (an 824 px
  rounded square with a soft shadow), simplifying the same way at 64 px and below.
- `macos/launcher.c`: the Mac app's main program. Built for both chips in one file; it starts the Booth
  program for the Mac it's on (`booth-arm64` or `booth-x86_64`, from two release runners).
- `mac_app.py`: puts `Radio Booth.app` together from those (Info.plist, icon, programs). The workflow then
  signs it (with the Developer ID once set up, else ad hoc) and zips it with `ditto`. How the app behaves
  once opened is in `src/radiobooth/macapp.py`.
- `signing.py`: decides whether a run signs each app, from the `signing` environment's settings.
- `macos/import_certificate.sh` and `macos/notarize.sh`: the Mac app's Developer ID signing and notarization.

Signing is built into the workflow and switches on once its certificates and settings are added (how, in
`docs/signing.md`). Until then the Mac app is signed ad hoc, so macOS asks once before opening it (System
Settings > Privacy & Security > Open Anyway), and the Windows app isn't signed, so SmartScreen warns.

## How the apps run

Neither app has a window of its own. Opened, Booth starts in the background and opens its page in the
browser (`src/radiobooth/web.py`, served on 127.0.0.1 only); opened again, it just opens that page. The
Windows build is made with `--noconsole`, so its messages go to `booth.log` next to the config file. Both
apps update themselves from GitHub releases (`src/radiobooth/update.py`): the release workflow publishes
`SHA256SUMS` with the downloads, and an app installs only a download that matches it.

#!/bin/bash
# Sends the signed Radio Booth.app to Apple's notary service, waits for its answer, and staples the ticket to
# the app, so a Mac opens it without asking even when it's offline.
#
#     packaging/macos/notarize.sh "dist/Radio Booth.app"
#
# Run by the release workflow on a Mac with the App Store Connect API key in MACOS_NOTARY_KEY (the .p8 file's
# text), MACOS_NOTARY_KEY_ID and MACOS_NOTARY_ISSUER_ID. See docs/signing.md for making the key.
set -euo pipefail

app="$1"
key="$RUNNER_TEMP/notary-key.p8"
zip="$RUNNER_TEMP/notarize.zip"
trap 'rm -f "$key" "$zip"' EXIT

printf '%s\n' "$MACOS_NOTARY_KEY" > "$key"
auth=(--key "$key" --key-id "$MACOS_NOTARY_KEY_ID" --issuer "$MACOS_NOTARY_ISSUER_ID")

# The notary service takes a zip, a disk image or an installer, not an app folder.
ditto -c -k --keepParent "$app" "$zip"
# Usually a few minutes. The status in the answer decides, not notarytool's exit code.
answer=$(xcrun notarytool submit "$zip" "${auth[@]}" --wait --timeout 1h --output-format json) || true
echo "$answer"
field() {
  printf '%s' "$answer" | python3 -c "import json, sys; print(json.load(sys.stdin).get('$1', ''))" 2>/dev/null || true
}
id=$(field id)
status=$(field status)
if [ "$status" != Accepted ]; then
  echo "::error::Apple's notary service answered \"$status\" for the Mac app; its log follows"
  [ -n "$id" ] && xcrun notarytool log "$id" "${auth[@]}"
  exit 1
fi

xcrun stapler staple "$app"
xcrun stapler validate "$app"
# What Gatekeeper will say on a listener's Mac: "accepted, source=Notarized Developer ID".
spctl --assess --type execute --verbose=4 "$app" 2>&1 | tee "$RUNNER_TEMP/spctl.txt"
grep -q "source=Notarized Developer ID" "$RUNNER_TEMP/spctl.txt"

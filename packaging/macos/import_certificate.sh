#!/bin/bash
# Puts the Developer ID Application certificate in a keychain of this job's own, so codesign can use it, and
# writes its identity (the certificate's SHA-1, which codesign takes in place of its name) to $GITHUB_OUTPUT.
#
# Run by the release workflow on a Mac with MACOS_CERTIFICATE_P12 (the .p12 export, base64) and
# MACOS_CERTIFICATE_PASSWORD (its password) set. See docs/signing.md for making both.
set -euo pipefail

keychain="$RUNNER_TEMP/signing.keychain-db"
password=$(uuidgen)  # only this job ever opens the keychain
p12="$RUNNER_TEMP/certificate.p12"
trap 'rm -f "$p12"' EXIT

printf '%s' "$MACOS_CERTIFICATE_P12" | base64 --decode > "$p12"
security create-keychain -p "$password" "$keychain"
security set-keychain-settings -lut 21600 "$keychain"  # stays unlocked for the whole job
security unlock-keychain -p "$password" "$keychain"
security import "$p12" -k "$keychain" -f pkcs12 -P "$MACOS_CERTIFICATE_PASSWORD" -T /usr/bin/codesign
# Lets codesign use the key without a dialog box asking (there's no one to click it).
security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$password" "$keychain" >/dev/null
# codesign finds identities only in keychains on the search list: add this one, keep the others.
# shellcheck disable=SC2046
security list-keychains -d user -s "$keychain" $(security list-keychains -d user | tr -d '"')

identity=$(security find-identity -v -p codesigning "$keychain" | awk '/"Developer ID Application: / {print $2; exit}')
if [ -z "$identity" ]; then
  echo "::error::MACOS_CERTIFICATE_P12 holds no valid Developer ID Application certificate with its key"
  security find-identity -v -p codesigning "$keychain"
  exit 1
fi
security find-identity -v -p codesigning "$keychain" | grep "$identity"
echo "identity=$identity" >> "$GITHUB_OUTPUT"

# Signing the apps

For developers. How the release workflow signs the two double-click apps, and the one-time setup that
switches it on. Until that setup is done, the workflow builds them unsigned, exactly as before: the Mac app is
signed ad hoc (listeners click **Open Anyway** once) and the Windows app not at all (SmartScreen warns).

| App | Signed with | Done in `release.yml` |
| --- | --- | --- |
| `RadioBooth-macOS.zip` | Apple Developer ID Application certificate, hardened runtime, then notarized by Apple and the ticket stapled to the app | `build` (each chip's program, by PyInstaller), `mac-app` (the app, then `packaging/macos/notarize.sh`) |
| `RadioBooth-Windows.exe` | Azure Artifact Signing (formerly Trusted Signing), certificate in Radio Booth LLC's name, timestamped | `build` (Windows), after PyInstaller |

Each app is signed before the workflow's own checks run it (`--version` and the render check), so those
checks test the program as listeners get it, and before `SHA256SUMS` is made, so self-updates check the
signed file.

## When it signs

`packaging/signing.py` decides, for each app on its own runner:

- **All of an app's settings are there:** that app is signed. A failure to sign stops the run.
- **None are:** that app is built unsigned, with a notice on the run.
- **Some are:** the run stops and names what's missing, so a typo can't quietly ship an unsigned app.
- **`SIGNING_REQUIRED` is `true`:** a release (not a build-only run) also stops when an app would go out
  unsigned. Set it once both apps have been signed for real (step 4 below).

The settings live in a GitHub environment named `signing`. Only runs from `main` or a `v*` tag use it; a run
started by hand from any other branch gets no environment and builds unsigned.

## 0. Allow the two Azure actions

radiobooth/engineer runs only actions from radiobooth, from GitHub, and those on its own allow list (until now
just `astral-sh/setup-uv@*`), and a workflow naming any other doesn't start at all. Windows signing uses two of
Microsoft's, so add them first, in the repository's **Settings > Actions > General > Actions permissions** >
*Allow or block specified actions and reusable workflows*, pinned to the commits `release.yml` uses, after the
line already there:

```
astral-sh/setup-uv@*,
azure/login@a641126d1b8aa4d1fa005f4f92df94a3a4c4c906,
azure/artifact-signing-action@c7ab2a863ab5f9a846ddb8265964877ef296ee82,
```

Bumping either action later means updating this list too.

## 1. The `signing` environment

In radiobooth/engineer, **Settings > Environments > New environment**, name `signing`. Make it before the
first run from `main` after this change lands (a run would otherwise create it with no rules).

- **Deployment branches and tags:** *Selected branches and tags*, then add the branch rule `main` and the tag
  rule `v*`.
- No required reviewers: releases are started by hand already, and a reviewer would hold every build job.

Each setting below goes in this environment: **secrets** under *Environment secrets*, **variables** under
*Environment variables* (they're IDs and names, not secrets).

## 2. Mac: Developer ID and notarization

Needs the Apple Developer Program membership for Radio Booth LLC to be active (enrollment accepted, agreement
accepted, fee paid), signed in as the Account Holder (thomas@radiobooth.fm): only the Account Holder can make a
Developer ID certificate.

### The certificate

A Mac isn't needed: OpenSSL makes the request and the `.p12` on any computer. In an empty folder that isn't a
git checkout:

```sh
openssl genrsa -out developer-id.key 2048
openssl req -new -key developer-id.key -out developer-id.csr \
  -subj "/emailAddress=thomas@radiobooth.fm/CN=Radio Booth LLC/C=US"
```

1. [developer.apple.com/account](https://developer.apple.com/account) > **Certificates, IDs & Profiles** >
   **Certificates** > **+** > **Developer ID Application**, profile type **G2 Sub-CA**, upload
   `developer-id.csr`, then download the certificate (`developerID_application.cer`).
2. Download Apple's **Developer ID - G2** intermediate certificate (`DeveloperIDG2CA.cer`) from
   [apple.com/certificateauthority](https://www.apple.com/certificateauthority/), so the `.p12` carries the
   whole chain.
3. Put the certificate, the chain and the key in one `.p12`, with a long random password. `-legacy` keeps it
   in the format macOS's `security import` reads on every macOS version:

   ```sh
   openssl x509 -inform DER -in developerID_application.cer -out developer-id.pem
   openssl x509 -inform DER -in DeveloperIDG2CA.cer -out developer-id-g2.pem
   openssl pkcs12 -export -legacy -inkey developer-id.key -in developer-id.pem \
     -certfile developer-id-g2.pem -name "Radio Booth LLC Developer ID" -out developer-id.p12
   base64 < developer-id.p12 | tr -d '\n' > developer-id.p12.b64
   ```

4. Secrets: `MACOS_CERTIFICATE_P12` = the contents of `developer-id.p12.b64`, `MACOS_CERTIFICATE_PASSWORD` = the
   password.
5. Keep `developer-id.p12` and its password in Bitwarden, then delete the folder. Apple allows only a few
   Developer ID certificates per team, and the certificate lasts 5 years: note its expiry date with the other
   renewals.

The certificate's name, "Developer ID Application: Radio Booth LLC (TEAMID)", is what Macs show as the app's
developer.

### The notary key

Apple's notary service is used with an App Store Connect API key, not an Apple Account password.

1. [App Store Connect](https://appstoreconnect.apple.com) > **Users and Access** > **Integrations** > **App
   Store Connect API** > **Team Keys** > **+**. Name it `engineer-notary`, access **Developer**.
2. Download the key (`AuthKey_XXXXXXXXXX.p8`): Apple offers it only once.
3. Secrets: `MACOS_NOTARY_KEY` = the whole text of the `.p8` file (the `-----BEGIN PRIVATE KEY-----` lines
   included), `MACOS_NOTARY_KEY_ID` = the key's ID, `MACOS_NOTARY_ISSUER_ID` = the Issuer ID shown above the
   key list.
4. Keep the `.p8` in Bitwarden. The key doesn't expire; revoke it there if it's ever exposed.

### What the workflow does with them

- `packaging/macos/import_certificate.sh` puts the certificate in a keychain of the job's own.
- In each `build` job, PyInstaller signs `booth` and every library packed inside it with the certificate and
  the hardened runtime, timestamped. No entitlements: Booth needs none, and the workflow's checks run the
  signed program, so one it needed would show up there first.
- `mac-app` signs the launcher and the app around the two programs, checks every part is Developer ID signed,
  sends the app to Apple's notary service and waits (usually minutes), staples the ticket, and checks
  Gatekeeper answers "Notarized Developer ID". If Apple refuses, its log is printed in the run.

## 3. Windows: Azure Artifact Signing

Needs the identity validation in the `radiobooth` Artifact Signing account (resource group
`radiobooth-signing`, East US) to say **Completed**.

### The certificate profile

In the Azure portal, the `radiobooth` account > **Certificate profiles** > **Create** > **Public Trust**.
Name it `radiobooth-public`, pick the completed identity validation, create. Azure makes and renews its
short-lived certificates by itself: nothing to download or keep.

### Sign-in from GitHub, with no stored password

The workflow signs in to Azure as an app registration that trusts radiobooth/engineer's `signing` environment
(OpenID Connect), and that may only sign.

1. **Microsoft Entra ID** > **App registrations** > **New registration**: name `radiobooth-engineer-release`,
   single tenant, no redirect URI. Note its **Application (client) ID** and **Directory (tenant) ID**.
2. In it, **Certificates & secrets** > **Federated credentials** > **Add credential**, scenario **GitHub
   Actions deploying Azure resources**: organization `radiobooth`, repository `engineer`, entity type
   **Environment**, environment `signing`. GitHub sends this repository's subject in its immutable form
   (the repository was renamed after 2026-07-15), so the portal also asks for the organization ID
   (`351797618`) and repository ID (`1443796831`), and the subject shown must be
   `repo:radiobooth@351797618/engineer@1443796831:environment:signing`. The repository's **Settings > Actions >
   OIDC** page shows the prefix GitHub uses. No client secret.
3. The `radiobooth` Artifact Signing account > **Access control (IAM)** > **Add role assignment** > **Artifact
   Signing Certificate Profile Signer** (older portals: *Trusted Signing Certificate Profile Signer*) >
   members: *User, group, or service principal*, search for `radiobooth-engineer-release`. Nothing else: no
   subscription roles (the workflow signs in with no subscription).

### Variables

| Variable | Value |
| --- | --- |
| `AZURE_CLIENT_ID` | the app registration's Application (client) ID |
| `AZURE_TENANT_ID` | its Directory (tenant) ID |
| `AZURE_SIGNING_ENDPOINT` | `https://eus.codesigning.azure.net/` (the account's region, East US; its overview page shows the Account URI) |
| `AZURE_SIGNING_ACCOUNT` | `radiobooth` |
| `AZURE_CERTIFICATE_PROFILE` | `radiobooth-public` |

A signed `booth.exe` shows "Radio Booth LLC" under **Properties > Digital Signatures**, and Windows names it as
the publisher. SmartScreen may still warn about a new download for a while: its reputation builds from signed
downloads over the first weeks, and doesn't move between certificates.

## 4. Check it, then require it

1. **Actions > Release > Run workflow** on `main`, "release" empty: a build-only run. Each app's logs say
   whether it was signed. Mac and Windows can be switched on one at a time.
2. Download `RadioBooth-macOS.zip` and `RadioBooth-Windows.exe` from the run's artifacts and open each on a
   real computer: the Mac app should open with no **Open Anyway** step (macOS only asks "downloaded from the
   internet, open it?"), and the Windows file should show Radio Booth LLC as its signer.
3. Add the variable `SIGNING_REQUIRED` = `true` to the `signing` environment, so no release can go out
   unsigned from then on.

The first signed release also needs:

- A line in its `CHANGELOG.md` section, for listeners: the apps are now signed, so they open without the extra
  steps.
- The Mac setup steps in `README.md` and `docs/getting-started.md` without **Open Anyway**, and
  `packaging/README.md`'s note on the unsigned Mac app removed. Keep the Windows "More info > Run anyway" step
  until SmartScreen stops warning about new downloads (see above), then drop it too.

## Costs and renewals

- Apple Developer Program: $99 a year. The Developer ID certificate lasts 5 years; a new one goes in
  `MACOS_CERTIFICATE_P12` the same way. Apps signed and notarized before it expires keep opening.
- Azure Artifact Signing Basic: billed monthly, with a monthly signature allowance far above a release a week
  (each run signs one file). Identity validation is renewed in the portal when Azure asks.

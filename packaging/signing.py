"""Decide whether this release workflow job signs the app it builds.

Run by the release workflow on each app's runner, with the signing settings in the environment:

    python packaging/signing.py macOS      (or Windows)

It writes `sign=true` or `sign=false` to $GITHUB_OUTPUT. Signing is on once every setting for that app is
there (docs/signing.md says where each comes from), and off while none are, so the workflow builds unsigned
apps until the certificates exist. It stops the job instead when only some settings are there (a typo or a
missing secret shouldn't quietly ship an unsigned app), and, once SIGNING_REQUIRED is "true", when a release
(RELEASE set to its tag) would go out unsigned.
"""

import os
import sys

# Secrets (MACOS_*) and variables (AZURE_*) of the "signing" environment, for each app.
SETTINGS = {
    "macOS": (
        "MACOS_CERTIFICATE_P12",
        "MACOS_CERTIFICATE_PASSWORD",
        "MACOS_NOTARY_KEY",
        "MACOS_NOTARY_KEY_ID",
        "MACOS_NOTARY_ISSUER_ID",
    ),
    "Windows": (
        "AZURE_CLIENT_ID",
        "AZURE_TENANT_ID",
        "AZURE_SIGNING_ENDPOINT",
        "AZURE_SIGNING_ACCOUNT",
        "AZURE_CERTIFICATE_PROFILE",
    ),
}


class SigningError(Exception):
    pass


def decide(app: str, env: dict[str, str]) -> bool:
    """True to sign `app` ("macOS" or "Windows"), False to build it unsigned; SigningError to stop."""
    names = SETTINGS[app]
    missing = [n for n in names if not env.get(n, "").strip()]
    if missing and len(missing) < len(names):
        raise SigningError(f"{app} signing is half set up; missing: {', '.join(missing)}")
    if not missing:
        return True
    release = env.get("RELEASE", "").strip()
    if release and env.get("SIGNING_REQUIRED", "").strip().lower() == "true":
        raise SigningError(f"{release} would ship an unsigned {app} app, and SIGNING_REQUIRED is true")
    return False


def main() -> None:
    app = sys.argv[1]
    try:
        sign = decide(app, dict(os.environ))
    except SigningError as e:
        print(f"::error::{e} (see docs/signing.md)")
        sys.exit(1)
    if not sign:
        print(f"::notice::{app} app not signed: its signing settings aren't set")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        out.write(f"sign={'true' if sign else 'false'}\n")


if __name__ == "__main__":
    main()

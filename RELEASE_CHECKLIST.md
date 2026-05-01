# Release Checklist

Use this checklist before publishing or tagging a release of this project.

## Repo Hygiene

- Confirm no real `config.json` files are committed.
- Confirm no API keys, shared secrets, session ids, device ids, or local IPs are present in tracked files.
- Confirm `.gitignore` is present and covers local config, runtime cache, venvs, and logs.
- Confirm example config files still use placeholder values only.

## Docs

- Verify [README.md](./README.md) matches the current code paths.
- Verify the Pi Zero and Pi 400 setup sections are still accurate.
- Verify the USB scanner notes still match supported hardware behavior.
- Verify systemd service files are documented as templates, not universal defaults.
- Verify sound-file attribution is still correct if the success sound feature remains enabled.

## Functional Checks

- Pi Zero:
  - Install dependencies in a fresh venv.
  - Confirm the scanner can read a QR/barcode and send the URL.
  - Confirm the preview/status reporting works if using a camera backend.
- Pi 400:
  - Install dependencies in a fresh venv.
  - Confirm the receiver starts and serves `/health`.
  - Confirm a previously downloaded video is found quickly via the media index.
  - Confirm a new URL downloads, appears in Jellyfin, and attempts playback on the target TV.

## Security Checks

- Confirm the project is described as trusted-LAN software, not public-internet software.
- Confirm receiver auth still uses a shared secret and that no secrets are hard-coded.
- Confirm request size limits remain enabled on the Flask receiver.
- Confirm preview uploads still validate expected content type.
- Confirm sound playback still uses explicit executable/path fields rather than free-form shell command execution.

## Release Notes

- Summarize notable behavior changes since the previous version.
- Call out any new dependency requirements.
- Mention any manual configuration changes users need to make when upgrading.

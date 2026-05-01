# Security Policy

## Supported Use

This project is intended for use on a trusted local network between devices you control.

It is not designed to be exposed directly to the public internet. If you deploy it outside a trusted LAN, you should add stronger authentication, transport security, and network restrictions.

## Secrets

Do not commit any of the following to Git:

- `config.json`
- Jellyfin API keys
- shared secrets
- device ids tied to your environment
- cookies files used by `yt-dlp`

Use the example config files in this repository as templates only.

## Reporting Security Issues

If you discover a security issue in this project:

1. Do not open a public issue containing secrets or exploit details.
2. Provide a short private description of the issue, the likely impact, and the affected file or feature.
3. Include reproduction steps only if they can be shared safely.

If you are maintaining your own fork, review:

- Flask receiver authentication behavior
- local file path handling
- media download command execution
- device/service permissions on the Pi Zero and Pi 400

## Operational Notes

- The receiver uses a shared-secret header for authentication.
- The project assumes the network between the Pi Zero and Pi 400 is trusted.
- The project may invoke local tools such as `yt-dlp`, `ffmpeg`, `rpicam-still`, and `aplay`; keep those dependencies updated on deployed systems.

# Pi QR to Jellyfin Bridge
# written with OpenAI Codex, Tracy Bruce May 2026. tracybruce.net
# This project is my version of implementing Gary Dupont's scanner system. See his site - https://guydupont.leaflet.pub/3mfimqfm3a22x

This project connects two Raspberry Pis:

1. A `Pi Zero 2` scans a QR code that contains a URL.
2. The `Pi 400` receives the URL, downloads the media with `yt-dlp`, stores it in a Jellyfin library, refreshes Jellyfin, and tells a TV client to play it.

The repository is set up for public use. Machine-specific values such as API keys, local paths, and shared secrets belong in local `config.json` files and are excluded from Git with `.gitignore`.

This project is intended for a trusted local network. Do not expose the receiver directly to the public internet without adding stronger authentication, transport security, and network restrictions.

## Files

- `pi_zero_scanner.py`: Pi Zero camera scanner and URL sender.
- `pi400_receiver.py`: Pi 400 receiver, downloader, Jellyfin refresher, and remote player.
- `jellyfin_list_sessions.py`: helper to discover controllable Jellyfin sessions and device ids.
- `config.pi-zero.example.json`: example config for the Pi Zero 2 scanner.
- `config.pi400.example.json`: example config for the Pi 400 receiver.
- `pi-zero-scanner.service`: optional systemd service for the Pi Zero.
- `pi400-receiver.service`: optional systemd service for the Pi 400.
- `requirements.txt`: Python dependencies.

## What To Copy Where

Pi Zero 2 needs:
- `pi_zero_scanner.py`
- `requirements.txt`
- `config.pi-zero.example.json` copied to `config.json`
- optionally `pi-zero-scanner.service`

Pi 400 needs:
- `pi400_receiver.py`
- `jellyfin_list_sessions.py`
- `requirements.txt`
- `config.pi400.example.json` copied to `config.json`
- optionally `pi400-receiver.service`

## Install

On each Pi:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

On the Pi 400, also install:

```bash
sudo apt update
sudo apt install -y yt-dlp ffmpeg
```

If your Pi Zero uses a Raspberry Pi camera module, make sure `rpicam-still` works on that device.
If your Pi Zero uses a USB barcode scanner such as the Netum L8 Pro in wired USB mode, make sure the scanner is configured to act as a USB keyboard/HID device and sends an Enter terminator after each scan.

## Pi Zero Config

Create `config.json` from `config.pi-zero.example.json`.

The Pi Zero config should only contain scanner-side settings:

- `shared_secret`: must match the Pi 400 config exactly.
- `scanner.input_backend`: use `usb_hid_scanner` for a USB scanner or keep a camera-based backend for camera QR reading.
- `scanner.receiver_url`: full URL of the Pi 400 receiver, for example `http://pi400.local:8787/enqueue`.
- `scanner.device_name_contains`: substring used to locate the USB scanner input device, for example `Netum`.
- `scanner.device_path`: optional explicit Linux input device path such as `/dev/input/event3`.
- `scanner.barcode_terminator_key`: keycode that marks the end of a scan, usually `KEY_ENTER`.
- `scanner.camera_backend`: `rpicam` for a Pi camera module, `opencv` for a USB webcam.
- `scanner.scan_cooldown_seconds`: duplicate scan debounce window.
- `scanner.preview_upload_seconds`: how often the Pi Zero uploads preview frames to the Pi 400 status page.
- `scanner.capture_width`, `scanner.capture_height`, `scanner.rpicam_timeout_ms`: camera capture settings.
- `scanner.autofocus_mode`, `scanner.autofocus_range`, `scanner.lens_position`: only useful on autofocus-capable Pi camera modules such as Camera Module 3.

Example Pi Zero workflow:

```bash
cp config.pi-zero.example.json config.json
python3 pi_zero_scanner.py
```

For a Netum L8 Pro in USB mode, the default example config already assumes `usb_hid_scanner`. If the scanner is not detected automatically, set `scanner.device_path` to the exact `/dev/input/event*` device for the scanner.

## Pi 400 Config

Create `config.json` from `config.pi400.example.json`.

The Pi 400 config should contain receiver, download, and Jellyfin settings:

- `shared_secret`: must match the Pi Zero config exactly.
- `receiver.host`: usually `0.0.0.0`.
- `receiver.port`: default `8787`.
- `receiver.max_content_length_bytes`: maximum accepted request size for preview uploads and API posts.
- `receiver.success_sound_player`: audio player used for the success sound, usually `aplay`.
- `receiver.success_sound_path`: local path to the success sound file on the Pi 400.
- `downloads.ytdlp_path`: `yt-dlp` path. Leave as `yt-dlp` if it is on PATH, or set a full path if needed.
- `downloads.ytdlp_format`: preferred yt-dlp format selector.
- `downloads.force_tv_safe_mp4`: re-encode new downloads to a more TV-friendly H.264/AAC MP4.
- `downloads.library_path`: folder that Jellyfin is actually watching.
- `downloads.archive_path`: optional yt-dlp archive file location.
- `downloads.media_index_path`: JSON cache used to speed up repeat scans by video id.
- `downloads.use_download_archive`: usually `false`, because the filename/video-id check already avoids repeat downloads.
- `downloads.cookie_file`: optional cookies file for sources that require authentication.
- `downloads.extra_ytdlp_args`: optional extra yt-dlp arguments.
- `downloads.jellyfin_index_timeout_seconds`: how long to wait for Jellyfin to index a newly downloaded file.
- `downloads.jellyfin_refresh_settle_seconds`: short delay after asking Jellyfin to refresh.
- `downloads.pre_play_delay_seconds`: small delay before switching the TV client to the new item.
- `downloads.post_start_watchdog_seconds`: how long to keep checking playback after the switch.
- `jellyfin.server_url`: Jellyfin base URL, often `http://127.0.0.1:8096` when Jellyfin runs on the Pi 400.
- `jellyfin.api_key`: Jellyfin API key created in the admin dashboard.
- `jellyfin.user_id`: Jellyfin internal user id, not the username.
- `jellyfin.target_device_id`: preferred way to target the TV client.
- `jellyfin.target_session_id` / `jellyfin.target_client_name_contains`: optional alternatives for targeting a session.

Example Pi 400 workflow:

```bash
cp config.pi400.example.json config.json
python3 pi400_receiver.py
```

## Find The TV Session

Open the Jellyfin app on the TV, then on the Pi 400 run:

```bash
python3 jellyfin_list_sessions.py
```

Use the returned `device_id` as `jellyfin.target_device_id` in the Pi 400 config.

## Status Page

When the Pi 400 receiver is running, open:

```text
http://pi400.local:8787/
```

The page shows:
- queue size and download status
- recent scan events
- bridge errors
- the latest camera preview uploaded by the Pi Zero

Health check:

```bash
curl http://127.0.0.1:8787/health
```

## Camera Notes

For a Pi camera module on the Pi Zero, `rpicam` is usually the right choice.

If you want to verify the camera outside Python:

```bash
rpicam-still --nopreview --no-raw --timeout 1000 --output test.jpg
```

If that fails, fix the camera setup before troubleshooting the scanner code.

## USB Scanner Notes

For a USB scanner such as the Netum L8 Pro:

- use `scanner.input_backend: "usb_hid_scanner"`
- keep the scanner in a USB keyboard/HID style mode
- configure the scanner to send an Enter suffix after each scan
- if your Pi user cannot read `/dev/input/event*`, add it to the `input` group or run the scanner service with appropriate permissions

The scanner path in this project is designed around the Netum behaving like a keyboard-style HID device over USB, which matches the manual's wired USB keyboard-oriented settings.

## Jellyfin Notes

- Downloaded files are renamed to `first15chars-videoid.ext`, for example `nevergonnagiveu-dQw4w9WgXcQ.mp4`.
- The Pi 400 keeps a small JSON index of known video ids to speed up repeat scans.
- The Pi 400 first tries to detect already-downloaded YouTube items by parsing the video id directly from the URL, which avoids an unnecessary `yt-dlp` metadata call.
- Some TV clients are still inconsistent with remote-control playback. A `target_device_id` is usually the most reliable option.

## Optional Systemd Services

Copy the matching service file to `/etc/systemd/system/` on each Pi, then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now pi400-receiver.service
```

or:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now pi-zero-scanner.service
```

Edit the service files before use if your project path, user, or venv location differs from the defaults.

## Practical Limitations

- Some sites require cookies or custom yt-dlp arguments.
- Not every Jellyfin client responds reliably to remote play commands.
- Some TV clients handle VP9/AV1 poorly, which is why the default config prefers H.264/AAC MP4 output.
- Playlist URLs are treated as single-item downloads because the code uses `--no-playlist`.
- The receiver uses a shared-secret header for authentication, which is fine for a trusted LAN but is not a substitute for full internet-facing auth and TLS.

# din-ding.wav by Daenn -- https://freesound.org/s/159158/ -- License: Creative Commons 0
# written with OpenAI Codex May 2026. Tracy Bruce
# This project is my version of implementing Gary Dupont's YouTube scanner system. See his site - https://guydupont.leaflet.pub/3mfimqfm3a22x

import hmac
import json
import logging
import os
import queue
import re
import threading
from collections import deque
from html import escape
from io import BytesIO
import subprocess
import time
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

import requests
from flask import Flask, jsonify, request, send_file


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
LOGGER = logging.getLogger("pi400-receiver")


def load_config():
    config_path = Path(os.environ.get("QR_JF_CONFIG", Path(__file__).with_name("config.json")))
    with config_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def is_probable_url(value: str) -> bool:
    try:
        parsed = urlparse(value.strip())
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def play_success_sound():
    receiver_config = CONFIG.get("receiver", {})
    sound_path = str(receiver_config.get("success_sound_path", "")).strip()
    player = str(receiver_config.get("success_sound_player", "aplay")).strip() or "aplay"
    if not sound_path:
        return
    try:
        subprocess.Popen([player, sound_path])
    except Exception:
        LOGGER.warning("Failed to play success sound with %s %s", player, sound_path, exc_info=True)


class JellyfinRemote:
    def __init__(self, config: dict):
        self.server_url = config["server_url"].rstrip("/")
        self.user_id = config["user_id"]
        self.session = requests.Session()
        self.session.headers.update(
            {
                "X-Emby-Token": config["api_key"],
                "Content-Type": "application/json",
            }
        )
        self.target_session_id = config.get("target_session_id", "")
        self.target_device_id = config.get("target_device_id", "")
        self.target_name_contains = config.get("target_client_name_contains", "").lower()

    def refresh_library(self):
        response = self.session.post(f"{self.server_url}/Library/Refresh", timeout=30)
        response.raise_for_status()

    @staticmethod
    def _normalize_path(value: str | Path) -> str:
        return os.path.normcase(os.path.normpath(str(value)))

    def find_item_by_path(self, media_path: Path) -> Optional[str]:
        stem = media_path.stem
        extracted_item_id = stem.rsplit("-", 1)[-1] if "-" in stem else stem
        params = {
            "Recursive": "true",
            "Fields": "Path",
            "SearchTerm": stem,
            "IncludeItemTypes": "Movie,Episode,Video",
            "Limit": "20",
        }
        response = self.session.get(
            f"{self.server_url}/Users/{self.user_id}/Items",
            params=params,
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        target_path = self._normalize_path(media_path)
        target_name = media_path.name.casefold()

        for item in payload.get("Items", []):
            item_path = item.get("Path")
            if not item_path:
                continue
            normalized_item_path = self._normalize_path(item_path)
            if normalized_item_path == target_path:
                return item["Id"]
            if Path(item_path).name.casefold() == target_name:
                return item["Id"]

        if extracted_item_id and extracted_item_id != stem:
            fallback_params = {
                "Recursive": "true",
                "Fields": "Path",
                "SearchTerm": extracted_item_id,
                "IncludeItemTypes": "Movie,Episode,Video",
                "Limit": "20",
            }
            fallback_response = self.session.get(
                f"{self.server_url}/Users/{self.user_id}/Items",
                params=fallback_params,
                timeout=30,
            )
            fallback_response.raise_for_status()
            fallback_payload = fallback_response.json()
            for item in fallback_payload.get("Items", []):
                item_path = item.get("Path")
                if not item_path:
                    continue
                if Path(item_path).stem.casefold().endswith(f"-{extracted_item_id}".casefold()):
                    return item["Id"]
        return None

    def wait_for_library_item(self, media_path: Path, timeout_seconds: int = 120) -> Optional[str]:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            item_id = self.find_item_by_path(media_path)
            if item_id:
                return item_id
            time.sleep(4)
        return None

    def select_session_id(self) -> str:
        if self.target_session_id:
            return self.target_session_id

        params = {"ControllableByUserId": self.user_id, "ActiveWithinSeconds": "3600"}
        if self.target_device_id:
            params["DeviceId"] = self.target_device_id

        response = self.session.get(f"{self.server_url}/Sessions", params=params, timeout=30)
        response.raise_for_status()
        sessions = response.json()

        def score_session(session_info: dict) -> tuple[int, int, int, int]:
            supports_remote = 1 if session_info.get("SupportsRemoteControl") else 0
            supports_media = 1 if session_info.get("SupportsMediaControl") else 0
            has_now_playing = 1 if session_info.get("NowPlayingItem") or session_info.get("NowViewingItem") else 0
            is_active = 1 if session_info.get("LastActivityDate") else 0
            return (supports_remote, supports_media, has_now_playing, is_active)

        def best_session(candidates: list[dict]) -> Optional[dict]:
            if not candidates:
                return None
            return max(candidates, key=score_session)

        device_matches = [
            session_info
            for session_info in sessions
            if self.target_device_id and session_info.get("DeviceId") == self.target_device_id
        ]
        chosen = best_session(device_matches)
        if chosen:
            return chosen["Id"]

        named_matches = [
            session_info
            for session_info in sessions
            if self.target_name_contains
            and self.target_name_contains
            in (session_info.get("DeviceName") or session_info.get("Client") or "").lower()
        ]
        chosen = best_session(named_matches)
        if chosen:
            return chosen["Id"]

        controllable_matches = [
            session_info
            for session_info in sessions
            if session_info.get("SupportsRemoteControl") or session_info.get("SupportsMediaControl")
        ]
        chosen = best_session(controllable_matches)
        if chosen:
            return chosen["Id"]

        chosen = best_session(sessions)
        if chosen:
            return chosen["Id"]
        raise RuntimeError("No controllable Jellyfin sessions were found.")

    def play_item(self, item_id: str, pre_play_delay_seconds: int = 0, watchdog_seconds: int = 5):
        session_id = self.select_session_id()
        self._best_effort_playstate(session_id, "Stop")
        time.sleep(1)

        if pre_play_delay_seconds > 0:
            time.sleep(pre_play_delay_seconds)
        self._send_play_now(session_id, item_id)
        self._ensure_active_playback(session_id, item_id, window_seconds=watchdog_seconds)
        return session_id

    def _send_play_now(self, session_id: str, item_id: str):
        params = {"playCommand": "PlayNow", "itemIds": item_id, "StartPositionTicks": "0"}
        response = self.session.post(
            f"{self.server_url}/Sessions/{session_id}/Playing",
            params=params,
            timeout=30,
        )
        response.raise_for_status()

    def _get_session_info(self, session_id: str) -> Optional[dict]:
        response = self.session.get(f"{self.server_url}/Sessions", timeout=15)
        response.raise_for_status()
        for session_info in response.json():
            if session_info.get("Id") == session_id:
                return session_info
        return None

    def _ensure_active_playback(self, session_id: str, item_id: str, window_seconds: int = 20):
        deadline = time.time() + window_seconds
        reissue_count = 0
        while time.time() < deadline:
            time.sleep(2)

            try:
                session_info = self._get_session_info(session_id)
            except Exception:
                LOGGER.warning("Failed to poll Jellyfin session state", exc_info=True)
                self._best_effort_playstate(session_id, "Unpause")
                self._best_effort_system_command(session_id, "Play")
                continue

            if not session_info:
                continue

            now_playing = session_info.get("NowPlayingItem") or {}
            current_item_id = str(now_playing.get("Id", ""))
            is_paused = bool((session_info.get("PlayState") or {}).get("IsPaused"))

            if current_item_id != item_id and reissue_count < 2:
                self._send_play_now(session_id, item_id)
                reissue_count += 1
                continue

            if is_paused:
                self._best_effort_playstate(session_id, "Unpause")
                self._best_effort_system_command(session_id, "Play")

    def _best_effort_playstate(self, session_id: str, command: str):
        try:
            response = self.session.post(
                f"{self.server_url}/Sessions/{session_id}/Playing/{command}",
                timeout=15,
            )
            response.raise_for_status()
        except Exception:
            LOGGER.warning("Playstate command failed: %s for session %s", command, session_id, exc_info=True)

    def _best_effort_system_command(self, session_id: str, command: str):
        try:
            response = self.session.post(
                f"{self.server_url}/Sessions/{session_id}/System/{command}",
                timeout=15,
            )
            response.raise_for_status()
        except Exception:
            LOGGER.warning("System command failed: %s for session %s", command, session_id, exc_info=True)


class DownloadPipeline:
    KNOWN_EXTENSIONS = {".mp4", ".mkv", ".webm", ".m4a", ".mp3", ".avi", ".mov"}

    def __init__(self, config: dict):
        downloads = config["downloads"]
        self.ytdlp_path = downloads.get("ytdlp_path", "yt-dlp").strip() or "yt-dlp"
        self.ytdlp_format = downloads.get(
            "ytdlp_format",
            "bv*[vcodec^=avc1]+ba[acodec^=mp4a]/b[ext=mp4]/b",
        ).strip()
        self.force_tv_safe_mp4 = bool(downloads.get("force_tv_safe_mp4", True))
        self.library_path = Path(downloads["library_path"])
        self.archive_path = Path(downloads["archive_path"])
        default_index_path = self.library_path / ".video-id-index.json"
        self.media_index_path = Path(downloads.get("media_index_path", str(default_index_path)))
        self.use_download_archive = bool(downloads.get("use_download_archive", False))
        self.cookie_file = downloads.get("cookie_file", "").strip()
        self.extra_ytdlp_args = downloads.get("extra_ytdlp_args", [])
        self.jellyfin_index_timeout_seconds = int(downloads.get("jellyfin_index_timeout_seconds", 300))
        self.jellyfin_refresh_settle_seconds = int(downloads.get("jellyfin_refresh_settle_seconds", 10))
        self.pre_play_delay_seconds = int(downloads.get("pre_play_delay_seconds", 0))
        self.post_start_watchdog_seconds = int(downloads.get("post_start_watchdog_seconds", 5))
        self.jellyfin = JellyfinRemote(config["jellyfin"])
        self.media_index_lock = threading.Lock()
        self.media_index: dict[str, str] = {}

        self.library_path.mkdir(parents=True, exist_ok=True)
        self.archive_path.parent.mkdir(parents=True, exist_ok=True)
        self.media_index_path.parent.mkdir(parents=True, exist_ok=True)
        self.output_template = str(self.library_path / "__incoming__-%(extractor)s-%(id)s.%(ext)s")
        self._load_or_rebuild_media_index()

    def _run(self, command: list[str]) -> subprocess.CompletedProcess:
        LOGGER.info("Running command: %s", " ".join(command))
        return subprocess.run(command, check=True, capture_output=True, text=True)

    def _base_ytdlp_command(self) -> list[str]:
        command = [self.ytdlp_path, "--no-playlist"]
        if self.ytdlp_format:
            command.extend(["--format", self.ytdlp_format])
        if self.cookie_file:
            command.extend(["--cookies", self.cookie_file])
        return command

    @staticmethod
    def _extract_youtube_id(url: str) -> Optional[str]:
        parsed = urlparse(url)
        host = (parsed.netloc or "").lower()
        path = parsed.path.strip("/")

        if host in {"youtu.be", "www.youtu.be"} and path:
            return path.split("/")[0]

        if host in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
            if path == "watch":
                return parse_qs(parsed.query).get("v", [None])[0]
            if path.startswith("shorts/"):
                return path.split("/", 1)[1].split("/")[0]
            if path.startswith("live/"):
                return path.split("/", 1)[1].split("/")[0]

        return None

    def _get_media_identity(self, url: str) -> tuple[str, str, str]:
        command = self._base_ytdlp_command() + ["--dump-single-json", url]
        result = self._run(command)
        data = json.loads(result.stdout)
        extractor = data["extractor"]
        item_id = data["id"]
        title = str(data.get("title") or "video")
        return extractor, item_id, title

    @staticmethod
    def _safe_title_prefix(title: str) -> str:
        sanitized = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-")
        return (sanitized[:15] or "video").lower()

    def _target_stem(self, title: str, item_id: str) -> str:
        return f"{self._safe_title_prefix(title)}-{item_id}"

    @staticmethod
    def _extract_item_id_from_path(path: Path) -> Optional[str]:
        stem = path.stem.strip()
        if "-" not in stem:
            return None
        candidate = stem.rsplit("-", 1)[-1].strip()
        return candidate or None

    def _load_or_rebuild_media_index(self):
        if self.media_index_path.exists():
            try:
                with self.media_index_path.open("r", encoding="utf-8") as handle:
                    data = json.load(handle)
                self.media_index = {
                    str(item_id): str(path)
                    for item_id, path in data.items()
                    if Path(path).exists()
                }
                return
            except Exception:
                LOGGER.warning("Failed to load media index, rebuilding it now.", exc_info=True)

        self._rebuild_media_index()

    def _save_media_index(self):
        with self.media_index_lock:
            payload = dict(sorted(self.media_index.items()))
        with self.media_index_path.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)

    def _rebuild_media_index(self):
        rebuilt: dict[str, str] = {}
        for path in self.library_path.iterdir():
            if not path.is_file() or path.suffix.lower() not in self.KNOWN_EXTENSIONS:
                continue
            item_id = self._extract_item_id_from_path(path)
            if item_id:
                rebuilt[item_id] = str(path)
        with self.media_index_lock:
            self.media_index = rebuilt
        self._save_media_index()

    def _update_media_index(self, item_id: str, media_path: Path):
        with self.media_index_lock:
            self.media_index[item_id] = str(media_path)
        self._save_media_index()

    def _find_existing_media(self, item_id: str) -> Optional[Path]:
        cached_path = self.media_index.get(item_id)
        if cached_path:
            candidate = Path(cached_path)
            if candidate.exists():
                return candidate

        suffix = f"-{item_id}".casefold()
        for path in self.library_path.iterdir():
            if not path.is_file() or path.suffix.lower() not in self.KNOWN_EXTENSIONS:
                continue
            stem = path.stem.casefold()
            if stem.endswith(suffix) or stem == item_id.casefold():
                self._update_media_index(item_id, path)
                return path
        return None

    def _find_incoming_media(self, extractor: str, item_id: str) -> Optional[Path]:
        prefix = f"__incoming__-{extractor}-{item_id}"
        for path in self.library_path.iterdir():
            if not path.is_file() or path.suffix.lower() not in self.KNOWN_EXTENSIONS:
                continue
            if path.stem.casefold() == prefix.casefold():
                return path
        return None

    def _snapshot_media_files(self) -> set[str]:
        return {
            str(path)
            for path in self.library_path.iterdir()
            if path.is_file() and path.suffix.lower() in self.KNOWN_EXTENSIONS
        }

    def _find_new_media_file(self, before: set[str]) -> Optional[Path]:
        after = self._snapshot_media_files()
        new_files = [Path(path) for path in (after - before)]
        if not new_files:
            return None
        return max(new_files, key=lambda path: path.stat().st_mtime)

    def _finalize_media_path(self, downloaded_path: Path, title: str, item_id: str) -> Path:
        target = downloaded_path.with_name(f"{self._target_stem(title, item_id)}{downloaded_path.suffix.lower()}")
        if downloaded_path == target:
            self._update_media_index(item_id, downloaded_path)
            return downloaded_path
        if target.exists():
            self._update_media_index(item_id, target)
            return target
        downloaded_path.rename(target)
        self._update_media_index(item_id, target)
        return target

    def _download_media(self, url: str) -> Optional[Path]:
        quick_youtube_id = self._extract_youtube_id(url)
        if quick_youtube_id:
            existing = self._find_existing_media(quick_youtube_id)
            if existing:
                LOGGER.info("Media already exists via cached YouTube id: %s", existing)
                return existing

        extractor, item_id, title = self._get_media_identity(url)
        existing = self._find_existing_media(item_id)
        if existing:
            LOGGER.info("Media already exists: %s", existing)
            return existing

        before_files = self._snapshot_media_files()
        command = self._base_ytdlp_command() + [
            "--restrict-filenames",
            "--output",
            self.output_template,
            "--print",
            "after_move:filepath",
        ]
        if self.force_tv_safe_mp4:
            command.extend(
                [
                    "--recode-video",
                    "mp4",
                    "--postprocessor-args",
                    "VideoConvertor:-c:v libx264 -preset veryfast -crf 23 -c:a aac -b:a 192k -movflags +faststart -pix_fmt yuv420p",
                ]
            )
        else:
            command.extend(["--merge-output-format", "mp4"])
        if self.use_download_archive:
            command[1:1] = ["--download-archive", str(self.archive_path)]
        command.extend(self.extra_ytdlp_args)
        command.append(url)

        result = self._run(command)
        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        for line in reversed(lines):
            candidate = Path(line)
            if candidate.exists():
                return self._finalize_media_path(candidate, title, item_id)

        incoming = self._find_incoming_media(extractor, item_id)
        if incoming:
            return self._finalize_media_path(incoming, title, item_id)

        new_file = self._find_new_media_file(before_files)
        if new_file:
            return self._finalize_media_path(new_file, title, item_id)

        found = self._find_existing_media(item_id)
        if found:
            return found

        return None

    def handle_url(self, url: str) -> dict:
        media_path = self._download_media(url)
        if not media_path:
            raise RuntimeError(
                "yt-dlp did not produce a media file in the configured library_path. "
                f"Checked {self.library_path}. Verify the yt-dlp output template, ffmpeg merge behavior, "
                "and whether the download archive is skipping items that are not present in this folder."
            )

        self.jellyfin.refresh_library()
        if self.jellyfin_refresh_settle_seconds > 0:
            time.sleep(self.jellyfin_refresh_settle_seconds)
        item_id = self.jellyfin.wait_for_library_item(
            media_path,
            timeout_seconds=self.jellyfin_index_timeout_seconds,
        )
        if not item_id:
            raise RuntimeError(
                "Jellyfin did not index the file in time. The file is downloaded, but playback was not started. "
                f"Checked for {self.jellyfin_index_timeout_seconds} seconds under {media_path}."
            )

        session_id = self.jellyfin.play_item(
            item_id,
            pre_play_delay_seconds=self.pre_play_delay_seconds,
            watchdog_seconds=self.post_start_watchdog_seconds,
        )
        return {
            "status": "ok",
            "media_path": str(media_path),
            "item_id": item_id,
            "session_id": session_id,
        }


CONFIG = load_config()
PIPELINE = DownloadPipeline(CONFIG)
JOB_QUEUE: queue.Queue[str] = queue.Queue()
RECENT_URLS: dict[str, float] = {}
QUEUE_LOCK = threading.Lock()
LAST_RESULT = {"status": "idle"}
SCAN_EVENTS = deque(maxlen=20)
LATEST_PREVIEW = {"bytes": None, "content_type": "image/jpeg", "updated_at": None}


def record_scan_event(event: str, detail: str):
    entry = {
        "event": event,
        "detail": detail,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    with QUEUE_LOCK:
        SCAN_EVENTS.appendleft(entry)
    return entry


def update_preview(image_bytes: bytes, content_type: str):
    with QUEUE_LOCK:
        LATEST_PREVIEW["bytes"] = image_bytes
        LATEST_PREVIEW["content_type"] = content_type or "image/jpeg"
        LATEST_PREVIEW["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")


def worker():
    global LAST_RESULT
    while True:
        url = JOB_QUEUE.get()
        try:
            LOGGER.info("Processing URL: %s", url)
            LAST_RESULT = {"status": "working", "url": url}
            LAST_RESULT = PIPELINE.handle_url(url)
            LAST_RESULT["url"] = url
            LOGGER.info("Completed URL: %s", url)
        except Exception as exc:
            LOGGER.exception("Failed to process URL")
            LAST_RESULT = {"status": "error", "url": url, "error": str(exc)}
        finally:
            JOB_QUEUE.task_done()


threading.Thread(target=worker, daemon=True).start()
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = int(CONFIG.get("receiver", {}).get("max_content_length_bytes", 2 * 1024 * 1024))


@app.get("/health")
def health():
    return jsonify(
        {
            "status": "ok",
            "queue_size": JOB_QUEUE.qsize(),
            "last_result": LAST_RESULT,
            "scan_events": list(SCAN_EVENTS),
            "camera_preview_updated_at": LATEST_PREVIEW["updated_at"],
        }
    )


@app.get("/")
def dashboard():
    latest = SCAN_EVENTS[0] if SCAN_EVENTS else None
    latest_event_html = "<p>No QR scan events received yet.</p>"
    if latest:
        latest_event_html = (
            f"<p><strong>{escape(latest['event'])}</strong> at {escape(latest['timestamp'])}<br>{escape(latest['detail'])}</p>"
        )

    event_rows = ""
    for item in SCAN_EVENTS:
        event_rows += (
            f"<tr><td>{escape(item['timestamp'])}</td><td>{escape(item['event'])}</td><td>{escape(item['detail'])}</td></tr>"
        )

    if not event_rows:
        event_rows = "<tr><td colspan='3'>No events yet.</td></tr>"

    status = LAST_RESULT.get("status", "idle")
    url = LAST_RESULT.get("url", "")
    detail = LAST_RESULT.get("error") or LAST_RESULT.get("media_path") or ""
    preview_updated = LATEST_PREVIEW["updated_at"]
    preview_html = "<p>No camera preview uploaded yet.</p>"
    if preview_updated:
        preview_html = (
            f"<p>Last preview update: {escape(preview_updated)}</p>"
            f"<img src='/camera-preview.jpg?t={int(time.time())}' alt='Pi Zero 2 camera preview' "
            f"style='max-width: 100%; border-radius: 8px; border: 1px solid #ccc;'>"
        )
    bridge_status_html = "<p>No Pi Zero bridge errors reported.</p>"
    if latest and latest["event"] in {"camera_error", "camera_fatal", "scan_error"}:
        bridge_status_html = (
            f"<p><strong>{escape(latest['event'])}</strong> at {escape(latest['timestamp'])}</p>"
            f"<p class='mono'>{escape(latest['detail'])}</p>"
        )
    html = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta http-equiv="refresh" content="5">
  <title>Pi QR to Jellyfin Status</title>
  <style>
    body {{ font-family: Arial, sans-serif; margin: 2rem; background: #f4f4f4; color: #111; }}
    .panel {{ background: white; padding: 1rem 1.25rem; margin-bottom: 1rem; border-radius: 10px; box-shadow: 0 2px 8px rgba(0,0,0,0.08); }}
    table {{ width: 100%; border-collapse: collapse; }}
    th, td {{ text-align: left; padding: 0.6rem; border-bottom: 1px solid #ddd; vertical-align: top; }}
    .mono {{ font-family: Consolas, monospace; word-break: break-word; }}
  </style>
</head>
<body>
  <div class="panel">
    <h1>Pi QR to Jellyfin Status</h1>
    <p>Queue size: <strong>{JOB_QUEUE.qsize()}</strong></p>
    <p>Download status: <strong>{escape(status)}</strong></p>
    <p class="mono">{escape(url)}</p>
    <p class="mono">{escape(detail)}</p>
  </div>
  <div class="panel">
    <h2>Latest QR Scan</h2>
    {latest_event_html}
  </div>
  <div class="panel">
    <h2>Bridge Status</h2>
    {bridge_status_html}
  </div>
  <div class="panel">
    <h2>Camera Preview</h2>
    {preview_html}
  </div>
  <div class="panel">
    <h2>Recent QR Events</h2>
    <table>
      <thead>
        <tr><th>Time</th><th>Event</th><th>Detail</th></tr>
      </thead>
      <tbody>
        {event_rows}
      </tbody>
    </table>
  </div>
</body>
</html>"""
    return html


@app.get("/camera-preview.jpg")
def camera_preview():
    image_bytes = LATEST_PREVIEW["bytes"]
    if not image_bytes:
        return ("No preview uploaded yet.", 404)
    return send_file(
        BytesIO(image_bytes),
        mimetype=LATEST_PREVIEW["content_type"],
        download_name="camera-preview.jpg",
    )


@app.post("/enqueue")
def enqueue():
    token = request.headers.get("X-Bridge-Token", "")
    if not hmac.compare_digest(token, CONFIG["shared_secret"]):
        return jsonify({"status": "error", "message": "unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    url = str(payload.get("url", "")).strip()
    if not is_probable_url(url):
        return jsonify({"status": "error", "message": "invalid URL"}), 400

    now = time.time()
    is_duplicate = False
    with QUEUE_LOCK:
        recent = RECENT_URLS.get(url, 0.0)
        if now - recent < 15:
            is_duplicate = True
        else:
            RECENT_URLS[url] = now

    if is_duplicate:
        record_scan_event("duplicate_scan", f"Duplicate URL ignored: {url}")
        return jsonify({"status": "ignored", "message": "duplicate scan ignored", "url": url}), 202

    record_scan_event("url_received", f"Pi 400 accepted scanned URL: {url}")
    JOB_QUEUE.put(url)
    return jsonify({"status": "queued", "url": url, "queue_size": JOB_QUEUE.qsize()}), 202


@app.post("/scan-event")
def scan_event():
    token = request.headers.get("X-Bridge-Token", "")
    if not hmac.compare_digest(token, CONFIG["shared_secret"]):
        return jsonify({"status": "error", "message": "unauthorized"}), 401

    payload = request.get_json(silent=True) or {}
    event = str(payload.get("event", "")).strip() or "unknown"
    detail = str(payload.get("detail", "")).strip() or "No details provided."
    entry = record_scan_event(event, detail)
    if event == "scan_success":
        play_success_sound()
    return jsonify({"status": "ok", "event": entry}), 202


@app.post("/camera-preview")
def camera_preview_upload():
    token = request.headers.get("X-Bridge-Token", "")
    if not hmac.compare_digest(token, CONFIG["shared_secret"]):
        return jsonify({"status": "error", "message": "unauthorized"}), 401

    frame = request.files.get("frame")
    if frame is None:
        return jsonify({"status": "error", "message": "missing frame"}), 400
    if frame.mimetype not in {"image/jpeg", "image/jpg"}:
        return jsonify({"status": "error", "message": "unsupported preview content type"}), 400

    image_bytes = frame.read()
    if not image_bytes:
        return jsonify({"status": "error", "message": "empty frame"}), 400

    update_preview(image_bytes, frame.mimetype or "image/jpeg")
    return jsonify({"status": "ok", "updated_at": LATEST_PREVIEW["updated_at"]}), 202


def main():
    receiver = CONFIG["receiver"]
    app.run(host=receiver.get("host", "0.0.0.0"), port=int(receiver.get("port", 8787)))


if __name__ == "__main__":
    main()

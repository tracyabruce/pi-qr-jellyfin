import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import cv2
import requests
from evdev import InputDevice, categorize, ecodes, list_devices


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


def post_url(receiver_url: str, shared_secret: str, url: str, timeout_seconds: int = 10):
    response = requests.post(
        receiver_url,
        headers={"X-Bridge-Token": shared_secret},
        json={"url": url},
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    return response.json()


def post_scan_event(receiver_url: str, shared_secret: str, event: str, detail: str, timeout_seconds: int = 10):
    base_url = receiver_url.rsplit("/", 1)[0]
    response = requests.post(
        f"{base_url}/scan-event",
        headers={"X-Bridge-Token": shared_secret},
        json={"event": event, "detail": detail},
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    return response.json()


def post_preview_frame(receiver_url: str, shared_secret: str, frame, timeout_seconds: int = 10):
    base_url = receiver_url.rsplit("/", 1)[0]
    ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
    if not ok:
        raise RuntimeError("Could not encode preview frame.")

    files = {
        "frame": (
            f"preview-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.jpg",
            encoded.tobytes(),
            "image/jpeg",
        )
    }
    response = requests.post(
        f"{base_url}/camera-preview",
        headers={"X-Bridge-Token": shared_secret},
        files=files,
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    return response.json()


def format_exception(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


class CameraReader:
    def __init__(self, scanner_config: dict):
        self.scanner_config = scanner_config
        self.backend = scanner_config.get("camera_backend", "opencv").strip().lower()
        self.camera = None

    def open(self):
        if self.backend == "opencv":
            self.camera = cv2.VideoCapture(int(self.scanner_config.get("camera_index", 0)))
            if not self.camera.isOpened():
                raise RuntimeError("Could not open camera. Check camera_index and camera wiring.")
            return

        if self.backend == "rpicam":
            return

        raise RuntimeError(f"Unsupported camera_backend: {self.backend}")

    def read(self):
        if self.backend == "opencv":
            return self.camera.read()

        if self.backend == "rpicam":
            return self._read_rpicam_frame()

        return False, None

    def release(self):
        if self.camera is not None:
            self.camera.release()

    def _read_rpicam_frame(self):
        width = int(self.scanner_config.get("capture_width", 1280))
        height = int(self.scanner_config.get("capture_height", 720))
        timeout_ms = int(self.scanner_config.get("rpicam_timeout_ms", 1000))
        autofocus_mode = str(self.scanner_config.get("autofocus_mode", "continuous")).strip().lower()
        autofocus_range = str(self.scanner_config.get("autofocus_range", "macro")).strip().lower()
        lens_position = self.scanner_config.get("lens_position")
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as temp_file:
            temp_path = temp_file.name

        try:
            command = [
                "rpicam-still",
                "--nopreview",
                "--no-raw",
                "--timeout",
                str(timeout_ms),
                "--width",
                str(width),
                "--height",
                str(height),
                "--encoding",
                "jpg",
                "--output",
                temp_path,
            ]
            if autofocus_mode and autofocus_mode != "default":
                command.extend(["--autofocus-mode", autofocus_mode])
            if autofocus_range:
                command.extend(["--autofocus-range", autofocus_range])
            if lens_position is not None:
                command.extend(["--lens-position", str(lens_position)])
            result = subprocess.run(command, capture_output=True, text=True)
            if result.returncode != 0:
                error_detail = (result.stderr or result.stdout or "rpicam-still returned a non-zero exit code.").strip()
                raise RuntimeError(error_detail)

            frame = cv2.imread(temp_path)
            if frame is None:
                raise RuntimeError("rpicam-still saved a file, but OpenCV could not decode it.")
            return True, frame
        finally:
            try:
                os.unlink(temp_path)
            except OSError:
                pass


class USBHIDScanner:
    SHIFT_KEYS = {"KEY_LEFTSHIFT", "KEY_RIGHTSHIFT"}
    KEY_MAP = {
        "KEY_SPACE": " ",
        "KEY_MINUS": ("-", "_"),
        "KEY_EQUAL": ("=", "+"),
        "KEY_LEFTBRACE": ("[", "{"),
        "KEY_RIGHTBRACE": ("]", "}"),
        "KEY_BACKSLASH": ("\\", "|"),
        "KEY_SEMICOLON": (";", ":"),
        "KEY_APOSTROPHE": ("'", '"'),
        "KEY_GRAVE": ("`", "~"),
        "KEY_COMMA": (",", "<"),
        "KEY_DOT": (".", ">"),
        "KEY_SLASH": ("/", "?"),
        "KEY_1": ("1", "!"),
        "KEY_2": ("2", "@"),
        "KEY_3": ("3", "#"),
        "KEY_4": ("4", "$"),
        "KEY_5": ("5", "%"),
        "KEY_6": ("6", "^"),
        "KEY_7": ("7", "&"),
        "KEY_8": ("8", "*"),
        "KEY_9": ("9", "("),
        "KEY_0": ("0", ")"),
    }

    def __init__(self, scanner_config: dict):
        self.scanner_config = scanner_config
        self.device = None
        self.shift_pressed = False
        self.terminator_key = str(scanner_config.get("barcode_terminator_key", "KEY_ENTER")).strip().upper()

    def open(self):
        device_path = str(self.scanner_config.get("device_path", "")).strip()
        if device_path:
            self.device = InputDevice(device_path)
            return

        name_match = str(self.scanner_config.get("device_name_contains", "Netum")).strip().lower()
        for path in list_devices():
            candidate = InputDevice(path)
            if name_match in (candidate.name or "").lower():
                self.device = candidate
                return

        raise RuntimeError(
            "Could not find the USB scanner input device. "
            "Set scanner.device_path or scanner.device_name_contains in config.json."
        )

    def release(self):
        if self.device is not None:
            self.device.close()

    def read_barcode(self) -> str:
        if self.device is None:
            raise RuntimeError("USB scanner device is not open.")

        chars: list[str] = []
        for event in self.device.read_loop():
            if event.type != ecodes.EV_KEY:
                continue

            key_event = categorize(event)
            keycode = key_event.keycode
            if isinstance(keycode, list):
                keycode = keycode[0]

            if keycode in self.SHIFT_KEYS:
                self.shift_pressed = key_event.keystate == key_event.key_down
                continue

            if key_event.keystate != key_event.key_down:
                continue

            if keycode == self.terminator_key:
                value = "".join(chars).strip()
                if value:
                    return value
                chars.clear()
                continue

            char = self._keycode_to_char(keycode)
            if char:
                chars.append(char)

    def _keycode_to_char(self, keycode: str) -> str:
        if keycode.startswith("KEY_") and len(keycode) == 5 and keycode[-1].isalpha():
            return keycode[-1].upper() if self.shift_pressed else keycode[-1].lower()

        if keycode in self.KEY_MAP:
            normal, shifted = self.KEY_MAP[keycode]
            return shifted if self.shift_pressed else normal

        return ""


def main():
    config = load_config()
    scanner = config["scanner"]
    shared_secret = config["shared_secret"]
    cooldown_seconds = float(scanner.get("scan_cooldown_seconds", 8))
    preview_upload_seconds = float(scanner.get("preview_upload_seconds", 2))
    input_backend = str(scanner.get("input_backend", "usb_hid_scanner")).strip().lower()

    last_url = ""
    last_sent_at = 0.0
    last_preview_at = 0.0
    last_bridge_error = ""
    detector = None
    reader = None

    if input_backend == "usb_hid_scanner":
        reader = USBHIDScanner(scanner)
        reader.open()
        print("Scanner ready. Waiting for barcode data from the USB scanner.")
    else:
        detector = cv2.QRCodeDetector()
        reader = CameraReader(scanner)
        reader.open()
        print("Scanner ready. Point the camera at a QR code with an http/https URL.")

    try:
        while True:
            if input_backend == "usb_hid_scanner":
                value = reader.read_barcode().strip()
                now = time.time()
            else:
                ok, frame = reader.read()
                if not ok:
                    try:
                        post_scan_event(
                            scanner["receiver_url"],
                            shared_secret,
                            "camera_error",
                            "Camera read failed on the Pi Zero 2. Check rpicam-still manually from the shell.",
                        )
                    except Exception:
                        pass
                    time.sleep(0.2)
                    continue

                now = time.time()
                if (now - last_preview_at) >= preview_upload_seconds:
                    try:
                        post_preview_frame(scanner["receiver_url"], shared_secret, frame)
                        last_preview_at = now
                        last_bridge_error = ""
                    except Exception as exc:
                        error_text = f"Preview upload failed to {scanner['receiver_url']}: {format_exception(exc)}"
                        print(error_text, file=sys.stderr)
                        if error_text != last_bridge_error:
                            try:
                                print(
                                    "Network/bridge issue detected while uploading preview. "
                                    "Check scanner.receiver_url and confirm the Pi 400 receiver is running.",
                                    file=sys.stderr,
                                )
                            except Exception:
                                pass
                            last_bridge_error = error_text

                value, _, _ = detector.detectAndDecode(frame)
                if not value:
                    continue
                value = value.strip()

            if not is_probable_url(value):
                print(f"Ignoring non-URL QR payload: {value}")
                try:
                    post_scan_event(
                        scanner["receiver_url"],
                        shared_secret,
                        "invalid_qr",
                        f"Decoded QR payload is not an http/https URL: {value}",
                    )
                except Exception as exc:
                    print(f"Failed to report invalid QR event: {exc}", file=sys.stderr)
                time.sleep(1.0)
                continue

            if value == last_url and (now - last_sent_at) < cooldown_seconds:
                continue

            try:
                result = post_url(scanner["receiver_url"], shared_secret, value)
                post_scan_event(
                    scanner["receiver_url"],
                    shared_secret,
                    "scan_success",
                    f"Decoded URL and queued it successfully: {value}",
                )
                print(f"Queued: {value}")
                print(json.dumps(result, indent=2))
                last_url = value
                last_sent_at = now
                last_bridge_error = ""
                time.sleep(1.5)
            except Exception as exc:
                error_text = f"URL enqueue failed to {scanner['receiver_url']}: {format_exception(exc)}"
                print(error_text, file=sys.stderr)
                try:
                    post_scan_event(
                        scanner["receiver_url"],
                        shared_secret,
                        "scan_error",
                        f"Decoded URL but failed to queue it: {value}. Error: {format_exception(exc)}",
                    )
                except Exception:
                    pass
                last_bridge_error = error_text
                time.sleep(2.0)
    except Exception as exc:
        try:
            post_scan_event(
                scanner["receiver_url"],
                shared_secret,
                "camera_fatal",
                f"Scanner stopped because the camera backend failed: {exc}",
            )
        except Exception:
            pass
        raise
    finally:
        if reader is not None:
            reader.release()


if __name__ == "__main__":
    main()

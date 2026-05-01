import json
import os
from pathlib import Path

import requests


def load_config():
    config_path = Path(os.environ.get("QR_JF_CONFIG", Path(__file__).with_name("config.json")))
    with config_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def main():
    config = load_config()["jellyfin"]
    session = requests.Session()
    session.headers.update({"X-Emby-Token": config["api_key"]})

    response = session.get(
        f"{config['server_url'].rstrip('/')}/Sessions",
        params={"ControllableByUserId": config["user_id"], "ActiveWithinSeconds": "3600"},
        timeout=30,
    )
    response.raise_for_status()

    for item in response.json():
        print(json.dumps(
            {
                "id": item.get("Id"),
                "device_id": item.get("DeviceId"),
                "device_name": item.get("DeviceName"),
                "client": item.get("Client"),
                "app_name": item.get("AppName"),
                "user_name": item.get("UserName"),
                "supports_remote_control": item.get("SupportsRemoteControl"),
                "supports_media_control": item.get("SupportsMediaControl"),
                "now_playing_item": (item.get("NowPlayingItem") or {}).get("Name"),
            },
            indent=2,
        ))


if __name__ == "__main__":
    main()

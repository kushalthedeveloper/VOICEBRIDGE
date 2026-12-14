from __future__ import annotations

import argparse
import json
import os
import ssl
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

AGENT_VERSION = "0.1.0"
MIN_INTERVAL_SECONDS = 30
MAX_INTERVAL_SECONDS = 300


def validate_api_url(api_url: str) -> str:
    parsed = urlsplit(api_url)
    local_hosts = {"localhost", "127.0.0.1", "::1"}
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("VOICEBRIDGE_API_URL must be a clean base URL.")
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and parsed.hostname in local_hosts
    ):
        raise ValueError("The agent requires HTTPS; HTTP is allowed only for loopback development.")
    return api_url.rstrip("/")


def build_heartbeat_request(api_url: str, token: str) -> Request:
    endpoint = validate_api_url(api_url) + "/v1/devices/heartbeat"
    payload = json.dumps({"state": "online"}).encode("utf-8")
    return Request(
        endpoint,
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": f"VOICEBRIDGE-Agent/{AGENT_VERSION}",
        },
        method="POST",
    )


def send_heartbeat(api_url: str, token: str, timeout: float = 10.0) -> None:
    request = build_heartbeat_request(api_url, token)
    with urlopen(request, timeout=timeout, context=ssl.create_default_context()) as response:
        if response.status != 200:
            raise RuntimeError(f"Heartbeat rejected with HTTP {response.status}.")


def run(interval: int, once: bool = False) -> int:
    api_url = validate_api_url(os.getenv("VOICEBRIDGE_API_URL", "").strip())
    token = os.getenv("VOICEBRIDGE_DEVICE_TOKEN", "").strip()
    if not token:
        raise ValueError("VOICEBRIDGE_DEVICE_TOKEN is required.")

    while True:
        try:
            send_heartbeat(api_url, token)
            stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            print(f"[{stamp}] VOICEBRIDGE heartbeat accepted.")
        except HTTPError as exc:
            if exc.code in (401, 403):
                print(f"Device credential rejected (HTTP {exc.code}); stopping agent.")
                return 2
            print(f"Heartbeat temporarily failed (HTTP {exc.code}).")
        except (URLError, TimeoutError, OSError, RuntimeError) as exc:
            print(f"Heartbeat temporarily unavailable: {type(exc).__name__}.")
        if once:
            return 0
        time.sleep(interval)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="VOICEBRIDGE read-only device status heartbeat agent."
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=int(os.getenv("VOICEBRIDGE_HEARTBEAT_SECONDS", "60")),
        help="Heartbeat interval in seconds (30-300).",
    )
    parser.add_argument("--once", action="store_true", help="Send one heartbeat and exit.")
    args = parser.parse_args()
    if not MIN_INTERVAL_SECONDS <= args.interval <= MAX_INTERVAL_SECONDS:
        parser.error("interval must be between 30 and 300 seconds.")
    try:
        return run(args.interval, once=args.once)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

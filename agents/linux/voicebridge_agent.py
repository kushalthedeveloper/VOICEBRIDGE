from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agents.common.credentials import (
    CredentialStoreError, clear_device_token, load_device_token,
    prompt_and_store_device_token,
)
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


def normalize_printer_status(printer_output: str, jobs_output: str, default_output: str = "") -> list[dict]:
    jobs = [line.strip() for line in jobs_output.splitlines() if line.strip()]
    printer_rows = []
    for line in printer_output.splitlines():
        match = re.match(r"^printer\s+(\S+)\s+(.+)$", line.strip(), re.IGNORECASE)
        if match:
            printer_rows.append(match.groups())
    names = sorted((name for name, _ in printer_rows), key=len, reverse=True)
    jobs_by_printer = {name: 0 for name in names}
    for job in jobs:
        for name in names:
            if job.startswith(f"{name}-"):
                jobs_by_printer[name] += 1
                break
    default_match = re.search(r"system default destination:\s*(\S+)", default_output, re.IGNORECASE)
    default_printer = default_match.group(1) if default_match else None
    result = []
    for name, status_text in printer_rows:
        job_count = jobs_by_printer[name]
        status = "disabled" if "disabled" in status_text.lower() else (
            "idle" if "idle" in status_text.lower() else (
                "printing" if "printing" in status_text.lower() else "unknown"
            )
        )
        result.append({
            "printer_name": name[:120],
            "status": status,
            "jobs_waiting": max(0, min(10000, job_count)),
            "is_default": name == default_printer,
        })
        if len(result) >= 20:
            break
    return result


def collect_printer_status(timeout: float = 8.0) -> list[dict]:
    # Fixed, read-only CUPS queries. No user-supplied command or printer operation is run.
    printers = subprocess.run(["lpstat", "-p"], capture_output=True, text=True, timeout=timeout, check=True)
    jobs = subprocess.run(["lpstat", "-o"], capture_output=True, text=True, timeout=timeout, check=False)
    default = subprocess.run(["lpstat", "-d"], capture_output=True, text=True, timeout=timeout, check=False)
    return normalize_printer_status(printers.stdout, jobs.stdout, default.stdout)


def collect_battery_status(root: str = "/sys/class/power_supply") -> dict | None:
    # Reads only standard Linux battery capacity/status attributes.
    power_root = Path(root)
    if not power_root.is_dir():
        return None
    for device in sorted(power_root.iterdir()):
        try:
            if (device / "type").read_text(encoding="ascii").strip() != "Battery":
                continue
            level = int((device / "capacity").read_text(encoding="ascii").strip())
            state = (device / "status").read_text(encoding="ascii").strip().lower()
            if 0 <= level <= 100:
                return {"level_percent": level, "is_charging": state == "charging"}
        except (OSError, ValueError):
            continue
    return None


def build_heartbeat_request(
    api_url: str,
    token: str,
    printer_status: list[dict] | None = None,
    battery_status: dict | None = None,
) -> Request:
    endpoint = validate_api_url(api_url) + "/v1/devices/heartbeat"
    body = {"state": "online"}
    if printer_status is not None:
        body["printer_status"] = printer_status[:20]
    if battery_status is not None:
        body["battery_status"] = battery_status
    return Request(
        endpoint,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": f"VOICEBRIDGE-Linux-Agent/{AGENT_VERSION}",
        },
        method="POST",
    )


def send_heartbeat(api_url: str, token: str, timeout: float = 10.0) -> None:
    with urlopen(build_heartbeat_request(api_url, token), timeout=timeout,
                 context=ssl.create_default_context()) as response:
        if response.status != 200:
            raise RuntimeError(f"Heartbeat rejected with HTTP {response.status}.")
        payload = json.loads(response.read().decode("utf-8"))
    capabilities = payload.get("capabilities", []) if isinstance(payload, dict) else []
    printers = None
    battery = None
    if "printer.status.read" in capabilities:
        try:
            printers = collect_printer_status()
        except (OSError, subprocess.SubprocessError):
            printers = None
    if "battery.status.read" in capabilities:
        battery = collect_battery_status()
    if printers is None and battery is None:
        return
    request = build_heartbeat_request(api_url, token, printers, battery)
    with urlopen(request, timeout=timeout, context=ssl.create_default_context()) as response:
        if response.status != 200:
            raise RuntimeError(f"Telemetry update rejected with HTTP {response.status}.")


def run(interval: int, once: bool = False) -> int:
    api_url = validate_api_url(os.getenv("VOICEBRIDGE_API_URL", "").strip())
    try:
        token = load_device_token()
    except CredentialStoreError:
        token = None
    token = token or os.getenv("VOICEBRIDGE_DEVICE_TOKEN", "").strip()
    if not token:
        raise ValueError(
            "No device token found. Run with --store-token or set VOICEBRIDGE_DEVICE_TOKEN."
        )
    while True:
        try:
            send_heartbeat(api_url, token)
            stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            print(f"[{stamp}] VOICEBRIDGE Linux heartbeat accepted.")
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
    parser = argparse.ArgumentParser(description="VOICEBRIDGE read-only Linux device status agent.")
    parser.add_argument(
        "--interval", type=int,
        default=int(os.getenv("VOICEBRIDGE_HEARTBEAT_SECONDS", "60")),
        help="Heartbeat interval in seconds (30-300).",
    )
    parser.add_argument("--once", action="store_true", help="Send one heartbeat and exit.")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--store-token", action="store_true", help="Securely store a token in Linux Secret Service.")
    actions.add_argument("--clear-token", action="store_true", help="Remove the stored token from Linux Secret Service.")
    args = parser.parse_args()
    if args.store_token:
        try:
            prompt_and_store_device_token()
            print("Device token stored in the OS credential store.")
            return 0
        except (CredentialStoreError, ValueError) as exc:
            parser.error(str(exc))
    if args.clear_token:
        try:
            clear_device_token()
            print("Stored device token cleared.")
            return 0
        except CredentialStoreError as exc:
            parser.error(str(exc))
    if not MIN_INTERVAL_SECONDS <= args.interval <= MAX_INTERVAL_SECONDS:
        parser.error("interval must be between 30 and 300.")
    try:
        return run(args.interval, once=args.once)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

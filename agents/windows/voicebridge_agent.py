from __future__ import annotations

import argparse
import json
import os
import ssl
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agents.common.credentials import (
    CredentialStoreError, clear_device_token, load_device_token,
    prompt_and_store_device_token,
)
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


def normalize_printer_status(raw: object) -> list[dict]:
    if isinstance(raw, dict):
        rows = [raw]
    elif isinstance(raw, list):
        rows = raw
    else:
        return []
    result = []
    for row in rows[:20]:
        if not isinstance(row, dict) or not isinstance(row.get("Name"), str):
            continue
        name = row["Name"].strip()[:120]
        if not name:
            continue
        try:
            jobs = max(0, min(10000, int(row.get("JobCount") or 0)))
        except (TypeError, ValueError):
            jobs = 0
        result.append({
            "printer_name": name,
            "status": str(row.get("PrinterStatus") or "unknown")[:80],
            "jobs_waiting": jobs,
            "is_default": bool(row.get("Default", False)),
        })
    return result


def collect_printer_status(timeout: float = 8.0) -> list[dict]:
    # Fixed, read-only Windows spooler query. No user-supplied command is executed.
    command = (
        "$ErrorActionPreference='Stop'; "
        "$defaults = @(Get-CimInstance Win32_Printer | Where-Object { $_.Default } | Select-Object -ExpandProperty Name); "
        "Get-Printer | ForEach-Object { $p = $_; $jobs = @(Get-PrintJob -PrinterName $p.Name -ErrorAction SilentlyContinue).Count; "
        "[pscustomobject]@{Name=$p.Name;PrinterStatus=$p.PrinterStatus;JobCount=$jobs;Default=($defaults -contains $p.Name)} } | ConvertTo-Json -Compress"
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, text=True, timeout=timeout, check=True,
    )
    if not completed.stdout.strip():
        return []
    return normalize_printer_status(json.loads(completed.stdout))


def build_heartbeat_request(api_url: str, token: str, printer_status: list[dict] | None = None) -> Request:
    endpoint = validate_api_url(api_url) + "/v1/devices/heartbeat"
    body = {"state": "online"}
    if printer_status is not None:
        body["printer_status"] = printer_status[:20]
    payload = json.dumps(body).encode("utf-8")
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
        payload = json.loads(response.read().decode("utf-8"))
    capabilities = payload.get("capabilities", []) if isinstance(payload, dict) else []
    if "printer.status.read" not in capabilities:
        return
    try:
        printers = collect_printer_status()
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return
    printer_request = build_heartbeat_request(api_url, token, printers)
    with urlopen(printer_request, timeout=timeout, context=ssl.create_default_context()) as response:
        if response.status != 200:
            raise RuntimeError(f"Printer status update rejected with HTTP {response.status}.")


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
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--store-token", action="store_true", help="Securely store a token in Windows Credential Manager.")
    actions.add_argument("--clear-token", action="store_true", help="Remove the stored token from Windows Credential Manager.")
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
        parser.error("interval must be between 30 and 300 seconds.")
    try:
        return run(args.interval, once=args.once)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

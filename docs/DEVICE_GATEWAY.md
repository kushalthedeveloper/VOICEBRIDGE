# Local device-gateway test

This guide tests the first pairing lifecycle on one development computer. It is not a remote-control setup and must not be exposed to a LAN or the internet.

## 1. Start the API on loopback

Windows PowerShell:

```powershell
$env:VOICEBRIDGE_ENABLE_DEV_DEVICE_REGISTRATION = "true"
$env:VOICEBRIDGE_ENV = "development"
$env:VOICEBRIDGE_AUTH_MODE = "development"
python -m pip install -e ".[dev]"
uvicorn voicebridge.main:app --host 127.0.0.1 --port 8000
```

Keep the API bound to `127.0.0.1`. The development identity headers below are spoofable and are only for local synthetic-data tests.

## 2. Issue a five-minute pairing code

```powershell
curl.exe -X POST http://127.0.0.1:8000/v1/devices/pairing-codes `
  -H "X-Actor-Id: principal-demo" `
  -H "X-Actor-Role: principal"
```

Copy the pairing code from the response. It can be claimed once and expires after five minutes.

## 3. Claim a device

```powershell
$pairingCode = "PASTE_ONE_TIME_PAIRING_CODE"
curl.exe -X POST http://127.0.0.1:8000/v1/devices/claim `
  -H "Content-Type: application/json" `
  -d "{`"pairing_code`":`"$pairingCode`",`"name`":`"Development PC`",`"platform`":`"windows`",`"capabilities`":[`"device.status.read`"]}"
```

The response includes a random device credential. Save it only in a local secret store; it is shown once. The server stores only its SHA-256 hash.

## 4. Send a heartbeat

```powershell
$deviceToken = "PASTE_DEVICE_CREDENTIAL"
curl.exe -X POST http://127.0.0.1:8000/v1/devices/heartbeat `
  -H "Authorization: Bearer $deviceToken" `
  -H "Content-Type: application/json" `
  -d "{`"state`":`"online`"}"
```

## 5. Inspect and revoke

List paired devices:

```powershell
curl.exe http://127.0.0.1:8000/v1/devices `
  -H "X-Actor-Id: principal-demo" `
  -H "X-Actor-Role: principal"
```

Only an admin can revoke a device:

```powershell
curl.exe -X DELETE http://127.0.0.1:8000/v1/devices/DEVICE_ID `
  -H "X-Actor-Id: admin-demo" `
  -H "X-Actor-Role: admin"
```

After revocation, the same device credential must fail heartbeat authentication.

## Current limits

- Pairing and heartbeat endpoints are local-only and disabled by default.
- Development actor headers are not authentication.
- Device-list responses classify heartbeat freshness as `fresh` (last heartbeat within 180 seconds), `stale` (older heartbeat), or `never_seen` (no heartbeat). This is derived at read time; stale detection does not rewrite the stored device state.

Only explicitly paired status capabilities are accepted. `battery.status.read` enables phone battery percentage/charging telemetry; `printer.status.read` enables Windows printer telemetry.
- The Windows agent can query locally installed printer queues using a fixed read-only Windows spooler query. It reports queue name, status, queued-job count, and default-printer flag; it does not print, cancel, or modify jobs.
- No arbitrary remote commands, file access, screen capture, or printer execution are supported.
- Do not use real school accounts, student data, or production devices.


## Optional manual phone battery status

The Android/iOS app is paired with `device.status.read` and `battery.status.read`. Battery percentage and charging state are read only when the user taps **Send status heartbeat** and are sent in that request. There is no background battery polling or continuous tracking. Devices without `battery.status.read` are rejected if they submit battery telemetry.

## Optional read-only Windows printer status

When claiming a Windows PC, include the explicit capability `printer.status.read` alongside `device.status.read`. On its next heartbeat the Windows agent checks the enrolled capability list and, only when authorized, runs a fixed read-only `Get-Printer` query on that PC. It reports at most 20 local queues with their name, status, queued-job count and default flag. No print jobs are submitted, cancelled, or modified. The dashboard displays the most recently reported queue status.

Printer queue names and status are school asset metadata. Enable this capability only on school-managed devices where administrators have approved that inventory collection.


## Linux read-only agent

The optional Linux agent is in [agents/linux](../agents/linux/README.md). It sends HTTPS heartbeats and reads only capability-authorized telemetry: printer queue name/status/count/default through fixed CUPS `lpstat` queries, and battery percentage/charging state through standard sysfs attributes. It sends no job titles or usernames and performs no printer operations. Build artifacts are produced by the installer workflow for Linux x86_64. Device credentials are currently supplied through an environment variable; use an OS credential store before unattended deployment.

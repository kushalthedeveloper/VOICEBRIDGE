# VOICEBRIDGE Windows status agent

This small agent sends a status heartbeat from a paired Windows computer to the VOICEBRIDGE API. It does not execute commands, read files, capture the screen, record audio, or control the computer.

## Pair first

1. Start the VOICEBRIDGE API with production OIDC and HTTPS configured, or use the local-only development setup in [DEVICE_GATEWAY.md](../../docs/DEVICE_GATEWAY.md).
2. A principal/admin issues a one-time pairing code.
3. Claim the Windows PC through `POST /v1/devices/claim`, with capability `device.status.read`.
4. Store the returned device token securely. The server stores only a hash; the raw token is returned once and expires after 90 days.

## Run with Python

PowerShell:

```powershell
$env:VOICEBRIDGE_API_URL = "https://your-voicebridge-api.example"
$env:VOICEBRIDGE_DEVICE_TOKEN = "YOUR_DEVICE_TOKEN"
python .\agents\windows\voicebridge_agent.py --interval 60
```

For local testing only, `http://127.0.0.1:8000` is accepted. Public HTTP endpoints are rejected. The agent validates TLS certificates using the operating system's default trust store.

## Download the Windows executable

Open the latest successful **Build VOICEBRIDGE installers** workflow and download the `windows-device-agent` artifact. Extract and run `VOICEBRIDGE-Agent.exe` from PowerShell after setting the two environment variables above.

Use `--once` to send one heartbeat and exit. The normal interval must be between 30 and 300 seconds.

## Current limits

- Read-only online heartbeat only.
- No remote commands, shell, file transfer, screen capture, or printer control.
- The token is supplied through an environment variable in this prototype. Use a managed OS credential store before unattended deployment.
- Do not run it on devices you do not own or administer.


## Optional printer status

The agent performs only a fixed, read-only Windows spooler query. It sends printer queue names, status, queued-job counts and default flags only if the device was paired with the `printer.status.read` capability. It never sends print jobs, documents, file contents or credentials in printer telemetry. The feature does not print, pause, resume or cancel jobs.

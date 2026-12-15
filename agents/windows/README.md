# VOICEBRIDGE Windows status agent

This small agent sends a status heartbeat from a paired Windows computer to the VOICEBRIDGE API. It does not execute commands, read files, capture the screen, record audio, or control the computer.

## Pair first

1. Start the VOICEBRIDGE API with production OIDC and HTTPS configured, or use the local-only development setup in [DEVICE_GATEWAY.md](../../docs/DEVICE_GATEWAY.md).
2. A principal/admin issues a one-time pairing code.
3. Claim the Windows PC through `POST /v1/devices/claim`, with capability `device.status.read`.
4. Store the returned device token securely. The server stores only a hash; the raw token is returned once and expires after 90 days.

## Store the token securely

Run this once in the Windows account that will run the agent:

```powershell
python -m pip install keyring
python .\agents\windows\voicebridge_agent.py --store-token
```

Enter the token at the hidden prompt. It is stored in Windows Credential Manager, not in a plaintext config file. To remove it, run:

```powershell
python .\agents\windows\voicebridge_agent.py --clear-token
```

The credential belongs to the Windows user profile that stored it. If the agent later runs under a different account or as a Windows service, that service identity needs its own credential provisioning.

## Run with Python

PowerShell:

```powershell
$env:VOICEBRIDGE_API_URL = "https://your-voicebridge-api.example"
python .\agents\windows\voicebridge_agent.py --interval 60
```

The agent prefers Windows Credential Manager. The environment variable `VOICEBRIDGE_DEVICE_TOKEN` remains a compatibility fallback for development and managed deployments.

For local testing only, `http://127.0.0.1:8000` is accepted. Public HTTP endpoints are rejected. The agent validates TLS certificates using the operating system's default trust store.

## Download the Windows executable

Open the latest successful **Build VOICEBRIDGE installers** workflow and download the `windows-device-agent` artifact. Extract and run `VOICEBRIDGE-Agent.exe` from PowerShell after setting the two environment variables above.

Use `--once` to send one heartbeat and exit. The normal interval must be between 30 and 300 seconds.

## Current limits

- Read-only online heartbeat only.
- No remote commands, shell, file transfer, screen capture, or printer control.
- Interactive token storage uses Windows Credential Manager and is scoped to the Windows user profile.
- Do not run it on devices you do not own or administer.


## Optional printer status

The agent performs only a fixed, read-only Windows spooler query. It sends printer queue names, status, queued-job counts and default flags only if the device was paired with the `printer.status.read` capability. It never sends print jobs, documents, file contents or credentials in printer telemetry. The feature does not print, pause, resume or cancel jobs.

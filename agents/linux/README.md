# VOICEBRIDGE Linux status agent

The Linux agent sends a periodic heartbeat from an enrolled Linux computer. It is read-only and has no remote command, shell, file-transfer, screen-capture, microphone, or printer-control feature.

## Pair first

1. Configure the VOICEBRIDGE API with HTTPS and production authentication, or use the local-only development configuration.
2. A principal/admin issues a one-time pairing code.
3. Claim the Linux computer using `POST /v1/devices/claim` and only the capabilities the administrator intends to allow.
4. Store the returned device token securely. The raw token is returned once and expires after 90 days.

For telemetry, pair with `device.status.read` and optionally `printer.status.read` and/or `battery.status.read`.

## Run with Python

```bash
export VOICEBRIDGE_API_URL="https://your-voicebridge-api.example"
export VOICEBRIDGE_DEVICE_TOKEN="YOUR_DEVICE_TOKEN"
python3 agents/linux/voicebridge_agent.py --interval 60
```

Use `--once` for one heartbeat. The normal interval is 30–300 seconds. HTTP is accepted only for loopback development endpoints; public endpoints must use HTTPS with valid TLS.

## Download the standalone Linux agent

Open the latest successful **Build VOICEBRIDGE installers** workflow and download `linux-device-agent`. The binary is built for Linux x86_64 by the current CI runner.

## Telemetry boundaries

- Printer information is read through fixed `lpstat` queries only when `printer.status.read` is granted. Only queue name, status, job count and default flag are sent; job titles and usernames are not sent.
- Battery percentage and charging state are read from standard `/sys/class/power_supply` attributes only when `battery.status.read` is granted.
- Missing CUPS or battery hardware is treated as unavailable telemetry, not as a device failure.
- The token is supplied through an environment variable in this prototype. Use an OS credential store before unattended deployment.
- Do not run it on devices you do not own or administer.

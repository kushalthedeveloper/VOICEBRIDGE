# VOICEBRIDGE

**One voice. One intelligent system. Every connected device.**

VOICEBRIDGE is a permission-based platform for turning natural-language instructions into clear, reviewable workflows across connected devices. Its first vertical is school operations: helping principals issue unambiguous instructions and helping teachers understand, complete, and track assigned work.

> This repository contains an early development foundation, not a production-ready device-control system. OIDC authentication is now wired into the dashboard, but it remains disabled until the school configures its identity provider and API deployment. Device integrations and deployment hardening remain in progress.

## What is in this first build

- FastAPI service for previewing, approving, listing, and completing school tasks.
- SQLite persistence for local zero-cost development.
- Explicit confirmation before an instruction is converted into active tasks.
- Role checks for principal and teacher workflows.
- Audit events for previews, approvals, and task status changes.
- A deliberately conservative instruction parser: uncertain details are flagged instead of invented.
- Automated tests and GitHub Actions.

## Quick start

Requires Python 3.11+.

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS/Linux:
source .venv/bin/activate

python -m pip install -e ".[dev]"
uvicorn voicebridge.main:app --reload
```

Open the API docs at http://127.0.0.1:8000/docs.

The local demo uses a development identity header. It is **not authentication** and must not be exposed to a network or used with real school/student data.

### Preview an instruction

```bash
curl -X POST http://127.0.0.1:8000/v1/instructions/preview \
  -H "Content-Type: application/json" \
  -H "X-Actor-Id: principal-demo" \
  -H "X-Actor-Role: principal" \
  -d '{"text":"Prepare the science timetable and share it with all teachers by Friday."}'
```

The response contains a preview ID, proposed tasks, and clarification flags. Review the preview. Resolve every clarification explicitly before approval:

```bash
curl -X POST http://127.0.0.1:8000/v1/instructions/PREVIEW_ID/resolve \
  -H "Content-Type: application/json" \
  -H "X-Actor-Id: principal-demo" \
  -H "X-Actor-Role: principal" \
  -d '{"answers":{"Confirm the responsible person and deadline if either is required.":"Assigned to teacher-demo; due 2026-12-18."},"assignee":"teacher-demo","due_date_text":"2026-12-18"}'
```

The `answers` object must contain every clarification string returned by the preview, as its exact key, with a non-empty explicit answer. Then approve the preview.

### Approve a preview

```bash
curl -X POST http://127.0.0.1:8000/v1/instructions/PREVIEW_ID/approve \
  -H "X-Actor-Id: principal-demo" \
  -H "X-Actor-Role: principal"
```

## Safety and trust model

- A voice match is never treated as identity authentication.
- Every actor must be authenticated by a future production identity provider.
- Device actions must be capability-scoped and checked against policy on every request.
- Sending messages, printing, deleting, changing access, and other external effects require explicit approval appropriate to their risk.
- The service records what was said, what was interpreted, what was approved, and what changed.
- A task marked queued is not marked completed. Completion requires a verified result.
- Do not continuously record classroom conversations. Use intentional capture and visible recording state.
- Use synthetic data only in development and tests.

## Planned architecture

```text
Voice UI / Dashboard
        |
FastAPI API + Identity
        |
Instruction Interpreter -> Clarification -> Approval
        |
Workflow / Task Engine -> Audit + Verification
        |
Device Gateway (future)
   |       |       |
Windows  Android  Printers / IoT
```

Planned integrations include Windows and Android agents, IPP printers, MQTT over TLS, Matter, and approved vendor APIs. Remote connectivity will use authenticated outbound connections or a secure relay; device-control ports must not be exposed directly to the public internet.

## Roadmap

1. **Foundation (current):** instruction preview, approvals, task state, audit, tests.
2. **Identity and dashboard:** real authentication, role/tenant boundaries, principal and teacher views.
3. **Device gateway:** explicit pairing, capability registry, Windows agent, Android agent, printer adapter.
4. **Voice and AI:** speech-to-text, text-to-speech, multilingual commands, clarification and evaluation.
5. **Reliable deployment:** encrypted transport, secrets management, monitoring, backups, signed agent updates.
6. **Connector SDK:** documented, permission-scoped integrations.

## Database backends

SQLite remains the zero-configuration local default. The API now also supports PostgreSQL through `VOICEBRIDGE_DATABASE_URL`; see [database backend setup and migration boundaries](docs/DATABASE_BACKENDS.md). Changing the database URL does not automatically transfer an existing SQLite database.

## Dashboard OIDC sign-in

The dashboard now uses the OIDC authorization-code flow with PKCE. It does not send development identity headers outside demo mode. Configure these build-time variables for a real deployment:

- `VITE_API_URL`: HTTPS base URL of the VOICEBRIDGE API.
- `VITE_OIDC_AUTHORITY`: HTTPS issuer URL of the school's identity provider.
- `VITE_OIDC_CLIENT_ID`: public SPA client ID (no client secret belongs in the browser).
- `VITE_OIDC_SCOPE`: optional scopes; defaults to `openid profile`.
- `VITE_OIDC_ROLE_CLAIM`: optional role claim name; defaults to `role`.

Register the exact redirect URI `<dashboard-origin><base-path>auth/callback` and post-logout URI `<dashboard-origin><base-path>` at the identity provider. The provider must issue an API-audience access token containing the configured role and tenant claims. The API independently validates the token signature, issuer, audience, expiry, role and tenant. The GitHub Pages site remains a demo build and is not configured for real school sign-in.

If the dashboard and API use different origins, set `VOICEBRIDGE_CORS_ORIGINS` on the API to a comma-separated list of exact HTTPS dashboard origins. Do not use a wildcard. Prefer a same-origin reverse proxy where possible.

## Production authentication foundation

The API supports an OIDC bearer-token mode. Configure `VOICEBRIDGE_AUTH_MODE=oidc`, `VOICEBRIDGE_ENV=production`, `VOICEBRIDGE_OIDC_ISSUER`, `VOICEBRIDGE_OIDC_AUDIENCE`, `VOICEBRIDGE_OIDC_JWKS_URL`, and `VOICEBRIDGE_TENANT_ID`. Tokens must be signed with RS256 or ES256 and contain `sub`, `exp`, `iat`, the configured tenant claim (default `tenant_id`), and an allowed role claim (default `role`: `admin`, `principal`, or `teacher`). Role and tenant claim names can be configured with `VOICEBRIDGE_ROLE_CLAIM` and `VOICEBRIDGE_TENANT_CLAIM`.

Use one VOICEBRIDGE deployment and database per school tenant in this prototype. Multi-tenant shared-database isolation is not implemented yet. Development identity headers are rejected when `VOICEBRIDGE_ENV=production`.

## Device gateway

The gateway supports one-time pairing codes (five-minute expiry), one-time credential delivery, hashed credential storage, 90-day device credentials, heartbeat status, a read-only capability allowlist, and administrator revocation.

For local testing, see [the device-gateway test guide](docs/DEVICE_GATEWAY.md). Set `VOICEBRIDGE_ENABLE_DEV_DEVICE_REGISTRATION=true`; keep the API bound to loopback. Development identity headers are spoofable and this mode is never suitable for a public network.

For production remote pairing, configure `VOICEBRIDGE_ENV=production`, `VOICEBRIDGE_AUTH_MODE=oidc`, all OIDC settings above, and a correctly configured HTTPS reverse proxy. The API checks the request scheme before allowing production device-gateway access. Trust forwarded-protocol headers only from your reverse proxy. A device credential is returned once and expires after 90 days.

Only read-only status capabilities are currently accepted. No remote commands, file access, arbitrary shell execution, or printer execution are implemented.

## Windows device agent\n\nA small read-only Windows agent can send authenticated online heartbeats after explicit device pairing. See [Windows agent instructions](agents/windows/README.md). It does not execute commands or access user files.\n\n## Principal's pilot guide

See [the school pilot and deployment guide](docs/PRINCIPAL_PILOT_GUIDE.md) for build downloads, production prerequisites, secure device pairing, and acceptance checks.

## Cross-platform applications

The shared dashboard currently has development builds for Android, Windows, and Linux. macOS and iOS packaging are deferred. Build artifacts are produced by the **Build VOICEBRIDGE installers** GitHub Actions workflow. See [cross-platform build instructions](docs/PLATFORM_BUILDS.md) for current artifacts, installation notes, and platform limitations.

## Development

```bash
pytest
```

See [SECURITY.md](SECURITY.md) before connecting devices or handling real data.


### Read-only printer status

Windows devices can optionally be paired with the `printer.status.read` capability. The Windows agent then reports local printer queue status and queued-job counts to the authenticated device registry. This is read-only telemetry; VOICEBRIDGE does not submit, pause, resume or cancel print jobs.


## Notification delivery boundary

The in-app notification inbox and per-user preferences are implemented. A durable, consent-bound delivery-queue foundation now supports idempotent enqueue, worker leases, bounded retries, and failure tracking for future channel adapters. External email, SMS, WhatsApp, and push providers are **not configured or contacted**; a queue record is not a delivery receipt. See [the principal pilot guide](docs/PRINCIPAL_PILOT_GUIDE.md).


The authenticated dashboard also exposes separate opt-in/withdrawal controls for each external notification channel. A provider-independent worker module is present, but its default adapter is disabled and it will not claim queue items. No external provider, credentials, or background dispatch process is configured.


### Linux device agent

A read-only Linux agent is available under [agents/linux](agents/linux/README.md). It supports HTTPS heartbeats and capability-gated printer and battery telemetry. The standalone Linux x86_64 binary is produced by the installer workflow. It does not execute remote commands or control printers.

### Delivery queue monitoring

The authenticated dashboard exposes privacy-scoped queue counts for queued, sending, retrying, delivered, failed, and cancelled notification jobs. Principals and admins see aggregate counts for their tenant; teachers see only their own counts. The endpoint does not expose recipient addresses, provider error text, or message content. “Delivered” currently means an enabled adapter reported success, not verified receipt or reading by a person. The default adapter remains disabled and no external messages are sent.

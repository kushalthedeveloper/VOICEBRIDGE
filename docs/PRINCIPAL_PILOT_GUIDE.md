# VOICEBRIDGE — Principal's School Pilot Guide

## 1. What is ready now

VOICEBRIDGE is an early pilot prototype for school instruction workflows and paired-device status monitoring.

- The public website is a demonstration build. Use sample data only.
- Backend CI tests and the dashboard production build have passed on the current revision.
- The Windows agent can send authenticated device heartbeats.
- A Windows device explicitly paired with `printer.status.read` can report local printer queue status and queued-job counts. This is read-only.
- Android/iOS builds include native voice capture and a secure-storage-based pairing flow. A phone heartbeat is user-triggered; there is no continuous background tracking.
- Tasks still require review/approval. A recorded task completion is a user attestation, not independent proof that an external device action happened.

## 2. Download test builds

1. Open the [VOICEBRIDGE Actions page](https://github.com/kushalthedeveloper/VOICEBRIDGE/actions).
2. Open the newest successful **Build VOICEBRIDGE installers** run.
3. Download the artifact for the required platform:
   - `android-debug-apk`: Android development/test APK; not a Play Store release.
   - `windows-installer`: unsigned Windows installer.
   - `linux-installers`: AppImage and/or Debian package.
   - `macos-installer`: unsigned macOS DMG.
   - `ios-simulator-app-not-for-iphone`: simulator-only app; cannot be installed on a physical iPhone.
   - `windows-device-agent`: read-only Windows agent executable.
4. Test with dummy school data. Do not enter student records, parent contact details, grades, health information, passwords, or real announcements into the public demo.

Build artifacts are temporary GitHub Actions artifacts and expire after the retention period shown by GitHub. They are not a permanent release.

## 3. Requirements before using real school data

A school IT administrator must arrange:

- An HTTPS API deployment with a persistent, backed-up database.
- A school identity provider that supports OpenID Connect (OIDC).
- A school-controlled tenant identifier and OIDC role claims for `admin`, `principal`, and `teacher`.
- A trusted dashboard origin and exact API CORS allowlist.
- A privacy/security review and written approval for the specific device and printer metadata collected.
- A named administrator responsible for device pairing, revocation, access review, and incident response.

Do not use development header authentication or the GitHub Pages demo for real school data.

## 4. Production configuration hand-off

The school IT administrator configures the API environment (not source code):

- `VOICEBRIDGE_ENV=production`
- `VOICEBRIDGE_AUTH_MODE=oidc`
- `VOICEBRIDGE_OIDC_ISSUER`: HTTPS issuer URL.
- `VOICEBRIDGE_OIDC_AUDIENCE`: API audience configured at the identity provider.
- `VOICEBRIDGE_OIDC_JWKS_URL`: HTTPS JWKS URL.
- `VOICEBRIDGE_TENANT_ID`: school tenant identifier.
- `VOICEBRIDGE_CORS_ORIGINS`: comma-separated exact HTTPS dashboard origins; never use `*`.
- Configure the reverse proxy to terminate HTTPS and trust forwarded-protocol headers only from that proxy.

The dashboard build receives only public SPA configuration:

- `VITE_API_URL`: HTTPS API base URL.
- `VITE_OIDC_AUTHORITY`: OIDC issuer/authority.
- `VITE_OIDC_CLIENT_ID`: public SPA client ID.
- Optional `VITE_OIDC_SCOPE` and `VITE_OIDC_ROLE_CLAIM`.

Register the exact dashboard callback URI ending in `auth/callback` and the dashboard base path as the post-logout URI with the identity provider. Use authorization code + PKCE. **Never create or place a client secret in the browser build.** Keep API secrets, signing keys, and database credentials in the hosting provider's secret manager.

This repository does not yet contain a school-specific identity-provider configuration or production API deployment. The public demo therefore remains demo-only until the school IT administrator completes this hand-off.

## 5. Pairing a school Windows PC and printer

1. Deploy and configure the production API first.
2. A school administrator signs in and creates a one-time pairing code from the device management screen.
3. The pairing code expires after five minutes and can be used once.
4. On the managed Windows PC, install/run the VOICEBRIDGE Windows agent and provide the API URL and device token through the approved OS credential-management process. Do not paste credentials into chat or commit them to Git.
5. For ordinary device status, pair only the minimum required status capabilities.
6. To enable printer queue telemetry, explicitly add `printer.status.read` at pairing time.
7. Confirm the device's last-seen time and printer status in the dashboard.
8. Revoke the device immediately if it is lost, retired, or no longer authorized.

The Windows agent's printer query is fixed and read-only. It reports queue names, status, queued-job counts, and the default-printer flag. It does not submit, pause, resume, or cancel print jobs. Printer queue names and counts are school asset metadata; collect them only on approved school-managed computers.

## 6. Pilot acceptance checklist

- [ ] The principal and teachers sign in through the school's OIDC provider.
- [ ] A teacher cannot perform principal/admin-only operations.
- [ ] Development identity headers are disabled in production.
- [ ] The API is reachable only over HTTPS and CORS allows only the trusted dashboard origin.
- [ ] A pairing code expires and cannot be replayed.
- [ ] A revoked device can no longer send heartbeats.
- [ ] A device without `printer.status.read` cannot submit printer telemetry.
- [ ] Printer telemetry is visible and remains read-only.
- [ ] Voice capture starts only after the user presses the microphone control.
- [ ] Staff know that speech recognition may be processed by the device's configured speech service.
- [ ] All pilot data is synthetic until the school has approved data handling and retention.

## 7. Not included yet

- No unrestricted remote PC or phone control, shell execution, file browsing, screen capture, or background classroom recording.
- No remote print-job submission or cancellation.
- No production-signed Android APK, physical-iPhone IPA, or signed desktop installers.
- No school-specific identity-provider configuration, production API hosting, or live-device acceptance test has been completed by the school.
- No independent verification of external task completion; task completion is currently user-reported.

## 8. What the school must provide to finish deployment

The next deployment gate is the school's IT configuration, not another generic code feature. The authorized school administrator/IT team must provide the OIDC issuer, API audience, JWKS URL, tenant ID, exact dashboard origin, and a chosen HTTPS API hosting environment through the approved secure configuration process. Do not send secrets or private keys in chat or commit them to the repository.


## In-app notification inbox

When a principal or admin approves a task with an explicit teacher assignee, VOICEBRIDGE creates an in-app notification for that teacher. The notification is scoped to the authenticated tenant, recipient ID, and recipient role. Teachers can list only their own notifications and mark only those notifications as read. Notification reads are audited.

The current delivery status is `in_app_available`: it means the record is available in the VOICEBRIDGE inbox. It does not mean an email, SMS, WhatsApp, mobile push, or external message was delivered. No external notification provider is configured or contacted. Notifications contain the task title and optional due date, not the full instruction text.

The notification table is added through the versioned schema initializer. SQLite-to-PostgreSQL migration includes notification records and treats a missing notification table in an older source database as an empty table.


### Notification preferences

Each authenticated user can enable or disable in-app task-assignment notifications for their own account. The default is enabled. Preferences are scoped by tenant, user ID, and role; users cannot change another account's settings. When disabled, future task-assignment inbox records are not created for that user. Existing notifications remain in the inbox.

Email, SMS, WhatsApp, and mobile push delivery are not configured or enabled by this preference. They remain unavailable until a provider, separate channel-specific consent, and delivery monitoring are implemented.


### Durable notification delivery queue foundation

The backend now has a versioned, durable queue record for future email, SMS, WhatsApp, and push adapters. Queue records store recipient/channel metadata, a consent scope and prior consent timestamp, idempotency key, attempt count, retry schedule, and worker lease. Message bodies and provider credentials are not stored in the queue.

The queue supports safe idempotent enqueue, single-worker claims with expiring leases, exponential retry delays, and terminal failure after the configured attempt limit. It is an infrastructure foundation only: **no worker or external provider is enabled, and no messages are sent**. An integration must independently verify current channel-specific consent and provider configuration before dispatch. The in-app inbox remains separate and is not represented as an external delivery.

Schema version 5 creates the queue table. SQLite-to-PostgreSQL migration copies queue records when present and treats the table as optional for older source databases.


### Channel-specific consent controls

Users can record or withdraw their own consent separately for email, SMS, WhatsApp, and push through `/v1/notification-channel-consents`. Consent is scoped to tenant, recipient, role, channel, and a fixed task-assignment purpose. Changes are audited. A queue insertion is rejected unless the matching consent is enabled and its recorded timestamp matches the delivery request. The queue claim operation checks consent again immediately before handing work to a future provider adapter; pending deliveries are cancelled after consent withdrawal.

This is consent infrastructure only. There is no provider adapter, dispatch worker, address/phone registration, or external message sending.


### Dashboard channel-consent controls and worker boundary

The authenticated dashboard now displays independent consent switches for email, SMS, WhatsApp, and push task-assignment alerts. The API supplies the authenticated tenant ID; users cannot submit consent changes for another user or tenant. Consent changes are audited.

A provider-independent worker entry point is available in `voicebridge.delivery_worker.DeliveryWorker`. It processes at most one queue record per call and requires an explicitly supplied adapter whose `enabled` flag is true. The default adapter is disabled and does not claim queue work. Adapter failures are recorded using exception type only, avoiding accidental persistence of provider response text or secrets. A worker lease must still be current when completion is recorded.

No scheduler, external adapter, provider credentials, or automatic dispatch process is installed. Provider adapters must use the queue idempotency key with the provider where supported and must report provider acceptance accurately; this worker does not independently prove that a recipient received or read a message.


## Notification delivery monitoring

The authenticated dashboard now includes privacy-scoped delivery queue counts. Principals and admins see tenant-level aggregate counts; teachers see only their own queue counts. The status endpoint returns counts by queue state, the number currently due, and the last update timestamp. It does not return message bodies, recipient addresses, or provider error strings. The default delivery adapter remains disabled. A successful adapter result is not proof that a person received or read a message. No external notification provider is configured by this milestone.

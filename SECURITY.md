# Security

VOICEBRIDGE is an early prototype. Do not connect production devices or store real student/staff personal data until the controls below are implemented and independently reviewed.

## Current prototype limitations

- The `X-Actor-Id` and `X-Actor-Role` headers are a local-development identity shim, not authentication. Anyone who can reach the service can spoof them.
- SQLite is suitable for local development only; it is not configured for multi-tenant production use.
- The instruction interpreter is heuristic and must not be trusted to infer missing assignees, dates, recipients, or permissions.
- Development device pairing is an opt-in local-only prototype and relies on spoofable identity headers. Never enable development registration on a public network.
- Production device-gateway routes require OIDC authentication for human/admin operations and an HTTPS request scheme. The reverse proxy must be configured to trust forwarded-protocol headers only from the proxy itself.
- Device credentials are stored as hashes, expire after 90 days, and can be revoked. The gateway currently accepts only read-only status capability declarations and does not execute device commands.

## Authentication configuration

The API now supports OIDC bearer validation when `VOICEBRIDGE_AUTH_MODE=oidc`. Production must set `VOICEBRIDGE_ENV=production` and configure issuer, audience, JWKS URL, and the deployment's tenant ID. JWT algorithms are restricted to RS256 and ES256; issuer, audience, expiry, issued-at, subject, tenant, and role are checked. The default role claim is `role`; the default tenant claim is `tenant_id`. Custom claim names can be configured with `VOICEBRIDGE_ROLE_CLAIM` and `VOICEBRIDGE_TENANT_CLAIM`.

This prototype is single-tenant per deployment/database. Do not place multiple schools in one shared database until tenant-scoped persistence and resource authorization have been implemented and reviewed.

## Required before production

1. Integrate a maintained OIDC identity provider; validate issuer, audience, signature, expiry, and tenant membership.
2. Enforce server-side role and resource-level authorization on every request.
3. Add tenant isolation, encrypted backups, managed secrets, TLS, rate limits, and security monitoring.
4. Pair each device explicitly; use unique revocable credentials and a declared capability manifest.
5. Require confirmation for external side effects and stronger approval for destructive or sensitive operations.
6. Verify device results before marking operations completed.
7. Add retention limits, access logging, and privacy review. Avoid ambient/continuous classroom recording.
8. Sign agent updates and prevent downgrade/replay attacks.

## Safe development

Use synthetic names and documents. Bind the local server to localhost. Never put tokens, passwords, private keys, or student records in source control.

## Reporting

For a suspected vulnerability, do not publish exploit details. Contact the repository owner privately through GitHub.

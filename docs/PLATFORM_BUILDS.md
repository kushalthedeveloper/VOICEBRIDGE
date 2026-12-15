# Cross-platform builds

VOICEBRIDGE currently publishes development/test builds for the following targets:

- **Android:** Capacitor debug APK. This is an unsigned development build, not a Play Store release.
- **Windows:** Electron NSIS installer (.exe), plus the standalone read-only Windows device agent (.exe).
- **Linux:** Electron AppImage and Debian package (.deb), plus the standalone read-only Linux device agent.
- **Web:** GitHub Pages demo build.

**Deferred:** macOS and iOS packaging are intentionally paused. They will be revisited separately.

## Get the current build files

Open the repository's [Actions tab](https://github.com/kushalthedeveloper/VOICEBRIDGE/actions), select **Build VOICEBRIDGE installers**, open the latest successful run, and download the matching artifact. Workflow artifacts are temporary and currently retained for 14 days.

The latest verified build run is [run 49592809658](https://github.com/kushalthedeveloper/VOICEBRIDGE/actions/runs/49592809658). It produced these artifacts:

- `windows-installer`
- `linux-installers`
- `android-debug-apk`
- `windows-device-agent`
- `linux-device-agent`

The Android debug APK can be installed for development testing on a compatible Android device. It is not production-signed. A production Android release needs a protected signing keystore and GitHub Actions secrets.

Desktop installers are currently unsigned development builds. Operating systems may show an unknown-developer warning until platform code-signing certificates are configured.

## Device agent boundaries

The Windows and Linux agents send authenticated heartbeats and capability-gated read-only status telemetry after explicit device pairing. They do not execute remote commands, access arbitrary files, capture screens, or control printers.

Linux Secret Service credential storage requires an unlocked user session. The Windows Credential Manager entry is scoped to the Windows user account running the agent. Headless Linux and service-account deployments need separately provisioned credentials.

## Product limitations

These packages are build artifacts, not proof of production readiness. The current application is a cross-platform shell around the implemented school-workflow dashboard and API. It does not yet provide unrestricted universal device control, full voice-driven orchestration, or configured external email/SMS/WhatsApp delivery.

Use synthetic data only until a production identity provider, tenant configuration, HTTPS deployment, monitoring, backups, signing, and real-device acceptance tests are completed. Do not use development identity headers with real school data.

## Production dashboard configuration

The browser client uses OIDC authorization code + PKCE. Set the dashboard build variables `VITE_API_URL`, `VITE_OIDC_AUTHORITY`, and `VITE_OIDC_CLIENT_ID`; optionally set `VITE_OIDC_SCOPE` and `VITE_OIDC_ROLE_CLAIM`. Register the generated callback URI `<dashboard-origin><base-path>auth/callback` and the app base path as the post-logout URI with the identity provider. Do not create a client secret for the browser app and do not put secrets in Vite variables.

The API must be configured independently with `VOICEBRIDGE_AUTH_MODE=oidc`, `VOICEBRIDGE_ENV=production`, issuer, audience, JWKS URL, tenant ID and claim names. If the dashboard and API are on separate origins, configure the API's `VOICEBRIDGE_CORS_ORIGINS` with exact trusted origins. The public GitHub Pages build is intentionally a demo and must not be used for real school data.

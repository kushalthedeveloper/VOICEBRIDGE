# Cross-platform builds

VOICEBRIDGE uses one shared React interface with platform-specific packaging:

- **Android:** Capacitor-generated Android project with native speech recognition and microphone permission requested only when the user starts voice capture. CI publishes a debug APK for testing.
- **iOS:** Capacitor-generated Xcode project with explicit microphone and speech-recognition privacy descriptions. CI publishes an unsigned iOS Simulator app.
- **Windows:** Electron NSIS installer (.exe).
- **Linux:** Electron AppImage and Debian package (.deb).
- **macOS:** Electron disk image (.dmg).
- **Web:** GitHub Pages progressive web demo.

## Get the build files

Open the repository's Actions tab, select **Build VOICEBRIDGE installers**, open the latest successful run, and download the platform artifact.

The Android debug APK can be sideloaded for development testing. It is not a production-signed release. A production Android release needs a protected signing keystore and GitHub Actions secrets.

Native voice uses the operating system's speech-recognition service; availability and supported locales vary by device. The user must explicitly start capture and can stop it. Audio may be processed by the device's configured speech service, so avoid student-sensitive content.

The iOS artifact is for the iOS Simulator only. It cannot be installed on a physical iPhone. A physical-device IPA requires Apple signing credentials, a provisioning profile, and an Apple Developer account. Those credentials must be added as GitHub Actions secrets by the repository owner; never commit certificates, profiles, or passwords.

Desktop installers are currently unsigned development builds. Operating systems may show an unknown-developer warning until platform code-signing certificates are configured.

## Security boundary

The current application is a cross-platform shell around the existing workflow demo. It does not yet remotely control computers, phones, printers, or IoT devices. Device integrations must be paired explicitly, advertise a limited capability set, and require per-action authorization. Do not use the demo identity headers with real school data.


## Production dashboard configuration

The browser client uses OIDC authorization code + PKCE. Set the dashboard build variables `VITE_API_URL`, `VITE_OIDC_AUTHORITY`, and `VITE_OIDC_CLIENT_ID`; optionally set `VITE_OIDC_SCOPE` and `VITE_OIDC_ROLE_CLAIM`. Register the generated callback URI `<dashboard-origin><base-path>auth/callback` and the app base path as the post-logout URI with the identity provider. Do not create a client secret for the browser app and do not put secrets in Vite variables.

The API must be configured independently with `VOICEBRIDGE_AUTH_MODE=oidc`, `VOICEBRIDGE_ENV=production`, issuer, audience, JWKS URL, tenant ID and claim names. If the dashboard and API are on separate origins, configure the API's `VOICEBRIDGE_CORS_ORIGINS` with exact trusted origins. The public GitHub Pages build is intentionally a demo and must not be used for real school data.


## Native device credential storage

Android/iOS pairing uses `capacitor-secure-storage-plugin@0.12.0`, pinned for Capacitor 7. Device bearer credentials are written only after native-platform detection and are stored through Android Keystore-backed storage or iOS Keychain. The plugin's web fallback is deliberately never used. A phone sends a status heartbeat only when the user taps the button; continuous background tracking is not enabled. The pairing code is one-time and short-lived, and the resulting device credential expires after 90 days.

The phone agent currently reports device/battery status only. It does not execute commands, capture screens, read files, or record audio in the background.

# Phase 12 implementation checkpoint

## Scope and protection

Phase 12 work adds a new Expo React Native client under `mobile/`. Existing Phase 11 backend, docs, data, and research artifacts were preserved. The client is configured for a local API; no production endpoint, data store, provider, email service, or migration was contacted. No secrets are checked into the mobile app.

## Implementation

- Expo SDK 58 with TypeScript, Expo Router, TanStack Query, Zustand, SecureStore, Expo Location/Task Manager, and MapLibre native maps.
- Explore, route planning, route comparison, environmental layers, PURA departure window, live navigation, account, and security/preferences flows.
- Route/map data is fetched from the FastAPI service; map pins use WGS84 coordinates, with no fake geocoder. Coverage, warnings, freshness, attribution, and unavailable data are displayed.
- Authentication covers registration, login, verification/resend, recovery/reset, logout/revoke-all, active sessions, profile, preferences, password change, and account deletion.
- Single-flight refresh for concurrent authenticated requests; mutation transport errors are never retried.
- Navigation supports signed-in and guest API contracts, secure guest token storage, foreground/background location and explicit stop.
- `mobile/docs/API_CONTRACT.md`, `LOCAL_DEVELOPMENT.md`, and `PRIVACY_AND_LIMITATIONS.md` describe source-verified contracts, local run steps, and implementation limits.

## Final verification (2026-11-28)

- Source TypeScript check: passed, exit 0.
- ESLint: passed, exit 0.
- Jest: **10 passed, 0 failed, 0 skipped** across 2 suites. Line coverage for API utility code: 90.76%.
- Expo Doctor: **20/20 checks passed** after keeping the project in Expo prebuild workflow.
- OpenAPI mapping: **43 mobile method/path contracts** found in the checked-in **59-path** loopback spec.
- Local read-only HTTP smoke: **8 passed, 0 failed, 0 skipped**, including ready, route modes, navigation privacy status, provider status, coverage catalog shape, OpenAPI, and the unauthenticated profile boundary. No writes, registrations, account emails, or token use occurred.
- Android `expo prebuild --platform android --no-install`: passed. Generated native output is reproducible with `npm run prebuild:android`; it is not kept as source in this CNG Expo project.
- Metro Android bundle: passed with `--no-bytecode`, **1.9 MB**. Normal Hermes bytecode export was blocked because Windows denied execution of `hermesc.exe` from `node_modules`.
- Android Gradle/device build: skipped because Android SDK, Android Studio, and ADB are absent. iOS native prebuild/build: skipped by Expo on Windows; Xcode requires macOS.
- Local API is `/ready`, but `/geospatial/study-areas` returns **0 active areas**. Real route, feature, risk-overlay, and PURA output cannot be demonstrated until real active local coverage is provided. UI states this explicitly.
- `npm audit`: **23 moderate, 0 high, 0 critical** across all dependencies. Runtime-only audit: **4 moderate, 0 high, 0 critical** (direct affected packages `expo` and `@maplibre/maplibre-react-native`; transitive affected entries include `@expo/fingerprint` and `minimatch`). Findings remain unresolved because the published Expo/MapLibre ranges in this SDK do not have a safe compatible fix identified by the audit.
- Credential-pattern scan: passed. Git whitespace check: passed; dedicated trailing-whitespace scan: passed across 45 source/config/doc files.
- `expo install --check` could not write its native-module cache under `C:\Users\ayush\.expo` (EPERM). Expo Doctor verified the installed SDK package set instead.

The consolidated, sanitized evidence is in `artifacts/phase12/verification.json`; the Metro output is in `.build-android-check/`. No production endpoint, production database, external email recipient, or deployment was contacted.

## Android integration follow-up (2026-11-28)

## Standalone private-demo preparation (2026-11-28)

- Reconciled the build-workspace GeoJSON route and environmental FeatureCollection handling into canonical source.
- Added an explicit private-demo HTTP opt-in. Release builds remain HTTPS-only unless both build-time private-demo flags are set and the configured endpoint is an RFC1918/loopback HTTP address. This permits the authorized private LAN demonstration endpoint without allowing arbitrary cleartext hosts.
- Backend account lifecycle and remote-runtime verification remain blocked: the configured API is remote, while this workstation has no local API listener, runtime `.env`, or Docker daemon. No remote database or account write was performed.

The implementation was preserved and the verified Connaught Place OSM source was retained. Its manifest confirms 2,804 pedestrian nodes, 6,236 directed edges, 1,108 features, and fingerprint `4ccca2676cd67ea245fa7db780b1c63768abdb4824116730c7acf3e57c0b0075`. Historical risk/routing research files remain in their existing `data/raw/` locations. The study data was not imported because the live API's backing database could not be proven to be the isolated local PostGIS instance; `/geospatial/study-areas` still reports zero active areas. No DB writes, account lifecycle writes, emails, or session mutations were made.

Follow-up mobile checks: TypeScript **1 pass**, ESLint **1 pass**, Jest **34 passed / 0 failed / 0 skipped** across 9 suites with **97.77% line coverage**, OpenAPI **43/43 contracts**, local read-only API **8 passed / 0 failed / 0 skipped**, credential scan **1 pass**, trailing-whitespace scan **65 files passed**, and `git diff --check` exit 0. Focused tests now cover concurrent refresh, revoked tokens, secure logout cleanup, missing environmental values, empty coverage, GeoJSON route input, stale navigation revisions, GPS order/duplicate filtering, permission denial, recovery requests, and navigation end handling. Expo Doctor reported **19/20 checks passed** after generating the Android folder when run with a temporary npm command shim; its single warning is the CNG notice that native configuration properties need prebuild when native folders are present. The build script runs prebuild first. Without that shim, host npm resolution caused four extra doctor probes to fail; the prior source-only Expo Doctor result was 20/20.

Expo Android prebuild passed and generated `android/`. A real Android run was attempted but exited 1 before Gradle: the SDK path and ADB are absent. No APK or device runtime exists. Normal Hermes export also exited 1 because Windows denied execution of the installed `hermesc.exe`; its ACL grants the current user Full Control, it is unsigned, and Defender event queries were unavailable. No protection settings or compiler binary were changed.

The development environment now configures OpenFreeMap Liberty through `EXPO_PUBLIC_MAP_STYLE_URL`, with MapLibre's attribution control enabled. Its public endpoint is documented for development only; native tiles, Connaught Place display, and overlays remain unverified without an Android build/device.

Local Compose networking trusts Android emulator host `10.0.2.2` and remains loopback-bound by default. Optional private-LAN bind/trusted-host overrides were added and Compose syntax parsed successfully in both default and sample-private-IP configurations. Docker engine access is denied to this shell, so the running API was not restarted to apply the changed trusted-host config. A USB device can use `adb reverse` and loopback without exposing port 8000.

Current npm audit results are **50 moderate / 0 high / 0 critical** across the full dependency tree and **31 moderate / 0 high / 0 critical** with dev dependencies omitted. Advisories are Glob `GHSA-3g3m-2fjr-6pw4` and minimatch `GHSA-g3hv-75wg-m249`. The npm dry run proposed zero changes; the available Expo/Jest remedies require incompatible major downgrades. Sanitized reports are under `artifacts/phase12/npm-audit-*`.

Exact environment prerequisites, build commands, test results, limitations, and remaining gates are recorded in [`ANDROID_BUILD_BLOCKERS.md`](ANDROID_BUILD_BLOCKERS.md), [`MAP_PROVIDER.md`](MAP_PROVIDER.md), and [`verification.json`](../artifacts/phase12/verification.json).

# EcoNav AI Mobile

Cross-platform native mobile client for the existing local EcoNav API. The app is built with Expo SDK 58, React Native, Expo Router, and MapLibre Native.

## Included flows

- Explore: local coverage catalog, consent-based location, freshness-aware weather/air status, and heat, pollution, and road-risk overlays.
- Plan: WGS84 map pins/coordinate inputs, server route optimization/comparison, selected route geometry, degraded-result warnings, and PURA departure samples.
- Navigate: guest or signed-in ephemeral session, explicit location/background permission, pause/resume/reroute/end, live status, and modeled exposure limitations.
- Account: registration, sign-in, email verification/resend, recovery/reset, profile, preferences, active sessions, password change, and account deletion.

No geocoder, sample routes, default map server, environmental fixture, account, or data area is fabricated. Map tiles require a style URL you are licensed to use. A missing local study-area catalog prevents route calculation and is shown to the user.

## Start

Read [local development](docs/LOCAL_DEVELOPMENT.md) before creating the development build. API contracts come from the checked-in [loopback OpenAPI spec](openapi.json); its generated TypeScript is in `src/api/schema.d.ts`. The source verification is summarized in [API contract mapping](docs/API_CONTRACT.md), and privacy/model limitations are in [privacy notes](docs/PRIVACY_AND_LIMITATIONS.md).

Expo loads `EXPO_PUBLIC_*` values from `.env` when bundling JavaScript. For a physical Android device, use the development computer's private Wi-Fi IPv4 address in `EXPO_PUBLIC_API_BASE_URL`; `localhost` and `10.0.2.2` are not the computer's LAN address. Keep the OpenFreeMap attribution control enabled and use its public Liberty style only under the provider terms documented in [map provider notes](docs/MAP_PROVIDER.md).

```powershell
npm ci
$env:EXPO_PUBLIC_API_BASE_URL='http://10.0.2.2:8000/api/v1'
$env:EXPO_PUBLIC_MAP_STYLE_URL='https://tiles.openfreemap.org/styles/liberty' # development only; see docs/MAP_PROVIDER.md
$env:MOBILE_DEV_HTTP='1'
npm run android
```

Use a private LAN address for a physical device. Do not use local HTTP or `MOBILE_DEV_HTTP=1` in a published build. Production app builds require an HTTPS API address. iOS prebuild/build requires macOS and Xcode.

The local Compose API stays bound to loopback by default and trusts the Android emulator host `10.0.2.2`. For a USB physical device, use `adb reverse tcp:8000 tcp:8000` and a loopback API URL. Direct LAN testing requires `LOCAL_API_BIND_ADDRESS` and `LOCAL_API_TRUSTED_HOSTS` set to the API host's private IP; see [local connectivity details](docs/LOCAL_DEVELOPMENT.md).

## Checks

`npm run typecheck`, `npm run lint`, `npm test -- --coverage`, `npm run doctor`, `npm run check:openapi`, and `npm run integration:local` cover the locally available checks. The integration probe performs read-only GET requests and rejects public API hosts.

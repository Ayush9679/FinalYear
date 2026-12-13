# Local development

## Requirements

- Node.js 22.13 or later (SDK 58 requirement), npm, Android Studio/SDK for Android, and macOS with Xcode for an iOS simulator/device build.
- A local EcoNav API at `/api/v1`. Docker Compose and a configured local database/providers are separate from this client.
- A MapLibre style URL. For local development, the project template uses OpenFreeMap Liberty; production needs a provider and service terms selected for that release.

## Install and run

```powershell
cd mobile
npm ci
Copy-Item .env.example .env
# Edit EXPO_PUBLIC_API_BASE_URL for the target. Android emulator: http://10.0.2.2:8000/api/v1
# iOS simulator: http://127.0.0.1:8000/api/v1
# Physical device: http://<private IPv4 of the API host>:8000/api/v1
$env:MOBILE_DEV_HTTP='1' # local HTTP only; enables dev-build cleartext networking
npm run prebuild:android
npx expo run:android # or npm run prebuild:ios && npx expo run:ios on macOS/Xcode
```

`MOBILE_DEV_HTTP=1` runs a development-only config plugin that permits local HTTP in the native development manifest. Omit it in production; release app config blocks insecure `http://` API URLs. Never use this flag in a published build. The Android emulator uses `10.0.2.2`; the local Compose API trusts that host and remains loopback-bound by default. For a USB-connected physical device, `adb reverse tcp:8000 tcp:8000` lets the app use `http://127.0.0.1:8000/api/v1` without exposing the backend to the LAN. For direct private LAN testing, set Compose `LOCAL_API_BIND_ADDRESS` to the API host's private interface IP and include that same IP in `LOCAL_API_TRUSTED_HOSTS`; keep host firewall rules limited to the trusted LAN. Do not bind to `0.0.0.0` or forward port 8000 from the router. Local account mail is delivered to the local Mailpit service.

Expo Go is not supported because MapLibre and background location require native modules. Rebuild the development client after changing native plugins or permissions.

## Map and location

The `.env.example` sets OpenFreeMap Liberty for local development. It has no API key and the MapLibre native attribution control remains enabled. The public endpoint is provided as-is without an SLA; see [map provider notes](MAP_PROVIDER.md). A selected route or environmental overlay is rendered from server GeoJSON; no sample dataset is substituted when API coverage is empty.

Location permission is requested only after the user chooses current location or starts navigation. Background permission is requested at start so a running route can receive updates while the screen is locked. The Android foreground notification identifies active navigation. End/stop the trip to stop background updates. Operating system policy can suspend work; this is not a safety-critical turn-by-turn navigation service.

## Validation

```powershell
npm run typecheck
npm run lint
npm test -- --coverage
npm run doctor
npm run check:openapi
npm run integration:local
npm audit --omit=dev
```

The app disables retries for mutations, uses bounded read retries, refreshes an expired session through a single-flight refresh call, and never retries a transport failure for a write operation. Do not capture real credentials in logs or test artifacts.

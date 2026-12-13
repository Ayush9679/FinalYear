# Android development build checkpoint

## Verified project requirements

The generated Expo SDK 58 / React Native 0.88.1 Android project uses:

- Android Gradle Plugin 9.2.1 and Gradle 9.4.1.
- JDK 17 minimum. The installed Java 24.0.1 is within the Gradle 9.4 runtime support range, though Gradle was not run because the Android SDK is absent.
- Android SDK Platform 37 (compile SDK 37), Build Tools 37.0.0, NDK 27.1.12297006, and Android SDK Platform Tools (`adb`). Target SDK is 36; minimum SDK is 24.
- Android Emulator plus an API 37 x86_64 system image only if emulator runtime testing is desired. A physical device can be used instead.

Use Android Studio's SDK Manager or the official command-line tools to install these components. Android Studio is not installed at its configured path, the SDK path recorded in its stale settings does not exist, and no ADB executable was found. The available JDK is Java 24.0.1; `JAVA_HOME` is unset.

Compatibility references: [AGP 9.2 release notes](https://developer.android.com/build/releases/agp-9-2-0-release-notes) and [Gradle 9.4.1 Java compatibility](https://docs.gradle.org/9.4.1/userguide/compatibility.html).

## Attempt results

- `npm run prebuild:android -- --no-install`: **passed**, exit 0. Expo generated `android/` from the current app configuration.
- `npx expo run:android --no-bundler`: **blocked**, exit 1. Expo reported missing `C:\Users\ayush\AppData\Local\Android\Sdk` and `adb` not recognized. It did not produce an APK or start a Gradle build.
- Normal Hermes-enabled `npx expo export --platform android`: **failed**, exit 1. `hermesc.exe` returned `permission denied`.
- Device/emulator runtime: **not run**; no ADB, emulator, or SDK installation is available.

The Hermes compiler file has a readable SHA-256 hash and an ACL granting the current user Full Control, but it has no Authenticode signature. Windows Defender event-log and threat queries were denied by the host. No security setting was changed and no replacement compiler was downloaded or executed. This does not identify which Windows policy blocked child-process execution.

## Build/run after Android components are installed

From `mobile/`, set the local development values shown in `.env.example`, then run:

```powershell
$env:ANDROID_HOME="$env:LOCALAPPDATA\Android\Sdk"
$env:JAVA_HOME='C:\Program Files\Java\jdk-24'
$env:EXPO_PUBLIC_API_BASE_URL='http://10.0.2.2:8000/api/v1' # emulator
$env:EXPO_PUBLIC_MAP_STYLE_URL='https://tiles.openfreemap.org/styles/liberty' # development only
$env:MOBILE_DEV_HTTP='1'
npm run android
```

For a USB-connected physical device, run `adb reverse tcp:8000 tcp:8000` and set the API URL to `http://127.0.0.1:8000/api/v1`; loopback is already trusted and the host port stays private. For direct private LAN testing, set Compose `LOCAL_API_BIND_ADDRESS` to the API host's private interface IP and `LOCAL_API_TRUSTED_HOSTS` to a JSON host list containing that same IP. The Compose defaults stay loopback-bound; don't bind to `0.0.0.0` or forward port 8000 from the router. The cleartext exception is development-only.

# Assistant UI — Install-Once Android User Hardware Shell

## 1. Purpose & Scope

The `android/` module builds the native Android APK (`au.assistantui.employee`, preserved for in-place APK upgrades) for the User Workspace. It is engineered strictly as an **install-once, zero-reinstall thin hardware bridge** connecting the live server-rendered React Single-Page Application (`/bookings`, `/arrivals`, availability management, and anonymized WebRTC voice calling) to privileged Android OS capabilities that mobile browsers and Progressive Web Apps cannot reliably execute while locked or pocketed:

- **100%-Volume Hardware Alarms (`AlarmEngine`)**: Synthesizes multi-tone 16-bit PCM chimes and continuous sirens over `AudioAttributes.USAGE_ALARM` routed to the built-in speaker (`TYPE_BUILTIN_SPEAKER`), overrides `STREAM_ALARM` to maximum volume when permitted by Do Not Disturb policy, wakes the lockscreen via `NotificationCompat.Builder.setFullScreenIntent`, and restores the user's prior alarm volume deterministically.
- **Persistent Real-Time Event Stream (`UserEventForegroundService`)**: Maintains an authenticated `specialUse` foreground service subscribed to `/api/user/events` (`Last-Event-ID` cursor replay, `35_000` ms read timeout paired with the server's `15s` `: keepalive` heartbeat, and `ConnectivityManager.NetworkCallback` instant Wi-Fi/Cellular handoff).
- **Offline SMS Backup Trigger (`SmsTriggerReceiver`)**: Listens for `android.provider.Telephony.SMS_RECEIVED` from server-configured gateway sender numbers (`arrivalTriggerSmsNumbers` and optional `arrivalTriggerSmsKeywords`) so customer arrivals still trigger a full-volume hardware alarm even when mobile data drops.
- **Origin-Locked WebRTC Voice Bridge (`MainActivity` & `UserJsBridge`)**: Grants `PermissionRequest.RESOURCE_AUDIO_CAPTURE` exclusively to the configured HTTPS server origin and transitions Android audio routing cleanly between hardware alarms (`USAGE_ALARM`) and full-duplex voice calls (`AudioManager.MODE_IN_COMMUNICATION`).

Zero business screens, booking forms, or alarm copy strings are hardcoded inside the APK. All UI updates ship directly from the `assistant-ui` server and hot-reload automatically when `frontendBuildId` changes.

---

## 2. Architecture & Key Files

| Path | Responsibility |
| :--- | :--- |
| `android/settings.gradle.kts` & `android/build.gradle.kts` | Root Gradle 8.7 configuration pinning Android Gradle Plugin `8.5.2` and Kotlin `1.9.24`. |
| `android/app/build.gradle.kts` | Module build targeting `minSdk = 26`, `targetSdk = 34`, `compileSdk = 34`, `jvmTarget = "17"`, reading optional `ANDROID_VERSION_CODE` / `ANDROID_VERSION_NAME` env vars, and wiring the deterministic signing keystore (`tmp/android-toolchain/signing/employee-shell.jks`) with automatic fallback to the standard debug keystore. |
| `android/app/src/main/AndroidManifest.xml` | Upfront install-once permissions (`RECORD_AUDIO`, `MODIFY_AUDIO_SETTINGS`, `RECEIVE_SMS`, `POST_NOTIFICATIONS`, `USE_FULL_SCREEN_INTENT`, `ACCESS_NOTIFICATION_POLICY`, `FOREGROUND_SERVICE_SPECIAL_USE`, `REQUEST_IGNORE_BATTERY_OPTIMIZATIONS`, `RECEIVE_BOOT_COMPLETED`, `WAKE_LOCK`, `VIBRATE`, `REQUEST_INSTALL_PACKAGES`), `<service>` declaration with nested `PROPERTY_SPECIAL_USE_FGS_SUBTYPE`, and `androidx.core.content.FileProvider` (`${applicationId}.fileprovider`). |
| `android/app/src/main/res/xml/file_paths.xml` | Exposes `cache-path` `updates/` (`apk_updates`) to `FileProvider` for in-app APK installation. |
| `android/app/src/main/res/xml/network_security_config.xml` | Enforces TLS (`cleartextTrafficPermitted="false"`) for all remote origins while allowing cleartext HTTP strictly on `localhost`, `127.0.0.1`, and `10.0.2.2`. |
| `android/app/src/main/java/au/assistantui/employee/MainActivity.kt` | Native initial setup & `POST /api/auth/login` screen, bidirectional `CookieManager` session sync, origin-locked `WebView` container, `WebChromeClient.onPermissionRequest` microphone gate, and automatic `frontendBuildId` hot-reload check. |
| `android/app/src/main/java/au/assistantui/employee/UserEventForegroundService.kt` | `specialUse` foreground monitor managing `/api/user/app-config` sync, `/api/user/events` SSE streaming, `10s` bounded alert wake locks, and `401`/`403` session revocation cleanup. |
| `android/app/src/main/java/au/assistantui/employee/AlarmEngine.kt` | Singleton PCM audio synthesizer (`AudioTrack`), vibrator controller, crash-safe volume override integration, full-screen lockscreen notification publisher, and `ackEndpoint` HTTP dispatcher. |
| `android/app/src/main/java/au/assistantui/employee/VolumeOverrideTracker.kt` | Crash-safe `STREAM_ALARM` override state machine persisting `preOverrideAlarmVolume` (`-1` sentinel) synchronously before raising volume and restoring on stop, call handoff, or post-crash startup. |
| `android/app/src/main/java/au/assistantui/employee/FullScreenAlertActivity.kt` | Lockscreen wake surface (`setShowWhenLocked(true)`, `setTurnScreenOn(true)`) presenting phone-scrubbed alert details with one-tap **Acknowledge & Open** / **Answer / Open Call** actions. |
| `android/app/src/main/java/au/assistantui/employee/UserJsBridge.kt` | Origin-verified `@JavascriptInterface` (`window.UserBridge`, with `window.EmployeeBridge` alias for rollout compatibility) exposing `enterCallAudioMode(speaker)`, `exitCallAudioMode()`, `openDeviceReadiness()`, `triggerTestAlarm()`, and `getNativeStatusJson()`. |
| `android/app/src/main/java/au/assistantui/employee/ReadinessSheet.kt` | Live hardware readiness sheet with one-tap deep-links for Notifications, SMS (including Android 13+ sideloaded restricted-settings steps), Do Not Disturb Policy Access, Full-Screen Intent, Microphone, Unrestricted Battery, and 100%-volume alarm self-test. |
| `android/app/src/main/java/au/assistantui/employee/SmsTriggerReceiver.kt` & `BootCompletedReceiver.kt` | Offline SMS wake-lock trigger (`60s` `PARTIAL_WAKE_LOCK`) and device reboot monitor auto-resume with `ForegroundServiceStartNotAllowedException` fallback notifications. |
| `android/app/src/main/java/au/assistantui/employee/OriginValidator.kt`, `PhoneNormalizer.kt`, `SseParser.kt`, `DeclarativeAlertEnvelope.kt`, `ConfigStore.kt`, `AppUpdatePolicy.kt` | Pure origin validation, Australian/E.164 phone normalization and PII scrubbing, W3C SSE line parsing, declarative alert decoding, synchronous `SharedPreferences` storage, and APK self-update URL/SHA-256 verification policy. |
| `android/app/src/test/java/au/assistantui/employee/*.kt` | JUnit 4 unit test suites (`AppUpdatePolicyTest`, `OriginValidatorTest`, `PendingAckTrackerTest`, `SmsTriggerMatcherTest`, `SseParserTest`, `VoiceTriggerTest`, `VolumeOverrideTrackerTest`). |

---

## 3. Setup, Configuration & Dependencies

### Toolchain & Disk Isolation (`F:\` Workspace Cache)
- **JDK Requirement**: Latest Google Android `commandlinetools` (`sdkmanager`) requires Java class file version 65 (**Eclipse Temurin JDK 21 LTS**), while Kotlin and Java compilation target **JVM 17** (`JavaVersion.VERSION_17`, `jvmTarget = "17"`).
- **Zero `C:\` Spillover**: All portable toolchains, SDK platforms (`platforms;android-34`, `build-tools;34.0.0`, `platform-tools`), Gradle caches, and Android user directories reside under gitignored `f:\Projects\assistant-ui\tmp\android-toolchain\`:
  - `JAVA_HOME=f:\Projects\assistant-ui\tmp\android-toolchain\jdk-21`
  - `ANDROID_HOME=f:\Projects\assistant-ui\tmp\android-toolchain\sdk`
  - `ANDROID_SDK_ROOT=f:\Projects\assistant-ui\tmp\android-toolchain\sdk`
  - `GRADLE_USER_HOME=f:\Projects\assistant-ui\tmp\android-toolchain\.gradle`
  - `ANDROID_USER_HOME=f:\Projects\assistant-ui\tmp\android-toolchain\.android`
- **Deterministic APK Signing & Versioning**: `app/build.gradle.kts` signs builds with `f:\Projects\assistant-ui\tmp\android-toolchain\signing\employee-shell.jks` (overrideable via `EMPLOYEE_SHELL_KEYSTORE_PATH`, `EMPLOYEE_SHELL_KEYSTORE_PASSWORD`, `EMPLOYEE_SHELL_KEY_ALIAS`, `EMPLOYEE_SHELL_KEY_PASSWORD`) so future source rebuilds keep a stable signing certificate and upgrade in place without uninstalling. When absent on a clean workstation, Gradle falls back cleanly to the standard Android debug keystore. Release builds can inject `ANDROID_VERSION_CODE` (default `1`) and `ANDROID_VERSION_NAME` (default `"1.0.0"`) via environment variables.

### First-Time Device Readiness on Android 13, 14 & 15
When sideloading an APK outside Play Store on Android 13+ (API 33+), Android places `RECEIVE_SMS` behind **Restricted Settings**:
1. Open the app and tap **Device Readiness & Permissions** (or **App Setup** inside the User Workspace).
2. On **2. Offline SMS Backup Trigger**, tap **Open App Info (Allow Restricted Settings)**.
3. Tap the **3-dot menu** in the top-right corner of Android's App Info screen and select **Allow restricted settings**, confirming with device PIN or biometrics.
4. Return to the Readiness Sheet and grant **SMS**, **Notifications**, **Do Not Disturb Policy Access**, **Full-Screen Intent** (API 34+), **Microphone**, and **Unrestricted Battery**, then press **Test 100% Volume Alarm**.

---

## 4. Core Workflows & Contracts

1. **Native Sign-In & Bidirectional Cookie Synchronization**:
   - Setup validates `serverOrigin` (`https://` mandatory except `localhost`, `127.0.0.1`, `10.0.2.2`), submits `POST /api/auth/login`, verifies user access via `GET /api/user/app-config`, and writes `assistant_ui_admin_session` into both `ConfigStore` (for OkHttp SSE/ack calls) and `CookieManager.getInstance()` + `flush()` (so the WebView opens `/bookings` authenticated with zero duplicate login prompt).
   - Subsequent WebView re-logins or `/api/auth/logout` requests reconcile cookie changes back to `ConfigStore`; `401` or `403` responses on `/api/user/events` or `/api/user/app-config` immediately clear local session state, silence active alarms, stop the foreground service, and return to the sign-in view.
2. **Automatic Hot-Reload Without APK Reinstall**:
   - `ConfigStore.syncFromAppConfigJson` tracks `frontendBuildId` from `/api/user/app-config` on service connect, `config_updated` SSE frames, and `MainActivity.onResume()`. Whenever `frontendBuildId` changes—or a `ui_reload` SSE frame arrives—the WebView flushes cache and reloads seamlessly.
3. **Declarative Hardware Alarms**:
   - `UserEventDecoder` decodes server envelopes into three behaviors:
     - `burst`: Plays `burstCount` (`1..10`) synthesized chimes at 100% `STREAM_ALARM` volume and automatically restores volume upon completion.
     - `continuous_until_ack`: Loops an urgent siren (or dual-cadence ringtone for `incoming_call`) + vibration and wakes the lockscreen via `setFullScreenIntent` (`FullScreenAlertActivity`) until the user taps **Acknowledge & Open** / **Answer / Open Call** (which POSTs `ackEndpoint` when provided, restores volume, and deep-links WebView to `deepLinkPath`) or a matching `silence` event arrives.
     - `silence`: Immediately stops playback, cancels the alert notification, dismisses `FullScreenAlertActivity`, and restores `STREAM_ALARM` when `targetAlertId` matches.
4. **WebRTC Voice Call Audio Handoff**:
   - `WebChromeClient.onPermissionRequest` verifies exact `(scheme.lowercase(), host.lowercase(), effectivePort)` equality against `ConfigStore.serverOrigin`, verifies OS `Manifest.permission.RECORD_AUDIO` (requesting it dynamically if needed), and grants strictly `arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE)`.
   - `window.UserBridge.enterCallAudioMode(speaker)` (also exposed as `window.EmployeeBridge`) synchronously stops `AlarmEngine`, restores `STREAM_ALARM`, acquires `USAGE_VOICE_COMMUNICATION` audio focus, sets `AudioManager.MODE_IN_COMMUNICATION`, and routes audio via `setCommunicationDevice` (API 31+) or `isSpeakerphoneOn` (API 26–30). `exitCallAudioMode()` clears the communication device and restores `MODE_NORMAL`.
5. **Resilient SSE & Offline SMS Backup**:
   - `UserEventForegroundService` sets `readTimeout = 35_000` ms (`> 15s` server heartbeat) to tear down half-open cellular sockets rapidly and uses `ConnectivityManager.NetworkCallback` for instant reconnect across network switches.
   - `SmsTriggerReceiver` normalizes Australian (`04xx...` / `614...` / `+614...`) and E.164 sender numbers, acquires a `60_000` ms `PARTIAL_WAKE_LOCK`, and forwards matched offline arrival triggers to `UserEventForegroundService`, catching `ForegroundServiceStartNotAllowedException` on API 31+ to invoke `AlarmEngine` and post the full-screen alarm notification directly.
6. **Self-Update (Tap-to-Update Notification, In-App Banner & `FileProvider` Installer)**:
   - `ConfigStore.syncFromAppConfigJson` reads `androidLatestVersionCode`, `androidLatestVersionName`, `androidApkUrl`, and `androidApkSha256` from `/api/user/app-config`. `AppUpdatePolicy` enforces `versionCode > installedVersionCode`, non-blank `versionName`, a 64-char hex SHA-256, and an `https://` URL on `github.com/elle4a69/assistant-ui/releases/download/...` or GitHub release CDN hosts (`objects.githubusercontent.com`, `release-assets.githubusercontent.com`).
   - `UserEventForegroundService.syncAppConfigOnce()` posts a silent notification (`app_updates_v1`, ID `4300`, `PendingIntent` requestCode `6102`) once per `versionCode` (`lastNotifiedUpdateVersionCode`) with `MainActivity.EXTRA_TRIGGER_APP_UPDATE = true`.
   - `MainActivity` displays an in-app `updateBanner` above `webView` inside a vertical `LinearLayout` (and `ReadinessSheet` surfaces an **Update Now** card), checks `packageManager.canRequestPackageInstalls()` (`Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES`), downloads via a redirect-following `OkHttpClient` to `cacheDir/updates/assistant-ui-user.apk.tmp`, verifies `AppUpdatePolicy.sha256Hex`, renames to `assistant-ui-user.apk`, and launches `Intent.ACTION_VIEW` with `FileProvider`.

---

## 5. Data Safety & Isolation

- **Zero Customer Phone PII Exposure**: Server SSE envelopes already omit `customerPhone`, `notes`, and `threadId`. As defense-in-depth, `PhoneNormalizer.redactPhoneNumbers` scrubs Australian and international 8–15 digit phone sequences (`[redacted-phone]`) inside decoded alert titles/lines and offline `SmsTriggerReceiver` previews before rendering on screen or lockscreen notifications.
- **Strict Origin Isolation**: `network_security_config.xml` blocks cleartext traffic to non-loopback hosts. External links clicked inside the WebView open in the system browser (`ACTION_VIEW`) rather than loading inside the bridged WebView, and every `UserJsBridge` method verifies the live WebView URL origin on the main thread before executing.
- **Crash-Safe Volume Recovery**: `ConfigStore` commits `preOverrideAlarmVolume` synchronously (`SharedPreferences.Editor.commit()`) only when the current value equals `-1`. Both `MainActivity.onCreate()` and `UserEventForegroundService.onCreate()` invoke `AlarmEngine.recoverStaleVolumeIfNeeded()` so an OS kill or battery depletion mid-alarm never leaves the user's `STREAM_ALARM` stuck at 100%.

---

## 6. Known Issues, Edge Cases & Outstanding Work

- **Android 13+ Sideloaded SMS Restriction**: Google blocks `RECEIVE_SMS` runtime grants on sideloaded APKs until the user explicitly enables *Allow restricted settings* in OS App Info; `ReadinessSheet.kt` surfaces step-by-step instructions and a direct App Info deep-link whenever `RECEIVE_SMS` is not yet granted.
- **OEM Aggressive Background Task Killers**: Devices from vendors with proprietary battery managers (such as Samsung OneUI, Xiaomi HyperOS, or OPPO ColorOS) can throttle foreground sockets unless battery optimization is disabled; Gate 6 in `ReadinessSheet.kt` launches `ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS` directly.
- **Do Not Disturb Policy Requirement**: Raising `STREAM_ALARM` when the device is in total-silence Do Not Disturb mode throws `SecurityException` unless `NotificationManager.isNotificationPolicyAccessGranted` is enabled; `VolumeOverrideTracker` catches `SecurityException` cleanly without corrupting the `-1` volume sentinel while Gate 3 guides the user to grant DND Policy Access.

---

## 7. Verification & Testing Commands

Run all Android unit tests, static lint checks, and debug APK assembly from PowerShell using the workspace-isolated `F:\` toolchain:

```powershell
$env:JAVA_HOME="f:\Projects\assistant-ui\tmp\android-toolchain\jdk-21"
$env:ANDROID_HOME="f:\Projects\assistant-ui\tmp\android-toolchain\sdk"
$env:ANDROID_SDK_ROOT="f:\Projects\assistant-ui\tmp\android-toolchain\sdk"
$env:GRADLE_USER_HOME="f:\Projects\assistant-ui\tmp\android-toolchain\.gradle"
$env:ANDROID_USER_HOME="f:\Projects\assistant-ui\tmp\android-toolchain\.android"
$env:TMP="f:\Projects\assistant-ui\tmp\android-toolchain\tmp"
$env:TEMP="f:\Projects\assistant-ui\tmp\android-toolchain\tmp"
Set-Location f:\Projects\assistant-ui\android
.\gradlew.bat testDebugUnitTest lintDebug assembleDebug --no-daemon
```

Verify the generated APK artifact on disk:

```powershell
Get-Item f:\Projects\assistant-ui\android\app\build\outputs\apk\debug\app-debug.apk
```

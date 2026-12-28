# Linxira Android Companion

First-party Android helper shipped with Linxira Gaming Manager as
`/usr/share/linxira/gaming-manager/linxira-android-companion.apk`.

## What it does

- `LinxiraAccessibilityService` exposes a fixed-operation accessibility
  service:
  - structured UI hierarchy dump (`dump`, with text, content description,
    resource id, clickability, bounds and center)
  - foreground package/activity (`current`)
  - tap/swipe gestures (`tap`, `swipe`)
  - click by exact visible text or resource id (`click_text`, `click_id`)
  - allow-listed global actions (`BACK`, `HOME`, `RECENTS`, `NOTIFICATIONS`,
    `QUICK_SETTINGS`)
- `LinxiraNotificationListener` exposes read-only active notifications with
  title/text/subtext/post time/ongoing fields.
- `CompanionProvider` (`content://org.linxira.companion.api`) is the only
  bridge used by `linxira-android`. It accepts one URL-safe base64 JSON argument
  naming a fixed method. It rejects callers whose UID is not Android root
  (`0`), ADB shell (`2000`), or the companion app itself.
- There is no arbitrary shell, arbitrary Intent, arbitrary file path, SQL,
  Internet permission, or network listener.

## Security model

- Installed by `linxira-android companion install` from the packaged APK only;
  no user-supplied APK path is accepted by the CLI.
- Services are exported with the Android platform bind permissions
  (`BIND_ACCESSIBILITY_SERVICE`, `BIND_NOTIFICATION_LISTENER_SERVICE`) and are
  inactive until the user explicitly enables them (`linxira-android companion
  enable` or Android Settings).
- `android:allowBackup="false"`, `android:debuggable="false"`, no exported
  activity, no Internet permission.
- `companion disable` removes the accessibility/notification settings without
  uninstalling the APK. `linxira-android root-disable` returns ADB to the
  non-root shell.

## Build

The signed APK in `data/linxira-android-companion.apk` is built from these
sources with Android SDK build-tools 35 and platform 35:

```bash
ANDROID_BUILD_TOOLS=/path/to/build-tools/35.0.0 \
ANDROID_PLATFORM_JAR=/path/to/platforms/android-35/android.jar \
python3 scripts/build-android-companion.py
```

`linxira-companion.keystore` is a non-secret, public update-signing key for
this unprivileged helper. It is not a Linxira package/release trust root and
must not be used for any other artifact. The security boundary is the provider
UID check plus Android's platform bind permissions, not this key.

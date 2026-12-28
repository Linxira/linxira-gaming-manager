---
name: linxira-android
description: "Control the Linxira Waydroid Android runtime through linxira-android fixed operations: status, accessibility UI/companion, app launching, notifications, screenshots, opt-in ADB root mode, and the Linxira Companion APK. Use when a task needs Android UI or notification automation on Linxira OS."
skill_class: system
load_policy: on-demand
risk_tags: [android, automation, privilege]
---

# Linxira Android (linxira-android)

`linxira-android` is the fixed-operation JSON CLI shipped by
`linxira-gaming-manager` at `/usr/bin/linxira-android`. It talks to the
Waydroid Android container through ADB or the optional Linxira Companion.
Installed skill: `/usr/share/linxira/agent/skills/linxira-android/SKILL.md`.

Machine-readable capability entry points:
`/usr/share/linxira/agent/capabilities.json` and
`linxira-android capabilities`. System docs:
`https://linxira.github.io/zh/docs/apps/#android-runtime` (English:
`/en/docs/apps/#android-runtime`).

## Output contract

Every invocation writes **one line of JSON** to stdout:

- success: `{"ok": true, "data": ...}`, exit code `0`;
- runtime/validation error: `{"ok": false, "error": "..."}`, exit code `1`;
- argparse usage errors use standard stderr and exit code `2`.

`--serial` selects an explicit ADB serial/host:port; otherwise the CLI
auto-connects to the Waydroid session IP reported by `waydroid status` on
port 5555. `capabilities` and `status` work before Android is running.

## Fixed commands

Read-only (except where noted):

```text
linxira-android capabilities                 # host requirements/capability JSON
linxira-android status                      # host + waydroid + android + companion
linxira-android apps [--all]                # installed packages
linxira-android ui [--backend auto|companion|uiautomator]
linxira-android current                     # foreground package/activity
linxira-android notifications [--companion]
linxira-android accessibility               # secure settings state
linxira-android root                        # shell UID, su/Magisk, root mode
linxira-android companion status            # install/enabled/provider state
```

User-triggered mutations (state changes require an explicit user decision):

```text
linxira-android tap X Y
linxira-android swipe X1 Y1 X2 Y2 [--duration MS]
linxira-android key KEY                     # allow-listed Android key events
linxira-android type TEXT                   # focused field, <= 1000 chars
linxira-android launch PACKAGE              # launcher intent for a package
linxira-android force-stop PACKAGE          # fixed am force-stop
linxira-android enable-accessibility PKG/.Service
linxira-android screenshot /user/chosen/path.png
linxira-android root-enable                 # explicit opt-in ADB root mode
linxira-android root-disable
linxira-android companion install           # packaged APK only
linxira-android companion enable            # accessibility + notification listener
linxira-android companion disable
linxira-android click-text TEXT             # companion UI action
linxira-android click-id RESOURCE_ID
linxira-android global BACK|HOME|RECENTS|NOTIFICATIONS|QUICK_SETTINGS
```

## Root boundary

`linxira-android root` is read-only. `root-enable` is an explicit user opt-in
that runs Android's fixed `adb root` transition when the Waydroid image allows
rooted debugging (`ro.debuggable=1`); `root-disable` restores the non-root
shell. Root mode is limited to the fixed `linxira-android` operations above —
there is **no arbitrary Android shell, arbitrary shell command, or host root
shell**. The CLI never calls host `sudo`/`pkexec`/package managers for these
operations and never installs Magisk/Kitsune or other third-party root images.
`su`/Magisk presence is reported only; app-level root provisioning is outside
the automatic contract.

Waydroid package installation and image initialization remain separate
Gaming Manager workflows (`bundle-android-runtime`, `waydroid init -s
VANILLA`, container service) requiring user confirmation and administrator
authorization; do not call those automatically.

## Companion boundary

`companion install` accepts only the packaged APK
`/usr/share/linxira/gaming-manager/linxira-android-companion.apk`; no
caller-supplied path is accepted by the CLI. `companion enable` enables the
accessibility service and notification listener after user confirmation.
`companion disable` removes those settings without uninstalling the app.
The companion provider accepts only Android root UID, ADB shell UID, or its
own UID, and only fixed methods; it has no Internet permission and no arbitrary
Intent/shell/file/SQL operation. `click-text`, `click-id`, `global`,
`--companion` notifications and companion UI backend require a user-enabled,
connected companion; fall back to `--backend uiautomator` / `dumpsys` when the
companion is unavailable.

## Safety rules

1. Ask the user before any mutating operation, root mode, companion install or
   service enablement, accessibility enablement, or screenshot path write.
2. Never pass unsanitized values into commands; use only documented flags.
3. Do not use `linxira-android` to gain a general root shell or bypass its fixed
   operation boundary.
4. Prefer `--backend auto`; inspect errors (`ok:false`) instead of retrying
   mutations blindly.
5. Android root/app-level root and Play Integrity/anti-cheat compatibility are
   best-effort and not guaranteed.

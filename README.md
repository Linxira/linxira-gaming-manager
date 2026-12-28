# Linxira Gaming Manager

Linxira Gaming Manager is a user-level library and compatibility workspace for
Linxira OS. It discovers Steam libraries, imports non-Steam executables,
launches games with fixed argument arrays, detects installed compatibility
tools, creates explicit restic backups, deploys the reviewed gaming environment
through a catalog-bound plan and confirmation, and exposes an Android runtime
(Waydroid) workflow with a fixed-operation `linxira-android` CLI for Zeta
accessibility automation.

The setup workflows request only `bundle-gaming-setup` or
`bundle-android-runtime` from the canonical Catalog. They show the resulting
immutable package plan and use the same fixed `linxira-components`
confirmation/apply boundary as the other Linxira software managers. They never
invoke a package manager or shell directly. Android image initialization uses
only the fixed `waydroid init -s VANILLA` and container service commands after
explicit user confirmation and administrator authorization.

Imported games use stable IDs, per-game managed prefixes, an environment
allowlist, a fixed UMU or Wine runner, optional per-game launch arguments, and
fixed GameMode / MangoHud / Gamescope wrapper flags. Only `.exe` payloads are
accepted; launch status and logs remain visible until the process exits.

State is stored in
`${XDG_DATA_HOME:-$HOME/.local/share}/linxira/gaming-manager/state.db`.
Backups use an existing restic repository and password file selected by the
user. Password contents are never stored by Gaming Manager.

## Android runtime and Zeta control

Gaming Manager owns the optional Waydroid runtime workflow:

- `bundle-android-runtime` installs official Arch packages `waydroid`,
  `android-tools` and `scrcpy` through the catalog-bound components transaction.
- The Android tab reports Wayland, binder, PipeWire audio, KVM/nested
  virtualization and Waydroid requirements, and runs only the fixed
  `waydroid init -s VANILLA` and container service provisioning commands after
  explicit confirmation.
- `linxira-android` is the fixed-operation JSON CLI for Zeta. It discovers the
  Waydroid session address, connects ADB and exposes UI hierarchy, tap/swipe/key
  input, app listing/launching, notifications, accessibility status/enabling,
  screenshots and root/su status. It intentionally has no arbitrary shell or
  arbitrary root command.

```bash
linxira-android capabilities
linxira-android status
linxira-android ui
linxira-android accessibility
linxira-android enable-accessibility com.example/.AutomationService
linxira-android launch com.example.daily
linxira-android notifications
```

from __future__ import annotations

import base64
from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from typing import Any
import xml.etree.ElementTree as ET


WAYDROID_BIN = "/usr/bin/waydroid"
ADB_BIN = "/usr/bin/adb"
SYSTEMCTL_BIN = "/usr/bin/systemctl"
PKEXEC_BIN = "/usr/bin/pkexec"
ANDROID_BUNDLE = "bundle-android-runtime"
UI_DUMP_PATH = "/sdcard/linxira_ui.xml"
ANDROID_SESSION_PORT = 5555

COMPANION_PACKAGE = "org.linxira.companion"
COMPANION_ACCESSIBILITY_SERVICE = f"{COMPANION_PACKAGE}/.LinxiraAccessibilityService"
COMPANION_NOTIFICATION_LISTENER = f"{COMPANION_PACKAGE}/.LinxiraNotificationListener"
COMPANION_PROVIDER_URI = "content://org.linxira.companion.api"
COMPANION_APK_PATH = Path("/usr/share/linxira/gaming-manager/linxira-android-companion.apk")
COMPANION_APK_ENV = "LINXIRA_ANDROID_COMPANION_APK"
COMPANION_METHODS = frozenset({
    "status", "dump", "current", "tap", "swipe", "click_text", "click_id",
    "global", "notifications",
})
GLOBAL_ACTIONS = frozenset({
    "BACK", "HOME", "RECENTS", "NOTIFICATIONS", "QUICK_SETTINGS",
})
MAGISK_PACKAGES = frozenset({
    "com.topjohnwu.magisk",
    "io.github.huskydg.magisk",
    "com.huskydg.magisk",
})
_RESOURCE_ID = re.compile(r"^[A-Za-z0-9_.:/$-]{1,200}$")

Runner = Callable[..., subprocess.CompletedProcess[bytes]]

_IPV4 = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
_TARGET = re.compile(r"^(?:[A-Za-z0-9.-]+):(\d{2,5})$")
_EMULATOR_SERIAL = re.compile(r"^emulator-\d+$")
_SAFE_SERIAL = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_PACKAGE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
_COMPONENT = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+(?:/\.?[A-Za-z0-9_.$]+)$")
_BOUNDS = re.compile(r"^\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]$")

KEY_EVENTS = frozenset({
    "HOME", "BACK", "ENTER", "DEL", "MENU", "POWER", "WAKEUP", "SLEEP",
    "APP_SWITCH", "VOLUME_UP", "VOLUME_DOWN", "VOLUME_MUTE", "MEDIA_PLAY_PAUSE",
    "DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT", "DPAD_CENTER",
})


class AndroidError(RuntimeError):
    pass


class AndroidCommandError(AndroidError):
    def __init__(self, message: str, *, returncode: int | None = None, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


@dataclass(frozen=True)
class WaydroidStatus:
    session: str
    container: str | None
    vendor_type: str | None
    ip_address: str | None
    session_user: str | None
    wayland_display: str | None
    running: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "session": self.session,
            "container": self.container,
            "vendor_type": self.vendor_type,
            "ip_address": self.ip_address,
            "session_user": self.session_user,
            "wayland_display": self.wayland_display,
            "running": self.running,
        }


def _decode(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _valid_ipv4(value: str) -> bool:
    if not _IPV4.fullmatch(value):
        return False
    return all(0 <= int(part) <= 255 for part in value.split("."))


def _validate_serial(serial: str) -> str:
    if not isinstance(serial, str) or not _SAFE_SERIAL.fullmatch(serial):
        raise ValueError("Invalid Android device serial")
    return serial


def _validate_target(target: str) -> str:
    if not isinstance(target, str) or not _TARGET.fullmatch(target):
        raise ValueError("Invalid Android network target")
    host, port_text = target.rsplit(":", 1)
    port = int(port_text)
    if not 1 <= port <= 65535:
        raise ValueError("Invalid Android network port")
    if host.replace(".", "").isdigit() and not _valid_ipv4(host):
        raise ValueError("Invalid Android network address")
    return target


def _validate_package(package: str) -> str:
    if not isinstance(package, str) or not _PACKAGE.fullmatch(package):
        raise ValueError("Invalid Android package name")
    return package


def _validate_component(component: str) -> str:
    if not isinstance(component, str) or not _COMPONENT.fullmatch(component):
        raise ValueError("Invalid Android accessibility component")
    return component


def _validate_coord(value: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100000:
        raise ValueError(f"Invalid Android coordinate: {label}")
    return value


def _validate_text(value: str, label: str, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"Invalid Android {label}")
    if any(ord(character) < 32 for character in value):
        raise ValueError(f"Invalid Android {label}")
    return value


def _component_name(value: str) -> str:
    package, _, component = value.partition("/")
    if not package or not component:
        return value
    if component.startswith("."):
        component = package + component
    return f"{package}/{component}"


def _component_enabled(entries: list[str], expected: str) -> bool:
    target = _component_name(expected)
    return any(_component_name(entry) == target for entry in entries)


def companion_apk_path() -> Path:
    override = os.environ.get(COMPANION_APK_ENV)
    path = Path(override) if override else COMPANION_APK_PATH
    if path.suffix.lower() != ".apk" or not path.is_file():
        raise AndroidError(f"Android companion APK is unavailable: {path}")
    return path


def parse_waydroid_status(text: str) -> WaydroidStatus:
    fields: dict[str, str] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        fields[key.strip().lower()] = value.strip()
    session = fields.get("session", "UNKNOWN")
    ip_address = fields.get("ip address")
    if ip_address is not None and not _valid_ipv4(ip_address):
        ip_address = None
    return WaydroidStatus(
        session=session,
        container=fields.get("container"),
        vendor_type=fields.get("vendor type"),
        ip_address=ip_address,
        session_user=fields.get("session user"),
        wayland_display=fields.get("wayland display"),
        running=session.upper() == "RUNNING",
    )


def _run_command(
    command: list[str],
    *,
    runner: Runner | None = None,
    timeout: int = 20,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    if not command or any(not isinstance(item, str) or "\x00" in item for item in command):
        raise ValueError("Invalid command array")
    execute = subprocess.run if runner is None else runner
    try:
        result = execute(
            command,
            capture_output=True,
            timeout=timeout,
            shell=False,
        )
    except FileNotFoundError as error:
        raise AndroidError(f"Executable is unavailable: {command[0]}") from error
    except subprocess.TimeoutExpired as error:
        raise AndroidError(f"Command timed out: {command[0]}") from error
    except OSError as error:
        raise AndroidError(f"Cannot run {command[0]}: {error}") from error
    if check and result.returncode != 0:
        detail = _decode(result.stderr) or _decode(result.stdout) or f"exit code {result.returncode}"
        raise AndroidCommandError(detail.strip(), returncode=result.returncode, stderr=_decode(result.stderr))
    return result


def waydroid_status(
    *,
    waydroid: str | None = None,
    runner: Runner | None = None,
    timeout: int = 10,
) -> WaydroidStatus:
    executable = waydroid or shutil.which("waydroid") or WAYDROID_BIN
    result = _run_command(
        [executable, "status"],
        runner=runner,
        timeout=timeout,
        check=True,
    )
    return parse_waydroid_status(_decode(result.stdout))


class AdbClient:
    def __init__(
        self,
        serial: str,
        *,
        adb: str | None = None,
        runner: Runner | None = None,
        timeout: int = 20,
        sleep: Callable[[float], None] | None = None,
    ):
        self.serial = _validate_serial(serial)
        self.adb = adb or shutil.which("adb") or ADB_BIN
        self.runner = runner
        self.timeout = timeout
        self._sleep = sleep or time.sleep

    def _invoke(self, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[bytes]:
        if any(not isinstance(item, str) or "\x00" in item for item in args):
            raise ValueError("Invalid adb argument")
        return _run_command(
            [self.adb, "-s", self.serial, *args],
            runner=self.runner,
            timeout=self.timeout,
            check=check,
        )

    def _shell(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
        return self._invoke(["shell", *args], check=check)

    def _shell_text(self, *args: str, check: bool = True) -> str:
        return _decode(self._shell(*args, check=check).stdout).strip()

    def _exec_out(self, *args: str) -> bytes:
        result = self._invoke(["exec-out", *args], check=True)
        stdout = result.stdout
        if isinstance(stdout, str):
            return stdout.encode("utf-8")
        return stdout or b""

    @classmethod
    def connect(
        cls,
        target: str,
        *,
        adb: str | None = None,
        runner: Runner | None = None,
        timeout: int = 10,
    ) -> AdbClient:
        target = _validate_target(target)
        executable = adb or shutil.which("adb") or ADB_BIN
        result = _run_command([executable, "connect", target], runner=runner, timeout=timeout, check=False)
        output = (_decode(result.stdout) + "\n" + _decode(result.stderr)).lower()
        if result.returncode != 0 or "cannot connect" in output or "failed to connect" in output:
            raise AndroidCommandError(
                (_decode(result.stderr) or _decode(result.stdout) or "adb connect failed").strip(),
                returncode=result.returncode,
                stderr=_decode(result.stderr),
            )
        if "connected to" not in output and "already connected" not in output:
            raise AndroidCommandError("adb did not confirm the connection", returncode=result.returncode)
        return cls(target, adb=executable, runner=runner, timeout=timeout)

    def device_info(self) -> dict[str, str]:
        return {
            "model": self._shell_text("getprop", "ro.product.model"),
            "android_version": self._shell_text("getprop", "ro.build.version.release"),
            "sdk": self._shell_text("getprop", "ro.build.version.sdk"),
            "abi": self._shell_text("getprop", "ro.product.cpu.abi"),
        }

    def root_status(self) -> dict[str, Any]:
        identity = self._shell_text("id")
        match = re.search(r"uid=(\d+)", identity)
        shell_uid = int(match.group(1)) if match else None
        su_result = self._shell("which", "su", check=False)
        su_text = _decode(su_result.stdout).strip() if su_result.returncode == 0 else ""
        magisk_result = self._shell("which", "magisk", check=False)
        magisk_text = _decode(magisk_result.stdout).strip() if magisk_result.returncode == 0 else ""
        package_result = self._shell("pm", "list", "packages", check=False)
        packages = set()
        if package_result.returncode == 0:
            for line in _decode(package_result.stdout).splitlines():
                if line.startswith("package:"):
                    packages.add(line[len("package:"):].strip())
        magisk_package = sorted(packages & MAGISK_PACKAGES)
        debuggable = self._shell_text("getprop", "ro.debuggable")
        build_tags = self._shell_text("getprop", "ro.build.tags")
        shell_is_root = shell_uid == 0
        return {
            "identity": identity,
            "shell_uid": shell_uid,
            "shell_is_root": shell_is_root,
            "su_present": bool(su_text),
            "su_path": su_text or None,
            "magisk_present": bool(magisk_text or magisk_package),
            "magisk_path": magisk_text or None,
            "magisk_package": magisk_package[0] if magisk_package else None,
            "debuggable": debuggable == "1",
            "build_tags": build_tags,
            "adb_root_capable": shell_is_root or debuggable == "1",
            "adb_root_active": shell_is_root,
            "root_backend": "adb-root" if shell_is_root else (
                "magisk" if (magisk_text or magisk_package) else ("su" if su_text else "none")
            ),
        }

    def _wait_for_root_state(self, expected: bool) -> dict[str, Any]:
        last_error = None
        for _ in range(12):
            try:
                status = self.root_status()
                if status["shell_is_root"] is expected:
                    return status
            except AndroidError as error:
                last_error = error
            self._sleep(0.5)
        target = "root" if expected else "non-root"
        detail = f" ({last_error})" if last_error else ""
        if expected:
            raise AndroidError(
                "ADB did not switch to root; enable Developer options > Rooted debugging "
                f"in Android and retry{detail}"
            )
        raise AndroidError(f"ADB did not return to {target} shell{detail}")

    def root_enable(self) -> dict[str, Any]:
        current = self.root_status()
        if current["shell_is_root"]:
            return current
        if not current["debuggable"]:
            raise AndroidError("Android image does not allow ADB root (ro.debuggable != 1)")
        result = self._invoke(["root"], check=False)
        output = (_decode(result.stdout) + "\n" + _decode(result.stderr)).strip()
        lowered = output.lower()
        if "cannot run as root" in lowered or "production builds" in lowered:
            raise AndroidError(
                "ADB root is disabled by the Android image; enable Developer options > "
                "Rooted debugging and retry"
            )
        if result.returncode != 0:
            raise AndroidCommandError(
                output or "ADB root was rejected by Android",
                returncode=result.returncode,
                stderr=_decode(result.stderr),
            )
        return self._wait_for_root_state(True)

    def root_disable(self) -> dict[str, Any]:
        current = self.root_status()
        if not current["shell_is_root"]:
            return current
        result = self._invoke(["unroot"], check=False)
        output = (_decode(result.stdout) + "\n" + _decode(result.stderr)).strip()
        if result.returncode != 0:
            raise AndroidCommandError(
                output or "ADB unroot failed",
                returncode=result.returncode,
                stderr=_decode(result.stderr),
            )
        return self._wait_for_root_state(False)

    def force_stop(self, package: str) -> dict[str, Any]:
        package = _validate_package(package)
        result = self._shell("am", "force-stop", package)
        return {"package": package, "result": _decode(result.stdout).strip()}

    def _notification_listeners(self) -> list[str]:
        raw = self._shell_text(
            "settings", "get", "secure", "enabled_notification_listeners", check=False
        )
        return [item for item in raw.split(":") if item and item != "null"]

    def _companion_installed_path(self) -> str | None:
        result = self._shell("pm", "path", COMPANION_PACKAGE, check=False)
        if result.returncode != 0:
            return None
        for line in _decode(result.stdout).splitlines():
            if line.startswith("package:"):
                return line[len("package:"):].strip()
        return None

    def companion_call(self, method: str, payload: dict[str, Any] | None = None) -> Any:
        if method not in COMPANION_METHODS:
            raise ValueError("Unsupported companion method")
        raw = json.dumps(payload or {}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(raw) > 20000:
            raise ValueError("Companion request is too large")
        argument = base64.urlsafe_b64encode(raw).decode("ascii")
        command = (
            f"content call --uri {COMPANION_PROVIDER_URI} "
            f"--method {method} --arg {argument}"
        )
        result = self._invoke(["shell", command], check=False)
        stdout = _decode(result.stdout)
        stderr = _decode(result.stderr)
        marker = "json="
        position = stdout.find(marker)
        if position < 0:
            detail = stderr.strip() or stdout.strip() or f"exit code {result.returncode}"
            raise AndroidCommandError(
                f"Companion provider is unavailable: {detail}",
                returncode=result.returncode,
                stderr=stderr,
            )
        encoded = stdout[position + len(marker):].strip()
        if encoded.endswith("}]"):
            encoded = encoded[:-2]
        try:
            document = json.loads(encoded)
        except json.JSONDecodeError as error:
            raise AndroidError("Companion returned invalid JSON") from error
        if not isinstance(document, dict):
            raise AndroidError("Companion returned an invalid response")
        if document.get("ok") is False:
            raise AndroidError(str(document.get("error") or "Companion operation failed"))
        if "data" not in document:
            raise AndroidError("Companion response is missing data")
        return document["data"]

    def companion_status(self) -> dict[str, Any]:
        installed_path = self._companion_installed_path()
        accessibility = self.accessibility_status()
        listeners = self._notification_listeners()
        status = {
            "package": COMPANION_PACKAGE,
            "installed": installed_path is not None,
            "installed_path": installed_path,
            "accessibility_enabled": _component_enabled(
                accessibility["enabled_services"], COMPANION_ACCESSIBILITY_SERVICE
            ),
            "notification_listener_enabled": _component_enabled(
                listeners, COMPANION_NOTIFICATION_LISTENER
            ),
            "provider": None,
            "provider_error": None,
        }
        if installed_path is not None:
            try:
                status["provider"] = self.companion_call("status")
            except AndroidError as error:
                status["provider_error"] = str(error)
        return status

    def companion_ui_dump(self, max_nodes: int = 500) -> dict[str, Any]:
        if isinstance(max_nodes, bool) or not isinstance(max_nodes, int) or not 1 <= max_nodes <= 2000:
            raise ValueError("Invalid UI node limit")
        return self.companion_call("dump", {"max_nodes": max_nodes})

    def companion_current(self) -> dict[str, Any]:
        return self.companion_call("current")

    def companion_tap(self, x: int, y: int) -> dict[str, Any]:
        x = _validate_coord(x, "x")
        y = _validate_coord(y, "y")
        return self.companion_call("tap", {"x": x, "y": y})

    def companion_swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> dict[str, Any]:
        x1 = _validate_coord(x1, "x1")
        y1 = _validate_coord(y1, "y1")
        x2 = _validate_coord(x2, "x2")
        y2 = _validate_coord(y2, "y2")
        if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or not 1 <= duration_ms <= 60000:
            raise ValueError("Invalid swipe duration")
        return self.companion_call(
            "swipe", {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "duration": duration_ms}
        )

    def companion_click_text(self, text: str) -> dict[str, Any]:
        text = _validate_text(text, "text", 500)
        return self.companion_call("click_text", {"text": text})

    def companion_click_id(self, resource_id: str) -> dict[str, Any]:
        if not isinstance(resource_id, str) or not _RESOURCE_ID.fullmatch(resource_id):
            raise ValueError("Invalid Android resource id")
        return self.companion_call("click_id", {"resource_id": resource_id})

    def companion_global(self, action: str) -> dict[str, Any]:
        if action not in GLOBAL_ACTIONS:
            raise ValueError("Unsupported Android global action")
        return self.companion_call("global", {"action": action})

    def companion_notifications(self) -> dict[str, Any]:
        return self.companion_call("notifications")

    def install_companion(self, apk_path: Path | None = None) -> dict[str, Any]:
        apk = Path(apk_path) if apk_path is not None else companion_apk_path()
        if apk.suffix.lower() != ".apk" or not apk.is_file():
            raise AndroidError(f"Android companion APK is unavailable: {apk}")
        result = self._invoke(["install", "-r", "-g", str(apk)], check=False)
        output = (_decode(result.stdout) + "\n" + _decode(result.stderr)).strip()
        if result.returncode != 0 or "Success" not in output:
            raise AndroidCommandError(
                output or "Companion APK installation failed",
                returncode=result.returncode,
                stderr=_decode(result.stderr),
            )
        installed_path = self._companion_installed_path()
        if installed_path is None:
            raise AndroidError("Companion APK installation was not confirmed")
        return {
            "package": COMPANION_PACKAGE,
            "installed": True,
            "installed_path": installed_path,
            "apk": str(apk),
            "output": output,
        }

    def enable_companion(self) -> dict[str, Any]:
        if self._companion_installed_path() is None:
            raise AndroidError("Linxira Android companion is not installed")
        self.enable_accessibility_service(COMPANION_ACCESSIBILITY_SERVICE)
        self._shell("cmd", "notification", "allow_listener", COMPANION_NOTIFICATION_LISTENER)
        return self.companion_status()

    def disable_companion(self) -> dict[str, Any]:
        accessibility = self.accessibility_status()
        remaining_services = [
            entry for entry in accessibility["enabled_services"]
            if _component_name(entry) != _component_name(COMPANION_ACCESSIBILITY_SERVICE)
        ]
        self._shell(
            "settings", "put", "secure", "enabled_accessibility_services",
            ":".join(remaining_services),
        )
        self._shell(
            "settings", "put", "secure", "accessibility_enabled",
            "1" if remaining_services else "0",
        )
        remaining_listeners = [
            entry for entry in self._notification_listeners()
            if _component_name(entry) != _component_name(COMPANION_NOTIFICATION_LISTENER)
        ]
        self._shell(
            "settings", "put", "secure", "enabled_notification_listeners",
            ":".join(remaining_listeners),
        )
        return self.companion_status()

    def accessibility_status(self) -> dict[str, Any]:
        raw_services = self._shell_text("settings", "get", "secure", "enabled_accessibility_services")
        services = [
            item for item in raw_services.split(":")
            if item and item != "null"
        ]
        enabled = self._shell_text("settings", "get", "secure", "accessibility_enabled") == "1"
        return {
            "enabled": enabled,
            "enabled_services": services,
            "raw_services": raw_services,
        }

    def enable_accessibility_service(self, component: str) -> dict[str, Any]:
        component = _validate_component(component)
        status = self.accessibility_status()
        services = list(status["enabled_services"])
        if component not in services:
            services.append(component)
        self._shell(
            "settings", "put", "secure", "enabled_accessibility_services", ":".join(services)
        )
        self._shell("settings", "put", "secure", "accessibility_enabled", "1")
        return self.accessibility_status()

    def list_packages(self, *, include_system: bool = False) -> list[str]:
        args = ["pm", "list", "packages"]
        if not include_system:
            args.append("-3")
        output = self._shell_text(*args)
        packages = []
        for line in output.splitlines():
            if line.startswith("package:"):
                value = line[len("package:"):].strip()
                if value:
                    packages.append(value)
        return sorted(set(packages))

    def current_activity(self) -> dict[str, str | None]:
        output = self._shell_text("dumpsys", "activity", "activities")
        match = re.search(
            r"(?:mResumedActivity|topResumedActivity)[^\n]*?\s([A-Za-z0-9_.$]+/[A-Za-z0-9_.$]+)",
            output,
        )
        if not match:
            return {"component": None, "package": None}
        component = match.group(1)
        return {"component": component, "package": component.split("/", 1)[0]}

    def launch_app(self, package: str) -> str:
        package = _validate_package(package)
        result = self._shell(
            "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1"
        )
        return _decode(result.stdout).strip()

    def tap(self, x: int, y: int) -> str:
        x = _validate_coord(x, "x")
        y = _validate_coord(y, "y")
        return self._shell_text("input", "tap", str(x), str(y))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> str:
        x1 = _validate_coord(x1, "x1")
        y1 = _validate_coord(y1, "y1")
        x2 = _validate_coord(x2, "x2")
        y2 = _validate_coord(y2, "y2")
        if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or not 1 <= duration_ms <= 60000:
            raise ValueError("Invalid swipe duration")
        return self._shell_text(
            "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration_ms)
        )

    def keyevent(self, key: str) -> str:
        if key not in KEY_EVENTS:
            raise ValueError("Unsupported Android key event")
        return self._shell_text("input", "keyevent", key)

    def type_text(self, text: str) -> str:
        if not isinstance(text, str) or not text:
            raise ValueError("Text input must not be empty")
        if len(text) > 1000 or any(ord(char) < 32 for char in text):
            raise ValueError("Text input contains unsupported characters")
        payload = shlex.quote(text.replace(" ", "%s"))
        result = self._invoke(["shell", f"input text {payload}"], check=True)
        return _decode(result.stdout).strip()

    def ui_dump(self, *, max_nodes: int = 500) -> dict[str, Any]:
        if isinstance(max_nodes, bool) or not isinstance(max_nodes, int) or not 1 <= max_nodes <= 2000:
            raise ValueError("Invalid UI node limit")
        self._shell("uiautomator", "dump", UI_DUMP_PATH)
        raw = self._exec_out("cat", UI_DUMP_PATH)
        return parse_ui_dump(raw, max_nodes=max_nodes)

    def notifications(self, *, max_chars: int = 200000) -> dict[str, Any]:
        if isinstance(max_chars, bool) or not isinstance(max_chars, int) or not 100 <= max_chars <= 2000000:
            raise ValueError("Invalid notification limit")
        result = self._shell("dumpsys", "notification", "--noredact", check=False)
        if result.returncode != 0 or not _decode(result.stdout).strip():
            result = self._shell("dumpsys", "notification", check=False)
        if result.returncode != 0:
            raise AndroidCommandError(
                (_decode(result.stderr) or "Cannot read Android notifications").strip(),
                returncode=result.returncode,
                stderr=_decode(result.stderr),
            )
        text = _decode(result.stdout)
        truncated = len(text) > max_chars
        return {"raw": text[:max_chars], "truncated": truncated}

    def screenshot(self, path: str | Path) -> dict[str, Any]:
        if not isinstance(path, (str, Path)) or not str(path):
            raise ValueError("Screenshot path is required")
        raw = self._exec_out("screencap", "-p")
        if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
            raise AndroidError("Android did not return a PNG screenshot")
        target = Path(path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=".linxira-android-", dir=target.parent)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, target)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        return {"path": str(target), "bytes": len(raw)}


def parse_ui_dump(raw: bytes | str, *, max_nodes: int = 500) -> dict[str, Any]:
    text = _decode(raw)
    if not text.strip():
        raise AndroidError("UI hierarchy dump is empty")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as error:
        raise AndroidError(f"Invalid UI hierarchy XML: {error}") from error
    nodes: list[dict[str, Any]] = []
    for element in root.iter("node"):
        attrs = element.attrib
        text_value = attrs.get("text", "")
        description = attrs.get("content-desc", "")
        resource_id = attrs.get("resource-id", "")
        clickable = attrs.get("clickable") == "true"
        long_clickable = attrs.get("long-clickable") == "true"
        if not (text_value or description or resource_id or clickable or long_clickable):
            continue
        bounds_text = attrs.get("bounds", "")
        center = None
        match = _BOUNDS.fullmatch(bounds_text)
        if match:
            left, top, right, bottom = (int(value) for value in match.groups())
            center = [(left + right) // 2, (top + bottom) // 2]
        nodes.append({
            "class": attrs.get("class", ""),
            "package": attrs.get("package", ""),
            "text": text_value,
            "content_desc": description,
            "resource_id": resource_id,
            "clickable": clickable,
            "long_clickable": long_clickable,
            "enabled": attrs.get("enabled") == "true",
            "checked": attrs.get("checked") == "true",
            "selected": attrs.get("selected") == "true",
            "bounds": bounds_text,
            "center": center,
        })
        if len(nodes) >= max_nodes:
            break
    return {"nodes": nodes, "count": len(nodes), "truncated": len(nodes) >= max_nodes}


def connect_waydroid(
    *,
    adb: str | None = None,
    runner: Runner | None = None,
    timeout: int = 10,
) -> AdbClient:
    status = waydroid_status(runner=runner, timeout=timeout)
    if not status.running:
        raise AndroidError("Waydroid session is not running")
    if not status.ip_address:
        raise AndroidError("Waydroid did not report an IP address")
    target = f"{status.ip_address}:{ANDROID_SESSION_PORT}"
    return AdbClient.connect(target, adb=adb, runner=runner, timeout=timeout)


def host_capabilities(
    *,
    env: dict[str, str] | None = None,
    root: Path = Path("/"),
    which: Callable[[str], str | None] = shutil.which,
) -> dict[str, Any]:
    environment = dict(os.environ if env is None else env)
    root = Path(root)

    def exists(relative: str) -> bool:
        try:
            return (root / relative.lstrip("/")).exists()
        except OSError:
            return False

    def read_text(relative: str) -> str:
        try:
            return (root / relative.lstrip("/")).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    wayland = bool(environment.get("WAYLAND_DISPLAY")) or environment.get("XDG_SESSION_TYPE") == "wayland"
    session_type = environment.get("XDG_SESSION_TYPE") or ("wayland" if wayland else "unknown")
    waydroid_installed = bool(which("waydroid"))
    adb_installed = bool(which("adb"))
    scrcpy_installed = bool(which("scrcpy"))
    modules = read_text("/proc/modules")
    binder = (
        exists("/dev/binderfs")
        or exists("/dev/binder")
        or exists("/sys/module/rust_binder")
        or exists("/sys/module/binder_linux")
        or "rust_binder" in modules
        or "binder_linux" in modules
    )
    kvm = exists("/dev/kvm")
    cpuinfo = read_text("/proc/cpuinfo").lower()
    cpu_virtualization = ("vmx" in cpuinfo) or ("svm" in cpuinfo)
    nested_values = []
    for module in ("kvm_intel", "kvm_amd"):
        value = read_text(f"/sys/module/{module}/parameters/nested").strip().lower()
        if value:
            nested_values.append(value in {"1", "y", "yes"})
    nested_enabled = any(nested_values) if nested_values else None

    gpu_ids: set[str] = set()
    try:
        for vendor_path in root.glob("sys/class/drm/card*/device/vendor"):
            vendor_id = vendor_path.read_text(encoding="utf-8", errors="replace").strip().lower()
            gpu_ids.add(vendor_id)
    except OSError:
        pass
    gpu_names = sorted({
        {"0x8086": "intel", "0x1002": "amd", "0x10de": "nvidia"}.get(value, value)
        for value in gpu_ids
    })

    runtime_dir = environment.get("XDG_RUNTIME_DIR")
    pulse_socket = bool(environment.get("PULSE_SERVER"))
    if runtime_dir:
        try:
            pulse_socket = pulse_socket or (Path(runtime_dir) / "pulse/native").exists()
        except OSError:
            pass
    pipewire_commands = any(which(name) for name in ("pipewire-pulse", "pactl", "wpctl"))

    missing = []
    if not wayland:
        missing.append("Wayland session")
    if not binder:
        missing.append("binder kernel support")
    if not waydroid_installed:
        missing.append("waydroid package")
    if not adb_installed:
        missing.append("android-tools package")
    if not pulse_socket:
        missing.append("PulseAudio/PipeWire socket")

    return {
        "session_type": session_type,
        "wayland": wayland,
        "waydroid_installed": waydroid_installed,
        "adb_installed": adb_installed,
        "scrcpy_installed": scrcpy_installed,
        "binder_support": binder,
        "kvm_available": kvm,
        "cpu_virtualization": cpu_virtualization,
        "nested_virtualization": nested_enabled,
        "gpu_vendors": gpu_names,
        "pulse_socket": pulse_socket,
        "pipewire_commands": pipewire_commands,
        "audio_ready": pulse_socket,
        "waydroid_ready": wayland and binder and waydroid_installed and adb_installed,
        "avd_ready": kvm and cpu_virtualization,
        "missing_for_waydroid": missing,
    }


def full_status(
    *,
    runner: Runner | None = None,
    env: dict[str, str] | None = None,
    root: Path = Path("/"),
    which: Callable[[str], str | None] = shutil.which,
) -> dict[str, Any]:
    capabilities = host_capabilities(env=env, root=root, which=which)
    result: dict[str, Any] = {
        "host": capabilities,
        "waydroid": None,
        "android": None,
        "errors": [],
    }
    try:
        status = waydroid_status(runner=runner)
        result["waydroid"] = status.as_dict()
    except AndroidError as error:
        result["errors"].append(f"waydroid: {error}")
        return result
    if not result["waydroid"]["running"] or not capabilities["adb_installed"]:
        return result
    try:
        client = connect_waydroid(runner=runner)
        result["android"] = {
            "serial": client.serial,
            "device": client.device_info(),
            "root": client.root_status(),
            "accessibility": client.accessibility_status(),
            "current_activity": client.current_activity(),
            "companion": client.companion_status(),
        }
    except AndroidError as error:
        result["errors"].append(f"android: {error}")
    return result


def provision_commands() -> tuple[tuple[str, ...], ...]:
    return (
        (PKEXEC_BIN, WAYDROID_BIN, "init", "-s", "VANILLA"),
        (PKEXEC_BIN, SYSTEMCTL_BIN, "enable", "--now", "waydroid-container.service"),
    )


def waydroid_session_commands() -> dict[str, tuple[str, ...]]:
    return {
        "session": (WAYDROID_BIN, "session", "start"),
        "ui": (WAYDROID_BIN, "show-full-ui"),
    }


def provision_android(
    *,
    runner: Runner | None = None,
    timeout: int = 900,
) -> str:
    outputs: list[str] = []
    for command in provision_commands():
        result = _run_command(list(command), runner=runner, timeout=timeout, check=True)
        text = (_decode(result.stdout) or _decode(result.stderr)).strip()
        if text:
            outputs.append(text)
    return "\n".join(outputs)

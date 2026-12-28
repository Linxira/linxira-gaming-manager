from __future__ import annotations

import base64
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock
import zipfile

from linxira_gaming_manager import android_cli
from linxira_gaming_manager.android import (
    COMPANION_ACCESSIBILITY_SERVICE,
    COMPANION_NOTIFICATION_LISTENER,
    COMPANION_PACKAGE,
    PKEXEC_BIN,
    SYSTEMCTL_BIN,
    WAYDROID_BIN,
    AdbClient,
    AndroidError,
    connect_waydroid,
    full_status,
    host_capabilities,
    parse_waydroid_status,
    provision_android,
    provision_commands,
    waydroid_session_commands,
    waydroid_status,
)


def result(stdout: bytes | str = b"", stderr: bytes | str = b"", code: int = 0):
    return subprocess.CompletedProcess(["cmd"], code, stdout, stderr)


class WaydroidStatusTests(unittest.TestCase):
    def test_parses_running_status_with_ip(self):
        status = parse_waydroid_status(
            "Session:\tRUNNING\n"
            "Container:\tRUNNING\n"
            "Vendor type:\tMAINLINE\n"
            "IP address:\t192.168.240.112\n"
            "Session user:\tuser(1000)\n"
            "Wayland display:\twayland-0\n"
        )
        self.assertTrue(status.running)
        self.assertEqual(status.ip_address, "192.168.240.112")
        self.assertEqual(status.container, "RUNNING")
        self.assertEqual(status.wayland_display, "wayland-0")

    def test_stopped_status_and_invalid_ip_are_safe(self):
        status = parse_waydroid_status("Session:\tSTOPPED\nIP address:\tnot-an-ip\n")
        self.assertFalse(status.running)
        self.assertIsNone(status.ip_address)

    def test_waydroid_status_uses_fixed_command(self):
        calls = []

        def run(command, **kwargs):
            calls.append((command, kwargs))
            return result(stdout="Session:\tRUNNING\nIP address:\t192.168.240.112\n")

        status = waydroid_status(waydroid="/usr/bin/waydroid", runner=run)
        self.assertTrue(status.running)
        self.assertEqual(calls[0][0], ["/usr/bin/waydroid", "status"])
        self.assertFalse(calls[0][1]["shell"])


class HostCapabilityTests(unittest.TestCase):
    def test_reports_ready_waydroid_host_capabilities(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "dev").mkdir()
            (root / "dev/binderfs").mkdir()
            (root / "dev/kvm").write_bytes(b"")
            (root / "proc").mkdir()
            (root / "proc/cpuinfo").write_text("flags : vmx\n", encoding="utf-8")
            (root / "sys/module/kvm_intel/parameters").mkdir(parents=True)
            (root / "sys/module/kvm_intel/parameters/nested").write_text("Y\n", encoding="utf-8")
            (root / "sys/module/rust_binder").mkdir(parents=True)
            vendor = root / "sys/class/drm/card0/device/vendor"
            vendor.parent.mkdir(parents=True)
            vendor.write_text("0x1002\n", encoding="utf-8")
            runtime = root / "run/user/1000"
            (runtime / "pulse").mkdir(parents=True)
            (runtime / "pulse/native").write_bytes(b"")
            which = lambda name: f"/usr/bin/{name}" if name in {
                "waydroid", "adb", "scrcpy", "pipewire-pulse"
            } else None
            report = host_capabilities(
                env={
                    "WAYLAND_DISPLAY": "wayland-0",
                    "XDG_SESSION_TYPE": "wayland",
                    "XDG_RUNTIME_DIR": str(runtime),
                },
                root=root,
                which=which,
            )
        self.assertTrue(report["waydroid_ready"])
        self.assertTrue(report["binder_support"])
        self.assertTrue(report["audio_ready"])
        self.assertTrue(report["kvm_available"])
        self.assertTrue(report["cpu_virtualization"])
        self.assertTrue(report["nested_virtualization"])
        self.assertTrue(report["avd_ready"])
        self.assertEqual(report["gpu_vendors"], ["amd"])
        self.assertEqual(report["missing_for_waydroid"], [])

    def test_reports_missing_requirements_without_linux_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = host_capabilities(
                env={"XDG_SESSION_TYPE": "x11"},
                root=root,
                which=lambda _name: None,
            )
        self.assertFalse(report["waydroid_ready"])
        self.assertFalse(report["wayland"])
        self.assertFalse(report["binder_support"])
        self.assertFalse(report["audio_ready"])
        self.assertIn("Wayland session", report["missing_for_waydroid"])
        self.assertIn("waydroid package", report["missing_for_waydroid"])


class AdbClientTests(unittest.TestCase):
    def record_runner(self, responses):
        calls = []

        def run(command, **kwargs):
            calls.append((command, kwargs))
            if callable(responses):
                return responses(command)
            for suffix, value in responses:
                if command[-len(suffix):] == suffix:
                    return value
            return result()

        return calls, run

    def test_connect_validates_target_and_confirms(self):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            return result(stdout="connected to 192.168.240.112:5555\n")

        client = AdbClient.connect("192.168.240.112:5555", adb="/usr/bin/adb", runner=run)
        self.assertEqual(client.serial, "192.168.240.112:5555")
        self.assertEqual(calls[0], ["/usr/bin/adb", "connect", "192.168.240.112:5555"])
        with self.assertRaises(ValueError):
            AdbClient.connect("192.168.240.112;rm -rf /", adb="/usr/bin/adb", runner=run)

    def test_root_accessibility_and_device_info(self):
        def respond(command):
            if command[-2:] == ["getprop", "ro.product.model"]:
                return result(stdout="Pixel_5\n")
            if command[-2:] == ["getprop", "ro.build.version.release"]:
                return result(stdout="13\n")
            if command[-2:] == ["getprop", "ro.build.version.sdk"]:
                return result(stdout="33\n")
            if command[-2:] == ["getprop", "ro.product.cpu.abi"]:
                return result(stdout="x86_64\n")
            if command[-2:] == ["shell", "id"]:
                return result(stdout="uid=0(root) gid=0(root)\n")
            if command[-3:] == ["shell", "which", "su"]:
                return result(stdout="/system/xbin/su\n")
            if command[-2:] == ["getprop", "ro.debuggable"]:
                return result(stdout="1\n")
            if command[-2:] == ["getprop", "ro.build.tags"]:
                return result(stdout="test-keys\n")
            return result()

        calls, runner = self.record_runner(respond)
        client = AdbClient("emulator-5554", adb="/usr/bin/adb", runner=runner)
        info = client.device_info()
        root = client.root_status()
        self.assertEqual(info["android_version"], "13")
        self.assertTrue(root["shell_is_root"])
        self.assertTrue(root["su_present"])
        self.assertTrue(root["adb_root_capable"])
        self.assertTrue(root["adb_root_active"])
        self.assertEqual(root["root_backend"], "adb-root")
        self.assertFalse(root["magisk_present"])
        self.assertGreater(len(calls), 5)

    def test_enable_accessibility_service_merges_and_validates(self):
        state = {"services": "com.example/.Existing", "enabled": "1"}
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            if command[-4:] == ["settings", "get", "secure", "enabled_accessibility_services"]:
                return result(stdout=state["services"] + "\n")
            if command[-4:] == ["settings", "get", "secure", "accessibility_enabled"]:
                return result(stdout=state["enabled"] + "\n")
            if "put" in command and "enabled_accessibility_services" in command:
                state["services"] = command[-1]
                return result()
            if "put" in command and "accessibility_enabled" in command:
                state["enabled"] = command[-1]
                return result()
            return result()

        client = AdbClient("emulator-5554", adb="/usr/bin/adb", runner=run)
        self.assertEqual(
            client.accessibility_status()["enabled_services"],
            ["com.example/.Existing"],
        )
        updated = client.enable_accessibility_service("com.zeta.helper/.AutoService")
        self.assertEqual(
            updated["enabled_services"],
            ["com.example/.Existing", "com.zeta.helper/.AutoService"],
        )
        client.enable_accessibility_service("com.zeta.helper/.AutoService")
        self.assertEqual(state["services"].count("com.zeta.helper/.AutoService"), 1)
        with self.assertRaises(ValueError):
            client.enable_accessibility_service("com.bad/.Svc; rm -rf /")

    def test_ui_dump_parses_text_clickable_and_center(self):
        xml = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<hierarchy rotation="0">'
            b'<node class="android.widget.FrameLayout" text="" content-desc="" resource-id="" '
            b'clickable="false" long-clickable="false" enabled="true" checked="false" '
            b'selected="false" bounds="[0,0][1080,2400]"/>'
            b'<node class="android.widget.Button" text="Daily report" content-desc="" '
            b'resource-id="com.example:id/report" clickable="true" long-clickable="false" '
            b'enabled="true" checked="false" selected="false" package="com.example" '
            b'bounds="[100,200][980,400]"/>'
            b"</hierarchy>"
        )

        def run(command, **kwargs):
            if "uiautomator" in command:
                return result(stdout="UI hierchary dumped to: /sdcard/linxira_ui.xml\n")
            if "cat" in command:
                return result(stdout=xml)
            return result()

        client = AdbClient("emulator-5554", adb="/usr/bin/adb", runner=run)
        dump = client.ui_dump()
        self.assertEqual(dump["count"], 1)
        node = dump["nodes"][0]
        self.assertEqual(node["text"], "Daily report")
        self.assertEqual(node["package"], "com.example")
        self.assertEqual(node["center"], [540, 300])
        self.assertTrue(node["clickable"])

    def test_type_text_quotes_remote_shell_metacharacters(self):
        calls = []

        def run(command, **kwargs):
            calls.append((command, kwargs))
            return result()

        client = AdbClient("emulator-5554", adb="/usr/bin/adb", runner=run)
        client.type_text("a;b c")
        self.assertEqual(
            calls[0][0],
            ["/usr/bin/adb", "-s", "emulator-5554", "shell", "input text 'a;b%sc'"],
        )
        self.assertFalse(calls[0][1]["shell"])
        for bad in ("", "line\nbreak", "x" * 1001):
            with self.assertRaises(ValueError):
                client.type_text(bad)

    def test_tap_swipe_key_launch_and_input_validation(self):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            return result(stdout="ok\n")

        client = AdbClient("emulator-5554", adb="/usr/bin/adb", runner=run)
        client.tap(10, 20)
        client.swipe(1, 2, 3, 4, 250)
        client.keyevent("HOME")
        client.launch_app("com.example.daily")
        self.assertEqual(calls[0][-4:], ["input", "tap", "10", "20"])
        self.assertEqual(calls[1][-7:], ["input", "swipe", "1", "2", "3", "4", "250"])
        self.assertEqual(calls[2][-3:], ["input", "keyevent", "HOME"])
        self.assertIn("com.example.daily", calls[3])
        for bad in (-1, 100001, True):
            with self.assertRaises(ValueError):
                client.tap(bad, 1)
        with self.assertRaises(ValueError):
            client.keyevent("SHELL")
        with self.assertRaises(ValueError):
            client.launch_app("com.example;reboot")

    def test_notifications_fallback_and_screenshot(self):
        def run(command, **kwargs):
            if "--noredact" in command:
                return result(stderr="permission denied", code=1)
            if "dumpsys" in command:
                return result(stdout="NotificationRecord: daily summary\n")
            if "screencap" in command:
                return result(stdout=b"\x89PNG\r\n\x1a\nrest")
            return result()

        client = AdbClient("emulator-5554", adb="/usr/bin/adb", runner=run)
        notes = client.notifications()
        self.assertIn("daily summary", notes["raw"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "screen.png"
            shot = client.screenshot(path)
            self.assertEqual(shot["bytes"], len(b"\x89PNG\r\n\x1a\nrest"))
            self.assertEqual(path.read_bytes(), b"\x89PNG\r\n\x1a\nrest")

        def bad_png(command, **kwargs):
            return result(stdout=b"not a png")

        with tempfile.TemporaryDirectory() as directory, self.assertRaises(AndroidError):
            AdbClient("emulator-5554", adb="/usr/bin/adb", runner=bad_png).screenshot(
                Path(directory) / "bad.png"
            )

    def test_connect_waydroid_uses_reported_ip(self):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            if command[-1] == "status":
                return result(stdout="Session:\tRUNNING\nIP address:\t192.168.240.112\n")
            if "connect" in command:
                return result(stdout="connected to 192.168.240.112:5555\n")
            return result()

        client = connect_waydroid(adb="/usr/bin/adb", runner=run)
        self.assertEqual(client.serial, "192.168.240.112:5555")
        self.assertEqual(calls[1], ["/usr/bin/adb", "connect", "192.168.240.112:5555"])

        def stopped(command, **kwargs):
            return result(stdout="Session:\tSTOPPED\n")

        with self.assertRaises(AndroidError):
            connect_waydroid(adb="/usr/bin/adb", runner=stopped)

    def test_full_status_includes_root_and_accessibility(self):
        def run(command, **kwargs):
            if command[-1] == "status":
                return result(stdout="Session:\tRUNNING\nIP address:\t192.168.240.112\n")
            if "connect" in command:
                return result(stdout="connected to 192.168.240.112:5555\n")
            if command[-2:] == ["getprop", "ro.product.model"]:
                return result(stdout="Waydroid\n")
            if command[-2:] == ["getprop", "ro.build.version.release"]:
                return result(stdout="13\n")
            if command[-2:] == ["getprop", "ro.build.version.sdk"]:
                return result(stdout="33\n")
            if command[-2:] == ["getprop", "ro.product.cpu.abi"]:
                return result(stdout="x86_64\n")
            if command[-2:] == ["shell", "id"]:
                return result(stdout="uid=0(root)\n")
            if command[-3:] == ["shell", "which", "su"]:
                return result(stdout="/system/bin/su\n")
            return result()

        report = full_status(
            runner=run,
            env={},
            root=Path(tempfile.gettempdir()),
            which=lambda name: f"/usr/bin/{name}" if name in ("waydroid", "adb") else None,
        )
        self.assertTrue(report["waydroid"]["running"])
        self.assertEqual(report["android"]["serial"], "192.168.240.112:5555")
        self.assertTrue(report["android"]["root"]["shell_is_root"])
        self.assertEqual(report["errors"], [])


    def test_root_enable_and_disable_use_opt_in_adb_root(self):
        state = {"root": False, "debuggable": "1"}
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            if command[-1] == "root":
                state["root"] = True
                return result(stdout="restarting adbd as root\n")
            if command[-1] == "unroot":
                state["root"] = False
                return result(stdout="restarting adbd as non root\n")
            if command[-2:] == ["shell", "id"]:
                return result(
                    stdout=(
                        "uid=0(root) gid=0(root)\n" if state["root"]
                        else "uid=2000(shell) gid=2000(shell)\n"
                    )
                )
            if command[-3:] == ["shell", "which", "su"]:
                return result(code=1)
            if command[-3:] == ["shell", "which", "magisk"]:
                return result(code=1)
            if command[-2:] == ["getprop", "ro.debuggable"]:
                return result(stdout=state["debuggable"] + "\n")
            if command[-2:] == ["getprop", "ro.build.tags"]:
                return result(stdout="test-keys\n")
            return result()

        client = AdbClient(
            "emulator-5554", adb="/usr/bin/adb", runner=run, sleep=lambda _: None
        )
        enabled = client.root_enable()
        self.assertTrue(enabled["shell_is_root"])
        self.assertTrue(enabled["adb_root_active"])
        self.assertIn(["root"], [call[-1:] for call in calls])
        disabled = client.root_disable()
        self.assertFalse(disabled["shell_is_root"])
        self.assertFalse(disabled["adb_root_active"])
        self.assertIn(["unroot"], [call[-1:] for call in calls])

        state["debuggable"] = "0"
        state["root"] = False
        with self.assertRaisesRegex(AndroidError, "ro.debuggable"):
            client.root_enable()

        state["debuggable"] = "1"

        def rejected(command, **kwargs):
            if command[-1] == "root":
                return result(stderr="adbd cannot run as root in production builds\n", code=1)
            return run(command, **kwargs)

        with self.assertRaisesRegex(AndroidError, "ADB root"):
            AdbClient(
                "emulator-5554", adb="/usr/bin/adb", runner=rejected, sleep=lambda _: None
            ).root_enable()

    def test_companion_call_encodes_json_and_parses_bundle(self):
        calls = []
        json_payload = json.dumps({"ok": True, "data": {"count": 1, "nodes": [{"text": "Daily"}]}})

        def run(command, **kwargs):
            calls.append((command, kwargs))
            return result(stdout="Result: Bundle[{json=" + json_payload + "}]\n")

        client = AdbClient("emulator-5554", adb="/usr/bin/adb", runner=run)
        data = client.companion_ui_dump()
        self.assertEqual(data["nodes"][0]["text"], "Daily")
        command = calls[0][0]
        self.assertEqual(command[:4], ["/usr/bin/adb", "-s", "emulator-5554", "shell"])
        self.assertIn("--method dump", command[4])
        self.assertIn("--uri content://org.linxira.companion.api", command[4])
        encoded = command[4].rsplit("--arg ", 1)[1]
        decoded = json.loads(base64.urlsafe_b64decode(encoded.encode("ascii")))
        self.assertEqual(decoded, {"max_nodes": 500})
        self.assertFalse(calls[0][1]["shell"])

        def provider_error(command, **kwargs):
            return result(stdout='Result: Bundle[{json={"ok":false,"error":"service not connected"}}]\n')

        with self.assertRaisesRegex(AndroidError, "service not connected"):
            AdbClient("emulator-5554", adb="/usr/bin/adb", runner=provider_error).companion_ui_dump()
        with self.assertRaises(ValueError):
            client.companion_call("shell", {})

    def test_companion_status_install_enable_and_disable(self):
        state = {
            "installed": False,
            "a11y": "com.example/.Other",
            "listeners": "com.example/.Listener",
            "enabled": "1",
        }
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            if "pm" in command and "path" in command and COMPANION_PACKAGE in command:
                if state["installed"]:
                    return result(stdout="package:/data/app/org.linxira.companion/base.apk\n")
                return result(code=1)
            if "install" in command:
                state["installed"] = True
                return result(stdout="Performing Streamed Install\nSuccess\n")
            if command[-4:] == ["settings", "get", "secure", "enabled_accessibility_services"]:
                return result(stdout=state["a11y"] + "\n")
            if command[-4:] == ["settings", "get", "secure", "accessibility_enabled"]:
                return result(stdout=state["enabled"] + "\n")
            if command[-4:] == ["settings", "get", "secure", "enabled_notification_listeners"]:
                return result(stdout=state["listeners"] + "\n")
            if "put" in command and "enabled_accessibility_services" in command:
                state["a11y"] = command[-1]
                return result()
            if "put" in command and "accessibility_enabled" in command:
                state["enabled"] = command[-1]
                return result()
            if "put" in command and "enabled_notification_listeners" in command:
                state["listeners"] = command[-1]
                return result()
            if "allow_listener" in command:
                state["listeners"] = state["listeners"] + ":" + command[-1]
                return result()
            if command and "content call" in command[-1]:
                if state["installed"]:
                    payload = json.dumps({
                        "ok": True,
                        "data": {
                            "package": COMPANION_PACKAGE,
                            "version": 1,
                            "accessibility_connected": True,
                            "notification_listener_connected": True,
                        },
                    })
                    return result(stdout="Result: Bundle[{json=" + payload + "}]\n")
                return result(stderr="provider unavailable\n", code=1)
            return result()

        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / "companion.apk"
            apk.write_bytes(b"PK")
            client = AdbClient("emulator-5554", adb="/usr/bin/adb", runner=run)
            before = client.companion_status()
            self.assertFalse(before["installed"])
            installed = client.install_companion(apk)
            self.assertTrue(installed["installed"])
            enabled = client.enable_companion()
            self.assertTrue(enabled["accessibility_enabled"])
            self.assertTrue(enabled["notification_listener_enabled"])
            self.assertTrue(enabled["provider"]["accessibility_connected"])
            disabled = client.disable_companion()
            self.assertFalse(disabled["accessibility_enabled"])
            self.assertFalse(disabled["notification_listener_enabled"])
            self.assertNotIn("LinxiraAccessibilityService", state["a11y"])
            self.assertNotIn("LinxiraNotificationListener", state["listeners"])
            with mock.patch.dict("os.environ", {}, clear=True):
                with self.assertRaises(AndroidError):
                    client.install_companion()

    def test_companion_validation_and_force_stop(self):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            return result(stdout="ok\n")

        client = AdbClient("emulator-5554", adb="/usr/bin/adb", runner=run)
        self.assertEqual(client.force_stop("com.example.daily")["package"], "com.example.daily")
        self.assertIn("force-stop", calls[-1])
        with self.assertRaises(ValueError):
            client.companion_click_text("")
        with self.assertRaises(ValueError):
            client.companion_click_id("com.example:id/bad;rm")
        with self.assertRaises(ValueError):
            client.companion_global("SHELL")
        with self.assertRaises(ValueError):
            client.force_stop("com.example;reboot")


class ProvisioningTests(unittest.TestCase):
    def test_provision_commands_are_fixed_and_explicit(self):
        commands = provision_commands()
        self.assertEqual(commands[0], (PKEXEC_BIN, WAYDROID_BIN, "init", "-s", "VANILLA"))
        self.assertEqual(
            commands[1],
            (PKEXEC_BIN, SYSTEMCTL_BIN, "enable", "--now", "waydroid-container.service"),
        )
        self.assertEqual(waydroid_session_commands()["session"][0], WAYDROID_BIN)

    def test_provision_runs_only_fixed_commands(self):
        calls = []

        def run(command, **kwargs):
            calls.append((command, kwargs))
            return result(stdout="ok\n")

        output = provision_android(runner=run)
        self.assertEqual(output, "ok\nok")
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(isinstance(call[0], list) for call in calls))
        self.assertTrue(all(call[1]["shell"] is False for call in calls))

    def test_missing_privileged_runner_is_wrapped_as_android_error(self):
        def run(command, **kwargs):
            raise FileNotFoundError(command[0])

        with self.assertRaises(AndroidError):
            provision_android(runner=run)


class CliTests(unittest.TestCase):
    def test_cli_emits_json_and_has_no_arbitrary_shell_command(self):
        with mock.patch.object(
            android_cli, "host_capabilities", return_value={"waydroid_ready": True}
        ):
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = android_cli.main(["capabilities"])
        self.assertEqual(code, 0)
        document = json.loads(buffer.getvalue())
        self.assertEqual(document["ok"], True)
        self.assertTrue(document["data"]["waydroid_ready"])
        parser = android_cli.build_parser()
        subparser_action = next(
            action for action in parser._actions
            if action.dest == "command"
        )
        self.assertNotIn("shell", subparser_action.choices)
        self.assertNotIn("exec", subparser_action.choices)

    def test_cli_reports_validation_errors_as_json(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = android_cli.main(["tap", "-1", "2"])
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(buffer.getvalue())["ok"])


class AndroidSafetyTests(unittest.TestCase):
    def test_cli_routes_root_and_companion_commands_as_json(self):
        fake = mock.Mock()
        fake.root_enable.return_value = {"shell_is_root": True}
        fake.companion_status.return_value = {"installed": True}
        fake.companion_click_text.return_value = {"clicked": True}
        fake.companion_global.return_value = {"result": True}
        fake.companion_ui_dump.return_value = {"count": 0}
        with mock.patch.object(android_cli, "connect_waydroid", return_value=fake):
            for argv, key in (
                (["root-enable"], "shell_is_root"),
                (["companion", "status"], "installed"),
                (["click-text", "Daily"], "clicked"),
                (["global", "HOME"], "result"),
                (["ui", "--backend", "companion"], "count"),
            ):
                buffer = io.StringIO()
                with contextlib.redirect_stdout(buffer):
                    code = android_cli.main(argv)
                self.assertEqual(code, 0, argv)
                document = json.loads(buffer.getvalue())
                self.assertTrue(document["ok"])
                self.assertIn(key, document["data"])

    def test_companion_apk_is_packaged_and_contains_fixed_components(self):
        root = Path(__file__).parents[1]
        apk = root / "data/linxira-android-companion.apk"
        self.assertTrue(apk.is_file())
        with zipfile.ZipFile(apk) as archive:
            names = set(archive.namelist())
            self.assertIn("AndroidManifest.xml", names)
            self.assertIn("classes.dex", names)
            self.assertIn("resources.arsc", names)
            self.assertIn("res/xml/accessibility_service_config.xml", names)
            manifest = archive.read("AndroidManifest.xml")
            self.assertIn(COMPANION_PACKAGE.encode("utf-16le"), manifest)
            self.assertIn("LinxiraAccessibilityService".encode("utf-16le"), manifest)
            self.assertIn("LinxiraNotificationListener".encode("utf-16le"), manifest)
            self.assertIn("CompanionProvider".encode("utf-16le"), manifest)
            dex = archive.read("classes.dex")
            self.assertIn(COMPANION_PACKAGE.encode(), dex)
            self.assertIn(b"LinxiraAccessibilityService", dex)

    def test_android_sources_do_not_use_shell_or_privileged_packages(self):
        root = Path(__file__).parents[1] / "src/linxira_gaming_manager"
        for name in ("android.py", "android_cli.py", "app.py"):
            source = (root / name).read_text(encoding="utf-8")
            for forbidden in ("sudo", "pacman", "flatpak", "shell=True"):
                self.assertNotIn(forbidden, source, f"{name}: {forbidden}")
        self.assertNotIn("pkexec", (root / "app.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

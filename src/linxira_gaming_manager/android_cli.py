from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from .android import (
    AdbClient,
    AndroidError,
    connect_waydroid,
    full_status,
    host_capabilities,
)


def _emit(document: dict[str, Any]) -> None:
    print(json.dumps(document, ensure_ascii=False, sort_keys=True))


def _client(args: argparse.Namespace) -> AdbClient:
    if args.serial:
        return AdbClient(args.serial)
    return connect_waydroid()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="linxira-android",
        description="Fixed-operation Android control interface for Linxira and Zeta",
    )
    parser.add_argument("--serial", help="ADB serial or host:port; defaults to the Waydroid session")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("capabilities", help="Report host Android environment capabilities")
    subparsers.add_parser("status", help="Report host, Waydroid and Android status")

    apps = subparsers.add_parser("apps", help="List installed Android packages")
    apps.add_argument("--all", action="store_true", help="Include system packages")

    subparsers.add_parser("ui", help="Dump the visible accessibility/UI hierarchy as JSON")
    subparsers.add_parser("current", help="Show the foreground Android activity")
    subparsers.add_parser("notifications", help="Read current Android notifications as JSON")
    subparsers.add_parser("accessibility", help="Show Android accessibility settings")
    subparsers.add_parser("root", help="Report Android shell root and su status")

    tap = subparsers.add_parser("tap", help="Tap normalised screen coordinates")
    tap.add_argument("x", type=int)
    tap.add_argument("y", type=int)

    swipe = subparsers.add_parser("swipe", help="Swipe between two screen coordinates")
    swipe.add_argument("x1", type=int)
    swipe.add_argument("y1", type=int)
    swipe.add_argument("x2", type=int)
    swipe.add_argument("y2", type=int)
    swipe.add_argument("--duration", type=int, default=300)

    key = subparsers.add_parser("key", help="Send an allow-listed Android key event")
    key.add_argument("name")

    text = subparsers.add_parser("type", help="Insert text into the focused Android field")
    text.add_argument("text")

    launch = subparsers.add_parser("launch", help="Launch an installed Android package")
    launch.add_argument("package")

    enable = subparsers.add_parser("enable-accessibility", help="Enable a validated accessibility service")
    enable.add_argument("component")

    screenshot = subparsers.add_parser("screenshot", help="Save an Android PNG screenshot")
    screenshot.add_argument("path")

    return parser


def _dispatch(args: argparse.Namespace) -> Any:
    if args.command == "capabilities":
        return host_capabilities()
    if args.command == "status":
        return full_status()
    client = _client(args)
    if args.command == "apps":
        return {"packages": client.list_packages(include_system=args.all)}
    if args.command == "ui":
        return client.ui_dump()
    if args.command == "current":
        return client.current_activity()
    if args.command == "notifications":
        return client.notifications()
    if args.command == "accessibility":
        return client.accessibility_status()
    if args.command == "root":
        return client.root_status()
    if args.command == "tap":
        return {"result": client.tap(args.x, args.y)}
    if args.command == "swipe":
        return {"result": client.swipe(args.x1, args.y1, args.x2, args.y2, args.duration)}
    if args.command == "key":
        return {"result": client.keyevent(args.name)}
    if args.command == "type":
        return {"result": client.type_text(args.text)}
    if args.command == "launch":
        return {"result": client.launch_app(args.package)}
    if args.command == "enable-accessibility":
        return client.enable_accessibility_service(args.component)
    if args.command == "screenshot":
        return client.screenshot(args.path)
    raise AndroidError(f"Unsupported command: {args.command}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        data = _dispatch(args)
    except (AndroidError, ValueError) as error:
        _emit({"ok": False, "error": str(error)})
        return 1
    _emit({"ok": True, "data": data})
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

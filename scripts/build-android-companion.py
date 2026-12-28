#!/usr/bin/env python3
"""Build and sign the first-party Linxira Android companion APK.

Requires an Android SDK build-tools directory and android.jar:
  ANDROID_BUILD_TOOLS=/path/to/build-tools/35.0.0
  ANDROID_PLATFORM_JAR=/path/to/platforms/android-35/android.jar
  JAVA_HOME=/path/to/jdk
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
COMPANION_DIR = ROOT / "android/companion"
DEFAULT_OUTPUT = ROOT / "data/linxira-android-companion.apk"
KEYSTORE = COMPANION_DIR / "linxira-companion.keystore"
KEY_ALIAS = "linxira-companion"
KEY_PASSWORD = "linxira-companion"


def _tool(tools: Path, name: str) -> Path:
    candidates = [tools / name]
    if os.name == "nt":
        candidates = [tools / f"{name}.exe", tools / f"{name}.bat"]
    else:
        candidates = [tools / name, tools / f"{name}.sh"]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise SystemExit(f"Android build tool is missing: {name} in {tools}")


def _run(command: list[str], *, cwd: Path | None = None) -> None:
    subprocess.run(command, cwd=cwd, check=True)


def build(output: Path, build_tools: Path, platform_jar: Path) -> Path:
    if not platform_jar.is_file():
        raise SystemExit(f"Android platform jar is missing: {platform_jar}")
    if not KEYSTORE.is_file():
        raise SystemExit(f"Companion keystore is missing: {KEYSTORE}")
    aapt2 = _tool(build_tools, "aapt2")
    d8 = _tool(build_tools, "d8")
    zipalign = _tool(build_tools, "zipalign")
    apksigner = _tool(build_tools, "apksigner")
    javac = Path(os.environ.get("JAVA_HOME", "")) / "bin" / ("javac.exe" if os.name == "nt" else "javac")
    if not javac.is_file():
        resolved = shutil.which("javac")
        if not resolved:
            raise SystemExit("javac is required; set JAVA_HOME or add it to PATH")
        javac = Path(resolved)

    with tempfile.TemporaryDirectory(prefix="linxira-companion-build-") as temporary:
        work = Path(temporary)
        classes_dir = work / "classes"
        generated_dir = work / "generated"
        dex_dir = work / "dex"
        for directory in (classes_dir, generated_dir, dex_dir):
            directory.mkdir()
        compiled = work / "compiled-resources.zip"
        _run([
            str(aapt2), "compile", "--dir", str(COMPANION_DIR / "res"),
            "-o", str(compiled),
        ])
        base_apk = work / "base.apk"
        _run([
            str(aapt2), "link", "-o", str(base_apk), "-I", str(platform_jar),
            "--manifest", str(COMPANION_DIR / "AndroidManifest.xml"),
            str(compiled), "--java", str(generated_dir),
        ])
        sources = sorted(
            [*(COMPANION_DIR / "src").rglob("*.java"), *generated_dir.rglob("*.java")]
        )
        _run([
            str(javac), "--release", "8", "-classpath", str(platform_jar),
            "-d", str(classes_dir), *[str(path) for path in sources],
        ])
        class_files = sorted(classes_dir.rglob("*.class"))
        _run([
            str(d8), "--lib", str(platform_jar), "--min-api", "24",
            "--output", str(dex_dir), *[str(path) for path in class_files],
        ])
        unaligned = work / "unaligned.apk"
        with zipfile.ZipFile(base_apk, "r") as source, zipfile.ZipFile(
            unaligned, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
        ) as destination:
            for info in source.infolist():
                destination.writestr(info, source.read(info.filename))
            destination.write(
                dex_dir / "classes.dex", "classes.dex",
                compress_type=zipfile.ZIP_DEFLATED, compresslevel=9,
            )
        aligned = work / "aligned.apk"
        _run([str(zipalign), "-f", "4", str(unaligned), str(aligned)])
        output.parent.mkdir(parents=True, exist_ok=True)
        _run([
            str(apksigner), "sign",
            "--ks", str(KEYSTORE),
            "--ks-key-alias", KEY_ALIAS,
            "--ks-pass", f"pass:{KEY_PASSWORD}",
            "--key-pass", f"pass:{KEY_PASSWORD}",
            "--out", str(output), str(aligned),
        ])
        _run([str(apksigner), "verify", "--verbose", str(output)])
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=DEFAULT_OUTPUT,
        help="APK output path (default: data/linxira-android-companion.apk)",
    )
    parser.add_argument(
        "--build-tools", type=Path,
        default=Path(os.environ["ANDROID_BUILD_TOOLS"]) if os.environ.get("ANDROID_BUILD_TOOLS") else None,
        help="Android SDK build-tools directory (or ANDROID_BUILD_TOOLS)",
    )
    parser.add_argument(
        "--platform-jar", type=Path,
        default=Path(os.environ["ANDROID_PLATFORM_JAR"]) if os.environ.get("ANDROID_PLATFORM_JAR") else None,
        help="Android platform android.jar (or ANDROID_PLATFORM_JAR)",
    )
    args = parser.parse_args(argv)
    if not args.build_tools:
        parser.error("--build-tools or ANDROID_BUILD_TOOLS is required")
    if not args.platform_jar:
        parser.error("--platform-jar or ANDROID_PLATFORM_JAR is required")
    path = build(args.output.resolve(), args.build_tools.resolve(), args.platform_jar.resolve())
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

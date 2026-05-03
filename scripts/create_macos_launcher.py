"""Create a lightweight macOS .app launcher for a central SecKinect venv."""

from __future__ import annotations

import os
from pathlib import Path
import plistlib
import shutil
import stat


ROOT = Path(__file__).resolve().parents[1]
ICON = ROOT / "src" / "seckinect" / "resources" / "icon.svg"
APP_PATH = Path(os.environ.get("SECKINECT_APP_PATH", str(Path.home() / "Applications" / "SecKinect.app")))
VENV_PYTHON = Path(
    os.environ.get(
        "SECKINECT_VENV_PYTHON",
        str(Path.home() / "Library" / "Application Support" / "SecKinect" / "venv" / "bin" / "python"),
    )
)


def main() -> int:
    contents = APP_PATH / "Contents"
    macos = contents / "MacOS"
    resources = contents / "Resources"
    if APP_PATH.exists():
        shutil.rmtree(APP_PATH)
    macos.mkdir(parents=True, exist_ok=True)
    resources.mkdir(parents=True, exist_ok=True)

    plist = {
        "CFBundleName": "SecKinect",
        "CFBundleDisplayName": "SecKinect",
        "CFBundleIdentifier": "org.seckinect.app",
        "CFBundleVersion": "1.0.0",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleExecutable": "SecKinect",
        "CFBundleIconFile": "icon.svg",
        "LSMinimumSystemVersion": "11.0",
        "NSCameraUsageDescription": "SecKinect needs camera access to monitor and record security footage.",
        "NSMicrophoneUsageDescription": "SecKinect needs microphone access for sound detection and audio recording.",
    }
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump(plist, handle)
    if ICON.exists():
        shutil.copy2(ICON, resources / "icon.svg")

    launcher = macos / "SecKinect"
    launcher.write_text(
        f"""#!/bin/sh
export PATH="{VENV_PYTHON.parent}:$PATH"
exec "{VENV_PYTHON}" -m seckinect "$@"
""",
        encoding="utf-8",
    )
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

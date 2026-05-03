"""Build SecKinect with PyInstaller.

This script is intentionally small so Windows, macOS, and Linux builders can
inspect the exact packaging command before running it.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
ICON = ROOT / "src" / "seckinect" / "resources" / "icon.svg"
LAUNCHER = ROOT / "scripts" / "seckinect_launcher.py"


def main() -> int:
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--name",
        "SecKinect",
        "--noconfirm",
        "--windowed",
        "--add-data",
        f"{ICON}{';' if sys.platform == 'win32' else ':'}seckinect/resources",
        str(LAUNCHER),
    ]
    return subprocess.call(command, cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(main())

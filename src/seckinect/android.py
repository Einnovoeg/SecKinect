"""ADB helpers for Android phone camera workflows.

Android does not expose a standard camera stream over ADB. These helpers cover
safe discovery and port-forwarding primitives that can be paired with a
phone-side camera streaming app.
"""

from __future__ import annotations

import shutil
import subprocess


class AndroidAdbError(RuntimeError):
    """Raised when an ADB helper command fails."""


def _adb() -> str:
    adb = shutil.which("adb")
    if not adb:
        raise AndroidAdbError("adb is not installed or is not on PATH.")
    return adb


def run_adb(serial: str, *args: str, timeout: int = 10) -> str:
    """Run an ADB command against a specific device and return stdout."""
    command = [_adb()]
    if serial:
        command.extend(["-s", serial])
    command.extend(args)
    completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    if completed.returncode != 0:
        raise AndroidAdbError(completed.stderr.strip() or completed.stdout.strip() or "ADB command failed.")
    return completed.stdout


def wake_device(serial: str) -> None:
    """Wake the screen so a user can start or supervise a phone camera app."""
    run_adb(serial, "shell", "input", "keyevent", "KEYCODE_WAKEUP")


def launch_video_camera(serial: str) -> None:
    """Ask Android to open its default video camera activity."""
    run_adb(serial, "shell", "am", "start", "-a", "android.media.action.VIDEO_CAMERA")


def forward_tcp(serial: str, local_port: int, remote_port: int) -> None:
    """Forward a local TCP port to a phone-side camera streaming app."""
    run_adb(serial, "forward", f"tcp:{local_port}", f"tcp:{remote_port}")

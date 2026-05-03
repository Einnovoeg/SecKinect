"""Device discovery helpers for cameras, microphones, Android, and Kinect."""

from __future__ import annotations

from dataclasses import dataclass
import importlib.util
import json
import shutil
import subprocess
import sys


@dataclass
class CameraDevice:
    index: int
    name: str
    width: int
    height: int
    fps: float


@dataclass
class MicrophoneDevice:
    index: int
    name: str
    channels: int
    samplerate: float


@dataclass
class ProbeStatus:
    name: str
    available: bool
    details: str


def scan_cameras(max_devices: int = 8, timeout_seconds: float = 2.0) -> list[CameraDevice]:
    """Probe numeric OpenCV camera indexes without letting one backend hang the GUI."""
    cameras: list[CameraDevice] = []
    for index in range(max_devices):
        camera = _probe_camera(index, timeout_seconds)
        if camera is not None:
            cameras.append(camera)
    return cameras


def _probe_camera(index: int, timeout_seconds: float) -> CameraDevice | None:
    """OpenCV camera probing can block inside native code, so isolate it."""
    code = """
import cv2, json, sys
index = int(sys.argv[1])
cap = cv2.VideoCapture(index)
try:
    if not cap.isOpened():
        raise SystemExit(2)
    print(json.dumps({
        "index": index,
        "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0),
        "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0),
        "fps": float(cap.get(cv2.CAP_PROP_FPS) or 0.0),
    }))
finally:
    cap.release()
"""
    try:
        completed = subprocess.run(
            [sys.executable, "-c", code, str(index)],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None
    if completed.returncode != 0 or not completed.stdout.strip():
        return None
    try:
        raw = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return None
    return CameraDevice(index, f"Camera {index}", int(raw["width"]), int(raw["height"]), float(raw["fps"]))


def scan_microphones() -> list[MicrophoneDevice]:
    """Return input devices visible through PortAudio/sounddevice."""
    try:
        import sounddevice as sd
    except Exception as exc:  # pragma: no cover - depends on optional native libs.
        return [MicrophoneDevice(-1, f"sounddevice unavailable: {exc}", 0, 0.0)]

    devices: list[MicrophoneDevice] = []
    for index, device in enumerate(sd.query_devices()):
        if int(device.get("max_input_channels", 0)) <= 0:
            continue
        devices.append(
            MicrophoneDevice(
                index=index,
                name=str(device.get("name", f"Microphone {index}")),
                channels=int(device.get("max_input_channels", 0)),
                samplerate=float(device.get("default_samplerate", 0.0)),
            )
        )
    return devices


def adb_devices() -> list[str]:
    """List connected Android devices reported by ``adb devices``."""
    adb = shutil.which("adb")
    if not adb:
        return []
    completed = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=5, check=False)
    devices: list[str] = []
    for line in completed.stdout.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            devices.append(parts[0])
    return devices


def kinect_probe() -> list[ProbeStatus]:
    """Report whether optional Kinect tooling is installed."""
    probes = [
        ProbeStatus(
            "Kinect v1 libfreenect Python module",
            importlib.util.find_spec("freenect") is not None,
            "Required for native Kinect v1 RGB/depth access.",
        ),
        ProbeStatus(
            "Kinect v1 freenect-glview command",
            shutil.which("freenect-glview") is not None,
            "Useful for validating libfreenect outside SecKinect.",
        ),
        ProbeStatus(
            "Kinect v2 pylibfreenect2 Python module",
            importlib.util.find_spec("pylibfreenect2") is not None,
            "Required for native Kinect v2 RGB/IR/depth access.",
        ),
        ProbeStatus(
            "Kinect v2 Protonect command",
            shutil.which("Protonect") is not None,
            "Useful for validating libfreenect2 outside SecKinect.",
        ),
    ]
    return probes

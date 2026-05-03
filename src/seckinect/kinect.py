"""Optional Kinect integration points.

The app can always use a Kinect if the operating system exposes it as a normal
camera. Native RGB/IR/depth support requires libfreenect or libfreenect2, which
are intentionally optional because their setup differs across platforms.
"""

from __future__ import annotations

from dataclasses import dataclass

from .devices import ProbeStatus, kinect_probe


@dataclass
class KinectCapabilities:
    rgb: bool
    infrared: bool
    depth: bool
    details: str


def get_kinect_status() -> list[ProbeStatus]:
    """Return installed optional driver status for the Devices tab."""
    return kinect_probe()


def summarize_capabilities() -> KinectCapabilities:
    """Summarize native Kinect features currently available to Python."""
    probes = {probe.name: probe.available for probe in kinect_probe()}
    v1 = probes.get("Kinect v1 libfreenect Python module", False)
    v2 = probes.get("Kinect v2 pylibfreenect2 Python module", False)
    if v1 and v2:
        details = "Kinect v1 and v2 Python modules were detected."
    elif v1:
        details = "Kinect v1 Python module was detected."
    elif v2:
        details = "Kinect v2 Python module was detected."
    else:
        details = "No native Kinect Python modules detected; use OS-exposed camera mode."
    return KinectCapabilities(rgb=v1 or v2, infrared=v1 or v2, depth=v1 or v2, details=details)

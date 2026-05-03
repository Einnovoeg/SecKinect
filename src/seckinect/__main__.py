"""Command-line entry point for launching the SecKinect desktop application."""

from __future__ import annotations

import argparse
import sys

from . import __version__


def main() -> int:
    """Parse lightweight CLI flags or run the Qt application."""
    parser = argparse.ArgumentParser(description="SecKinect encrypted security camera application.")
    parser.add_argument("--version", action="store_true", help="Print the SecKinect version and exit.")
    parser.add_argument("--diagnose", action="store_true", help="Print device probe information and exit.")
    args = parser.parse_args()
    if args.version:
        print(__version__)
        return 0
    if args.diagnose:
        from .devices import adb_devices, kinect_probe, scan_cameras, scan_microphones

        print("Cameras:")
        for camera in scan_cameras():
            print(f"  {camera.index}: {camera.name} {camera.width}x{camera.height} {camera.fps:.0f} fps")
        print("Microphones:")
        for mic in scan_microphones():
            print(f"  {mic.index}: {mic.name} {mic.channels} ch {mic.samplerate:.0f} Hz")
        print("ADB devices:")
        for device in adb_devices():
            print(f"  {device}")
        print("Kinect probes:")
        for probe in kinect_probe():
            print(f"  {probe.name}: {'available' if probe.available else 'missing'} - {probe.details}")
        return 0
    from .app import run

    return run()


if __name__ == "__main__":
    sys.exit(main())

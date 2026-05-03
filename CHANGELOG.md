# Changelog

## 1.0.0 - 2026-05-03

Initial public release.

- Added PySide6 desktop GUI with hover tooltips and live camera preview.
- Added OpenCV camera capture for standard OS-exposed cameras.
- Added microphone discovery and recording through sounddevice/PortAudio.
- Added constant, motion-triggered, sound-triggered, combined trigger, and time-lapse modes.
- Added local motion detection and optional OpenCV HOG person detection.
- Added encrypted vault storage using AES-256-GCM with scrypt-derived keys.
- Added encrypted manifest, recording export, recording delete, staging cleanup, and quota enforcement.
- Added encrypted upload adapters for Dropbox, Google Drive, and local sync folders.
- Added SMTP email alarm notifications with passwords supplied through environment variables.
- Added ADB helpers for Android device workflows and Kinect v1/v2 driver probes.
- Added MIT license, third-party notices, dependency documentation, README, app icon, and macOS launcher script.

Known 1.0 limitations:

- Android camera streaming still needs a phone-side streaming app or platform-specific adapter.
- Native Kinect RGB/IR/depth streams need hardware-tested libfreenect/libfreenect2 adapters.
- Google Photos upload is intentionally blocked for encrypted vault blobs.
- Active segments are temporarily staged before encryption.
- Audio and video are stored as separate encrypted artifacts.
- Windows and Linux packaging still need verification on those operating systems.

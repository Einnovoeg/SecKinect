# Changelog

## 1.0.0 - 2026-05-11

- Added a native Rust/eGUI desktop application for Windows, Linux, and macOS.
- Added root Cargo project and lockfile for reproducible Rust builds.
- Added encrypted Rust vault implementation using AES-256-GCM and scrypt.
- Added FFmpeg-backed recording for constant and time-lapse modes.
- Added OS-specific device probing for macOS, Windows, and Linux.
- Added ADB probing for Android phone workflows.
- Added Kinect SDK/freenect probing with configurable SDK folder support.
- Added encrypted local sync folder upload.
- Removed obsolete prototype files, generated experiments, and build artifacts from the application source.

Known 1.0 limitations:

- Native frame/audio trigger detection is not complete in Rust yet.
- Direct Kinect RGB/IR/depth capture is not complete; current support is probing plus OS-exposed camera recording.
- Dropbox/Google Drive OAuth upload adapters are not enabled in the Rust build.
- macOS is the first verified target; Windows and Linux still need hardware verification.

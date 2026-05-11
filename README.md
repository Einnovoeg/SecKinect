# SecKinect

SecKinect is a native Rust desktop application for consumer security camera use on Windows, Linux, and macOS. It provides a graphical interface for selecting camera and microphone sources, recording with FFmpeg, storing recordings in an encrypted quota-limited vault, probing Android/Kinect hardware paths, and copying encrypted vault files to a local sync folder.

[Buy Me a Coffee](https://buymeacoffee.com/einnovoeg)

## Current Status

Version 1.0 is a native Rust/eGUI application. The macOS build is the first target being verified, while the same codebase is structured for Windows and Linux.

Implemented now:

- Native Rust GUI using `eframe`/`egui`.
- macOS, Windows, and Linux build foundation from one Cargo project.
- FFmpeg-backed constant recording and time-lapse recording.
- AES-256-GCM encrypted vault files with scrypt-derived keys.
- Encrypted manifest, quota enforcement, and oldest-record cleanup.
- Camera and microphone probing through OS-specific FFmpeg/device checks.
- ADB device probing for Android phone camera workflows.
- Kinect SDK/freenect probing, including a configurable SDK folder.
- Local sync folder upload of encrypted `.skv` files.
- Hover tooltips for GUI controls.

## What Still Needs Work

Please help fix issues you encounter and open pull requests with improvements.

- Native frame-level motion, sound, and person detection are not complete in the Rust runtime yet. Trigger modes are armed in the UI and can be captured manually with **Trigger Now** while the frame/audio pipeline is completed.
- Direct Kinect v1/v2 RGB, infrared, and depth capture is not complete. SecKinect currently detects SDK/freenect availability and can use a Kinect only if the OS/FFmpeg exposes it as a normal camera source.
- Android phones still require a phone-side camera streaming app or USB webcam mode. ADB probing is implemented; a full native Android companion streamer is not included in this repository yet.
- Dropbox and Google Drive OAuth upload adapters are not complete in the Rust build. Encrypted local sync folder upload is implemented.
- Google Photos is intentionally blocked for encrypted vault blobs because it expects normal media files.
- Active recordings are staged by FFmpeg before encryption. Use full-disk encryption for stronger recovery resistance on SSDs.
- Windows and Linux builds need hardware verification on those operating systems.

## Requirements

- Rust stable toolchain.
- FFmpeg on `PATH` for recording and camera/microphone probing.
- Optional: ADB on `PATH` for Android probing.
- Optional: libfreenect/libfreenect2 commands on `PATH`, or a Kinect SDK folder configured through the app.

## Build And Run

### macOS

```bash
brew install rust ffmpeg android-platform-tools
cd /path/to/SecKinect
cargo run --release
```

Camera and microphone permissions are controlled by macOS. If FFmpeg cannot access a device, grant Terminal or the packaged app camera/microphone permissions in System Settings.

### Windows

```powershell
winget install Rustlang.Rustup
winget install Gyan.FFmpeg
cd C:\path\to\SecKinect
cargo run --release
```

FFmpeg DirectShow camera names can be scanned from the Devices tab or manually entered.

### Linux

```bash
sudo apt install build-essential pkg-config libx11-dev libxi-dev libgl1-mesa-dev ffmpeg alsa-utils
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh
cd /path/to/SecKinect
cargo run --release
```

Linux users may need membership in the `video` and `audio` groups.

## Kinect SDK Folder

Set `SECKINECT_KINECT_SDK_DIR` or enter the folder in the Devices tab. The app looks for Kinect SDK subfolders such as:

- `v1.8`
- `v2.0_1409`

If you keep the SDK bundle in a sibling project named `winKinect/resources/bin/Kinect`, SecKinect will also find it when run from this project directory.

## Storage And Security

- Recordings are stored as encrypted `.skv` files.
- The manifest is encrypted as `manifest.skm`.
- Keys are derived from the vault password with scrypt.
- AES-256-GCM provides confidentiality and tamper detection.
- The configured quota controls total vault size; oldest records are removed first.
- Secrets are not stored in the repository.

## Cloud Uploads

The Rust build currently supports encrypted local sync folder upload. Choose a folder that is already synced by Dropbox, Google Drive, Syncthing, OneDrive, or another provider.

OAuth-backed Dropbox and Google Drive upload adapters are planned, but they are not enabled yet.

## Repository Hygiene

Do not commit local vaults, session logs, SDK bundles, build products, or OS metadata. `AGENTS.md` and `sessions*.md` are intentionally ignored for local agent continuity and are not uploaded.

See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for license notices and [CHANGELOG.md](CHANGELOG.md) for release history.

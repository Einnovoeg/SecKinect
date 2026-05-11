# Building SecKinect

SecKinect is now a Rust desktop application. Build from the repository root with Cargo.

## Development Build

```bash
cargo run
```

## Release Build

```bash
cargo build --release
```

The binary is created at:

- macOS/Linux: `target/release/seckinect`
- Windows: `target\release\seckinect.exe`

## macOS App Wrapper

Create a local unsigned `.app` wrapper with:

```bash
scripts/package_macos.sh
```

By default this writes `~/Applications/SecKinect.app`. Set `SECKINECT_APP_PATH` to use a different destination. Signing and notarization are still separate distribution tasks.

## Runtime Tools

Install FFmpeg before trying to record. Kinect and Android features depend on optional external tools:

- `ffmpeg` for camera/microphone probing and recording.
- `adb` for Android device detection and port-forward setup workflows.
- `freenect-glview` for Kinect v1 validation.
- `Protonect` for Kinect v2 validation.

## Cross-Platform Notes

- macOS recording uses FFmpeg AVFoundation source identifiers.
- Windows recording uses FFmpeg DirectShow source names.
- Linux recording uses Video4Linux paths such as `/dev/video0`.

Native Kinect RGB/IR/depth capture is not implemented yet. The current app probes SDKs and drivers and can record Kinect video only when exposed to the OS/FFmpeg as a standard camera.

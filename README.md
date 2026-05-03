# SecKinect

SecKinect is a consumer security camera application for Windows, macOS, and Linux. It uses standard system cameras and microphones, records continuously or when motion/sound is detected, stores recordings in an encrypted quota-limited vault, and can upload encrypted footage to supported cloud storage providers.

[Buy Me a Coffee](https://buymeacoffee.com/einnovoeg)

## Current status

Version 1.0 is a functional desktop foundation, not a finished professional DVR. The app currently supports:

- Standard USB, built-in, and OS-exposed cameras through OpenCV.
- Standard microphones through PortAudio/sounddevice.
- Constant, motion-triggered, sound-triggered, combined trigger, and time-lapse recording modes.
- Local motion detection and optional local person detection using OpenCV's built-in HOG detector.
- Encrypted per-segment vault storage using AES-256-GCM and a password-derived scrypt key.
- Quota enforcement that removes the oldest encrypted recordings when the configured storage cap is exceeded.
- Dropbox, Google Drive, and local-folder upload adapters for encrypted vault files.
- SMTP email alarm notifications.
- ADB device discovery and helper commands for Android camera workflows.
- Kinect driver probing and documentation for Kinect v1/v2 setup.

## What does not work yet

Please help fix issues you encounter and open pull requests with improvements.

- Android phones do not expose a universal raw camera stream over ADB alone. SecKinect can detect devices and help with ADB port forwarding, but a phone-side camera streaming app or OS-specific integration is still required.
- Direct Kinect v1/v2 RGB, infrared, and depth capture depends on third-party drivers. SecKinect can use Kinect cameras when the OS exposes them as normal cameras and can probe optional Kinect libraries, but native multi-stream Kinect capture needs more adapter work.
- Google Photos is not enabled for encrypted vault blobs because Google Photos expects normal image/video media. Uploading decrypted footage would weaken the end-to-end encryption model, so Google Drive is the recommended Google target.
- Active recordings are staged as temporary media files before being encrypted into the vault. The app performs best-effort cleanup, but SSD wear-leveling means deleted temporary bytes cannot be guaranteed unrecoverable by software alone.
- Audio and video are recorded as separate encrypted artifacts. Muxed encrypted A/V export is a future improvement.
- Cross-platform packaging has been prepared, but Windows and Linux builds still need verification on those operating systems.

## Install from source

### macOS

```bash
cd /path/to/SecKinect
python3 -m venv "$HOME/Library/Application Support/SecKinect/venv"
"$HOME/Library/Application Support/SecKinect/venv/bin/python" -m pip install --upgrade pip
"$HOME/Library/Application Support/SecKinect/venv/bin/python" -m pip install -e ".[cloud,build]"
"$HOME/Library/Application Support/SecKinect/venv/bin/seckinect"
```

### Windows

```powershell
cd C:\path\to\SecKinect
py -3 -m venv C:\SecKinect\venv
C:\SecKinect\venv\Scripts\python.exe -m pip install --upgrade pip
C:\SecKinect\venv\Scripts\python.exe -m pip install -e ".[cloud,build]"
C:\SecKinect\venv\Scripts\seckinect.exe
```

### Linux

```bash
sudo apt install python3-venv portaudio19-dev
cd /path/to/SecKinect
python3 -m venv ~/.local/share/seckinect/venv
~/.local/share/seckinect/venv/bin/python -m pip install --upgrade pip
~/.local/share/seckinect/venv/bin/python -m pip install -e ".[cloud,build]"
~/.local/share/seckinect/venv/bin/seckinect
```

Linux users may need to add their account to the `video` and `audio` groups or configure PipeWire/PulseAudio permissions.

## Build a distributable app

PyInstaller is included as an optional build dependency:

```bash
python scripts/build_app.py
```

The build script creates a one-folder desktop build under `dist/`. Native camera, microphone, and cloud-provider permissions still need to be granted by the operating system.

## Cloud uploads

SecKinect uploads encrypted `.skv` vault files by default.

- Dropbox: set `SECKINECT_DROPBOX_TOKEN` to a Dropbox app access token.
- Google Drive: provide an OAuth client secret file in the GUI and allow the app to create a local OAuth token.
- Local sync folder: choose a folder that is already synced by another cloud application.

Cloud credentials are not committed to the repository. Do not place secrets in tracked files.

## Email notifications

SMTP settings are entered in the app. Set the SMTP password in the `SECKINECT_SMTP_PASSWORD` environment variable so it is not stored in project files.

## Android phone cameras

ADB can detect phones and forward ports, but Android does not provide a standard ADB command that streams the camera sensor as a webcam. Recommended approaches:

- Use a phone camera streaming app that exposes RTSP, MJPEG, or USB webcam mode.
- Use ADB only for discovery, waking the device, launching the camera app, or forwarding a local port to the phone-side streaming app.

## Kinect support

SecKinect supports Kinect cameras when the operating system exposes them as standard cameras. Native Kinect features need optional drivers:

- Kinect v1: libfreenect.
- Kinect v2: libfreenect2.

RGB, infrared, and depth streams are priority future work. Please contribute driver adapters if you can test the hardware.

## Security model

- Vault files are encrypted with AES-256-GCM.
- Keys are derived from the user's vault password with scrypt and a per-file salt.
- The manifest is encrypted too, so the recording list is not readable without the password.
- Old recordings are removed when the configured quota is exceeded.
- Cloud uploads use encrypted vault files unless a future user explicitly implements a clear-media provider.

This software is a home security tool. It is not a substitute for a professionally certified alarm or evidence-retention system.

## Dependencies

Runtime:

- Python
- PySide6 / Qt for the desktop GUI.
- OpenCV and NumPy for camera capture and local detection.
- cryptography for vault encryption.
- sounddevice / PortAudio for microphone capture.
- requests for provider HTTP calls.

Optional:

- dropbox for Dropbox uploads.
- google-api-python-client and google-auth-oauthlib for Google Drive uploads.
- PyInstaller for app packaging.
- ADB for Android device discovery and port forwarding.
- libfreenect or libfreenect2 for native Kinect work.

See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for license notices.
See [CHANGELOG.md](CHANGELOG.md) for release history.

## Contributing

Please help fix any bugs or missing hardware integrations you come across. Useful contributions include Windows/Linux packaging verification, Kinect v1/v2 capture adapters, Android phone camera adapters, muxed encrypted audio/video export, and stronger recovery-resistant temporary-file handling.

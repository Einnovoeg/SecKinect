# Third-Party Notices

SecKinect is licensed under the MIT License. Third-party dependencies are installed through Cargo or system package managers; binary distributors must include the exact license texts for the dependency versions they ship.

| Project | Purpose | License |
| --- | --- | --- |
| Rust | Language and toolchain | MIT / Apache-2.0 |
| eframe / egui | Cross-platform desktop GUI | MIT / Apache-2.0 |
| aes-gcm | AES-GCM encryption | MIT / Apache-2.0 |
| scrypt | Password-based key derivation | MIT / Apache-2.0 |
| sha2 | SHA-256 hashing | MIT / Apache-2.0 |
| rand | Random nonce and salt generation | MIT / Apache-2.0 |
| serde / serde_json | Configuration and manifest serialization | MIT / Apache-2.0 |
| chrono | Timestamps | MIT / Apache-2.0 |
| dirs | Platform-specific user directories | MIT / Apache-2.0 |
| uuid | Record identifiers | MIT / Apache-2.0 |
| base64 | Header encoding | MIT / Apache-2.0 |
| FFmpeg | Camera/audio capture and encoding runtime | LGPL/GPL depending on build configuration |
| Android Debug Bridge | Optional Android device discovery | Apache-2.0 |
| Microsoft Kinect SDK | Optional Kinect runtime and headers | Microsoft Kinect SDK license |
| libfreenect | Optional Kinect v1 driver | Apache-2.0 / GPL components depending on build |
| libfreenect2 | Optional Kinect v2 driver | Apache-2.0 |

This repository does not vendor the Kinect SDK, FFmpeg, Android SDK, libfreenect, or libfreenect2.

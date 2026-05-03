# Third-Party Notices

SecKinect is licensed under the MIT License. It does not vendor third-party source code in this repository. The application depends on third-party packages installed from their normal package channels; keep their license files with any redistributed binary build.

The project gives credit to the following upstream authors and projects:

| Project | Purpose | License |
| --- | --- | --- |
| Python | Runtime | Python Software Foundation License |
| Qt / PySide6 | Cross-platform GUI toolkit and Python bindings | LGPLv3/GPLv3/commercial, depending on distribution choice |
| OpenCV | Camera capture and computer vision | Apache License 2.0 |
| NumPy | Array processing | BSD 3-Clause |
| cryptography | Encryption primitives | Apache License 2.0 or BSD |
| sounddevice | PortAudio bindings | MIT |
| PortAudio | Cross-platform audio I/O | MIT-style PortAudio license |
| requests | HTTP support | Apache License 2.0 |
| platformdirs | Platform-specific config/data paths | MIT |
| Dropbox Python SDK | Dropbox uploads | MIT |
| Google API Python Client | Google Drive uploads | Apache License 2.0 |
| Google Auth OAuthlib | Google OAuth flow | Apache License 2.0 |
| PyInstaller | Optional packaging | GPLv2-or-later with bootloader exception |
| libfreenect | Optional Kinect v1 support | Apache License 2.0 / GPL components depending on build |
| libfreenect2 | Optional Kinect v2 support | Apache License 2.0 |

Binary distributors must review the exact dependency versions they ship and include the matching license texts. In particular, Qt/PySide6 LGPL obligations require allowing users to replace or relink the LGPL-covered Qt libraries unless a commercial Qt license is used.

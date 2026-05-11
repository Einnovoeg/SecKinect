#!/bin/sh
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP_PATH="${SECKINECT_APP_PATH:-$HOME/Applications/SecKinect.app}"
BINARY="$ROOT/target/release/seckinect"
ICON_SVG="$ROOT/assets/icon.svg"
ICON_ICNS="$ROOT/assets/icon.icns"

cd "$ROOT"

# Release bundles should not leak local build paths through Rust panic/debug
# metadata. CARGO_ENCODED_RUSTFLAGS preserves paths that contain spaces.
UNIT_SEPARATOR="$(printf '\037')"
REMAP_HOME="--remap-path-prefix=$HOME=~"
REMAP_ROOT="--remap-path-prefix=$ROOT=."
if [ -n "${CARGO_ENCODED_RUSTFLAGS:-}" ]; then
  export CARGO_ENCODED_RUSTFLAGS="${CARGO_ENCODED_RUSTFLAGS}${UNIT_SEPARATOR}${REMAP_HOME}${UNIT_SEPARATOR}${REMAP_ROOT}"
else
  export CARGO_ENCODED_RUSTFLAGS="${REMAP_HOME}${UNIT_SEPARATOR}${REMAP_ROOT}"
fi

cargo build --release

rm -rf "$APP_PATH"
mkdir -p "$APP_PATH/Contents/MacOS" "$APP_PATH/Contents/Resources"
cp "$BINARY" "$APP_PATH/Contents/MacOS/SecKinect"

if [ -f "$ICON_ICNS" ]; then
  cp "$ICON_ICNS" "$APP_PATH/Contents/Resources/SecKinect.icns"
elif command -v rsvg-convert >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
  ICON_TMP="$(mktemp -d "${TMPDIR:-/tmp}/seckinect-icon.XXXXXX")"
  ICONSET="$ICON_TMP/SecKinect.iconset"
  mkdir -p "$ICONSET"
  for size in 16 32 128 256 512; do
    rsvg-convert -w "$size" -h "$size" "$ICON_SVG" -o "$ICONSET/icon_${size}x${size}.png"
    double_size=$((size * 2))
    rsvg-convert -w "$double_size" -h "$double_size" "$ICON_SVG" -o "$ICONSET/icon_${size}x${size}@2x.png"
  done
  iconutil -c icns "$ICONSET" -o "$APP_PATH/Contents/Resources/SecKinect.icns"
  rm -rf "$ICON_TMP"
else
  cp "$ICON_SVG" "$APP_PATH/Contents/Resources/icon.svg"
fi

cat > "$APP_PATH/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>SecKinect</string>
  <key>CFBundleDisplayName</key>
  <string>SecKinect</string>
  <key>CFBundleIconFile</key>
  <string>SecKinect</string>
  <key>CFBundleIdentifier</key>
  <string>org.seckinect.app</string>
  <key>CFBundleVersion</key>
  <string>1.0.0</string>
  <key>CFBundleShortVersionString</key>
  <string>1.0.0</string>
  <key>CFBundleExecutable</key>
  <string>SecKinect</string>
  <key>LSMinimumSystemVersion</key>
  <string>12.0</string>
  <key>NSCameraUsageDescription</key>
  <string>SecKinect needs camera access to monitor and record security footage.</string>
  <key>NSMicrophoneUsageDescription</key>
  <string>SecKinect needs microphone access for sound detection and audio recording.</string>
</dict>
</plist>
PLIST

echo "$APP_PATH"

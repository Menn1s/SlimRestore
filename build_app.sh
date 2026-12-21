#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "$0")" && pwd)"
APP_SRC="$PROJECT_ROOT/app"
APP_BUNDLE="$PROJECT_ROOT/iPhone Backup Slicer.app"
APP_VERSION="$(tr -d '[:space:]' < "$PROJECT_ROOT/VERSION")"
BUILD_NUMBER="$(git -C "$PROJECT_ROOT" rev-list --count HEAD 2>/dev/null || echo 1)"

echo "Building iPhone Backup Slicer (SwiftUI release)..."
CACHE_DIR="/tmp/iphone-backup-slicer-modulecache"
mkdir -p "$CACHE_DIR" "$APP_SRC/.build/release"
BIN_PATH="$APP_SRC/.build/release/iPhoneBackupSlicer"

TMPDIR=/tmp CLANG_MODULE_CACHE_PATH="$CACHE_DIR" swiftc \
    -O \
    -swift-version 5 \
    -target arm64-apple-macosx14.0 \
    -module-cache-path "$CACHE_DIR" \
    -framework SwiftUI \
    -framework AppKit \
    -framework Foundation \
    "$APP_SRC/Sources/Models.swift" \
    "$APP_SRC/Sources/BackendRunner.swift" \
    "$APP_SRC/Sources/AppState.swift" \
    "$APP_SRC/Sources/ContentView.swift" \
    "$APP_SRC/Sources/iPhoneBackupSlicerApp.swift" \
    -o "$BIN_PATH"
if [[ ! -x "$BIN_PATH" ]]; then
    echo "Error: built executable not found at $BIN_PATH" >&2
    exit 1
fi

echo "Packaging $APP_BUNDLE..."
rm -rf "$APP_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"
cp "$BIN_PATH" "$APP_BUNDLE/Contents/MacOS/iPhoneBackupSlicer"

cat > "$APP_BUNDLE/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>en</string>
    <key>CFBundleDisplayName</key>
    <string>iPhone Backup Slicer</string>
    <key>CFBundleExecutable</key>
    <string>iPhoneBackupSlicer</string>
    <key>CFBundleIdentifier</key>
    <string>com.local.iphone-backup-slicer</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>iPhone Backup Slicer</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>$APP_VERSION</string>
    <key>CFBundleVersion</key>
    <string>$BUILD_NUMBER</string>
    <key>LSMinimumSystemVersion</key>
    <string>14.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>SlicerProjectRoot</key>
    <string>$PROJECT_ROOT</string>
</dict>
</plist>
EOF

codesign --force --deep --sign - "$APP_BUNDLE" >/dev/null 2>&1 || true

echo "Done! Launch with:"
echo "  open \"$APP_BUNDLE\""

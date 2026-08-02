#!/usr/bin/env bash
# Build whereami as a real app bundle.
#
# A bare command-line binary cannot get location on modern macOS. CoreLocation
# attributes every request to a bundle identifier, and a loose executable does
# not have one — so the permission prompt never appears and the request simply
# times out, which looks like a slow GPS rather than a missing permission.
#
# Wrapping the same binary in a minimal .app with an Info.plist gives macOS
# something to attribute the request to, and the prompt appears.
#
#     ./build_whereami.sh
#     ./whereami.app/Contents/MacOS/whereami

set -euo pipefail
cd "$(dirname "$0")"

APP="whereami.app"
BIN="$APP/Contents/MacOS/whereami"

command -v swiftc >/dev/null || {
  echo "swiftc not found. Install Xcode command line tools:"
  echo "    xcode-select --install"
  exit 1
}

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS"

cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key><string>whereami</string>
  <key>CFBundleIdentifier</key><string>local.cass.whereami</string>
  <key>CFBundleName</key><string>Cass Location</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSUIElement</key><true/>
  <!-- Shown verbatim in the permission prompt, so it should explain itself. -->
  <key>NSLocationUsageDescription</key>
  <string>Cass uses your location for local weather and travel times.</string>
  <key>NSLocationWhenInUseUsageDescription</key>
  <string>Cass uses your location for local weather and travel times.</string>
</dict>
</plist>
PLIST

echo "compiling…"
swiftc -O whereami.swift -o "$BIN"

# Ad-hoc signing. Unsigned bundles are treated inconsistently by TCC; a local
# signature is enough for something that never leaves this Mac.
codesign --force --sign - "$APP" 2>/dev/null || echo "  (codesign skipped)"

echo "built $APP"
echo
echo "Run it once to trigger the permission prompt:"
echo "    ./$BIN"
echo
echo "If no prompt appears, add it by hand:"
echo "    System Settings > Privacy & Security > Location Services"

#!/bin/sh
# Build Diskkeeper.app: SwiftUI front end + the Python engine bundled inside.
# Needs only Apple's Command Line Tools (xcode-select --install).
#
#   scripts/build.sh            # builds build/Diskkeeper.app
#   scripts/build.sh install    # also copies it to /Applications and opens it

set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/build/Diskkeeper.app"
ENGINE_FILES="config.py rules.py scanner.py report.py mover.py weekly.py engine.py"

mkdir -p "$ROOT/build"
if [ ! -f "$ROOT/mac/AppIcon.icns" ]; then
  swiftc -O "$ROOT/scripts/icon/main.swift" -o "$ROOT/build/make-icon"
  "$ROOT/build/make-icon" "$ROOT/build/AppIcon.iconset"
  iconutil -c icns "$ROOT/build/AppIcon.iconset" -o "$ROOT/mac/AppIcon.icns"
fi

rm -rf "$APP"   # previous build output only, never user data
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/engine"
swiftc -O -swift-version 5 -parse-as-library -target "$(uname -m)-apple-macos14.0" \
  "$ROOT"/mac/Sources/*.swift -o "$APP/Contents/MacOS/Diskkeeper"
cp "$ROOT/mac/Info.plist" "$APP/Contents/Info.plist"
cp "$ROOT/mac/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
for f in $ENGINE_FILES; do cp "$ROOT/diskkeeper/$f" "$APP/Contents/Resources/engine/$f"; done
codesign --force --sign - "$APP"   # ad-hoc signature, enough to run on your own Mac
echo "Built $APP"

if [ "$1" = "install" ]; then
  osascript -e 'quit app id "com.diskkeeper.app"' 2>/dev/null || true
  sleep 1
  if [ -d /Applications/Diskkeeper.app ]; then
    mv /Applications/Diskkeeper.app "$HOME/.Trash/Diskkeeper $(date +%H.%M.%S).app"
  fi
  cp -R "$APP" /Applications/
  open /Applications/Diskkeeper.app
  echo "Installed to /Applications/Diskkeeper.app (the previous copy went to the Trash)."
fi

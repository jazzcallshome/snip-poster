#!/bin/bash
# Builds "Jazz's Snip Poster.app".
#   ./mac/build.sh                build for this Mac (Intel) with Lyric Snips Pro's Python, and install it here
#   ./mac/build.sh --no-install   build only (into build/)
#   ARCH=arm64 ./mac/build.sh     Apple silicon build, with its own Python (python-build-standalone), into
#   ARCH=x86_64 ./mac/build.sh    build/mac-$ARCH/ plus an installer build/SnipPoster-Mac-*.dmg (never installs)
# ./mac/make-dmg.sh wraps the built app in a drag-to-Applications disk image for other Macs.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAME="Jazz's Snip Poster"
DEST="/Applications/$NAME.app"
DATA="$HOME/Library/Application Support/$NAME"
LABEL="com.jazzcallshome.snipposter"
VERSION="$(cat "$ROOT/VERSION" 2>/dev/null || echo 1.1)"
LSP_PY="/Applications/Jazz's Lyric Snips Pro.app/Contents/Resources/python"

if [ -n "${ARCH:-}" ]; then
  # release build for one kind of Mac: a Python runtime downloaded for that chip
  case "$ARCH" in
    arm64)  TRIPLE="aarch64-apple-darwin"; SWIFT_TARGET="arm64-apple-macos13.0"; CHIP="Apple-Silicon" ;;
    x86_64) TRIPLE="x86_64-apple-darwin";  SWIFT_TARGET="x86_64-apple-macos13.0"; CHIP="Intel" ;;
    *) echo "ARCH must be arm64 or x86_64"; exit 1 ;;
  esac
  OUT="$ROOT/build/mac-$ARCH"
  APP="$OUT/$NAME.app"
  PY="$OUT/python"
  PBS_TAG="20261210"; PBS_PY="3.12.16"
  CACHE="$ROOT/build/cache"; mkdir -p "$CACHE"
  TAR="cpython-$PBS_PY+$PBS_TAG-$TRIPLE-install_only.tar.gz"
  [ -f "$CACHE/$TAR" ] || curl -fsSL -o "$CACHE/$TAR" \
    "https://github.com/astral-sh/python-build-standalone/releases/download/$PBS_TAG/$TAR"
  rm -rf "$OUT"; mkdir -p "$OUT"
  tar -xzf "$CACHE/$TAR" -C "$OUT"          # -> $OUT/python
  LIB="$PY/lib/python3.12"
  rm -rf "$LIB/test" "$LIB/idlelib" "$LIB/tkinter" "$LIB/turtledemo" "$LIB/ensurepip" "$LIB/lib2to3" \
    "$LIB/pydoc_data" "$LIB"/config-* "$LIB"/lib-dynload/_tkinter* "$PY/include" "$PY/share" \
    "$PY"/lib/libtcl* "$PY"/lib/libtk* "$PY"/lib/tcl* "$PY"/lib/tk* "$PY"/lib/itcl* "$PY"/lib/thread* \
    "$LIB"/site-packages/pip "$LIB"/site-packages/pip-*
  find "$PY" -name "__pycache__" -type d -prune -exec rm -rf {} +
  set -- --no-install
else
  # this Mac's own build (Intel), with the standard library taken from Lyric Snips Pro's runtime
  ARCH=x86_64; SWIFT_TARGET="x86_64-apple-macos13.0"; CHIP=""
  APP="$ROOT/build/$NAME.app"
  PY="$ROOT/build/python"  # trimmed Python runtime that ships inside the app
  if [ ! -x "$PY/bin/python3" ]; then
    [ -x "$LSP_PY/bin/python3.11" ] || { echo "Need Jazz's Lyric Snips Pro installed to take its Python runtime from."; exit 1; }
    echo "Preparing the bundled Python…"
    mkdir -p "$PY/bin" "$PY/lib"
    cp "$LSP_PY/bin/python3.11" "$PY/bin/python3"
    rsync -a --exclude 'site-packages/*' --exclude '__pycache__' --exclude 'test/' --exclude 'tests/' \
      --exclude 'idlelib/' --exclude 'tkinter/' --exclude 'turtledemo/' --exclude 'ensurepip/' --exclude 'lib2to3/' \
      --exclude 'pydoc_data/' --exclude 'config-3.11-darwin/' --exclude '_tkinter*' --exclude 'unittest/' \
      "$LSP_PY/lib/python3.11" "$PY/lib/"
    "$PY/bin/python3" -s -E -m compileall -q -j 0 "$PY/lib/python3.11" >/dev/null || true  # fast starts; the app never writes these
  fi
fi

echo "Building $NAME ($ARCH)…"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/engine/assets"
swiftc -O -swift-version 5 -target "$SWIFT_TARGET" \
  -framework Cocoa -framework WebKit -framework UserNotifications -framework AVFoundation \
  "$ROOT/mac/SnipPoster.swift" -o "$APP/Contents/MacOS/SnipPoster"

# engine: the Python code and dashboard the app runs in the background
cp "$ROOT/app.py" "$ROOT/tiktok.py" "$ROOT/parts.py" "$ROOT/locate_worker.py" "$ROOT/dashboard.html" "$APP/Contents/Resources/engine/"
cp "$ROOT/assets/"* "$APP/Contents/Resources/engine/assets/"
"$PY/bin/python3" -s -E -m compileall -q "$APP/Contents/Resources/engine" >/dev/null 2>&1 || true
cp -R "$PY" "$APP/Contents/Resources/python"

# icon: every size macOS wants, from the 1024px render of mac/assets/icon.svg
ICONSET="$ROOT/build/AppIcon.iconset"
rm -rf "$ICONSET"; mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
  sips -z $s $s "$ROOT/mac/assets/icon-1024.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$ROOT/mac/assets/icon-1024.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"
rm -rf "$ICONSET"

cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$NAME</string>
  <key>CFBundleDisplayName</key><string>$NAME</string>
  <key>CFBundleExecutable</key><string>SnipPoster</string>
  <key>CFBundleIdentifier</key><string>$LABEL</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.social-networking</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>Made with love by Jazz Calls Home + Claude</string>
  <key>NSDesktopFolderUsageDescription</key><string>Snip Poster reads the lyric videos in the folders you choose so it can post them.</string>
  <key>NSDocumentsFolderUsageDescription</key><string>Snip Poster reads the lyric videos in the folders you choose so it can post them.</string>
  <key>NSDownloadsFolderUsageDescription</key><string>Snip Poster reads the lyric videos in the folders you choose so it can post them.</string>
  <key>NSRemovableVolumesUsageDescription</key><string>Snip Poster reads the lyric videos in the folders you choose so it can post them.</string>
</dict>
</plist>
EOF
# ad-hoc signature: every binary inside first, then the app
find "$APP/Contents/Resources" -type f \( -name "*.so" -o -name "*.dylib" -o -perm -u+x \) -print0 | while IFS= read -r -d '' f; do
  file -b "$f" | grep -q "Mach-O" && codesign --force --sign - "$f" >/dev/null 2>&1 || true
done
codesign --force --sign - "$APP" >/dev/null 2>&1
echo "Built $APP ($(du -sh "$APP" | cut -f1))"
if [ -n "$CHIP" ]; then
  APP="$APP" CHIP="$CHIP" DMG="$ROOT/build/SnipPoster-Mac-$CHIP.dmg" "$ROOT/mac/make-dmg.sh"
fi
[ "${1:-}" = "--no-install" ] && exit 0

echo "Installing…"
# stop every older copy: the first background version, the script-applet version, and this app
launchctl bootout "gui/$(id -u)/com.snipposter.app" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/com.snipposter.app.plist"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
osascript -e "tell application id \"$LABEL\" to quit" 2>/dev/null || true
# wait for the old copy to be fully gone, or macOS hands the new launch to the one that's closing
for _ in $(seq 1 20); do pgrep -f "$NAME.app/Contents/MacOS/SnipPoster" >/dev/null || break; sleep 0.5; done
pkill -f "$NAME.app/Contents/MacOS/SnipPoster" 2>/dev/null || true
for pid in $(lsof -ti tcp:8765 2>/dev/null); do kill "$pid" 2>/dev/null || true; done
sleep 1
rm -rf "$ROOT/Snip Poster.app"

# carry over settings, history and the TikTok connection from the pre-app version
mkdir -p "$DATA"
if [ ! -f "$DATA/state.json" ] && [ -f "$ROOT/data/state.json" ]; then
  cp -p "$ROOT/data/state.json" "$DATA/"
  [ -f "$ROOT/data/tiktok.json" ] && cp -p "$ROOT/data/tiktok.json" "$DATA/" && chmod 600 "$DATA/tiktok.json"
  echo "Moved your settings and TikTok connection into the app."
fi

rm -rf "$DEST"
cp -R "$APP" "$DEST"
open -a "$DEST"   # the app sets up Start at Login itself
echo "Installed $DEST."

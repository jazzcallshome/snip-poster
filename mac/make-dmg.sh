#!/bin/bash
# Wraps the built app in a drag-to-Applications disk image.
#   ./mac/make-dmg.sh       after ./mac/build.sh --no-install -> build/Jazz's Snip Poster.dmg
# mac/build.sh calls it with APP, DMG and CHIP set for the release builds.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAME="Jazz's Snip Poster"
APP="${APP:-$ROOT/build/$NAME.app}"
DMG="${DMG:-$ROOT/build/$NAME.dmg}"
CHIP="${CHIP:-Intel}"
STAGE="$(dirname "$APP")/dmg"
[ -d "$APP" ] || { echo "Build the app first: ./mac/build.sh --no-install"; exit 1; }

rm -rf "$STAGE" "$DMG"
mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
WHICH=$([ "$CHIP" = "Apple-Silicon" ] && echo "Apple silicon (M1 and later)" || echo "Intel")
sed "s/@CHIP@/$WHICH/" "$ROOT/mac/ReadMeFirst.txt" > "$STAGE/Read Me First.txt"
hdiutil create -volname "$NAME" -srcfolder "$STAGE" -ov -format UDZO -fs HFS+ "$DMG" >/dev/null
rm -rf "$STAGE"
echo "Made $DMG ($(du -h "$DMG" | cut -f1))"

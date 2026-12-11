#!/bin/bash
# Packages Jazz's Snip Poster for Windows or Linux. Run it on that system (the GitHub workflow does):
#   ./desktop/build.sh
# Windows -> build/out/SnipPoster-Windows-Setup.exe and SnipPoster-Windows-Portable.zip
# Linux   -> build/out/SnipPoster-Linux.AppImage and SnipPoster-Linux.tar.gz
# Each carries its own Python; the engine itself needs only the standard library.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
VERSION="$(cat VERSION)"
PYTHON="${PYTHON:-python}"
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) OS=windows ;; Linux) OS=linux ;; *) echo "Run this on Windows or Linux"; exit 1 ;; esac
SEP=":"

"$PYTHON" -m pip install -q --upgrade pip
"$PYTHON" -m pip install -q pyinstaller pillow
[ "$OS" = windows ] && "$PYTHON" -m pip install -q pywebview

rm -rf build/dist build/pyi build/out build/icons
mkdir -p build/out build/icons
"$PYTHON" desktop/make_icons.py mac/assets/icon-1024.png build/icons

ICON=build/icons/icon-256.png
[ "$OS" = windows ] && ICON=build/icons/icon.ico
"$PYTHON" -m PyInstaller --noconfirm --clean --windowed --name SnipPoster --icon "$ICON" \
  --paths . --hidden-import app --hidden-import parts --hidden-import tiktok --hidden-import tkinter \
  --add-data "dashboard.html${SEP}." --add-data "locate_worker.py${SEP}." --add-data "assets${SEP}assets" \
  --distpath build/dist --workpath build/pyi desktop/snipposter.py
rm -f SnipPoster.spec

if [ "$OS" = windows ]; then
  # the installer (Inno Setup); a plain zip for running without installing
  ISCC="/c/Program Files (x86)/Inno Setup 6/ISCC.exe"
  [ -x "$ISCC" ] || { choco install innosetup -y --no-progress >/dev/null; }
  SP_VERSION="$VERSION" "$ISCC" //Q desktop/windows/installer.iss
  (cd build/dist && powershell -NoProfile -Command "Compress-Archive -Path SnipPoster -DestinationPath ../out/SnipPoster-Windows-Portable.zip -Force")
else
  # AppImage: one file that runs on most Linux desktops
  APPDIR=build/AppDir
  rm -rf "$APPDIR"
  mkdir -p "$APPDIR/usr/lib"
  cp -R build/dist/SnipPoster "$APPDIR/usr/lib/snipposter"
  cp desktop/linux/AppRun "$APPDIR/AppRun"
  chmod +x "$APPDIR/AppRun"
  cp desktop/linux/jazzs-snip-poster.desktop "$APPDIR/"
  cp build/icons/icon-256.png "$APPDIR/jazzs-snip-poster.png"
  cp build/icons/icon-256.png "$APPDIR/.DirIcon"
  TOOL=build/appimagetool
  [ -x "$TOOL" ] || { curl -fsSL -o "$TOOL" https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage; chmod +x "$TOOL"; }
  ARCH=x86_64 "$TOOL" --appimage-extract-and-run --no-appstream "$APPDIR" build/out/SnipPoster-Linux.AppImage
  # tarball: unpack anywhere and run ./SnipPoster/SnipPoster (or ./install.sh for a menu entry)
  cp desktop/linux/install.sh build/dist/SnipPoster/install.sh
  cp build/icons/icon-256.png build/dist/SnipPoster/jazzs-snip-poster.png
  tar -czf build/out/SnipPoster-Linux.tar.gz -C build/dist SnipPoster
fi
ls -l build/out

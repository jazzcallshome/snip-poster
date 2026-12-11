#!/bin/sh
# Adds Jazz's Snip Poster to your applications menu, pointing at this folder.
# Run it from inside the unpacked SnipPoster folder:  ./install.sh
#   ./install.sh --autostart   also start it (in the background) when you log in
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
mkdir -p "$APPS" "$ICONS"
cp "$HERE/jazzs-snip-poster.png" "$ICONS/"
entry() {
cat <<EOT
[Desktop Entry]
Type=Application
Name=Jazz's Snip Poster
Comment=Posts your Lyric Snips Pro videos to TikTok at random times through the day
Exec="$HERE/SnipPoster" $1
Icon=jazzs-snip-poster
Categories=AudioVideo;Video;Network;
Terminal=false
EOT
}
entry "" > "$APPS/jazzs-snip-poster.desktop"
echo "Added Jazz's Snip Poster to your applications menu."
if [ "${1:-}" = "--autostart" ]; then
  AUTO="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
  mkdir -p "$AUTO"
  entry "--minimized" > "$AUTO/jazzs-snip-poster.desktop"
  echo "It will also start in the background when you log in."
fi

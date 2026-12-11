#!/bin/bash
# Quits Jazz's Snip Poster, stops it starting at login, and removes it from /Applications.
# Your settings stay in ~/Library/Application Support/Jazz's Snip Poster.
launchctl bootout "gui/$(id -u)/com.jazzcallshome.snipposter" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/com.jazzcallshome.snipposter.plist"
osascript -e 'tell application id "com.jazzcallshome.snipposter" to quit' 2>/dev/null || true
sleep 1
for pid in $(lsof -ti tcp:8765 2>/dev/null); do kill "$pid" 2>/dev/null || true; done
rm -rf "/Applications/Jazz's Snip Poster.app"
echo "Jazz's Snip Poster removed."

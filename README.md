# Jazz's Snip Poster

**Posts your lyric videos to TikTok for you, at random times through the day.** Mac (Apple silicon and Intel), Windows and Linux.

> **You need [Jazz's Lyric Snips Pro](https://jazzcallshome.ca/product/jazzs-lyric-snips-pro/) to use Snip Poster.**
> Snip Poster is the companion app to Lyric Snips Pro. It watches the folders Lyric Snips Pro saves your videos to,
> writes captions from your songs' synced lyrics, and uses Lyric Snips Pro's audio engine to work out which part of a
> song each video used. Get Lyric Snips Pro here: **https://jazzcallshome.ca/product/jazzs-lyric-snips-pro/**

## Download

Get the installer for your computer from the **[latest release](https://github.com/jazzcallshome/snip-poster/releases/latest)**:

| Your computer | Download |
|---|---|
| Mac with Apple silicon (M1 and later) | **SnipPoster-Mac-Apple-Silicon.dmg** |
| Mac with an Intel chip | **SnipPoster-Mac-Intel.dmg** |
| Windows 10 or 11 (64-bit) | **SnipPoster-Windows-Setup.exe** (or the Portable .zip to run it without installing) |
| Linux (64-bit) | **SnipPoster-Linux.AppImage** (or the .tar.gz) |

Then follow the **[Setup Guide](docs/Snip%20Poster%20Setup%20Guide.pdf)** ([web version](docs/Snip%20Poster%20Setup%20Guide.html)).
It takes about an hour, mostly waiting on TikTok.

## What it does

- Watches the folders you choose for new videos, and posts up to 10 a day at random times within the hours you set.
- Uploads each video to your **TikTok drafts** through TikTok's Content Posting API. Your phone gets a notification with
  a ready-made caption (a lyric line, the song title and hashtags). You open the draft, paste the caption and post.
- Posts to several TikTok accounts, each fed from its own folders, and never sends the same video to two accounts.
- Keeps within TikTok's draft limit (5 unposted drafts per account per day). When the drafts are full, it can hand the
  next video to you instead: caption on the clipboard, the file highlighted, and TikTok's upload page open.
- **Insights:** which hours, songs, parts of songs and hashtags get the most views on each account.
- Phone notifications through [ntfy](https://ntfy.sh), free and with no account.

TikTok doesn't let personal apps publish on their own, so you always press Post yourself.

## First time you open it

- **Mac:** open the .dmg and drag the app onto Applications. macOS blocks it the first time because it isn't signed by
  a registered Apple developer: open System Settings > Privacy & Security and click **Open Anyway** (on macOS 13–14,
  right-click the app and choose Open). It lives in the menu bar (scissors icon) and starts at login.
- **Windows:** SmartScreen may say "Windows protected your PC": click **More info**, then **Run anyway**. Snip Poster
  posts while its window is open, so minimise it rather than closing it. The installer can start it at sign-in.
- **Linux:** make the AppImage executable (`chmod +x SnipPoster-Linux.AppImage`) and open it. The dashboard opens in
  your web browser and Snip Poster keeps running in the background. For copying captions, install `wl-clipboard` or
  `xclip`. With the .tar.gz, `./install.sh --autostart` adds it to your menu and starts it when you log in.

To post to TikTok you set up your own free TikTok developer app (it stays in TikTok's sandbox, for your own
accounts only). The Setup Guide walks through it, and the pages TikTok asks for are ready in
[docs/website-for-tiktok](docs/website-for-tiktok).

## Privacy

Everything runs on your computer. There is no Snip Poster server. Your TikTok keys and sign-ins are stored only in
Snip Poster's settings folder on your computer:

- Mac: `~/Library/Application Support/Jazz's Snip Poster`
- Windows: `%APPDATA%\Jazz's Snip Poster`
- Linux: `~/.local/share/Jazz's Snip Poster`

## Building it yourself

The engine (`app.py`, `parts.py`, `tiktok.py`) is plain Python 3 with no extra packages: `python3 app.py`, then open
http://localhost:8765.

- Mac app: `ARCH=arm64 ./mac/build.sh` or `ARCH=x86_64 ./mac/build.sh` (makes `build/SnipPoster-Mac-*.dmg`)
- Windows / Linux: `./desktop/build.sh`, run on that system
- GitHub Actions builds all four on every push, and publishes a release for tags like `v1.2`.

Made with love by [Jazz Calls Home](https://jazzcallshome.ca) + Claude.

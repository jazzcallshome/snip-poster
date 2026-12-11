#!/usr/bin/env python3
"""Snip Poster: watches Lyric Snips Pro output folders, schedules new videos at
random times through the day (at most 10 per day), and at each slot either uploads
the video to your TikTok drafts through the Content Posting API (tiktok.py) or hands
it to you on this Mac: notification, caption on the clipboard, file revealed in
Finder and TikTok's upload page opened.

Run:  python3 app.py      then open http://localhost:8765
Standard library only (Python 3.9+).
"""
import datetime as dt
import hashlib
import json
import mimetypes
import os
import random
import re
import secrets
import shutil
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

import parts
from tiktok import TikTok, TikTokError

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("SNIP_POSTER_DATA") or os.path.join(APP_DIR, "data")
STATE_PATH = os.path.join(DATA_DIR, "state.json")
DASHBOARD_PATH = os.path.join(APP_DIR, "dashboard.html")
ASSETS_DIR = os.path.join(APP_DIR, "assets")  # fonts and images for the dashboard
PORT = int(os.environ.get("SNIP_POSTER_PORT", "8765"))
DRY_RUN = os.environ.get("SNIP_POSTER_DRY_RUN") == "1"  # skip notifications/opening apps (testing)
NATIVE = os.environ.get("SNIP_POSTER_NATIVE") == "1"  # running inside the Mac app, which shows notifications itself
IS_MAC, IS_WIN = sys.platform == "darwin", os.name == "nt"

HARD_DAILY_CAP = 10
TICK_SECONDS = 20
SETTLE_SECONDS = 30  # a file must be untouched this long before it counts (still rendering otherwise)
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm"}
TIKTOK_UPLOAD_URL = "https://www.tiktok.com/tiktokstudio/upload"

DEFAULT_SETTINGS = {
    "folders": [],  # [{"path", "enabled", "hashtags", "accounts"}]; hashtags blank = use the default below;
                   # accounts: the linked TikTok accounts (open_ids) whose drafts this folder's clips go to
    "post_method": "handoff",
    "mac_account": "",  # the account signed in on tiktok.com on this Mac (blank = the first one linked)  # "drafts": upload to TikTok drafts via the API; "handoff": open the uploader on this Mac
    "max_per_day": 10,
    "window_start": "09:00",
    "window_end": "22:00",
    "min_gap_minutes": 30,
    "caption_template": "{lyric}\n{title} - {artist}\n{hashtags}",
    "artist": "Jazz Calls Home",  # {artist} in captions
    # the hashtag pool; each post gets tags_per_post of them at random
    "hashtags": "#cyberpunk #synthrock #glitchpop #synthwave #synthpop #darksynth #artpop "
                "#experimentalelectronic #lyrics #lyricvideo #newmusic #originalmusic",
    "tags_per_post": 3,
    "favor_hashtags": True,  # pick hashtags whose posts get more views more often (once there's data)
    "title_drop": "NK Master",  # comma-separated words/phrases removed from {title}
    "include_existing": False,  # queue videos already in a folder when it is first added
    "move_posted": True,  # once a post is confirmed, move the clip into a "Posted" folder beside it
    "smart_times": True,  # lean the random times toward the hours your posts do best (once there's enough data)
    "favor_styles": False,  # pick queued clips in styles that do well more often (still random)
    "spread_songs": True,
    "balance_accounts": True,
    "share_between_macs": True,  # share which clip became which post (and its song part) with your other Macs
    "share_folder": "",  # blank: "Snip Poster Shared" in iCloud Drive
    "mac_id": "",  # each slot goes to the account that has had the fewest clips today  # don't post the same song back to back on an account when other songs are queued
    "phone_notify": False,  # send the caption to your phone (ntfy app) when a clip lands in TikTok drafts
    "ntfy_server": "https://ntfy.sh",
    "ntfy_topic": "",  # random, hard-to-guess name; anyone who knows it can read the messages
    "ntfy_set_at": 0,  # when the topic was chosen; the newest choice is shared with your other Macs
    "open_tiktok": True,
    "reveal_in_finder": True,
    "notify": True,
    "paused": False,
}

# brand.json ships only in the neutral "Snip Poster" build for other people: their own app name,
# no Jazz Calls Home logo, and a blank artist and starter hashtags instead of Jazz's.
BRAND_PATH = os.path.join(APP_DIR, "brand.json")
BRAND = json.load(open(BRAND_PATH, encoding="utf-8")) if os.path.exists(BRAND_PATH) else {}
DEFAULT_SETTINGS.update(BRAND.get("defaults") or {})


PLATFORM_WORDS = [  # on Windows and Linux the dashboard talks about "this computer", not "this Mac"
    (b"Show a Mac notification", b"Show a desktop notification"),
    (b"Highlight the video in Finder", b"Show the video in the file manager"),
    (b"Show in Finder", b"Show file"), (b"file in Finder", b"file in the file manager"),
    (b"shared through iCloud", b"shared through the shared folder"),
    (b"iCloud Drive isn\\'t on for this Mac, so there\\'s nowhere to share.",
     b"Sharing between computers uses iCloud Drive, so it only works between Macs."),
    (b"Through iCloud Drive", b"Through"),
    (b"my other Macs", b"my other computers"), (b"Other Macs", b"Other computers"),
    (b"other Mac", b"other computer"), (b"another Mac", b"another computer"), (b"Every Mac", b"Every computer"),
    (b"this Mac", b"this computer"), (b"the Mac account", b"this computer's account"),
    (b"the Mac", b"the computer"), (b"Mac app", b"desktop app"),
]


def branded(html):
    """The dashboard page, with Jazz's name and logo swapped out in the neutral build,
    and Mac words swapped for Windows and Linux."""
    html = html.replace(b"Follow <b>SETUP-TIKTOK.md</b> in the Snips Poster folder on your Desktop",
                        b'Follow the <a href="https://github.com/jazzcallshome/snip-poster/blob/main/SETUP-TIKTOK.md" '
                        b'target="_blank" rel="noopener">TikTok setup guide</a>')
    if not IS_MAC:
        for old, new in PLATFORM_WORDS:
            html = html.replace(old, new)
    if not BRAND:
        return html
    for old, new in [(b"<title>Jazz's Snip Poster</title>", b"<title>Snip Poster</title>"),
                     (b'<span class="j">JAZZ\'S</span> ', b""),
                     (b'<img class="jch" src="/assets/jch-logo.png" alt="Jazz Calls Home logo">', b""),
                     (b'placeholder="Jazz Calls Home"', b'placeholder="Your artist name"'),
                     (b'<img src="/assets/jch-logo.png" alt="">', b""),
                     (b"Follow <b>SETUP-TIKTOK.md</b> in the Snips Poster folder on your Desktop",
                      b"Follow steps 2\xe2\x80\x934 of the <b>Snip Poster Setup Guide</b> (it came with the app)")]:
        html = html.replace(old, new)
    return html

lock = threading.RLock()
state = {}
tiktok = TikTok(os.path.join(DATA_DIR, "tiktok.json"), f"http://localhost:{PORT}/tiktok/callback/")
DRAFTS_PER_DAY = 4  # TikTok allows 5 unposted API drafts per 24 hours; going past it counts as spam, so stay under
AWAY_AFTER_SECONDS = 300  # no keyboard/mouse for this long = you're away; Mac posts wait for you
BACK_WITHIN_SECONDS = 60  # input this recent = you're back
RELEASE_GAP_SECONDS = 180  # when several posts are waiting, open them this far apart


# ---------- state ----------

def now():
    return dt.datetime.now().replace(microsecond=0)


def today_str():
    return now().date().isoformat()


OLD_CAPTION_TEMPLATES = ("{lyric} {hashtags}",)


def load_state():
    global state
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH, encoding="utf-8") as f:
            state = json.load(f)
    s = state.setdefault("settings", {})
    old_folder = s.pop("folder", "")  # single-folder versions
    if not s.get("mac_id"):
        s["mac_id"] = secrets.token_hex(4)
    if s.get("caption_template") in OLD_CAPTION_TEMPLATES:  # untouched old default: take the new one
        s["caption_template"] = DEFAULT_SETTINGS["caption_template"]
    for k, v in DEFAULT_SETTINGS.items():
        s.setdefault(k, v)
    if old_folder and not s["folders"]:
        s["folders"] = [{"path": old_folder, "enabled": True, "hashtags": ""}]
    state.setdefault("videos", {})
    state.setdefault("plan", {"date": "", "slots": []})
    old_init = state.pop("initialized_folder", "")
    state.setdefault("initialized_folders", [old_init] if old_init else [])
    state.setdefault("log", [])
    first = tiktok.account_ids()[:1]
    for f in s["folders"]:
        f.setdefault("accounts", list(first))
    for v in state["videos"].values():
        v.setdefault("folder", os.path.dirname(v["path"]))
        migrate_video(v)


LEGACY_UPLOAD_KEYS = ("upload_state", "upload_error", "publish_id", "checked_at", "post_id", "post_url", "confirmed_by")


def migrate_video(v):
    """One-account versions kept a single upload status on the clip; it becomes that account's copy."""
    if "targets" in v:
        return
    old = {k: v.pop(k, None) for k in LEGACY_UPLOAD_KEYS}
    v["targets"] = {}
    if v["status"] != "sent":
        return
    ids = tiktok.account_ids()
    us = old["upload_state"]
    if old["publish_id"]:
        st = us if us in ("processing", "in_drafts", "posted") else "on_mac"
    else:
        st = "posted" if us == "posted" else "on_mac" if us in (None, "failed") else "failed"
    v["targets"][ids[0] if ids else MAC] = {
        "state": st, "at": v.get("sent_at") or now().isoformat(), "publish_id": old["publish_id"],
        "error": old["upload_error"], "checked_at": old["checked_at"] or 0, "tries": 0, "retry_at": 0,
        "post_id": old["post_id"], "post_url": old["post_url"], "confirmed_by": old["confirmed_by"],
        "posted_at": v.get("posted_at") if st == "posted" else None}


def save_state():
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE_PATH)


def log(msg):
    entry = {"at": now().isoformat(), "msg": msg}
    state["log"] = (state["log"] + [entry])[-200:]
    print(f"[{entry['at']}] {msg}", flush=True)


def video_id(path):
    return hashlib.sha1(path.encode()).hexdigest()[:12]


# ---------- folder watching ----------

def norm_folder(path):
    return os.path.abspath(os.path.expanduser(str(path).strip())).rstrip("/") or "/"


def find_folder(path):
    path = norm_folder(path)
    return next((f for f in state["settings"]["folders"] if f["path"] == path), None)


def folder_enabled(path):
    f = find_folder(path)
    return bool(f and f["enabled"])


def list_videos(folder):
    """Video files directly in a folder as [(path, name, mtime)], or None if it can't be read.
    Call it without holding the lock: the first read can wait on macOS's folder-access prompt."""
    try:
        entries = list(os.scandir(folder))
    except OSError as e:
        print("can't read folder:", folder, e, flush=True)
        return None
    found = []
    for entry in entries:
        name = entry.name
        if name.startswith(".") or os.path.splitext(name)[1].lower() not in VIDEO_EXTS:
            continue
        try:
            if entry.is_file():
                found.append((entry.path, name, entry.stat().st_mtime))
        except OSError:
            continue
    return found


def scan_folder(folder, listing=None):
    """Pick up new finished videos in one folder (not its subfolders; add those separately)."""
    s = state["settings"]
    if listing is None:
        listing = list_videos(folder)
    if listing is None:
        return
    first_scan = folder not in state["initialized_folders"]
    cutoff = time.time() - SETTLE_SECONDS
    found = 0
    for path, name, mtime in listing:
        vid = video_id(path)
        if vid in state["videos"] or (mtime > cutoff and not first_scan):
            continue
        status = "queued" if (not first_scan or s["include_existing"]) else "ignored"
        state["videos"][vid] = {
            "id": vid, "path": path, "name": name, "folder": folder,
            "created": dt.datetime.fromtimestamp(mtime).replace(microsecond=0).isoformat(),
            "found": now().isoformat(), "status": status, "sent_at": None, "sent_how": None,
        }
        found += 1
        if not first_scan:
            log(f"New video queued from {os.path.basename(folder)}: {name}")
    if first_scan:
        state["initialized_folders"].append(folder)
        left_out = f" ({found} existing videos left out of the queue)" if found and not s["include_existing"] else ""
        log(f"Watching {folder}{left_out}")


def scan_folders(listings=None):
    """Scan every folder in the list; drop unposted entries whose file disappeared.
    listings: {folder: list_videos(folder)} read beforehand outside the lock."""
    for f in state["settings"]["folders"]:
        if listings is None:
            scan_folder(f["path"])
        elif listings.get(f["path"]) is not None:
            scan_folder(f["path"], listings[f["path"]])
    for vid in list(state["videos"]):
        v = state["videos"][vid]
        if v["status"] in ("queued", "ignored", "skipped") and not os.path.exists(v["path"]):
            del state["videos"][vid]


# ---------- daily plan ----------

def parse_hm(text):
    h, m = text.split(":")
    return dt.time(int(h), int(m))


def sent_today():
    t = today_str()
    return sum(1 for v in state["videos"].values()
               if v["status"] == "sent" and (v["sent_at"] or "").startswith(t))


def allowance_left():
    cap = min(int(state["settings"]["max_per_day"]), HARD_DAILY_CAP)
    return max(0, cap - sent_today())


def make_plan():
    """Random slot times for the rest of today, spaced at least min_gap apart."""
    s = state["settings"]
    d = now().date()
    start = dt.datetime.combine(d, parse_hm(s["window_start"]))
    end = dt.datetime.combine(d, parse_hm(s["window_end"]))
    start = max(start, now() + dt.timedelta(minutes=2))
    gap = max(1, int(s["min_gap_minutes"]))
    span = int((end - start).total_seconds() // 60)
    n = allowance_left()
    slots = []
    if span > 0 and n > 0:
        n = min(n, span // gap + 1)
        weights = hour_weights()
        offsets = weighted_offsets(start, span, n, gap, weights) if weights else None
        if offsets is None:
            # n sorted points in the slack, then spread each by i*gap: uniform and gap-respecting
            slack = span - (n - 1) * gap
            offsets = [o + i * gap for i, o in enumerate(sorted(random.uniform(0, slack) for _ in range(n)))]
        slots = [(start + dt.timedelta(minutes=o)).replace(second=0, microsecond=0).isoformat() for o in offsets]
    state["plan"] = {"date": d.isoformat(), "slots": slots, "smart": bool(weights) if span > 0 and n > 0 else False}


def weighted_offsets(start, span, n, gap, weights):
    """Random minutes in the window, more likely in hours that do well, still at least `gap` apart.
    Returns None when it can't fit them (the caller falls back to evenly random times)."""
    minutes = list(range(span + 1))
    w = [weights[(start + dt.timedelta(minutes=m)).hour] for m in minutes]
    for _ in range(300):
        picks = sorted(random.choices(minutes, weights=w, k=n))
        if all(b - a >= gap for a, b in zip(picks, picks[1:])):
            return picks
    return None


def trim_plan():
    """Never keep more upcoming slots than posts left today."""
    slots = state["plan"]["slots"]
    while len(slots) > allowance_left():
        slots.pop(random.randrange(len(slots)))


# ---------- handing a video to you ----------

def name_parts(name):
    """Lyric Snips Pro names files "<song> – <style> – <MM-DD HH.MM.SS>.mp4"; returns (song, style)."""
    stem = os.path.splitext(name)[0]
    parts = [p.strip() for p in re.split(r"\s+[–—-]\s+", stem) if p.strip()] or [stem]
    if len(parts) > 1 and re.fullmatch(r"[\d.:\- ]+", parts[-1]):
        parts.pop()  # render timestamp
    song = parts[0]
    for phrase in state["settings"].get("title_drop", "").split(","):
        if phrase.strip():
            song = re.sub(r"\b" + re.escape(phrase.strip()) + r"\b", " ", song, flags=re.I)
    song = re.sub(r"\bv\d+\b", " ", song, flags=re.I)     # version tags like v1
    song = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", song)       # PanicsPrerogative -> Panics Prerogative
    song = re.sub(r"[_]+|(?<=\w)-(?=\w)", " ", song)
    song = re.sub(r"\b\d{6,}\b|\(\d+\)", " ", song)        # long timestamps, duplicate markers "(2)"
    style = parts[1] if len(parts) > 1 else ""
    style = re.sub(r"\s*custom:\S+", "", style)            # "vhs custom:ec4de229af" -> "vhs"
    tidy = lambda t: re.sub(r"\s+", " ", t).strip()
    return tidy(song) or tidy(stem), tidy(style)


def title_from_name(name):
    return name_parts(name)[0]


def parse_tags(text):
    """'#a #b, c' -> ['#a', '#b', '#c'] (no duplicates, original order and spelling)."""
    out, seen = [], set()
    for t in re.findall(r"#?([^\s#,]+)", text or ""):
        tag = "#" + t
        if tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
    return out


def tag_pool(v):
    f = find_folder(v.get("folder", ""))
    return parse_tags((f and f.get("hashtags", "").strip()) or state["settings"]["hashtags"])


_tag_cache = [None, {}]


def tag_scores():
    """{#tag (lowercase): score} from your posts' stats, 1.0 = typical. Cached until stats refresh."""
    if _tag_cache[0] != state.get("stats_at"):
        _tag_cache[:] = [state.get("stats_at"), {x["key"]: x["score"] for x in insights(all_tags=True)["hashtags"]}]
    return _tag_cache[1]


def pick_hashtags(v):
    """tags_per_post hashtags from the clip's pool. Random, but fixed per clip (the preview matches the post),
    and leaning toward hashtags that have done well when favor_hashtags is on."""
    pool = tag_pool(v)
    k = max(1, int(state["settings"].get("tags_per_post", 3)))
    if len(pool) <= k:
        return pool
    rng = random.Random(v["id"])
    scores = tag_scores() if state["settings"].get("favor_hashtags") else {}
    # never below half or above double a typical tag, and untried tags count as typical, so new ones get a chance
    weights = {t: min(2.0, max(0.5, scores.get(t.lower(), 1.0))) for t in pool}
    left, chosen = list(pool), []
    for _ in range(k):
        t = rng.choices(left, weights=[weights[x] for x in left])[0]
        left.remove(t)
        chosen.append(t)
    return sorted(chosen, key=pool.index)


def hashtags_for(v):
    return " ".join(pick_hashtags(v))


LYRIC_SNIPS_STATES = [os.path.join(d, "state.json") for d in parts.LYRIC_SNIPS_DATA]
LYRIC_MIN_WORDS = 3   # skip "Ooh", "Da-da-da", "Running away"
LYRIC_AVOID_RECENT = 6  # don't reuse a line from this many of the song's latest posts
LYRIC_ACCOUNT_DAYS = 14  # and never reuse a line on the same account within this many days
_lyrics_cache = {"mtimes": None, "songs": {}}


def clean_lyric_lines(text):
    """Caption-worthy lines: backing vocals lose their brackets, filler and repeats are dropped."""
    out, seen = [], set()
    for line in (text or "").splitlines():
        line = re.sub(r"\s+", " ", line.strip().strip("()[]{}").strip())
        if line.startswith(("[", "(")) or len(line.split()) < LYRIC_MIN_WORDS:
            continue
        key = re.sub(r"[^a-z0-9]+", "", line.lower())
        if key and key not in seen:
            seen.add(key)
            out.append(line)
    return out


def song_lyrics():
    """{song key: {"name", "lines"}} read from Lyric Snips Pro's saved songs (re-read when it saves)."""
    mtimes = tuple(os.path.getmtime(p) if os.path.exists(p) else 0 for p in LYRIC_SNIPS_STATES)
    if mtimes != _lyrics_cache["mtimes"]:
        songs = {}
        for path in LYRIC_SNIPS_STATES:
            try:
                with open(path, encoding="utf-8") as f:
                    saved = json.load(f).get("songs") or {}
            except (OSError, ValueError, AttributeError):
                continue
            for song_path, info in saved.items():
                stem = os.path.splitext(os.path.basename(song_path))[0].replace("_", " ")
                name = title_from_name(stem + ".wav")
                key = re.sub(r"[^a-z0-9]+", "", name.lower())
                entry = songs.setdefault(key, {"name": name, "lines": []})
                for line in clean_lyric_lines((info or {}).get("lyrics")):
                    if line not in entry["lines"]:
                        entry["lines"].append(line)
        _lyrics_cache.update(mtimes=mtimes, songs={k: v for k, v in songs.items() if v["lines"]})
    return _lyrics_cache["songs"]


def pick_lyric(v):
    """A random line from the clip's song, fixed per clip, avoiding lines the song's latest posts used."""
    lines = (song_lyrics().get(song_key(v)) or {}).get("lines")
    if not lines:
        return None
    if v.get("status") == "sent" and v.get("lyric"):
        return v["lyric"]
    song = song_key(v)
    recent = [x.get("lyric") for x in sorted((x for x in state["videos"].values()
              if x is not v and x["status"] == "sent" and x.get("lyric") and song_key(x) == song),
              key=lambda x: x["sent_at"] or "", reverse=True)[:LYRIC_AVOID_RECENT]]
    used = lyrics_used_on(destinations(v), v)
    fresh = [l for l in lines if lyric_key(l) not in used]
    choices = [l for l in fresh if l not in recent] or fresh or [l for l in lines if l not in recent] or lines
    return random.Random(v["id"] + ":lyric").choice(choices)


def lyric_key(text):
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def lyrics_used_on(accts, skip=None):
    """Lyric lines (as keys) these accounts posted in the last LYRIC_ACCOUNT_DAYS days: from this Mac's
    sends and from the accounts' TikTok posts, so lines the other Mac or you posted count too."""
    accts = set(accts)
    since = now() - dt.timedelta(days=LYRIC_ACCOUNT_DAYS)
    used = {lyric_key(x["lyric"]) for x in state["videos"].values()
            if x is not skip and x["status"] == "sent" and x.get("lyric") and (x.get("sent_at") or "") > since.isoformat()
            and accts & set(x.get("targets") or {})}
    lines = [l for e in song_lyrics().values() for l in e["lines"]]
    for a in accts:
        for p in (state.get("stats") or {}).get(a) or []:
            if p.get("t", 0) > since.timestamp():
                cap = lyric_key(p.get("title", "").split("#")[0])
                used.update(lyric_key(l) for l in lines if len(lyric_key(l)) >= 6 and cap.startswith(lyric_key(l)))
    return used


def song_for_caption(title):
    """Which song a caption's lyric line comes from, if any (for posts not linked to a clip)."""
    text = re.sub(r"[^a-z0-9]+", "", title.split("#")[0].lower())
    if len(text) < 8:
        return None
    for entry in song_lyrics().values():
        if any(text in re.sub(r"[^a-z0-9]+", "", l.lower()) or re.sub(r"[^a-z0-9]+", "", l.lower()) in text
               for l in entry["lines"]):
            return entry["name"]
    return None


def caption_for(v):
    s = state["settings"]
    song, style = name_parts(v["name"])
    song = (song_lyrics().get(song_key(v)) or {}).get("name") or song  # Lyric Snips' spelling, e.g. Panic's
    lyric = pick_lyric(v)
    template = s["caption_template"]
    if not lyric:  # no lyrics for this song: skip the lyric line rather than repeat the title
        lyric = "" if "{title}" in template else song
    vals = {"title": song, "artist": s.get("artist", ""), "style": style, "hashtags": hashtags_for(v),
            "lyric": lyric, "folder": os.path.basename(v.get("folder", "")),
            "filename": v["name"], "date": f"{now():%b} {now().day}"}
    try:
        text = template.format(**vals)
    except (KeyError, IndexError, ValueError):
        text = f"{vals['title']} {vals['hashtags']}"
    lines = [re.sub(r"[ \t]+", " ", l).strip() for l in text.splitlines()]
    lines = [re.sub(r"^- | -$", "", l).strip() for l in lines]  # "Song - " when the artist is blank
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def run(cmd, input_text=None):
    if DRY_RUN:
        print("DRY RUN:", " ".join(cmd), flush=True)
        return
    try:
        extra = {"creationflags": 0x08000000} if IS_WIN else {}  # no console window flashing up on Windows
        subprocess.run(cmd, input=input_text.encode() if input_text else None, timeout=30, check=False, **extra)
    except Exception as e:  # noqa: BLE001 - side effects are best effort
        print("command failed:", cmd, e, flush=True)


def applescript_str(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def copy_to_clipboard(text):
    if IS_MAC:
        run(["pbcopy"], input_text=text)
    elif IS_WIN:
        # Set-Clipboard keeps emoji and accents intact (clip.exe mangles them)
        run(["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value ([Console]::In.ReadToEnd())"], input_text=text)
    else:
        for tool in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            if shutil.which(tool[0]):
                run(tool, input_text=text)
                return
        print("No clipboard tool found: install wl-clipboard or xclip", flush=True)


def reveal_file(path):
    """Show the file in Finder / File Explorer / the file manager."""
    if IS_MAC:
        run(["open", "-R", path])
    elif IS_WIN:
        run(["explorer", "/select,", os.path.normpath(path)])
    else:
        run(["xdg-open", os.path.dirname(path)])


def open_url(url):
    if DRY_RUN:
        print("DRY RUN: open", url, flush=True)
    elif IS_MAC:
        run(["open", url])
    else:
        webbrowser.open(url)


pending_notifications = []  # picked up by the Mac app via /api/notifications


def notify(title, body):
    if not state["settings"]["notify"]:
        return
    if NATIVE:
        pending_notifications.append({"title": title, "body": body})
        del pending_notifications[:-20]
    elif IS_MAC:
        run(["osascript", "-e", f"display notification {applescript_str(body)}"
                                f" with title {applescript_str(title)} sound name \"Glass\""])
    elif IS_WIN:
        def ps(s):
            return "'" + s.replace("'", "''") + "'"
        run(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
             "Add-Type -AssemblyName System.Windows.Forms; $n = New-Object System.Windows.Forms.NotifyIcon; "
             "$n.Icon = [System.Drawing.SystemIcons]::Information; $n.Visible = $true; "
             f"$n.ShowBalloonTip(8000, {ps(title)}, {ps(body)}, 'Info'); Start-Sleep 9; $n.Dispose()"])
    elif shutil.which("notify-send"):
        run(["notify-send", "-a", "Snip Poster", title, body])


PHONE_RETRY_DELAYS = (0, 30, 120, 300, 600)  # seconds before each try
PHONE_DELAY = 0  # seconds to wait before sending; 0 = as soon as the clip lands in drafts


def phone_push(title, message, wait=False, delay=0):
    """Send a notification to your phone through ntfy (free app, no account). The message is just
    the caption, so it's easy to copy. Runs in the background unless wait=True; returns an error or None."""
    s = state["settings"]
    if not s.get("ntfy_topic"):
        return "No phone topic set."
    body = json.dumps({"topic": s["ntfy_topic"], "title": title, "message": message, "tags": ["scissors"]}).encode()
    url = s["ntfy_server"].rstrip("/") + "/"

    def send():
        if DRY_RUN:
            print("DRY RUN: phone:", title, "|", message, flush=True)
            return None
        try:
            req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=20).close()
        except (urllib.error.URLError, OSError) as e:
            print("phone notification failed:", e, flush=True)
            return f"Couldn't reach {url}: {getattr(e, 'reason', e)}"
        return None
    if wait:
        return send()

    def send_with_retries():  # a dropped connection shouldn't lose the caption: try for about 15 minutes
        time.sleep(delay)
        err = None
        for pause in PHONE_RETRY_DELAYS:
            time.sleep(pause)
            err = send()
            if not err:
                with lock:
                    log(f"Sent to your phone: {title}")
                return
        with lock:
            log(f"Couldn't send to your phone after {len(PHONE_RETRY_DELAYS)} tries ({err}): {title}")
            notify("Couldn't reach your phone", "The caption is on the clipboard and in Snip Poster. " + err)
    threading.Thread(target=send_with_retries, daemon=True).start()
    return None


def uses_drafts():
    return state["settings"]["post_method"] == "drafts" and tiktok.connected()


MAC = "mac"  # target for a clip handed to you while no TikTok account was linked


def mac_account():
    """The account you're signed into on tiktok.com on this Mac: Mac hand-offs post there."""
    ids = tiktok.account_ids()
    m = state["settings"].get("mac_account")
    return m if m in ids else (ids[0] if ids else MAC)


def acct_name(key):
    return "this Mac" if key == MAC else tiktok.name(key)


def folder_accounts(folder):
    """Linked accounts a folder's clips go to. With one account linked, every folder uses it."""
    ids = tiktok.account_ids()
    if len(ids) <= 1:
        return ids
    f = find_folder(folder)
    return [a for a in (f.get("accounts") or []) if a in ids] if f else []


def new_target(st, **kw):
    """One account's copy of a clip: uploading, processing, in_drafts, held (waiting for drafts room),
    on_mac (handed to you for the Mac uploader), posted or failed."""
    return {"state": st, "at": now().isoformat(), "publish_id": None, "error": None,
            "checked_at": 0, "tries": 0, "retry_at": 0, **kw}


def all_posted(v):
    ts = v.get("targets") or {}
    return bool(ts) and all(t["state"] == "posted" for t in ts.values())


def hand_off(v, how):
    """Mark a video sent, then upload it to the drafts of each account its folder sends to,
    or set up posting on this Mac."""
    lyric = pick_lyric(v)  # before status changes, so it's the same line the preview showed
    v.update(status="sent", sent_at=now().isoformat(), sent_how=how, caption=caption_for(v),
             tags=pick_hashtags(v), lyric=lyric, waiting=False, targets={})
    trim_plan()
    note = pick_notes.pop(v["id"], None)
    log(f"{'Post now' if how == 'now' else 'Scheduled slot'}: {v['name']}" + (f" ({note})" if note and how != "now" else ""))
    accts = [a for a in folder_accounts(v["folder"]) if tiktok.connected(a)] if uses_drafts() else []
    mac_msg = None
    for a in accts:
        if drafts_pending(a) < DRAFTS_PER_DAY:
            start_upload(v, a)
        elif a == mac_account():  # its drafts are used up, so this copy gets posted from the Mac
            mac_msg = f"{tiktok.name(a)}'s {DRAFTS_PER_DAY} TikTok drafts for today are in use, so this one is for posting on the Mac."
            v["targets"][a] = new_target("on_mac", error=mac_msg)
        else:
            hold(v, a)
    if not accts:
        v["targets"][mac_account()] = new_target("on_mac")
        deliver_on_mac(v)
    elif mac_msg:
        deliver_on_mac(v, "TikTok drafts are full", mac_msg)
    save_state()


def start_upload(v, a):
    tries = (v["targets"].get(a) or {}).get("tries", 0)
    v["targets"][a] = new_target("uploading", tries=tries)
    threading.Thread(target=upload_worker, args=(v["id"], a), daemon=True).start()


def hold(v, a, error=None, retry_in=0):
    """Park one account's copy until that account has room in its drafts (or a retry is due)."""
    t = v["targets"].get(a) or new_target("held")
    t.update(state="held", error=error or f"{tiktok.name(a)} already has {DRAFTS_PER_DAY} TikTok drafts waiting."
             " This goes to its drafts as soon as one is posted.", retry_at=time.time() + retry_in)
    v["targets"][a] = t
    if not error:
        log(f"Waiting for room in {tiktok.name(a)}'s drafts: {v['name']}")


def release_held():
    """Send held copies, oldest first, to accounts that have room in their drafts again."""
    held = sorted(((v, a) for v in state["videos"].values() if v["status"] == "sent"
                   for a, t in (v.get("targets") or {}).items() if t["state"] == "held"),
                  key=lambda x: x[0]["sent_at"])
    for v, a in held:
        if not tiktok.connected(a) or time.time() < v["targets"][a].get("retry_at", 0):
            continue
        if drafts_pending(a) < DRAFTS_PER_DAY:
            log(f"Sending to {tiktok.name(a)}'s drafts now: {v['name']}")
            start_upload(v, a)


def idle_seconds():
    """Seconds since the last keyboard or mouse input on this computer."""
    if IS_WIN:
        try:
            import ctypes

            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
            info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
            ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
            return max(0, (ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000
        except Exception:  # noqa: BLE001
            return 0
    if not IS_MAC:
        try:  # X11 with xprintidle installed; otherwise assume you're here
            out = subprocess.run(["xprintidle"], capture_output=True, text=True, timeout=5).stdout
            return int(out.strip()) / 1000
        except Exception:  # noqa: BLE001
            return 0
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True, timeout=10).stdout
        m = re.search(r'"HIDIdleTime" = (\d+)', out)
        return int(m.group(1)) / 1e9 if m else 0
    except Exception:  # noqa: BLE001 - if unsure, assume you're here
        return 0


def deliver_on_mac(v, title=None, body=None):
    """Mac-method post: open it now if you're here, otherwise hold it until you're back."""
    if v["sent_how"] != "now" and idle_seconds() > AWAY_AFTER_SECONDS:
        v["waiting"] = True
        log(f"Waiting for you (away from the Mac): {v['name']}")
        notify("Waiting for you: " + title_from_name(v["name"]),
               "Snip Poster will open it for posting when you're back at the Mac.")
    elif body:
        open_on_mac(v, title, body)
    else:
        open_on_mac(v)


def release_waiting():
    """When you're back, open waiting posts one at a time."""
    waiting = sorted((v for v in state["videos"].values() if v.get("waiting")), key=lambda v: v["sent_at"])
    if not waiting or time.time() - state.get("last_released", 0) < RELEASE_GAP_SECONDS:
        return
    if idle_seconds() > BACK_WITHIN_SECONDS:
        return
    v = waiting[0]
    v["waiting"] = False
    state["last_released"] = time.time()
    more = len(waiting) - 1
    log(f"You're back; opened for posting: {v['name']}" + (f" ({more} more waiting)" if more else ""))
    open_on_mac(v, "Ready to post: " + title_from_name(v["name"]),
                "Caption copied. Drag the highlighted file into TikTok, paste, and post."
                + (f" {more} more waiting; the next opens in a few minutes." if more else ""))


def open_on_mac(v, title=None, body="Caption copied. Drag the highlighted file into TikTok, paste, and post."):
    """Manual posting: caption on the clipboard, file in Finder, TikTok uploader open."""
    s = state["settings"]
    copy_to_clipboard(v["caption"])
    if s["reveal_in_finder"]:
        reveal_file(v["path"])
    if s["open_tiktok"]:
        open_url(TIKTOK_UPLOAD_URL)
    notify(title or "Time to post: " + title_from_name(v["name"]), body)


def upload_worker(vid, a):
    """Runs off the main lock: network uploads can take a while."""
    with lock:
        path = state["videos"][vid]["path"]
    try:
        publish_id = tiktok.upload_to_inbox(a, path)
    except Exception as e:  # noqa: BLE001 - anything unexpected must not leave the copy stuck "uploading"
        if not isinstance(e, TikTokError):
            e = TikTokError("unexpected", str(e))
        with lock:
            v = state["videos"].get(vid)
            if v and a in (v.get("targets") or {}):
                upload_failed(v, a, e)
            save_state()
        return
    with lock:
        v = state["videos"].get(vid)
        if v and a in (v.get("targets") or {}):
            v["targets"][a].update(publish_id=publish_id, state="processing", checked_at=0, error=None,
                                   at=now().isoformat())
            log(f"Uploaded to {tiktok.name(a)}'s TikTok, processing: {v['name']}")
        save_state()


FULL_RETRY = 1800  # seconds to wait after TikTok says an account's drafts are full
PERMANENT = {"spam_risk_user_banned_from_posting", "scope_not_authorized", "not_connected", "failed"}


def upload_failed(v, a, err):
    t = v["targets"][a]
    t["tries"] = t.get("tries", 0) + 1
    log(f"TikTok upload to {tiktok.name(a)} failed for {v['name']}: {err}")
    name = title_from_name(v["name"])
    full = err.code == "spam_risk_too_many_pending_share"
    others = [k for k in v["targets"] if k != a]
    on_mac = any(x["state"] == "on_mac" for x in v["targets"].values())
    if not others and v["sent_how"] != "now" and not full:  # scheduled: put it back so a later slot tries again
        v.update(status="queued", sent_at=None, sent_how=None, targets={})
        notify(f"Couldn't send {name} to TikTok", err.friendly() + " It's back in the queue.")
    elif a == mac_account() and (v["sent_how"] == "now" or full) and not on_mac:  # finish it by hand on the Mac
        t.update(state="on_mac", error=err.friendly())
        deliver_on_mac(v, "Couldn't send to TikTok drafts", err.friendly() + " Opened the uploader instead.")
    elif full:  # TikTok counts drafts from every device and app, so ours can be off: wait before asking again
        hold(v, a, error=f"TikTok says {tiktok.name(a)} already has {DRAFTS_PER_DAY} drafts waiting"
                         f" (some may be from another Mac or app). Trying again in {FULL_RETRY // 60} minutes.",
             retry_in=FULL_RETRY)
    elif t["tries"] < 3 and err.code not in PERMANENT:  # try again in 10, then 20 minutes
        hold(v, a, error=err.friendly() + " Trying again shortly.", retry_in=600 * t["tries"])
    else:
        t.update(state="failed", error=err.friendly())
        notify(f"Couldn't send {name} to {tiktok.name(a)}", err.friendly())


POSTED_FOLDER = "Posted"
CONFIRM_DAYS = 7  # keep looking for a Mac-uploaded clip on your profile this long
CONFIRM_EVERY = 600  # seconds between checks of your profile


def mp4_duration(path):
    """Length in seconds from an MP4/MOV header (moov > mvhd), or None. Reads only box headers."""
    try:
        with open(path, "rb") as f:
            def boxes(start, end):
                pos = start
                while pos + 8 <= end:
                    f.seek(pos)
                    size, kind = struct.unpack(">I4s", f.read(8))
                    head = 8
                    if size == 1:
                        size, head = struct.unpack(">Q", f.read(8))[0], 16
                    elif size == 0:
                        size = end - pos
                    if size < head:
                        return
                    yield kind, pos + head, pos + size
                    pos += size
            for kind, body, end in boxes(0, os.path.getsize(path)):
                if kind == b"moov":
                    for kind2, body2, _ in boxes(body, end):
                        if kind2 == b"mvhd":
                            f.seek(body2)
                            version = f.read(4)[0]
                            if version == 1:
                                f.seek(body2 + 20)
                                scale, length = struct.unpack(">IQ", f.read(12))
                            else:
                                f.seek(body2 + 12)
                                scale, length = struct.unpack(">II", f.read(8))
                            return length / scale if scale else None
    except (OSError, struct.error, IndexError):
        pass
    return None


def awaiting_confirmation(v, t):
    """A copy handed to you for the Mac uploader, and not yet seen on the profile."""
    return v["status"] == "sent" and t["state"] == "on_mac" and not v.get("waiting")


def mark_posted(v, key, how, post_id=None, url=None):
    """Record one account's copy as posted (confirmed by TikTok, by matching the profile, or by you).
    Once every account's copy is posted, file the clip away."""
    t = v["targets"][key]
    t.update(state="posted", confirmed_by=how, post_id=str(post_id) if post_id else t.get("post_id"),
             post_url=url or t.get("post_url"), posted_at=t.get("posted_at") or now().isoformat(), error=None)
    source = {"tiktok": "TikTok confirmed", "profile": "found on the TikTok profile", "you": "marked by you"}[how]
    where = f" to {acct_name(key)}" if len(v["targets"]) > 1 or len(tiktok.account_ids()) > 1 else ""
    log(f"Posted on TikTok{where} ({source}): {v['name']}")
    if all_posted(v):
        v["posted_at"] = v.get("posted_at") or now().isoformat()
        if state["settings"]["move_posted"]:
            move_to_posted(v)


def move_to_posted(v):
    """Move a posted clip into a "Posted" folder beside it. The folder scan doesn't look inside it."""
    src = v["path"]
    if v.get("moved") or not os.path.exists(src):
        return
    dest_dir = os.path.join(os.path.dirname(src), POSTED_FOLDER)
    base, ext = os.path.splitext(os.path.basename(src))
    dest = os.path.join(dest_dir, base + ext)
    n = 2
    while os.path.exists(dest):  # never overwrite: add " (2)", " (3)"...
        dest = os.path.join(dest_dir, f"{base} ({n}){ext}")
        n += 1
    try:
        os.makedirs(dest_dir, exist_ok=True)
        shutil.move(src, dest)
    except OSError as e:
        log(f"Couldn't move {v['name']} to {POSTED_FOLDER}: {e}")
        return
    v.update(path=dest, moved=True)
    log(f"Moved to {os.path.basename(os.path.dirname(dest_dir))}/{POSTED_FOLDER}: {v['name']}")


def file_posted_clips():
    """Move clips that were confirmed posted before moving existed (or while it was off)."""
    if state["settings"]["move_posted"]:
        for v in state["videos"].values():
            if all_posted(v) and not v.get("moved"):
                move_to_posted(v)


def song_words(name):
    return [w for w in re.findall(r"[a-z0-9]+", title_from_name(name).lower()) if len(w) >= 3]


def clip_duration(v):
    if not v.get("duration"):
        v["duration"] = mp4_duration(v["path"])
    return v["duration"]


def clip_fits(p, v):
    """Could post p ({"t", "dur", "title"}) be clip v? It appeared after the clip was handed over (within
    CONFIRM_DAYS) and has the same length within 1.5 s. Songs have different lengths, so the length
    identifies the song whatever the caption says. Only if a length is unknown does the caption decide."""
    sent = dt.datetime.fromisoformat(v["sent_at"]).timestamp()
    if not sent - 120 <= p["t"] <= sent + CONFIRM_DAYS * 86400:
        return False
    if v.get("duration") and p.get("dur"):
        return abs(p["dur"] - v["duration"]) <= 1.5
    return mentions_song(p, v)


def mentions_song(p, v):
    caption = re.sub(r"[^a-z0-9]+", "", (p.get("title") or "").lower())
    words = song_words(v["name"])
    return bool(words) and any(w in caption for w in words)


def best_clip(p, candidates):
    """The (clip, account) a post most likely came from, or None. Among clips that fit, one whose song the
    caption mentions wins, then the closest length, then the one handed over most recently before the post
    (you post right after a hand-off, and clips of one song are usually the same length)."""
    fits = [c for c in candidates if clip_fits(p, c[0])]
    if not fits:
        return None
    def closeness(v):  # clips of one song share a length, so this only separates different songs
        return -round(abs(p["dur"] - v["duration"]), 1) if p.get("dur") and v.get("duration") else -9
    return max(fits, key=lambda c: (mentions_song(p, c[0]), closeness(c[0]), c[0]["sent_at"]))


def link_past_posts():
    """Link posts in your stats that aren't tied to a clip yet (posted by hand and marked posted by you,
    or matched before captions stopped mattering) to the clip they came from, by length and timing."""
    stats = state.get("stats") or {}
    claimed = {t["post_id"] for v in state["videos"].values()
               for t in (v.get("targets") or {}).values() if t.get("post_id")}
    linked = 0
    for a, posts in stats.items():
        keys = {a, MAC} if a == mac_account() else {a}
        open_copies = [(v, k) for v in state["videos"].values() if v["status"] == "sent" and v.get("sent_at")
                       for k, t in (v.get("targets") or {}).items()
                       if k in keys and t["state"] == "posted" and not t.get("post_id")]
        for v, _ in open_copies:
            clip_duration(v)
        for p in sorted(posts, key=lambda p: p["t"]):  # oldest post first, like confirming
            if p.get("clip") or p["id"] in claimed:
                continue
            match = best_clip(p, open_copies)
            if match:
                v, k = match
                v["targets"][k].update(post_id=p["id"], post_url=v["targets"][k].get("post_url") or p.get("url"))
                p["clip"] = v["name"]
                claimed.add(p["id"])
                open_copies.remove(match)
                linked += 1
    if linked:
        _tag_cache[0] = None  # scores depend on links
        log(f"Linked {linked} earlier post{'s' if linked > 1 else ''} to {'their clips' if linked > 1 else 'its clip'} by length and timing")
    return linked


def confirm_mac_posts():
    """Match copies handed to you for the Mac uploader to new posts on that account's TikTok profile,
    by length and timing (see clip_fits / best_clip); the caption doesn't need to mention the song.
    Each post confirms at most one clip."""
    accts = [a for a in tiktok.account_ids() if tiktok.can_list(a)]
    if not accts or time.time() - state.get("last_profile_check", 0) < CONFIRM_EVERY:
        return
    oldest = (now() - dt.timedelta(days=CONFIRM_DAYS)).isoformat()
    with lock:
        pending = sorted(((v, k) for v in state["videos"].values() for k, t in (v.get("targets") or {}).items()
                          if awaiting_confirmation(v, t) and (v.get("sent_at") or "") > oldest),
                         key=lambda x: x[0]["sent_at"])
        if not pending:
            return
        state["last_profile_check"] = time.time()
        claimed = {t["post_id"] for v in state["videos"].values()
                   for t in (v.get("targets") or {}).values() if t.get("post_id")}
        jobs = {v["id"]: (v["path"], v.get("duration")) for v, _ in pending}
    durations = {vid: d if d else mp4_duration(path) for vid, (path, d) in jobs.items()}  # disk reads outside the lock
    for a in accts:
        mine = [(v, k) for v, k in pending if k in (a, MAC)]
        if not mine:
            continue
        since = dt.datetime.fromisoformat(mine[0][0]["sent_at"]).timestamp() - 120
        try:
            posts = sorted(tiktok.list_posts(a, since), key=lambda p: p.get("create_time", 0))
        except TikTokError as e:
            print("profile check failed:", e, flush=True)
            continue
        with lock:
            open_clips = []
            for v, k in mine:
                t = (v.get("targets") or {}).get(k)
                if v["id"] in state["videos"] and t and awaiting_confirmation(v, t):
                    v["duration"] = durations.get(v["id"])
                    open_clips.append((v, k))
            # oldest post first; each goes to the clip handed to you most recently before it was posted,
            # since you post right after a hand-off (clips of one song are often the same length)
            for p in posts:
                pid = str(p.get("id"))
                if pid in claimed:
                    continue
                match = best_clip({"t": p.get("create_time", 0), "dur": p.get("duration"), "title": p.get("title")}, open_clips)
                if match:
                    v, k = match
                    claimed.add(pid)
                    open_clips.remove(match)
                    mark_posted(v, k, "profile", post_id=pid, url=p.get("share_url"))
            save_state()


def check_upload_statuses():
    """Follow each account's upload until it reaches the TikTok inbox and, when TikTok reports it, gets posted."""
    cutoff = (now() - dt.timedelta(hours=72)).isoformat()
    with lock:
        release_held()
        due = [(v["id"], a, t["publish_id"]) for v in state["videos"].values()
               for a, t in (v.get("targets") or {}).items()
               if t.get("publish_id") and t["state"] in ("processing", "in_drafts") and t.get("at", "") > cutoff
               and time.time() - t.get("checked_at", 0) > (10 if t["state"] == "processing" else 600)]
    for vid, a, publish_id in due:
        try:
            data = tiktok.status(a, publish_id)
        except TikTokError as e:
            print("status check failed:", e, flush=True)
            with lock:
                t = (state["videos"].get(vid, {}).get("targets") or {}).get(a)
                if t:
                    t["checked_at"] = time.time()
            continue
        with lock:
            v = state["videos"].get(vid)
            t = (v.get("targets") or {}).get(a) if v else None
            if not t or t.get("publish_id") != publish_id:
                continue
            t["checked_at"] = time.time()
            st = data.get("status")
            many = len(tiktok.account_ids()) > 1
            if st == "SEND_TO_USER_INBOX" and t["state"] != "in_drafts":
                t["state"] = "in_drafts"
                copy_to_clipboard(v["caption"])  # with Universal Clipboard this pastes on your iPhone too
                where = f"{tiktok.name(a)}'s TikTok drafts" if many else "your TikTok drafts"
                log(f"In {where}: {v['name']}")
                notify(f"In {where}: " + title_from_name(v["name"]),
                       "Open TikTok on your phone" + (f" as {tiktok.name(a)}" if many else "")
                       + ", tap the inbox notification, paste the caption and post.")
                if state["settings"].get("phone_notify"):
                    look = name_parts(v["name"])[1]
                    phone_push(f"Ready to post on {tiktok.name(a)}: {title_from_name(v['name'])}" + (f" ({look})" if look else ""),
                               v["caption"], delay=PHONE_DELAY)
            elif st == "PUBLISH_COMPLETE":
                ids = data.get("publicaly_available_post_id") or []  # (sic) TikTok's spelling
                mark_posted(v, a, "tiktok", post_id=ids[0] if ids else None)
            elif st == "FAILED":
                upload_failed(v, a, TikTokError("failed", data.get("fail_reason") or "TikTok couldn't process the video."))
            save_state()


def other_sends():
    """Recent uploads made by your other Macs (they post to the same accounts): [{acct, song, at, state, name}]."""
    mine = {v["name"] for v in state["videos"].values()}
    return [d for d in parts.read_shared(state["settings"]).get("sends") or [] if d.get("name") not in mine]


def drafts_pending(a):
    """Uploads TikTok is still holding for this account from the last 24 hours (from every Mac)."""
    cutoff = (now() - dt.timedelta(hours=24)).isoformat()
    here = sum(1 for v in state["videos"].values() for k, t in (v.get("targets") or {}).items()
               if k == a and t["state"] in ("uploading", "processing", "in_drafts") and t.get("at", "") > cutoff)
    return here + sum(1 for d in other_sends() if d["acct"] == a and d.get("state") in ("uploading", "processing", "in_drafts")
                      and d["at"] > cutoff)



pick_notes = {}  # video id -> why the queue picked it over an older clip (for the activity log)
SPREAD_LOOKBACK = 3  # how many of an account's latest posts count as "recent" for song spacing


def song_key(v):
    return re.sub(r"[^a-z0-9]+", "", title_from_name(v["name"]).lower())


def destinations(v):
    """Accounts a queued clip would go to if it were sent now."""
    accts = [a for a in folder_accounts(v["folder"]) if tiktok.connected(a)] if uses_drafts() else []
    return accts or [mac_account()]


def recent_songs(acct):
    """Songs of this account's latest posts, newest first (Mac hand-offs count for the Mac account)."""
    keys = {acct, MAC} if acct == mac_account() else {acct}
    sent = [(v["sent_at"] or "", song_key(v)) for v in state["videos"].values()
            if v["status"] == "sent" and keys & set(v.get("targets") or {})]
    sent += [(d["at"], d.get("song") or "") for d in other_sends() if d["acct"] == acct]  # your other Mac's sends too
    return [song for _, song in sorted(sent, reverse=True)[:SPREAD_LOOKBACK]]


def song_repeat(v, recent):
    """0 = song not among its accounts' recent posts; higher = posted more recently (3 = it was the last post)."""
    song, worst = song_key(v), 0
    for a in destinations(v):
        songs = recent.setdefault(a, recent_songs(a))
        if song in songs:
            worst = max(worst, SPREAD_LOOKBACK - songs.index(song))
    return worst


def songs_today_by_account():
    """{account: song keys it got today}, from this Mac's sends and the accounts' TikTok posts."""
    today, out = today_str(), {}
    for v in state["videos"].values():
        for a, t in (v.get("targets") or {}).items():
            if (t.get("at") or "")[:10] == today:
                out.setdefault(mac_account() if a == MAC else a, set()).add(song_key(v))
    for d in other_sends():
        if d["at"][:10] == today and d.get("song"):
            out.setdefault(d["acct"], set()).add(d["song"])
    start = dt.datetime.combine(now().date(), dt.time()).timestamp()
    for a, posts in (state.get("stats") or {}).items():
        for p in posts:
            if p.get("t", 0) >= start:
                name = song_for_caption(p.get("title", ""))
                if name:
                    out.setdefault(a, set()).add(re.sub(r"[^a-z0-9]+", "", name.lower()))
    return out


def shared_today(v, today):
    """How many other accounts already got this clip's song today."""
    mine, song = set(destinations(v)), song_key(v)
    return sum(1 for a, songs in today.items() if a not in mine and song in songs)


def account_load():
    """{account: (clips sent to it today, when it last got one)}, so the quieter account goes next."""
    today, load = today_str(), {}
    for v in state["videos"].values():
        for a, t in (v.get("targets") or {}).items():
            a = mac_account() if a == MAC else a
            at = t.get("at") or ""
            n, last = load.get(a, (0, ""))
            load[a] = (n + (at[:10] == today), max(last, at))
    for d in other_sends():  # what your other Mac sent counts too, so the accounts stay even across both Macs
        n, last = load.get(d["acct"], (0, ""))
        load[d["acct"]] = (n + (d["at"][:10] == today), max(last, d["at"]))
    return load


def already_posted_where(v):
    """Where a clip with this file name already went (a copy in another folder, or sent from your other Mac):
    an account name, or None. TikTok treats the same video twice as unoriginal and barely shows the second one."""
    name = v["name"]
    for x in state["videos"].values():
        if x is v or x["name"] != name:
            continue
        for k, t in (x.get("targets") or {}).items():
            if t.get("state") not in ("failed", "held"):
                return acct_name(mac_account() if k == MAC else k)
    shared_posts = {pid for pid, clip in parts.read_shared(state["settings"])["posts"].items() if clip == name}
    for a, posts in (state.get("stats") or {}).items():
        for p in posts:
            if p.get("clip") == name or str(p.get("id")) in shared_posts:
                return acct_name(a)
    return "another account" if shared_posts else None


def skip_reposts(queued):
    """Take clips that were already posted somewhere out of the queue (unless you queued them again yourself)."""
    keep = []
    for v in queued:
        where = None if v.get("allow_repost") else already_posted_where(v)
        if where:
            v.update(status="skipped", repost_of=where)
            log(f"Skipped {title_from_name(v['name'])}: the same video is already on {where}")
        else:
            keep.append(v)
    return keep


def next_queued():
    queued = [v for v in state["videos"].values() if v["status"] == "queued" and folder_enabled(v["folder"])]
    queued = skip_reposts(queued)
    if not queued:
        return None
    # skip clips whose accounts all have their drafts full, so they don't pile up past TikTok's spam limit
    room = [v for v in queued if any(a == mac_account() or not tiktok.connected(a) or drafts_pending(a) < DRAFTS_PER_DAY
                                     for a in destinations(v))]
    queued = room or queued
    if state["settings"].get("balance_accounts") and len({a for v in queued for a in destinations(v)}) > 1:
        load = account_load()
        busy = {v["id"]: max(load.get(a, (0, "")) for a in destinations(v)) for v in queued}
        quiet = min(busy.values())
        queued = [v for v in queued if busy[v["id"]] == quiet]
    # prefer songs no other account got today, so the accounts don't all post the same song
    today = songs_today_by_account()
    shared = {v["id"]: shared_today(v, today) for v in queued}
    fewest = min(shared.values())
    queued = [v for v in queued if shared[v["id"]] == fewest]
    oldest = min(queued, key=lambda v: v["created"])
    if state["settings"].get("spread_songs"):
        # keep the clips whose song is least recent on their accounts, so one song doesn't post back to back
        recent = {}
        repeat = {v["id"]: song_repeat(v, recent) for v in queued}
        least = min(repeat.values())
        queued = [v for v in queued if repeat[v["id"]] == least]
    pick = min(queued, key=lambda v: v["created"])  # oldest first, so nothing starves
    if state["settings"].get("favor_styles"):
        scores = {x["key"]: x["score"] for x in insights()["styles"]}
        if scores:  # weighted pick: better styles come up more often, nothing is shut out
            pick = random.choices(queued, weights=[scores.get(name_parts(v["name"])[1].lower(), 1.0) for v in queued])[0]
    if pick is not oldest and song_key(pick) != song_key(oldest) and state["settings"].get("spread_songs"):
        pick_notes[pick["id"]] = f"{title_from_name(oldest['name'])} was posted recently, so a different song goes first"
    return pick


def newest_unsent(folder=None):
    cands = [v for v in state["videos"].values()
             if v["status"] in ("queued", "ignored", "skipped")
             and (v["folder"] == folder if folder else folder_enabled(v["folder"]))]
    return max(cands, key=lambda v: v["created"]) if cands else None


def tick():
    with lock:
        folders = [f["path"] for f in state["settings"]["folders"]]
    listings = {f: list_videos(f) for f in folders}  # slow disk reads, outside the lock
    with lock:
        scan_folders(listings)
        if state["plan"]["date"] != today_str():
            make_plan()
            log(f"New day: {len(state['plan']['slots'])} random slots planned")
        current = now().isoformat()
        due = [x for x in state["plan"]["slots"] if x <= current]
        if due:
            state["plan"]["slots"] = [x for x in state["plan"]["slots"] if x > current]
            end = dt.datetime.combine(now().date(), parse_hm(state["settings"]["window_end"]))
            v = next_queued()
            if state["settings"]["paused"]:
                pass
            elif now() > end:
                log("Slot missed (Mac was asleep past the posting window)")
            elif v and allowance_left() > 0:
                hand_off(v, "scheduled")
            if len(due) > 1 and now() < end:  # woke from sleep: spread the missed slots over what's left
                make_plan()
                log(f"Missed {len(due) - 1} slot(s) while asleep; replanned the rest of today")
        if not state["settings"]["paused"]:
            release_waiting()
        file_posted_clips()
        save_state()


def scheduler_loop():
    while True:
        try:
            tick()
        except Exception as e:  # noqa: BLE001 - keep the scheduler alive
            print("tick error:", repr(e), flush=True)
        time.sleep(TICK_SECONDS)


PHONE_SYNC_EVERY = 60  # seconds between checks that every Mac uses the same phone topic


def sync_phone_topic():
    with lock:
        s = state["settings"]
        before = (s["ntfy_topic"], s["ntfy_server"], s.get("ntfy_set_at"))
        adopted = parts.sync_phone(s)
        if adopted:
            log(f"Phone topic now matches your other Mac: {adopted}")
        if before != (s["ntfy_topic"], s["ntfy_server"], s.get("ntfy_set_at")):
            save_state()


def status_loop():
    last_phone_sync = 0
    while True:
        time.sleep(10)
        try:
            if time.time() - last_phone_sync >= PHONE_SYNC_EVERY:
                last_phone_sync = time.time()
                sync_phone_topic()
                with lock:  # tell your other Macs what this one just sent (accounts and songs), every minute
                    payload, settings = shared_payload(), state["settings"]
                _shared_last[0] = parts.write_shared(settings, payload, _shared_last[0])
            check_upload_statuses()
            confirm_mac_posts()
            refresh_stats()
        except Exception as e:  # noqa: BLE001 - keep the poller alive
            print("status check error:", repr(e), flush=True)


# ---------- stats ----------

STATS_EVERY = 6 * 3600   # refresh view counts this often
STATS_DAYS = 30          # look at posts from this far back
MATURE_HOURS = 48        # views keep climbing for a couple of days; younger posts don't count toward patterns
MIN_FOR_PATTERNS = 10    # mature posts needed before smart times kick in
SHRINK = 3               # pulls scores with few posts toward "typical" (1.0)


def refresh_stats(force=False):
    """Read each account's recent posts with their view/like/comment/share counts."""
    accts = [a for a in tiktok.account_ids() if tiktok.can_list(a)]
    if not accts or (not force and time.time() - state.get("stats_at", 0) < STATS_EVERY):
        return
    with lock:
        state["stats_at"] = time.time()
    since = time.time() - STATS_DAYS * 86400
    got = {}
    for a in accts:  # network: outside the lock
        try:
            got[a] = tiktok.list_posts(a, since)
        except TikTokError as e:
            print("stats refresh failed:", e, flush=True)
    with lock:
        clips = {t["post_id"]: v["name"] for v in state["videos"].values()
                 for t in (v.get("targets") or {}).values() if t.get("post_id")}
        stats = state.setdefault("stats", {})
        for a, posts in got.items():
            stats[a] = [{"id": str(p.get("id")), "t": p.get("create_time", 0), "title": (p.get("title") or "")[:150],
                         "url": p.get("share_url"), "dur": p.get("duration"), "views": p.get("view_count") or 0, "likes": p.get("like_count") or 0,
                         "comments": p.get("comment_count") or 0, "shares": p.get("share_count") or 0,
                         "clip": clips.get(str(p.get("id")))} for p in posts]
        if got:
            log(f"Updated TikTok stats ({sum(len(p) for p in got.values())} posts)")
            link_past_posts()
        save_state()


def all_songs():
    """Every song known here or on your other Macs: {song key: {"name", "length", "loops", "lines"}}."""
    return {**parts.read_shared(state["settings"])["songs"], **parts.songs_here(title_from_name)}


def clip_part(name, shared=None, recorded=None):
    """Where in its song a clip sits: {"start", "end", "how"}, or None if nobody knows yet."""
    for found in ((recorded if recorded is not None else parts.recorded_parts()).get(name),
                  (state.get("parts") or {}).get(name),
                  (shared if shared is not None else parts.read_shared(state["settings"]))["clips"].get(name)):
        if found and found.get("start") is not None and found.get("end"):
            return found
    return None


def caption_song(title, songs):
    """The song a caption names or quotes, for a post no clip is known for (key, or None)."""
    text = parts.key(title.split("#")[0])
    if len(text) < 6:
        return None
    for k in sorted(songs, key=len, reverse=True):  # "... Special Delivery - Jazz Calls Home"
        if len(k) >= 5 and k in text:
            return k
    for k, song in songs.items():  # a lyric line from it
        for _, line in song.get("lines") or []:
            l = parts.key(line)
            if len(l) >= 8 and (l in text or (len(text) >= 8 and text in l)):
                return k
    return None


def post_info(p, ctx):
    """Song, style and song part of a post. The clip it came from decides (this Mac's or another Mac's);
    the caption is only a last resort, and is never taken for a song name itself."""
    songs, shared = ctx["songs"], ctx["shared"]
    clip = p.get("clip") or shared["posts"].get(str(p["id"]))
    if clip:
        song, style = name_parts(clip)
        k = parts.key((shared["clips"].get(clip) or {}).get("song") or song)
        return {"clip": clip, "key": k, "song": (songs.get(k) or {}).get("name", song), "style": style.lower(),
                "part": clip_part(clip, shared, ctx["recorded"])}
    k = caption_song(p.get("title") or "", songs)
    return {"clip": None, "key": k, "song": (songs.get(k) or {}).get("name") if k else None, "style": "", "part": None}


def insights(acct=None, all_tags=False):
    """What's working, for one account or all: best hours, styles and songs (each scored against
    that account's typical post, so a bigger account doesn't drown out a smaller one), and top posts."""
    stats = state.get("stats") or {}
    accts = [acct] if acct else list(stats)
    cutoff = time.time() - MATURE_HOURS * 3600
    posts, rated, rated_accts = [], [], []
    for a in accts:
        mine = stats.get(a) or []
        posts += [{**p, "acct": a} for p in mine]
        mature = [p for p in mine if p["t"] < cutoff]
        if mature:
            typical = max(1, sorted(p["views"] for p in mature)[len(mature) // 2])
            rated += [(p, p["views"] / typical) for p in mature]
            rated_accts += [a] * len(mature)

    ctx = {"songs": all_songs(), "shared": parts.read_shared(state["settings"]), "recorded": parts.recorded_parts()}
    info = {}

    def about(p):
        k = (p.get("acct"), p["id"])
        if k not in info:
            info[k] = post_info(p, ctx)
        return info[k]

    rated = [({**p, "acct": a}, r) for (p, r), a in zip(rated, rated_accts)]

    def group(key):
        groups = {}
        for p, r in rated:
            k = key(p)
            for one in (k if isinstance(k, list) else [k]):
                if one:
                    groups.setdefault(one, []).append((p, r))
        out = []
        for k, items in groups.items():
            views = sorted(p["views"] for p, _ in items)
            out.append({"key": k, "n": len(items), "median_views": views[len(views) // 2],
                        "score": round((sum(r for _, r in items) + SHRINK) / (len(items) + SHRINK), 2)})
        return sorted(out, key=lambda x: -x["score"])

    hours = {x["key"]: x for x in group(lambda p: dt.datetime.fromtimestamp(p["t"]).hour + 1)}  # +1: hour 0 is falsy
    views = sorted(p["views"] for p in posts)
    songs = group(lambda p: about(p)["song"])
    song_score = {x["key"]: x["score"] for x in songs}
    rows = []
    for p, r in rated:  # each post against its own song's average, so a strong song doesn't flatter its parts
        x = about(p)
        if x["part"] and x["key"]:
            rows.append({"song": x["key"], "start": x["part"]["start"], "end": x["part"]["end"], "views": p["views"],
                         "ratio": r / (song_score.get(x["song"]) or 1)})
    known = [about(p) for p in posts]
    return {
        "posts": len(posts), "mature": len(rated), "enough": len(rated) >= MIN_FOR_PATTERNS,
        "views": sum(views), "likes": sum(p["likes"] for p in posts), "comments": sum(p["comments"] for p in posts),
        "shares": sum(p["shares"] for p in posts), "median_views": views[len(views) // 2] if views else 0,
        "hours": [{"hour": h, **({k: v for k, v in hours[h + 1].items() if k != "key"} if h + 1 in hours
                                 else {"n": 0, "median_views": 0, "score": None})} for h in range(24)],
        "styles": group(lambda p: about(p)["style"])[:8],
        "hashtags": group(lambda p: [t.lower() for t in parse_tags(" ".join(re.findall(r"#\S+", p["title"])))])[:None if all_tags else 15],
        "songs": songs[:8],
        "song_known": sum(1 for x in known if x["song"]), "part_known": sum(1 for x in known if x["part"]),
        "parts": parts.song_parts(rows, ctx["songs"], SHRINK),
        "top": [{"acct": tiktok.name(p["acct"]), "title": p["title"], "url": p["url"], "views": p["views"],
                 "likes": p["likes"], "t": p["t"], "song": about(p)["song"],
                 "part": parts.label(about(p)["part"]["start"], about(p)["part"]["end"], ctx["songs"].get(about(p)["key"]) or {})
                 if about(p)["part"] else None} for p in sorted(posts, key=lambda p: -p["views"])[:5]],
        "updated": state.get("stats_at", 0),
    }


def hour_weights():
    """Per-hour weights for picking slot times, or None (evenly random) until there's enough data."""
    if not state["settings"].get("smart_times"):
        return None
    ins = insights()
    if not ins["enough"]:
        return None
    # never below half or above double a typical hour: it leans, it doesn't lock in
    return {h["hour"]: min(2.0, max(0.5, h["score"] if h["score"] is not None else 1.0)) for h in ins["hours"]}


# ---------- song parts and sharing with your other Macs ----------

PARTS_EVERY = 10 * 60
LISTEN_BATCH = 20
_shared_last = [None]
SENDS_SHARED_DAYS = 3  # how far back this Mac's uploads are shared with your other Macs


def shared_payload():
    """What this Mac tells your other Macs: its clips (song, part, length), which posts they became, its songs."""
    clips, posts = {}, {}
    recorded = parts.recorded_parts()
    for v in state["videos"].values():
        if v["status"] != "sent":
            continue
        song, _ = name_parts(v["name"])
        part = recorded.get(v["name"]) or (state.get("parts") or {}).get(v["name"]) or {}
        clips[v["name"]] = {"song": (parts.songs_here(title_from_name).get(parts.key(song)) or {}).get("name", song),
                            "dur": v.get("duration"), "start": part.get("start"), "end": part.get("end"), "how": part.get("how")}
        for t in (v.get("targets") or {}).values():
            if t.get("post_id"):
                posts[str(t["post_id"])] = v["name"]
    for a_posts in (state.get("stats") or {}).values():
        for p in a_posts:
            if p.get("clip") and p["clip"] in clips:
                posts[str(p["id"])] = p["clip"]
    songs = {k: {x: s[x] for x in ("name", "length", "loops", "lines")} for k, s in parts.songs_here(title_from_name).items()}
    since = (now() - dt.timedelta(days=SENDS_SHARED_DAYS)).isoformat()
    sends = [{"acct": mac_account() if a == MAC else a, "song": song_key(v), "at": t["at"], "state": t.get("state"), "name": v["name"]}
             for v in state["videos"].values() for a, t in (v.get("targets") or {}).items()
             if (t.get("at") or "") > since and t.get("state") not in ("failed", "held")]
    return {"clips": clips, "posts": posts, "songs": songs, "sends": sorted(sends, key=lambda d: d["at"])}


def listen_for_parts():
    """Find the song part of sent clips nobody has recorded, by their sound (a few at a time)."""
    with lock:
        recorded, mine = parts.recorded_parts(), state.setdefault("parts", {})
        songs = parts.songs_here(title_from_name)
        todo = []
        for v in sorted(state["videos"].values(), key=lambda v: v.get("sent_at") or "", reverse=True):
            song = songs.get(song_key(v))
            if (v["status"] == "sent" and v["name"] not in recorded and v["name"] not in mine
                    and song and song["path"] and os.path.exists(v["path"])):
                todo.append({"name": v["name"], "path": v["path"], "song": song["path"]})
        todo = todo[:LISTEN_BATCH]
    if not todo:
        return
    found = parts.listen(todo, os.path.join(DATA_DIR, "listening"))
    with lock:
        keep = {n: r for n, r in found.items()  # a missing app or a crash is worth another try later
                if r.get("start") is not None or r.get("miss") in ("no clear match",)}
        state["parts"].update(keep)
        got = sum(1 for r in keep.values() if r.get("start") is not None)
        if got:
            log(f"Found the song part of {got} clip{'s' if got > 1 else ''} by listening")
        save_state()


def parts_loop():
    time.sleep(20)
    while True:
        try:
            listen_for_parts()
            with lock:
                payload, settings = shared_payload(), state["settings"]
            _shared_last[0] = parts.write_shared(settings, payload, _shared_last[0])
        except Exception as e:  # noqa: BLE001 - keep the loop alive; the next round tries again
            print("song parts:", e, flush=True)
        time.sleep(PARTS_EVERY)


# ---------- API ----------

def public_state():
    s = state["settings"]
    videos = sorted(state["videos"].values(), key=lambda v: v["created"], reverse=True)
    out = []
    for v in videos:
        targets = [{"id": k, "name": acct_name(k), **t} for k, t in (v.get("targets") or {}).items()]
        out.append({**v, "title": title_from_name(v["name"]), "enabled": folder_enabled(v["folder"]),
                    "folder_name": os.path.basename(v["folder"]),
                    "caption": v.get("caption") or caption_for(v),
                    "exists": os.path.exists(v["path"]), "targets": targets})
    folders = []
    for f in s["folders"]:
        mine = [v for v in videos if v["folder"] == f["path"]]
        folders.append({**f, "name": os.path.basename(f["path"]) or f["path"], "accounts": folder_accounts(f["path"]),
                        "exists": os.path.isdir(f["path"]),
                        "queued": sum(1 for v in mine if v["status"] == "queued"),
                        "unsent": sum(1 for v in mine if v["status"] != "sent"),
                        "total": len(mine)})
    upcoming = [x for x in state["plan"]["slots"] if x > now().isoformat()]
    tt = tiktok.public()
    for a in tt["accounts"]:
        a["drafts_pending"] = drafts_pending(a["id"])
    tt["mac_account"] = mac_account()
    return {
        "settings": s, "hard_cap": HARD_DAILY_CAP, "folders": folders,
        "tiktok": tt, "uses_drafts": uses_drafts(), "drafts_per_day": DRAFTS_PER_DAY,
        "waiting": sum(1 for v in state["videos"].values() if v.get("waiting")),
        "folder_ok": any(f["enabled"] and f["exists"] for f in folders),
        "sent_today": sent_today(), "allowance_left": allowance_left(),
        "upcoming": upcoming, "queued": sum(1 for v in out if v["status"] == "queued" and v["enabled"]),
        "videos": out, "log": list(reversed(state["log"][-30:])), "now": now().isoformat(),
        "smart_plan": state["plan"].get("smart", False),
        "lyrics": sorted(({"name": e["name"], "lines": len(e["lines"])} for e in song_lyrics().values()), key=lambda x: x["name"]),
        "share": {"folder": parts.share_dir(s) or "", "macs": parts.read_shared(s)["macs"]},
        "insights": {"all": insights(), **{a: insights(a) for a in tiktok.account_ids() if (state.get("stats") or {}).get(a)}},
    }


def update_settings(body):
    s = state["settings"]
    old = dict(s)
    if "tags_per_post" in body:
        s["tags_per_post"] = max(1, min(10, int(body["tags_per_post"])))
    if "max_per_day" in body:
        s["max_per_day"] = max(1, min(HARD_DAILY_CAP, int(body["max_per_day"])))
    for k in ("window_start", "window_end"):
        if k in body:
            parse_hm(body[k])  # validates
            s[k] = body[k]
    if parse_hm(s["window_end"]) <= parse_hm(s["window_start"]):
        s.update(window_start=old["window_start"], window_end=old["window_end"])
        raise ValueError("The posting window must end after it starts.")
    if "min_gap_minutes" in body:
        s["min_gap_minutes"] = max(5, min(240, int(body["min_gap_minutes"])))
    if "post_method" in body:
        if body["post_method"] not in ("drafts", "handoff"):
            raise ValueError("Unknown posting method")
        s["post_method"] = body["post_method"]
    if "mac_account" in body:
        if body["mac_account"] not in tiktok.account_ids():
            raise ValueError("That TikTok account isn't linked.")
        s["mac_account"] = body["mac_account"]
    for k in ("caption_template", "hashtags", "title_drop", "artist"):
        if k in body:
            s[k] = str(body[k])
    if "ntfy_server" in body:
        server = str(body["ntfy_server"]).strip().rstrip("/") or DEFAULT_SETTINGS["ntfy_server"]
        if not re.match(r"https?://[^\s/]+", server):
            raise ValueError("The phone server must be a web address like https://ntfy.sh")
        if server != s["ntfy_server"]:
            s["ntfy_server"], s["ntfy_set_at"] = server, int(time.time())
    if body.get("phone_notify") and not s.get("ntfy_topic"):
        s["ntfy_topic"], s["ntfy_set_at"] = "snip-" + secrets.token_hex(8), int(time.time())
    for k in ("include_existing", "open_tiktok", "reveal_in_finder", "notify", "paused", "move_posted",
              "smart_times", "favor_styles", "phone_notify", "spread_songs", "favor_hashtags",
              "balance_accounts", "share_between_macs"):
        if k in body:
            s[k] = bool(body[k])
    if any(s[k] != old[k] for k in ("max_per_day", "window_start", "window_end", "min_gap_minutes", "smart_times")):
        make_plan()
        log(f"Settings changed; replanned today ({len(state['plan']['slots'])} slots)")


def add_folder(path):
    path = norm_folder(path)
    if not os.path.isdir(path):
        raise ValueError(f"Folder not found: {path}")
    if find_folder(path):
        raise ValueError(f"Already watching {os.path.basename(path)}")
    first = [mac_account()] if tiktok.account_ids() else []
    state["settings"]["folders"].append({"path": path, "enabled": True, "hashtags": "", "accounts": first})
    scan_folder(path)
    return f"Now watching {os.path.basename(path)}"


def update_folder(body):
    f = find_folder(body.get("path", ""))
    if not f:
        raise ValueError("Folder not in the list")
    if "enabled" in body:
        f["enabled"] = bool(body["enabled"])
        log(f"{'Turned on' if f['enabled'] else 'Turned off'} {os.path.basename(f['path'])}")
    if "hashtags" in body:
        f["hashtags"] = str(body["hashtags"]).strip()
    if "accounts" in body:
        ids = tiktok.account_ids()
        f["accounts"] = [a for a in ids if a in (body["accounts"] or [])]
        names = ", ".join(tiktok.name(a) for a in f["accounts"]) or "no account (posted from this Mac)"
        log(f"{os.path.basename(f['path'])} now sends to {names}")
    return "Folder updated"


def remove_folder(path):
    f = find_folder(path)
    if not f:
        raise ValueError("Folder not in the list")
    state["settings"]["folders"].remove(f)
    for vid in [k for k, v in state["videos"].items() if v["folder"] == f["path"] and v["status"] != "sent"]:
        del state["videos"][vid]
    if f["path"] in state["initialized_folders"]:  # re-adding later starts fresh (existing files left out)
        state["initialized_folders"].remove(f["path"])
    log(f"Stopped watching {f['path']}")
    return f"Removed {os.path.basename(f['path'])}"


def pick_folder():
    if not IS_MAC:
        try:
            import tkinter
            from tkinter import filedialog
            root = tkinter.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            d = filedialog.askdirectory(parent=root, title="Choose the folder Lyric Snips Pro saves videos to",
                                        mustexist=True)
            root.destroy()
            return os.path.normpath(d) if d else None
        except Exception as e:  # noqa: BLE001
            print("couldn't show the folder chooser:", e, flush=True)
            return None
    try:
        r = subprocess.run(["osascript", "-e",
                            'POSIX path of (choose folder with prompt "Choose the folder Lyric Snips Pro saves videos to")'],
                           capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return None
    return r.stdout.strip().rstrip("/") or None if r.returncode == 0 else None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            with open(DASHBOARD_PATH, "rb") as f:
                data = branded(f.read())
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif path.rstrip("/") == "/tiktok/callback":
            self.tiktok_callback()
        elif path == "/api/state":
            with lock:
                self.send_json(public_state())
        elif path == "/api/notifications":
            with lock:
                items = pending_notifications[:]
                pending_notifications.clear()
            self.send_json({"notifications": items})
        elif path.startswith("/assets/"):
            name = os.path.basename(path)  # flat folder: no ../ tricks
            fpath = os.path.join(ASSETS_DIR, name)
            if not name or not os.path.isfile(fpath):
                return self.send_error(404)
            with open(fpath, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(fpath)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(data)
        elif path.startswith("/video/"):
            with lock:
                v = state["videos"].get(path.split("/")[2])
            if not v or not os.path.exists(v["path"]):
                return self.send_error(404)
            self.serve_file(v["path"])
        else:
            self.send_error(404)

    def serve_file(self, fpath):
        size = os.path.getsize(fpath)
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
        if m:
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
            elif m.group(2):
                start = max(0, size - int(m.group(2)))
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", mimetypes.guess_type(fpath)[0] or "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")  # don't let the web view keep copies of videos
        self.send_header("Content-Length", str(end - start + 1))
        if m:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with open(fpath, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 16, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        # Custom header blocks other websites from driving this local API (forces a CORS preflight).
        if self.headers.get("X-Snip-Poster") != "1":
            return self.send_error(403)
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self.send_json({"error": "Bad JSON"}, 400)
        parts = urlparse(self.path).path.strip("/").split("/")
        self.extra = {}
        try:
            with lock:
                msg = self.route(parts, body)
                save_state()
                self.send_json({"ok": True, "message": msg, "state": public_state(), **self.extra})
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)
        except TikTokError as e:
            self.send_json({"error": e.friendly()}, 400)

    def tiktok_callback(self):
        """TikTok sends you back here after you approve Snip Poster."""
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        if q.get("error"):
            result = "tiktok_error=" + quote(q.get("error_description") or q["error"])
        else:
            try:
                acct, is_new = tiktok.finish_auth(q.get("state", ""), q.get("code", ""))  # network: outside the lock
                with lock:
                    state["settings"]["post_method"] = "drafts"
                    name = tiktok.name(acct)
                    if not is_new:
                        log(f"Reconnected TikTok account {name}")
                        result = "tiktok=connected"
                    elif len(tiktok.account_ids()) == 1:
                        for f in state["settings"]["folders"]:
                            f["accounts"] = [acct]
                        state["settings"]["mac_account"] = acct
                        log(f"Connected TikTok account {name}")
                        result = "tiktok=connected"
                    else:
                        log(f"Added TikTok account {name}. Tick it on the folders it should post from.")
                        result = "tiktok=added&name=" + quote(name)
                    save_state()
            except TikTokError as e:
                result = "tiktok_error=" + quote(e.friendly())
        self.send_response(302)
        self.send_header("Location", "/?" + result)
        self.end_headers()

    def route(self, parts, body):
        if parts == ["api", "settings"]:
            update_settings(body)
            return "Settings saved"
        if parts == ["api", "folders", "add"]:
            folder = body.get("path")
            if not folder:
                lock.release()  # don't block the scheduler while the dialog is open
                try:
                    folder = pick_folder()
                finally:
                    lock.acquire()
                if not folder:
                    return "No folder chosen"
            return add_folder(folder)
        if parts == ["api", "folders", "update"]:
            return update_folder(body)
        if parts == ["api", "folders", "remove"]:
            return remove_folder(body.get("path", ""))
        if parts == ["api", "post-now"]:
            if body.get("id"):
                v = state["videos"].get(body["id"])
            else:
                v = newest_unsent(norm_folder(body["folder"]) if body.get("folder") else None)
            if not v:
                raise ValueError("No unposted videos found.")
            if allowance_left() <= 0:
                raise ValueError(f"Daily limit reached ({state['settings']['max_per_day']} today).")
            hand_off(v, "now")
            return f"Ready to post: {title_from_name(v['name'])}"
        if parts == ["api", "reshuffle"]:
            make_plan()
            log(f"Reshuffled today's times ({len(state['plan']['slots'])} slots)")
            return "New random times picked"
        if parts == ["api", "phone", "test"]:
            sample = next((v for v in sorted(state["videos"].values(), key=lambda v: v["created"], reverse=True)), None)
            caption = (sample.get("caption") or caption_for(sample)) if sample else "Your caption shows up here #fyp"
            lock.release()  # network call: don't hold up the scheduler
            try:
                err = phone_push("Snip Poster test: copy this caption", caption, wait=True)
            finally:
                lock.acquire()
            if err:
                raise ValueError(err)
            return "Test sent to your phone"
        if parts == ["api", "phone", "new-topic"]:
            state["settings"]["ntfy_topic"] = "snip-" + secrets.token_hex(8)
            state["settings"]["ntfy_set_at"] = int(time.time())
            log("Made a new phone topic (subscribe to it again in the ntfy app)")
            return "New topic made. Subscribe to it in the ntfy app."
        if parts == ["api", "stats", "refresh"]:
            state["stats_at"] = 0
            threading.Thread(target=refresh_stats, daemon=True).start()
            return "Fetching TikTok stats…"
        if parts == ["api", "rescan"]:
            scan_folders()
            return "Folders rescanned"
        if len(parts) == 4 and parts[:2] == ["api", "video"]:
            v = state["videos"].get(parts[2])
            if not v:
                raise ValueError("Video not found")
            action = parts[3]
            if action == "queue":
                again = v.get("repost_of")
                v.update(status="queued", sent_at=None, sent_how=None, waiting=False, targets={}, posted_at=None, lyric=None,
                         allow_repost=bool(again), repost_of=None)
                return f"Back in the queue (it will post even though it's already on {again})" if again else "Back in the queue"
            if action == "mark-posted":
                if v["status"] != "sent":
                    raise ValueError("Only clips that were sent can be marked posted.")
                v["waiting"] = False
                if not v.get("targets"):
                    v["targets"] = {mac_account(): new_target("on_mac")}
                for k in [k for k, t in v["targets"].items() if t["state"] != "posted"]:
                    mark_posted(v, k, "you")
                return "Marked as posted" + (" and moved to Posted" if v.get("moved") else "")
            if action == "open":
                v["waiting"] = False
                open_on_mac(v)
                return "Opened for posting"
            if action == "skip":
                v["status"] = "skipped"
                return "Skipped"
            if action == "reveal":
                reveal_file(v["path"])
                return "Shown in Finder" if IS_MAC else "Shown in the file manager"
            if action == "copy":
                copy_to_clipboard(v.get("caption") or caption_for(v))
                return "Caption copied"
        if parts == ["api", "tiktok", "credentials"]:
            tiktok.set_credentials(body.get("client_key"), body.get("client_secret"))
            log("TikTok app keys saved")
            return "TikTok app keys saved. Now press Connect."
        if parts == ["api", "tiktok", "connect"]:
            self.extra = {"url": tiktok.auth_url()}
            return "Opening TikTok sign-in…"
        if parts == ["api", "tiktok", "disconnect"]:
            acct = body.get("account", "")
            if acct not in tiktok.account_ids():
                raise ValueError("That TikTok account isn't linked.")
            name = tiktok.name(acct)
            tiktok.disconnect(acct)
            if not tiktok.account_ids():
                state["settings"]["post_method"] = "handoff"
            log(f"Removed TikTok account {name}")
            return f"Removed {name}"
        if parts == ["api", "open-tiktok"]:
            open_url(TIKTOK_UPLOAD_URL)
            return "Opened TikTok upload"
        raise ValueError("Unknown action")


def main():
    load_state()
    # the scheduler's first tick scans the folders, which can wait on macOS's folder-access prompt,
    # so it runs on its own thread and the dashboard comes up right away
    threading.Thread(target=scheduler_loop, daemon=True).start()
    threading.Thread(target=status_loop, daemon=True).start()
    threading.Thread(target=parts_loop, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Snip Poster running at http://localhost:{PORT}", flush=True)
    if "--open" in sys.argv:
        open_url(f"http://localhost:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

"""Song parts: which song, and which stretch of it, each clip used, whatever its caption says.

Where a clip's part comes from, best first:
  1. Lyric Snips' recipe for the video (<Lyric Snips data>/recipes/<video>.json): exact.
  2. Snip Autopilot's records (its recipes, and clips it located by sound).
  3. Listening: the clip's sound is lined up against the song with Lyric Snips Pro's own matcher
     (locate_worker.py, run in Lyric Snips' Python, which has numpy).

Each Mac also writes what it knows (its clips, which posts they became, its songs and their lyric timings)
to a shared iCloud Drive folder, so posts made from the other Mac's videos are known here too.
"""
import glob
import json
import os
import re
import secrets
import subprocess
import sys
import time
import unicodedata
import wave

IS_MAC, IS_WIN = sys.platform == "darwin", os.name == "nt"
if IS_MAC:
    SUPPORT = os.path.expanduser("~/Library/Application Support")
elif IS_WIN:
    SUPPORT = os.environ.get("APPDATA") or os.path.expanduser("~")
else:
    SUPPORT = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
LYRIC_SNIPS_DATA = [os.path.join(SUPPORT, d) for d in ("Jazz's Lyric Snips", "Jazz's Lyric Snips (Shared)")]
AUTOPILOT_STATE = os.path.join(SUPPORT, "Jazz's Snip Autopilot", "state.json")
ICLOUD = os.path.expanduser("~/Library/Mobile Documents/com~apple~CloudDocs") if IS_MAC else ""
SHARED_NAME = "Snip Poster Shared"
HERE = os.path.dirname(os.path.abspath(__file__))


def key(name):
    """Comparable form of a song name or caption: "Spécial Delivery" and "Special delivery" -> "specialdelivery"."""
    plain = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", plain.lower())


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {} if default is None else default


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def _wav_length(path):
    try:
        with wave.open(path) as w:
            return w.getnframes() / float(w.getframerate())
    except (OSError, wave.Error, EOFError):
        return None


# ---------- songs on this Mac ----------

_songs = {"sig": None, "songs": {}}


def songs_here(title_from_name):
    """{song key: {"name", "path", "length", "loops": [{name, start, end}], "lines": [[start, text], ...]}}
    from Lyric Snips' saved songs."""
    paths = [os.path.join(d, "state.json") for d in LYRIC_SNIPS_DATA]
    sig = tuple(_mtime(p) for p in paths)
    if sig == _songs["sig"]:
        return _songs["songs"]
    out = {}
    for p in paths:
        for song_path, info in (read_json(p).get("songs") or {}).items():
            info = info or {}
            stem = os.path.splitext(os.path.basename(song_path))[0].replace("_", " ")
            name = title_from_name(stem + ".wav")
            k = key(name)
            if k in out and out[k]["lines"]:
                continue
            texts = (info.get("lyrics") or "").split("\n")
            times = info.get("timings") or []
            lines = [[round(t["start"], 2), x.strip()] for x, t in zip(texts, times)
                     if x.strip() and isinstance(t, dict) and t.get("start") is not None]
            length = _wav_length(song_path) if song_path.lower().endswith(".wav") else None
            if not length:
                ends = [l.get("end") for l in info.get("loops") or []] + [l[0] + 5 for l in lines[-1:]]
                length = max([e for e in ends if e] or [0]) or None
            out[k] = {"name": name, "path": song_path if os.path.exists(song_path) else "",
                      "length": round(length, 2) if length else None,
                      "loops": [{"name": l.get("name") or "Loop", "start": l["start"], "end": l["end"]}
                                for l in info.get("loops") or [] if l.get("start") is not None and l.get("end")],
                      "lines": lines}
    _songs.update(sig=sig, songs=out)
    return out


# ---------- where each clip sits in its song ----------

_known = {"sig": None, "parts": {}}


def recorded_parts():
    """{video name: {"start", "end", "how"}} from Lyric Snips' recipes and Snip Autopilot's records."""
    recipe_dirs = [os.path.join(d, "recipes") for d in LYRIC_SNIPS_DATA]
    sig = tuple(_mtime(d) for d in recipe_dirs) + (_mtime(AUTOPILOT_STATE),)
    if sig == _known["sig"]:
        return _known["parts"]
    out = {}
    auto = read_json(AUTOPILOT_STATE)
    for name, r in (auto.get("located") or {}).items():
        if r.get("start") is not None and r.get("length"):
            out[name] = {"start": r["start"], "end": round(r["start"] + r["length"], 2), "how": "heard by Autopilot"}
    for r in auto.get("recipes") or []:
        if r.get("name") and r.get("start") is not None and r.get("end"):
            out[r["name"]] = {"start": r["start"], "end": r["end"], "how": "Autopilot recipe"}
    for d in recipe_dirs:
        for f in glob.glob(os.path.join(d, "*.json")):
            r = read_json(f)
            if r.get("start") is not None and r.get("end"):
                out[r.get("video") or os.path.basename(f)[:-5]] = {"start": r["start"], "end": r["end"],
                                                                   "how": "Lyric Snips recipe"}
    _known.update(sig=sig, parts=out)
    return out


def _engine_at(res, py):
    """Lyric Snips Pro's engine in folder res, run by the Python at py, if it's a version that can listen."""
    code = os.path.join(res, "app")
    try:
        with open(os.path.join(code, "engine.py"), encoding="utf-8") as f:
            usable = "def _sync_performance" in f.read()
    except OSError:
        return None
    if not (usable and os.path.exists(py)):
        return None
    ffmpeg = os.path.join(res, "bin", "ffmpeg.exe" if IS_WIN else "ffmpeg")
    return {"py": py, "app": code, "ffmpeg": ffmpeg, "models": os.path.join(res, "models")}


def lyric_snips_folders():
    """Where Lyric Snips Pro might be: Applications on a Mac; on Windows and Linux, the folder it was
    unzipped to (looked for in the usual places, or set with LYRIC_SNIPS_PRO_DIR)."""
    if IS_MAC:
        apps = glob.glob("/Applications/*Lyric Snips*.app") + glob.glob(os.path.expanduser("~/Applications/*Lyric Snips*.app"))
        return [os.path.join(a, "Contents", "Resources")
                for a in sorted(apps, key=lambda a: ("Pro" not in a, "JCH" not in a))]
    home = os.path.expanduser("~")
    roots = [home] + [os.path.join(home, d) for d in ("Desktop", "Downloads", "Documents", "Applications", "Apps", "opt")]
    if IS_WIN:
        roots += [os.environ.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        roots += [os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")]
    else:
        roots += ["/opt", "/usr/local", "/usr/lib"]
    found = [os.environ["LYRIC_SNIPS_PRO_DIR"]] if os.environ.get("LYRIC_SNIPS_PRO_DIR") else []
    for r in filter(None, roots):
        for pat in ("*Lyric Snips*", "*Lyric Snips*/*Lyric Snips*", "*lyric-snips*"):
            found += glob.glob(os.path.join(r, pat))
    return sorted({f for f in found if os.path.isdir(f)}, key=lambda a: ("Pro" not in a, a))


def find_engine():
    """Lyric Snips Pro's Python and engine (for listening), or None if it isn't installed."""
    for res in lyric_snips_folders():
        if IS_WIN:
            py = os.path.join(res, "python", "python.exe")
        else:
            py = os.path.join(res, "python", "bin", "python3")
        eng = _engine_at(res, py)
        if eng:
            return eng
    return None


def listen(clips, scratch):
    """Line each clip up with its song by sound. clips: [{"name", "path", "song"}].
    Returns {name: {"start", "end", "how"} or {"miss": reason}}."""
    eng = find_engine()
    if not eng:
        return {c["name"]: {"miss": "Lyric Snips Pro isn't installed"} for c in clips}
    os.makedirs(scratch, exist_ok=True)
    env = {**os.environ, "SNIP_ENGINE_APP": eng["app"], "LYRICSNIPS_DATA": scratch,
           "LYRICSNIPS_FFMPEG": eng["ffmpeg"], "LYRICSNIPS_MODELS": eng["models"]}
    try:  # -B: never write __pycache__ into the Lyric Snips app (it would break its code signature)
        cmd = [eng["py"], "-s", "-E", "-B", os.path.join(HERE, "locate_worker.py")]
        extra = {}
        if IS_WIN:  # low priority, and no console window
            extra["creationflags"] = 0x00004000 | 0x08000000  # BELOW_NORMAL_PRIORITY_CLASS | CREATE_NO_WINDOW
        else:
            cmd = ["/usr/bin/nice" if os.path.exists("/usr/bin/nice") else "nice", "-n", "15"] + cmd
        p = subprocess.run(cmd, input=json.dumps(clips), capture_output=True, text=True, env=env, **extra,
                           timeout=120 + 60 * len(clips))
        found = json.loads((p.stdout.strip().splitlines() or ["{}"])[-1])
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return {c["name"]: {"miss": f"couldn't listen: {e}"[:200]} for c in clips}
    return {c["name"]: found.get(c["name"]) or {"miss": "no answer"} for c in clips}


# ---------- sharing between Macs ----------

def share_dir(settings):
    if not settings.get("share_between_macs"):
        return None
    d = settings.get("share_folder") or (os.path.join(ICLOUD, SHARED_NAME) if os.path.isdir(ICLOUD) else "")
    return d or None


def computer_name():
    if not IS_MAC:
        import platform
        return platform.node() or "Computer"
    try:
        return subprocess.run(["/usr/sbin/scutil", "--get", "ComputerName"], capture_output=True,
                              text=True, timeout=5).stdout.strip() or "Mac"
    except (OSError, subprocess.SubprocessError):
        return "Mac"


def write_shared(settings, payload, last):
    """Write this Mac's file in the shared folder if anything changed. Returns the text written (or last)."""
    d = share_dir(settings)
    if not d:
        return last
    if not settings.get("mac_id"):
        settings["mac_id"] = secrets.token_hex(4)
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    if text == last:
        return last
    try:
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, f".{settings['mac_id']}.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps({**payload, "mac": computer_name(), "updated": int(time.time())}, ensure_ascii=False))
        os.replace(tmp, os.path.join(d, f"{settings['mac_id']}.json"))
    except OSError as e:
        print("couldn't write the shared file:", e, flush=True)
        return last
    return text


PHONE_FILE = "phone.json"  # the one ntfy topic every Mac sends to


def sync_phone(settings):
    """Keep every Mac on the same ntfy topic. The most recently chosen topic wins; a Mac whose topic
    is older adopts it. Returns the topic adopted from another Mac, or None."""
    d = share_dir(settings)
    if not d or not settings.get("ntfy_topic"):
        return None
    path = os.path.join(d, PHONE_FILE)
    x = read_json(path)
    mine = settings.get("ntfy_set_at") or 0
    if x.get("topic") and (x.get("set_at") or 0) >= mine:
        theirs = (x["topic"], x.get("server") or settings["ntfy_server"])
        changed = theirs != (settings["ntfy_topic"], settings["ntfy_server"])
        settings.update(ntfy_topic=theirs[0], ntfy_server=theirs[1], ntfy_set_at=x.get("set_at") or 0)
        return theirs[0] if changed else None
    settings["ntfy_set_at"] = mine or int(time.time())
    try:
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, ".phone.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"topic": settings["ntfy_topic"], "server": settings["ntfy_server"],
                       "set_at": settings["ntfy_set_at"], "mac": computer_name()}, f)
        os.replace(tmp, path)
    except OSError as e:
        print("couldn't write the shared phone topic:", e, flush=True)
    return None


_others = {"sig": None, "data": {"clips": {}, "posts": {}, "songs": {}, "macs": [], "sends": []}}


def read_shared(settings):
    """What the other Macs wrote: {"clips": {name: {...}}, "posts": {post id: clip name}, "songs": {...}, "macs": [...],
    "sends": [{"acct", "song", "at", "state", "name"}, ...] (their recent uploads, so both Macs balance and space songs together)}."""
    d = share_dir(settings)
    skip = (f"{settings.get('mac_id')}.json", PHONE_FILE)
    files = [f for f in glob.glob(os.path.join(d, "*.json")) if os.path.basename(f) not in skip] if d else []
    sig = tuple(sorted((f, _mtime(f)) for f in files))
    if sig == _others["sig"]:
        return _others["data"]
    out = {"clips": {}, "posts": {}, "songs": {}, "macs": [], "sends": []}
    for f in files:
        x = read_json(f)
        out["macs"].append({"name": x.get("mac") or "Another Mac", "updated": x.get("updated", 0)})
        out["clips"].update(x.get("clips") or {})
        out["posts"].update(x.get("posts") or {})
        out["sends"] += [d for d in (x.get("sends") or []) if isinstance(d, dict) and d.get("acct") and d.get("at")]
        for k, s in (x.get("songs") or {}).items():
            if k not in out["songs"] or len(s.get("lines") or []) > len(out["songs"][k].get("lines") or []):
                out["songs"][k] = s
    _others.update(sig=sig, data=out)
    return out


# ---------- scoring the parts of a song ----------

def fmt_t(t):
    t = int(round(t))
    return f"{t // 60}:{t % 60:02d}"


def label(start, end, song):
    """A saved loop's name if the part is (nearly) that loop, else its times."""
    best = None
    for l in song.get("loops") or []:
        overlap = min(end, l["end"]) - max(start, l["start"])
        if overlap > 0 and overlap / max(end - start, l["end"] - l["start"]) >= 0.8:
            best = l["name"]
    return best or f"{fmt_t(start)}–{fmt_t(end)}"


def first_line(start, end, song):
    for t, text in song.get("lines") or []:
        if start - 0.5 <= t < end and len(re.sub(r"[\[\(].*?[\]\)]", "", text).split()) >= 2:
            return text
    return ""


def song_parts(rows, songs, shrink):
    """rows: [{"song" (key), "start", "end", "ratio", "views"}] (ratio already divided by the song's score).
    Per song: a per-second heat line and the parts that were posted, best first."""
    out = []
    for k in {r["song"] for r in rows}:
        song = songs.get(k) or {}
        mine = [r for r in rows if r["song"] == k]
        length = song.get("length") or max(r["end"] for r in mine)
        n_secs = int(length) + 1
        sums, ns = [0.0] * n_secs, [0] * n_secs
        for r in mine:
            for s in range(max(0, int(r["start"])), min(n_secs, int(-(-r["end"] // 1)))):
                sums[s] += r["ratio"]
                ns[s] += 1
        heat = [round((sums[s] + shrink) / (ns[s] + shrink), 2) if ns[s] else None for s in range(n_secs)]
        groups = []  # same part = the same saved loop, or starts and ends within 2 s of each other
        for r in sorted(mine, key=lambda r: (r["start"], r["end"])):
            name = label(r["start"], r["end"], song)
            loop = name if ":" not in name else None
            g = next((g for g in groups if (loop and g["loop"] == loop) or (not loop and not g["loop"]
                      and abs(g["start"] - r["start"]) <= 2 and abs(g["end"] - r["end"]) <= 2)), None)
            if g:
                g["items"].append(r)
            else:
                groups.append({"start": r["start"], "end": r["end"], "loop": loop, "label": name, "items": [r]})
        parts = []
        for g in groups:
            views = sorted(r["views"] for r in g["items"])
            if g["loop"]:
                l = next(l for l in song.get("loops") or [] if l["name"] == g["loop"])
                g["start"], g["end"] = l["start"], l["end"]
            parts.append({"start": g["start"], "end": g["end"], "label": g["label"],
                          "line": first_line(g["start"], g["end"], song), "n": len(g["items"]),
                          "median_views": views[len(views) // 2],
                          "score": round((sum(r["ratio"] for r in g["items"]) + shrink) / (len(g["items"]) + shrink), 2)})
        parts.sort(key=lambda p: -p["score"])
        out.append({"song": song.get("name") or k, "key": k, "length": round(length, 1), "n": len(mine),
                    "heat": heat, "loops": song.get("loops") or [], "lines": song.get("lines") or [], "parts": parts})
    return sorted(out, key=lambda s: -s["n"])

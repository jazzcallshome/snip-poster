"""Runs inside Lyric Snips Pro's Python (it has numpy): finds where in its song each clip starts,
by lining the clip's sound up with the song. Job on stdin: [{"name", "path", "song"}]. Last stdout line: JSON."""
import json
import os
import sys

sys.path.insert(0, os.environ["SNIP_ENGINE_APP"])
sys.stdout, real_out = sys.stderr, sys.stdout  # the engine's own prints must not mix with the answer
import engine  # noqa: E402

cache = {}
band_logs = engine._band_logs


def cached(path):  # each song is decoded once, however many clips use it
    if path not in cache:
        cache[path] = band_logs(path)
    return cache[path]


out = {}
for c in json.loads(sys.stdin.read() or "[]"):
    engine._band_logs = lambda p, song=c["song"]: cached(p) if p == song else band_logs(p)
    try:
        r = engine._sync_performance(c["path"], c["song"])
        start = round(max(0.0, -r["offset"]), 2)
        out[c["name"]] = ({"start": start, "end": round(start + r["duration"], 2), "how": "heard by Snip Poster"}
                          if r.get("confident") else {"miss": "no clear match"})
    except Exception as e:  # noqa: BLE001 - one unreadable clip shouldn't stop the rest
        out[c["name"]] = {"miss": str(e)[:200]}
real_out.write(json.dumps(out) + "\n")

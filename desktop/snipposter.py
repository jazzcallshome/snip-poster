"""Jazz's Snip Poster for Windows and Linux: runs the posting engine and shows its dashboard.

Windows: the dashboard opens in its own window (pywebview, with the Edge WebView2 that Windows ships with).
         Snip Poster keeps posting while the window is open (minimise it); closing it stops posting.
Linux:   the dashboard opens in your web browser and Snip Poster keeps running in the background.
Opening it again while it's running just shows the dashboard.
"""
import json
import os
import sys
import threading
import time
import traceback
import urllib.request

APP_NAME = "Jazz's Snip Poster"
IS_WIN = os.name == "nt"
PORT = int(os.environ.get("SNIP_POSTER_PORT", "8765"))
URL = f"http://localhost:{PORT}"


def data_dir():
    if IS_WIN:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, APP_NAME)


def running():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def start_engine():
    import app
    threading.Thread(target=app.main, daemon=True).start()
    for _ in range(100):
        if running():
            return True
        time.sleep(0.1)
    return False


def selftest(folder):
    """Used by the GitHub builds: start the engine, load the dashboard and its state, write result.json."""
    os.makedirs(folder, exist_ok=True)
    result = {"ok": False}
    try:
        os.environ["SNIP_POSTER_DATA"] = os.path.join(folder, "data")
        os.environ["SNIP_POSTER_DRY_RUN"] = "1"
        result["started"] = start_engine()
        page = urllib.request.urlopen(URL + "/", timeout=10).read()
        req = urllib.request.Request(URL + "/api/state", headers={"X-Snip-Poster": "1"})
        st = json.loads(urllib.request.urlopen(req, timeout=10).read())
        import parts
        result.update(page_bytes=len(page), settings=sorted(st.get("settings", {}))[:5],
                      lyric_snips_found=bool(parts.find_engine()), this_computer=b"this computer" in page)
        result["ok"] = result["started"] and len(page) > 10000 and "settings" in st
    except Exception:
        result["error"] = traceback.format_exc()
    with open(os.path.join(folder, "result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    return result["ok"]


def log_to_file(data):
    try:
        log = os.path.join(data, "app.log")
        if os.path.exists(log) and os.path.getsize(log) > 5_000_000:
            os.remove(log)
        sys.stdout = sys.stderr = open(log, "a", encoding="utf-8", buffering=1)
    except OSError:
        pass


def show_window(minimized=False, viewer=False):
    """Windows: the dashboard in its own window. Returns False if it can't (then the browser is used)."""
    try:
        import webview
    except Exception:
        return False
    try:
        win = webview.create_window(APP_NAME, URL, width=1180, height=860, min_size=(760, 560),
                                    background_color="#0c0c0d", minimized=minimized)

        def closing():
            try:
                return bool(win.create_confirmation_dialog(
                    "Quit Snip Poster?",
                    "Snip Poster only posts while it's open. Minimise the window instead to keep it posting. Quit anyway?"))
            except Exception:
                return True

        if not viewer:  # a second window onto an already-running Snip Poster closes without asking
            win.events.closing += closing
        webview.start(private_mode=False)
        return True
    except Exception:
        traceback.print_exc()
        return False


def main():
    if os.environ.get("SNIP_POSTER_SELFTEST"):
        sys.exit(0 if selftest(os.environ["SNIP_POSTER_SELFTEST"]) else 1)
    data = data_dir()
    os.makedirs(data, exist_ok=True)
    os.environ.setdefault("SNIP_POSTER_DATA", data)
    if getattr(sys, "frozen", False) and (sys.stderr is None or not sys.stderr.isatty()):
        log_to_file(data)
    minimized = "--minimized" in sys.argv
    if running():  # already open: just show it
        if not (IS_WIN and show_window(viewer=True)):
            import webbrowser
            webbrowser.open(URL)
        return
    if not start_engine():
        print("Snip Poster couldn't start: is something else using port", PORT, flush=True)
        sys.exit(1)
    if IS_WIN and show_window(minimized):
        return  # window closed: quit
    if not minimized:
        import webbrowser
        webbrowser.open(URL)
    while True:  # keep posting in the background
        time.sleep(3600)


if __name__ == "__main__":
    main()

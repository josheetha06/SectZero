"""SectorZero desktop app: runs the server in the background and opens the trainer in its own window.

Double-click (or use the Desktop / Start Menu shortcut). Closing the window stops the server.
"""
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8765  # fixed so the window's saved session (localStorage) survives restarts
URL = f"http://127.0.0.1:{PORT}/"
PROFILE = Path(os.environ.get("LOCALAPPDATA", ROOT)) / "SectorZero" / "window-profile"
LOG = ROOT / "data" / "app.log"

# pythonw has no console: send output to a log file so uvicorn doesn't crash writing to it
LOG.parent.mkdir(parents=True, exist_ok=True)
sys.stdout = sys.stderr = open(LOG, "a", encoding="utf-8", buffering=1)
sys.path.insert(0, str(ROOT / "backend"))

key_file = ROOT / "mentor_key.txt"  # optional: paste an Anthropic API key here to turn on the Claude mentor
if key_file.exists() and not os.environ.get("ANTHROPIC_API_KEY"):
    os.environ["ANTHROPIC_API_KEY"] = key_file.read_text(encoding="utf-8").strip()


def alive() -> bool:
    try:
        with urllib.request.urlopen(URL + "api/mentor/status", timeout=0.5) as r:
            return r.status == 200
    except OSError:
        return False


def start_server():
    import uvicorn
    from main import app

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_config=None))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if alive():
            return server
        time.sleep(0.1)
    raise RuntimeError(f"server did not start, see {LOG}")


def find_browser():
    candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return shutil.which("msedge") or shutil.which("chrome")


def keep_alive_window(server):
    """No Edge/Chrome: open the normal browser and show a small window that stops the server when closed."""
    import tkinter as tk

    webbrowser.open(URL)
    w = tk.Tk()
    w.title("SectorZero")
    tk.Label(w, text=f"SectorZero is running at {URL}\nClose this window to stop it.", padx=24, pady=16).pack()
    tk.Button(w, text="Open again", command=lambda: webbrowser.open(URL)).pack(pady=(0, 16))
    w.mainloop()


def main():
    server = None if alive() else start_server()
    browser = find_browser()
    if not browser:
        keep_alive_window(server)
        return
    PROFILE.mkdir(parents=True, exist_ok=True)
    # a dedicated profile makes this a separate app window whose process ends when the window closes
    subprocess.run([browser, f"--app={URL}", f"--user-data-dir={PROFILE}", "--no-first-run",
                    "--no-default-browser-check", "--window-size=1440,900"])
    if server:
        server.should_exit = True
        time.sleep(0.5)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # show the error instead of failing silently
        import traceback
        traceback.print_exc()
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, f"SectorZero could not start:\n{e}\n\nDetails: {LOG}", "SectorZero", 0x10)

"""Запуск Гравиона как программы: поднимает сервер в фоне и открывает отдельное окно.

Ярлык на рабочем столе запускает именно этот файл через pythonw (без чёрного окна консоли).
Окно открывается в своём профиле браузера: там один раз разрешается микрофон, а звук
разрешён сразу — Гравион может поздороваться голосом при запуске."""
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT = 8765
URL = f"http://127.0.0.1:{PORT}/"
PROFILE = ROOT / "data" / "app-profile"
LOG = ROOT / "data" / "server.log"


def server_up() -> bool:
    try:
        with urllib.request.urlopen(URL, timeout=1) as r:
            return r.status == 200
    except OSError:
        return False


def start_server() -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    py = Path(sys.executable)
    pythonw = py.with_name("pythonw.exe") if py.with_name("pythonw.exe").exists() else py
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
    with open(LOG, "ab") as log:
        subprocess.Popen(
            [str(pythonw), str(ROOT / "run.py"), "--no-browser", "--app"],
            cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, env=env,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
        )


def find_browser() -> str | None:
    candidates = [
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return shutil.which("chrome") or shutil.which("msedge")


def main() -> None:
    if not server_up():
        start_server()
        for _ in range(60):  # до 15 секунд
            if server_up():
                break
            time.sleep(0.25)
    browser = find_browser()
    if not browser:
        import webbrowser

        webbrowser.open(URL)
        return
    subprocess.Popen([
        browser,
        f"--app={URL}",
        f"--user-data-dir={PROFILE}",
        "--window-size=1440,880",
        "--autoplay-policy=no-user-gesture-required",
        "--no-first-run",
        "--no-default-browser-check",
    ])


if __name__ == "__main__":
    main()

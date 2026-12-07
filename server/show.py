"""Режим «Стенд»: показ Гравиона на выставке.

Реплики заранее озвучены и лежат в show/*.mp3 — на показе не нужны ни интернет, ни распознавание.
Мост ко второму проекту открывает Maxa World во весь экран, а глобальная клавиша F9
закрывает его и возвращает Гравиона — чтобы встретить следующую группу.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import shutil
import socket
import subprocess
import threading
from pathlib import Path

import psutil

from .config import load_settings
from .voice import log

ROOT = Path(__file__).resolve().parent.parent
SHOW_DIR = ROOT / "show"
MAXA_PROFILE = ROOT / "data" / "maxa-profile"
MAXA_PORT = 5274
MAXA_URL = f"http://localhost:{MAXA_PORT}/?demo"

# Текст — для субтитров (и запасной озвучки, если файла вдруг нет).
LINES = {
    "greeting": {
        "file": "greeting.mp3", "lang": "kk",
        "text": "Сәлеметсіздер ме, құрметті қонақтар. Менің атым — Гравион. Мен — жасанды интеллект "
                "көмекшісімін. Мені осылай атады, себебі мен жауаптарды гравитация сияқты өзіме тартамын. "
                "Шынымды айтсам, осынша университеттің алдында... сәл толқып тұрмын. Ал енді сөзді мені "
                "жасаған адамға берейін. Таныс болыңыздар — Мұхамәди Махамбет.",
    },
    "bridge": {
        "file": "bridge.mp3", "lang": "kk", "then": "maxa",
        "text": "Рақмет, Махамбет. Мен — бір ғана жасанды интеллектпін. Ал енді елестетіп көріңіздер: "
                "ондаған жасанды интеллект бір қалада тұрады, бірге жұмыс істейді, шаршайды, қуанады... "
                "Таныс болыңыздар — Maxa World.",
    },
    "intro_en": {
        "file": "intro_en.mp3", "lang": "en",
        "text": "Hello, everyone. My name is Gravion. I'm a voice AI assistant, built from scratch by one student, "
                "Makhambet. Let me show you what's under the hood. First, I listen. Speech recognition runs locally, "
                "on this computer's graphics card, with Whisper. I understand Kazakh, Russian and English. Then, I think. "
                "My brain is Claude, by Anthropic. I have twenty-eight tools: I can open apps, control this computer, "
                "search the web, set reminders, check the weather. And if the internet goes down? I don't panic. "
                "A smaller local brain takes over, running right here, through Ollama. Finally, I speak. My voice comes "
                "from ElevenLabs, with two backup voices that work fully offline. All of this is held together by a "
                "Python server, built on FastAPI. And the interface you're looking at is a web page, written in "
                "JavaScript. So: I hear. I think. I act. Thank you.",
    },
}


def line_audio(name: str) -> bytes | None:
    path = SHOW_DIR / LINES[name]["file"]
    return path.read_bytes() if path.exists() else None


# ---------------------------------------------------------------- Maxa World


def _maxa_folder() -> Path:
    for p in load_settings().get("projects", []):
        if p.get("name") == "Maxa World":
            return Path(p["folder"])
    return Path.home() / "MAXAWORLD"


def maxa_up() -> bool:
    try:
        with socket.create_connection(("localhost", MAXA_PORT), timeout=0.5):
            return True
    except OSError:
        return False


_maxa_proc: subprocess.Popen | None = None


def ensure_maxa_server() -> str:
    """Запускает сервер Maxa World заранее (при включении «Стенда»), чтобы мост открылся мгновенно."""
    global _maxa_proc
    if maxa_up():
        return "running"
    if _maxa_proc and _maxa_proc.poll() is None:
        return "starting"
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        log("Стенд: npm не найден — Maxa World не запустить")
        return "no-npm"
    logf = open(ROOT / "data" / "maxa-dev.log", "ab")  # noqa: SIM115 — живёт вместе с процессом
    _maxa_proc = subprocess.Popen(  # noqa: S603
        [npm, "run", "dev"], cwd=_maxa_folder(), stdout=logf, stderr=subprocess.STDOUT,
        env={**os.environ, "PORT": str(MAXA_PORT)}, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    log("Стенд: запускаю сервер Maxa World")
    return "starting"


def _browser() -> str | None:
    candidates = [
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return shutil.which("chrome") or shutil.which("msedge")


def close_maxa() -> int:
    """Закрывает окно Maxa World, открытое «Стендом» (у него свой профиль браузера)."""
    marker = str(MAXA_PROFILE).lower()
    killed = 0
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            if (p.info["name"] or "").lower() not in ("chrome.exe", "msedge.exe"):
                continue
            if any(marker in (a or "").lower() for a in p.info["cmdline"] or []):
                p.kill()
                killed += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return killed


def open_maxa() -> str:
    """Открывает Maxa World во весь экран отдельным окном (каждый раз заново — с заставкой)."""
    close_maxa()
    if not maxa_up():
        ensure_maxa_server()
    browser = _browser()
    if not browser:
        os.startfile(MAXA_URL)  # noqa: S606
        return "default-browser"
    MAXA_PROFILE.mkdir(parents=True, exist_ok=True)
    subprocess.Popen([  # noqa: S603
        browser, f"--app={MAXA_URL}", f"--user-data-dir={MAXA_PROFILE}", "--start-fullscreen",
        "--no-first-run", "--no-default-browser-check", "--autoplay-policy=no-user-gesture-required",
    ])
    return "ok"


# ---------------------------------------------------------------- F9 из любого окна

WM_HOTKEY, WM_APP = 0x0312, 0x8000
VK_F9 = 0x78
_hotkey_thread: threading.Thread | None = None
_hotkey_tid = 0
_hotkey_want = False


def _hotkey_loop() -> None:
    global _hotkey_tid
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    _hotkey_tid = kernel32.GetCurrentThreadId()
    registered = False
    msg = wt.MSG()
    # WM_APP будит цикл, когда «Стенд» включили или выключили
    user32.PostThreadMessageW(_hotkey_tid, WM_APP, 0, 0)
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == WM_APP:
            if _hotkey_want and not registered:
                registered = bool(user32.RegisterHotKey(None, 1, 0x4000, VK_F9))  # MOD_NOREPEAT
                log(f"Стенд: F9 {'включена (закрыть Maxa World)' if registered else 'занята другой программой'}")
            elif not _hotkey_want and registered:
                user32.UnregisterHotKey(None, 1)
                registered = False
        elif msg.message == WM_HOTKEY:
            n = close_maxa()
            _focus_gravion()
            log(f"Стенд: F9 — Maxa World закрыт ({n} проц.)")


def _focus_gravion() -> None:
    """Выводит окно Гравиона вперёд (нажатие горячей клавиши даёт на это право)."""
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def each(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value.startswith("Gravion"):
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(each, 0)
    if found:
        user32.ShowWindow(found[0], 9)  # SW_RESTORE
        user32.SetForegroundWindow(found[0])


def set_hotkey(on: bool) -> None:
    global _hotkey_thread, _hotkey_want
    _hotkey_want = on
    if _hotkey_thread is None:
        _hotkey_thread = threading.Thread(target=_hotkey_loop, name="show-hotkey", daemon=True)
        _hotkey_thread.start()
    elif _hotkey_tid:
        ctypes.windll.user32.PostThreadMessageW(_hotkey_tid, WM_APP, 0, 0)

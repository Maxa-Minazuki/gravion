"""Инструменты управления Windows-компьютером и источники информации."""
from __future__ import annotations

import ctypes
import re
import datetime as dt
import os
import shutil
import subprocess
import time
import urllib.parse
from pathlib import Path

import httpx
import psutil

from .config import load_settings

# ---------------------------------------------------------------- состояние

STATE = {
    "guest": None,          # имя гостя или None
    "pending_power": None,  # {"action": ..., "turn": n} — ждёт подтверждения
    "turn": 0,              # номер реплики пользователя
    "timers": [],           # таймеры, поставленные за эту реплику (уходят в браузер)
}

# ---------------------------------------------------------------- программы


def _start_menu_shortcuts() -> list[Path]:
    roots = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
    ]
    found: list[Path] = []
    for root in roots:
        if root.exists():
            found.extend(root.rglob("*.lnk"))
    return found


def _launch(target: str) -> None:
    """Запуск команды, URI или пути без открытия консоли."""
    if "://" in target or target.endswith(":") or Path(target).exists():
        os.startfile(target)  # noqa: S606 — локальный запуск по просьбе владельца
        return
    exe = shutil.which(target)
    if exe:
        subprocess.Popen(["cmd", "/c", exe], creationflags=subprocess.CREATE_NO_WINDOW)
        return
    # последний шанс: оболочка Windows знает зарегистрированные приложения (msedge, wt, ...)
    subprocess.Popen(["cmd", "/c", "start", "", target], creationflags=subprocess.CREATE_NO_WINDOW)


def open_app(name: str) -> str:
    query = name.strip().lower()
    apps = load_settings()["apps"]
    if query in apps:
        try:
            _launch(apps[query])
            return f"Запущено: {name}"
        except OSError as e:
            return f"Ошибка запуска {name}: {e}"
    # поиск по ярлыкам меню «Пуск»
    shortcuts = _start_menu_shortcuts()
    exact = [s for s in shortcuts if s.stem.lower() == query]
    partial = [s for s in shortcuts if query in s.stem.lower()]
    match = (exact or sorted(partial, key=lambda s: len(s.stem)))[:1]
    if match:
        os.startfile(match[0])  # noqa: S606
        return f"Запущено: {match[0].stem}"
    return f"Ошибка: программа «{name}» не найдена ни в настройках, ни в меню Пуск."


def open_url(url: str) -> str:
    sites = load_settings()["sites"]
    key = url.strip().lower()
    if key in sites:
        url = sites[key]
    elif not url.startswith(("http://", "https://")):
        url = "https://" + url.strip()
    os.startfile(url)  # noqa: S606
    return f"Открыт сайт: {url}"


def web_search(query: str, where: str = "google") -> str:
    q = urllib.parse.quote_plus(query)
    if where == "youtube":
        url = f"https://www.youtube.com/results?search_query={q}"
    else:
        url = f"https://www.google.com/search?q={q}"
    os.startfile(url)  # noqa: S606
    return f"Открыт поиск ({where}): {query}"


KNOWN_FOLDERS = {
    "desktop": "Desktop", "рабочий стол": "Desktop",
    "downloads": "Downloads", "загрузки": "Downloads",
    "documents": "Documents", "документы": "Documents",
    "pictures": "Pictures", "картинки": "Pictures", "изображения": "Pictures", "фото": "Pictures",
    "music": "Music", "музыка": "Music",
    "videos": "Videos", "видео": "Videos",
    "home": "", "домашняя": "",
}


def open_folder(name: str) -> str:
    key = name.strip().lower()
    home = Path.home()
    path = home / KNOWN_FOLDERS[key] if key in KNOWN_FOLDERS else Path(os.path.expandvars(name)).expanduser()
    if not path.exists():
        return f"Ошибка: папка «{name}» не найдена."
    os.startfile(path)  # noqa: S606
    return f"Открыта папка: {path}"


def show_projects(name: str = "", what: str = "demo") -> str:
    """Без имени — список проектов (для рассказа). С именем — открыть демо (видео/скриншоты)
    или, если просят именно код, папку проекта."""
    projects = load_settings().get("projects", [])
    if not projects:
        return "Ошибка: проекты не настроены в config/settings.json"
    key = (name or "").strip().lower()
    if not key:
        return "Проекты создателя:\n" + "\n".join(f"- {p['name']}: {p['about']}" for p in projects)
    hit = next((p for p in projects if key == p["name"].lower() or any(a in key or key in a for a in p["aliases"])), None)
    if not hit:
        return f"Ошибка: проекта «{name}» нет в списке для показа. Доступны: " + ", ".join(p["name"] for p in projects)
    target = hit["folder"] if what == "folder" else hit["show"]
    if not Path(target).exists():
        target = hit["folder"]
    os.startfile(target)  # noqa: S606
    shown = "папка проекта" if target == hit["folder"] else "демо"
    return f"Открыто ({shown}): {hit['name']}. {hit['about']}"


# ---------------------------------------------------------------- клавиши

_VK = {
    "volume_up": 0xAF, "volume_down": 0xAE, "mute": 0xAD,
    "play_pause": 0xB3, "next": 0xB0, "previous": 0xB1,
}


def _press(vk: int, times: int = 1) -> None:
    user32 = ctypes.windll.user32
    for _ in range(times):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP
        time.sleep(0.02)


def volume(action: str, steps: int = 5) -> str:
    steps = max(1, min(int(steps), 50))
    if action == "up":
        _press(_VK["volume_up"], steps)
        return f"Громкость увеличена на {steps * 2}%"
    if action == "down":
        _press(_VK["volume_down"], steps)
        return f"Громкость уменьшена на {steps * 2}%"
    if action == "mute":
        _press(_VK["mute"])
        return "Звук выключен/включён (переключено)"
    return f"Ошибка: неизвестное действие громкости «{action}»"


def media(action: str) -> str:
    vk = _VK.get(action)
    if not vk or action not in ("play_pause", "next", "previous"):
        return f"Ошибка: неизвестная медиакоманда «{action}»"
    _press(vk)
    return f"Медиакоманда выполнена: {action}"


def screenshot() -> str:
    from PIL import ImageGrab

    folder = Path.home() / "Pictures" / "Gravion"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"screenshot_{dt.datetime.now():%Y-%m-%d_%H-%M-%S}.png"
    ImageGrab.grab(all_screens=True).save(path)
    return f"Скриншот сохранён: {path}"


def lock_pc() -> str:
    ctypes.windll.user32.LockWorkStation()
    return "Компьютер заблокирован"


def power(action: str, confirmed: bool = False) -> str:
    """Выключение/перезагрузка/сон. Сервер сам проверяет, что подтверждение
    пришло отдельной репликой пользователя после вопроса."""
    if action not in ("shutdown", "restart", "sleep"):
        return f"Ошибка: неизвестное действие «{action}»"
    pending = STATE["pending_power"]
    if not confirmed or not pending or pending["action"] != action or STATE["turn"] <= pending["turn"]:
        STATE["pending_power"] = {"action": action, "turn": STATE["turn"]}
        return ("Не выполнено: нужно подтверждение. Спроси пользователя, точно ли выполнить это действие, "
                "и вызови инструмент с confirmed=true только после его ответа «да».")
    STATE["pending_power"] = None
    if action == "shutdown":
        subprocess.Popen(["shutdown", "/s", "/t", "30"], creationflags=subprocess.CREATE_NO_WINDOW)
        return "Компьютер выключится через 30 секунд. Отменить можно командой cancel_power."
    if action == "restart":
        subprocess.Popen(["shutdown", "/r", "/t", "30"], creationflags=subprocess.CREATE_NO_WINDOW)
        return "Компьютер перезагрузится через 30 секунд. Отменить можно командой cancel_power."
    subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
    return "Компьютер уходит в сон"


def cancel_power() -> str:
    STATE["pending_power"] = None
    r = subprocess.run(["shutdown", "/a"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return "Выключение отменено" if r.returncode == 0 else "Запланированного выключения не было"


def set_timer(seconds: int, label: str = "") -> str:
    seconds = int(seconds)
    if not 1 <= seconds <= 24 * 3600:
        return "Ошибка: таймер можно поставить от 1 секунды до 24 часов"
    STATE["timers"].append({"seconds": seconds, "label": (label or "").strip()[:60]})
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    span = " ".join(x for x in (f"{h} ч" if h else "", f"{m} мин" if m else "", f"{s} с" if s else "") if x)
    return f"Таймер поставлен на {span}" + (f" ({label})" if label else "")


def set_guest(name: str = "") -> str:
    name = (name or "").strip()
    STATE["guest"] = name or None
    return f"Режим гостя: {name}" if name else "Режим гостя выключен, снова говорит создатель"


# ---------------------------------------------------------------- информация


def system_status() -> dict:
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage(Path.home().anchor)
    battery = psutil.sensors_battery()
    return {
        "cpu": round(psutil.cpu_percent(interval=None)),
        "ram": round(vm.percent),
        "ram_used_gb": round(vm.used / 2**30, 1),
        "ram_total_gb": round(vm.total / 2**30, 1),
        "disk": round(disk.percent),
        "battery": None if battery is None else round(battery.percent),
        "charging": None if battery is None else bool(battery.power_plugged),
        "uptime_h": round((time.time() - psutil.boot_time()) / 3600, 1),
    }


def system_status_text() -> str:
    s = system_status()
    parts = [f"Процессор загружен на {s['cpu']}%",
             f"память занята на {s['ram']}% ({s['ram_used_gb']} из {s['ram_total_gb']} ГБ)",
             f"диск заполнен на {s['disk']}%"]
    if s["battery"] is not None:
        parts.append(f"батарея {s['battery']}%" + (", заряжается" if s["charging"] else ""))
    parts.append(f"компьютер работает {s['uptime_h']} ч")
    return ", ".join(parts)


WEATHER_CODES = {
    0: "ясно", 1: "в основном ясно", 2: "переменная облачность", 3: "пасмурно",
    45: "туман", 48: "изморозь", 51: "лёгкая морось", 53: "морось", 55: "сильная морось",
    56: "ледяная морось", 57: "ледяная морось", 61: "небольшой дождь", 63: "дождь", 65: "сильный дождь",
    66: "ледяной дождь", 67: "ледяной дождь", 71: "небольшой снег", 73: "снег", 75: "сильный снег",
    77: "снежная крупа", 80: "ливень", 81: "ливень", 82: "сильный ливень",
    85: "снегопад", 86: "сильный снегопад", 95: "гроза", 96: "гроза с градом", 99: "гроза с градом",
}

_weather_cache: dict = {"t": 0.0, "data": None}


def city_candidates(word: str) -> list[str]:
    """«астане», «москве», «париже» → варианты именительного падежа."""
    w = word.strip(" ?.!,").capitalize()
    out = [w]
    if len(w) > 3 and w[-1] in "еиу":
        out += [w[:-1] + "а", w[:-1], w[:-1] + "ь", w[:-1] + "я"]
    return out


def find_city(name: str) -> dict | None:
    """Из всех вариантов названия берём самый населённый город — так «москве» станет Москвой."""
    best = None
    for cand in city_candidates(name):
        geo = httpx.get("https://geocoding-api.open-meteo.com/v1/search",
                        params={"name": cand, "count": 3, "language": "ru"}, timeout=8).json()
        for r in geo.get("results", []):
            if best is None or (r.get("population") or 0) > (best.get("population") or 0):
                best = r
    return best


def weather(city: str | None = None) -> dict:
    """Погода через бесплатный Open-Meteo (без ключа)."""
    settings = load_settings()["city"]
    lat, lon, name = settings["latitude"], settings["longitude"], settings["name"]
    if city and city.strip().lower() not in (name.lower(), "almaty", "алматы", "алмате"):
        r = find_city(city)
        if not r:
            return {"error": f"Город «{city}» не найден"}
        lat, lon, name = r["latitude"], r["longitude"], r["name"]
    elif _weather_cache["data"] and time.time() - _weather_cache["t"] < 600:
        return _weather_cache["data"]
    data = httpx.get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": lat, "longitude": lon, "timezone": "auto",
        "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m",
        "daily": "temperature_2m_max,temperature_2m_min,weather_code", "forecast_days": 2,
    }, timeout=8).json()
    cur, daily = data["current"], data["daily"]
    result = {
        "city": name,
        "temp": round(cur["temperature_2m"]),
        "feels": round(cur["apparent_temperature"]),
        "desc": WEATHER_CODES.get(cur["weather_code"], "—"),
        "code": cur["weather_code"],
        "wind": round(cur["wind_speed_10m"] / 3.6, 1),  # км/ч → м/с
        "humidity": cur["relative_humidity_2m"],
        "today": [round(daily["temperature_2m_min"][0]), round(daily["temperature_2m_max"][0])],
        "tomorrow": [round(daily["temperature_2m_min"][1]), round(daily["temperature_2m_max"][1]),
                     WEATHER_CODES.get(daily["weather_code"][1], "—")],
    }
    if city is None or name == settings["name"]:
        _weather_cache.update(t=time.time(), data=result)
    return result


def weather_text(city: str | None = None) -> str:
    try:
        w = weather(city)
    except httpx.HTTPError as e:
        return f"Ошибка: не удалось получить погоду ({e.__class__.__name__})"
    if "error" in w:
        return "Ошибка: " + w["error"]
    return (f"{w['city']}: сейчас {w['temp']}°C, ощущается как {w['feels']}°C, {w['desc']}, "
            f"ветер {w['wind']} м/с, влажность {w['humidity']}%. Сегодня от {w['today'][0]} до {w['today'][1]}°C. "
            f"Завтра от {w['tomorrow'][0]} до {w['tomorrow'][1]}°C, {w['tomorrow'][2]}.")


def screen_for_ai(max_side: int = 1568) -> tuple[str, str]:
    """Снимок экрана для «посмотри на экран»: уменьшенный JPEG в base64 (≈1–2 тыс. токенов)."""
    import base64
    import io

    from PIL import ImageGrab

    img = ImageGrab.grab(all_screens=True).convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=72)
    return "image/jpeg", base64.b64encode(buf.getvalue()).decode()


# ---------------------------------------------------------------- буфер обмена


def read_clipboard(limit: int = 8000) -> str:
    """Текст из буфера обмена Windows (то, что пользователь скопировал)."""
    CF_UNICODETEXT = 13
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    for _ in range(5):  # буфер бывает занят другой программой — пробуем ещё раз
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return "Ошибка: буфер обмена занят другой программой"
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return "Ошибка: в буфере обмена нет текста"
        ptr = kernel32.GlobalLock(handle)
        try:
            text = ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
    text = text.strip()
    if not text:
        return "Ошибка: буфер обмена пуст"
    cut = "\n[…текст обрезан]" if len(text) > limit else ""
    return f"Скопированный текст:\n{text[:limit]}{cut}"


# ---------------------------------------------------------------- музыка


def play_youtube(query: str) -> str:
    """Находит видео на YouTube и сразу открывает его (оно начинает играть само)."""
    try:
        html = httpx.get("https://www.youtube.com/results", params={"search_query": query, "hl": "ru"},
                         headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "ru"}, timeout=8).text
        ids = re.findall(r'"videoRenderer":\{"videoId":"([\w-]{11})"', html)
        if ids:
            title = re.search(r'"videoRenderer":\{"videoId":"' + re.escape(ids[0]) + r'".*?"title":\{"runs":\[\{"text":"(.*?)"', html)
            os.startfile(f"https://www.youtube.com/watch?v={ids[0]}")  # noqa: S606
            return f"Включено на YouTube: {title.group(1) if title else query}"
    except httpx.HTTPError:
        pass
    web_search(query, "youtube")
    return f"Не смог выбрать видео сам — открыл поиск на YouTube: {query}"


# ---------------------------------------------------------------- курс валют

_rates_cache: dict = {"t": 0.0, "data": None}


def exchange_rates() -> str:
    """Курс тенге к доллару, евро и рублю (бесплатный open.er-api.com, обновляется раз в сутки)."""
    if not _rates_cache["data"] or time.time() - _rates_cache["t"] > 3600:
        data = httpx.get("https://open.er-api.com/v6/latest/KZT", timeout=8).json()
        if data.get("result") != "success":
            return "Ошибка: сервис курсов недоступен"
        _rates_cache.update(t=time.time(), data=data)
    r = _rates_cache["data"]["rates"]
    usd, eur, rub = 1 / r["USD"], 1 / r["EUR"], 1 / r["RUB"]
    return (f"Курс (по данным open.er-api.com на {_rates_cache['data'].get('time_last_update_utc', '')[:16]}): "
            f"1 доллар = {usd:.2f} тенге, 1 евро = {eur:.2f} тенге, 1 рубль = {rub:.2f} тенге.")


# ---------------------------------------------------------------- уведомления Windows


def toast(title: str, text: str) -> None:
    """Всплывающее уведомление Windows — видно, даже если окно Гравиона свёрнуто."""
    def esc(s: str) -> str:
        return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                 .replace('"', "&quot;").replace("'", "&apos;"))[:200]
    xml = (f"<toast><visual><binding template='ToastGeneric'><text>{esc(title)}</text>"
           f"<text>{esc(text)}</text></binding></visual><audio src='ms-winsoundevent:Notification.Reminder'/></toast>")
    script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null;"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument; $x.LoadXml($env:GRAVION_TOAST);"
        r"$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show("
        "[Windows.UI.Notifications.ToastNotification]::new($x))"
    )
    # текст передаём через переменную окружения — так кавычки в нём ничего не сломают
    subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                     env={**os.environ, "GRAVION_TOAST": xml}, creationflags=subprocess.CREATE_NO_WINDOW)

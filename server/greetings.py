"""Приветствие при запуске: каждый раз разное.

Собирается из кусочков: начало по времени суток, иногда — замечание про день недели, погоду
или про то, как давно создатель заходил; состояние системы; погода; сколько дел и напоминаний.
О личном — только числа («одно напоминание»), без подробностей: рядом может быть гость.
Недавние фразы запоминаются, чтобы не повторяться."""
from __future__ import annotations

import datetime as dt
import json
import random

from . import planner
from .config import ROOT

STATE = ROOT / "data" / "greeting.json"

OPENERS = {
    "morning": [
        "Доброе утро, Сэр.",
        "С добрым утром, Сэр.",
        "Доброе утро, Сэр. Новый день — новые орбиты.",
        "Утро доброе, Сэр. Я уже на связи.",
        "Доброе утро, Сэр. Надеюсь, вы выспались лучше, чем я. Впрочем, я не сплю.",
        "Доброе утро, Сэр. Гравитация на месте, я тоже.",
        "С пробуждением, Сэр.",
    ],
    "day": [
        "Добрый день, Сэр.",
        "Добрый день, Сэр. Рад вас слышать.",
        "Добрый день, Сэр. Я на связи.",
        "Добрый день, Сэр. Орбиты в порядке, жду указаний.",
        "Здравствуйте, Сэр. Чем займёмся?",
        "Добрый день, Сэр. Всё готово к работе.",
    ],
    "evening": [
        "Добрый вечер, Сэр.",
        "Добрый вечер, Сэр. Как прошёл день?",
        "Добрый вечер, Сэр. Самое время для чего-нибудь интересного.",
        "Добрый вечер, Сэр. Я на связи.",
        "Добрый вечер, Сэр. Вечер — лучшее время для великих идей.",
        "Вечер добрый, Сэр. Жду указаний.",
    ],
    "night": [
        "Доброй ночи, Сэр. Не спится?",
        "Доброй ночи, Сэр. Ночные смены — моя стихия.",
        "Доброй ночи, Сэр. Город спит, а мы работаем.",
        "Доброй ночи, Сэр. Только не засиживайтесь слишком долго.",
        "Доброй ночи, Сэр. Звёзды на месте, я тоже.",
    ],
}

# как давно не виделись (минуты) — заменяет обычное начало
RETURNING_SOON = [
    "С возвращением, Сэр. Я даже не успел соскучиться.",
    "Снова на связи, Сэр.",
    "И снова здравствуйте, Сэр.",
]
RETURNING_LONG = [
    "Давно не виделись, Сэр. Я присматривал за орбитами.",
    "Рад снова вас слышать, Сэр. Без вас тут было тихо.",
    "С возвращением, Сэр. Я скучал — насколько это возможно для программы.",
]

WEEKDAY = {
    0: ["Понедельник. Гравитация сегодня особенно сильная.", "Начало недели. Хороший момент для смелых планов."],
    2: ["Середина недели. Экватор пройден."],
    4: ["Пятница. Финишная прямая.", "Пятница. Неделя почти позади."],
    5: ["Выходной. Даже чёрные дыры иногда отдыхают.", "Суббота. Можно и не спешить."],
    6: ["Воскресенье. Время перезарядиться.", "Воскресенье. Завтра новая неделя, а сегодня — отдых."],
}

STATUS_OK = ["Все системы в норме.", "Системы работают штатно.", "Орбиты стабильны, системы в норме.",
             "Все системы на месте.", "Компьютер в отличной форме."]
STATUS_BUSY = ["Компьютер сейчас под нагрузкой.", "Процессор сейчас занят, Сэр."]


def _weather_line(w: dict) -> str:
    t = w["temp"]
    sign = "плюс " if t > 0 else "минус " if t < 0 else ""
    templates = [f"В городе {w['city']} {sign}{abs(t)}, {w['desc']}.",
                 f"За окном {sign}{abs(t)}, {w['desc']}.",
                 f"На улице {sign}{abs(t)}, {w['desc']}."]
    line = random.choice(templates)
    desc = w["desc"]
    # иногда — короткий совет по погоде
    if "снег" in desc:
        line += random.choice([" Одевайтесь теплее.", " Зима всерьёз."])
    elif "дожд" in desc or "ливень" in desc or "морось" in desc:
        line += random.choice([" Зонт не помешает.", ""])
    elif "туман" in desc:
        line += random.choice([" Видимость как у чёрной дыры.", ""])
    elif t <= -15:
        line += " Мороз серьёзный, Сэр."
    elif t >= 30:
        line += " Жарко — не забывайте про воду."
    return line


def _count(n: int, one: str, few: str, many: str) -> str:
    words = {1: "одно" if one.endswith(("о", "е")) else "один", 2: "два", 3: "три", 4: "четыре"}
    n100 = n % 100
    form = many if 11 <= n100 <= 19 else one if n % 10 == 1 else few if 2 <= n % 10 <= 4 else many
    return f"{words.get(n, n)} {form}"


def _planner_line(now: dt.datetime) -> str | None:
    today = now.strftime("%Y-%m-%d")
    rem = [r for r in planner.pending() if r["at"].startswith(today)]
    tasks = [t for t in planner.tasks() if not t["done"]]
    if rem:
        return f"Сегодня у вас {_count(len(rem), 'напоминание', 'напоминания', 'напоминаний')}."
    if tasks:
        return f"В списке дел {_count(len(tasks), 'пункт', 'пункта', 'пунктов')}."
    return None


def _load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _pick(options: list[str], recent: list[str]) -> str:
    fresh = [o for o in options if o not in recent] or options
    return random.choice(fresh)


def compose(now: dt.datetime, system: dict, weather: dict | None) -> str:
    state = _load_state()
    recent = state.get("recent", [])
    h = now.hour
    period = ("night" if h < 5 or h >= 23 else "morning" if h < 12 else "day" if h < 18 else "evening")

    last = state.get("last_seen")
    gap_min = None
    if last:
        try:
            gap_min = (now - dt.datetime.fromisoformat(last)).total_seconds() / 60
        except ValueError:
            gap_min = None

    if gap_min is not None and gap_min < 20:
        opener = _pick(RETURNING_SOON, recent)
    elif gap_min is not None and gap_min > 3 * 24 * 60:
        opener = _pick(RETURNING_LONG, recent)
    else:
        opener = _pick(OPENERS[period], recent)
    parts = [opener]

    # иногда — про день недели (не ночью и не при быстром возвращении)
    if period != "night" and now.weekday() in WEEKDAY and random.random() < 0.45 and not opener.startswith(("С возвращ", "Снова", "И снова")):
        parts.append(_pick(WEEKDAY[now.weekday()], recent))

    busy = system["cpu"] >= 85 or system["ram"] >= 90
    if busy or random.random() < 0.7:
        parts.append(random.choice(STATUS_BUSY if busy else STATUS_OK))
    if system.get("battery") is not None and system["battery"] < 20 and not system.get("charging"):
        parts.append(f"Заряд батареи {system['battery']} процентов, стоит подключить зарядку.")
    if weather and "error" not in weather and random.random() < 0.85:
        parts.append(_weather_line(weather))
    try:
        if line := _planner_line(now):
            # напоминание на сегодня говорим всегда, список дел — через раз
            if "напомин" in line or random.random() < 0.5:
                parts.append(line)
    except Exception:  # noqa: BLE001 — без дел тоже приветствие
        pass

    # не больше 4 частей: начало + самое важное (дела/батарея важнее статуса и погоды)
    while len(parts) > 4:
        for weak in (STATUS_OK, WEEKDAY.get(now.weekday(), [])):
            drop = next((x for x in parts[1:] if x in weak), None)
            if drop:
                parts.remove(drop)
                break
        else:
            parts.pop(-2)
    text = " ".join(parts)
    state["recent"] = (recent + [p for p in parts[:2]])[-12:]
    state["last_seen"] = now.isoformat()
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    return text

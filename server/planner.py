"""Дела и напоминания Гравиона. Хранятся на этом компьютере в data/ и переживают перезапуск."""
from __future__ import annotations

import datetime as dt
import json
import threading
import uuid
from zoneinfo import ZoneInfo

from .config import ROOT, load_settings

TASKS = ROOT / "data" / "tasks.json"
REMINDERS = ROOT / "data" / "reminders.json"
_lock = threading.Lock()


def _tz() -> ZoneInfo:
    return ZoneInfo(load_settings()["city"]["timezone"])


def _load(path) -> list[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _save(path, items: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _match(item: dict, what: str) -> bool:
    what = what.strip().lower()
    text = item["text"].lower()
    words = [w for w in what.split() if len(w) > 2]
    return item["id"] == what or what in text or bool(words and all(w in text for w in words))


# ---------------------------------------------------------------- дела


def add_task(text: str) -> str:
    text = " ".join(text.split())[:200]
    if len(text) < 2:
        return "Ошибка: пустое дело"
    with _lock:
        tasks = _load(TASKS)
        tasks.append({"id": uuid.uuid4().hex[:6], "text": text, "done": False,
                      "created": dt.datetime.now(_tz()).strftime("%Y-%m-%d")})
        _save(TASKS, tasks[-100:])
    return f"Добавил в дела: {text}"


def complete_task(what: str, done: bool = True) -> str:
    with _lock:
        tasks = _load(TASKS)
        hit = [t for t in tasks if not t["done"] == done and _match(t, what)] or [t for t in tasks if _match(t, what)]
        if not hit:
            return f"Ошибка: не нашёл в делах «{what}»"
        for t in hit:
            t["done"] = done
        _save(TASKS, tasks)
    return ("Отметил выполненным: " if done else "Вернул в список: ") + "; ".join(t["text"] for t in hit)


def remove_task(what: str) -> str:
    with _lock:
        tasks = _load(TASKS)
        if what.strip().lower() in ("выполненные", "сделанные", "done"):
            keep = [t for t in tasks if not t["done"]]
            _save(TASKS, keep)
            return f"Убрал выполненные дела ({len(tasks) - len(keep)})"
        keep = [t for t in tasks if not _match(t, what)]
        if len(keep) == len(tasks):
            return f"Ошибка: не нашёл в делах «{what}»"
        _save(TASKS, keep)
    return f"Удалил из дел ({len(tasks) - len(keep)})"


def tasks() -> list[dict]:
    return _load(TASKS)


def tasks_text() -> str:
    open_ = [t for t in _load(TASKS) if not t["done"]]
    if not open_:
        return "Список дел пуст."
    return "Дела: " + "; ".join(f"[{t['id']}] {t['text']}" for t in open_)


# ---------------------------------------------------------------- напоминания


def set_reminder(at: str, text: str) -> str:
    """at — местное время «ГГГГ-ММ-ДД ЧЧ:ММ»."""
    try:
        when = dt.datetime.strptime(at.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=_tz())
    except ValueError:
        return "Ошибка: время нужно в формате ГГГГ-ММ-ДД ЧЧ:ММ"
    now = dt.datetime.now(_tz())
    if when <= now:
        return f"Ошибка: время {at} уже прошло (сейчас {now:%Y-%m-%d %H:%M})"
    text = " ".join(text.split())[:200] or "Напоминание"
    with _lock:
        items = _load(REMINDERS)
        items.append({"id": uuid.uuid4().hex[:6], "at": when.strftime("%Y-%m-%d %H:%M"), "text": text, "fired": False})
        _save(REMINDERS, items[-100:])
    return f"Напомню {when:%d.%m в %H:%M}: {text}"


def cancel_reminder(what: str) -> str:
    with _lock:
        items = _load(REMINDERS)
        keep = [r for r in items if r["fired"] or not _match(r, what)]
        if len(keep) == len(items):
            return f"Ошибка: не нашёл напоминание «{what}»"
        _save(REMINDERS, keep)
    return f"Отменил напоминаний: {len(items) - len(keep)}"


def pending() -> list[dict]:
    return sorted((r for r in _load(REMINDERS) if not r["fired"]), key=lambda r: r["at"])


def reminders_text() -> str:
    p = pending()
    if not p:
        return "Напоминаний нет."
    return "Напоминания: " + "; ".join(f"[{r['id']}] {r['at']} — {r['text']}" for r in p)


def take_due() -> list[dict]:
    """Напоминания, время которых пришло. Отмечаются сработавшими (старые сработавшие чистятся)."""
    now = dt.datetime.now(_tz()).strftime("%Y-%m-%d %H:%M")
    with _lock:
        items = _load(REMINDERS)
        due = [r for r in items if not r["fired"] and r["at"] <= now]
        if not due:
            return []
        for r in due:
            r["fired"] = True
            r["late"] = r["at"] < now  # пропущено, пока Гравион был выключен
        week_ago = (dt.datetime.now(_tz()) - dt.timedelta(days=7)).strftime("%Y-%m-%d %H:%M")
        _save(REMINDERS, [r for r in items if not r["fired"] or r["at"] >= week_ago])
    return due


def planner_prompt() -> str:
    return f"# Дела и напоминания\n\n{tasks_text()}\n{reminders_text()}"

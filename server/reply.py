"""Общий формат ответа Гравиона (и для Claude, и для демо-режима)."""
from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo

from . import pc
from .config import load_settings
from .voice import detect_lang

ACTION_LABELS = {
    "open_app": "Запуск программы", "open_website": "Открытие сайта", "web_search": "Поиск",
    "open_folder": "Открытие папки", "show_projects": "Проекты создателя", "volume": "Громкость",
    "media": "Медиа", "screenshot": "Скриншот", "lock_pc": "Блокировка", "power": "Питание",
    "cancel_power": "Отмена выключения", "system_status": "Диагностика системы", "weather": "Погода",
    "set_guest": "Режим гостя", "set_timer": "Таймер", "remember": "Запомнил", "forget": "Забыл",
    "look_at_screen": "Взгляд на экран", "open_search": "Поиск", "play_music": "Музыка",
    "read_clipboard": "Буфер обмена", "exchange_rates": "Курс валют", "briefing": "Сводка",
    "add_task": "Дела", "complete_task": "Дела", "remove_task": "Дела",
    "set_reminder": "Напоминание", "cancel_reminder": "Напоминание", "internet": "Интернет",
    "start_presentation": "Презентация",
}


class SpeechSplitter:
    """Режет поток текста от Claude на фразы для озвучки.

    Первое предложение отдаётся сразу — чтобы Гравион заговорил как можно раньше.
    Следующие склеиваются в куски ~100+ символов: меньше запросов к голосу, меньше пауз.
    Всё после строки «---» — только для экрана, вслух не читается."""

    BOUNDARY = re.compile(r"(?<=[.!?…])[\"»”)]*\s+|\n+")
    GROUP = 100

    def __init__(self) -> None:
        self.buf = ""
        self.closed = False
        self.sent_any = False
        self.group = ""

    def _emit(self, parts: list[str], final: bool) -> list[str]:
        out = []
        for p in parts:
            p = p.strip()
            if not p:
                continue
            if not self.sent_any:
                out.append(p)
                self.sent_any = True
                continue
            self.group = f"{self.group} {p}".strip()
            if len(self.group) >= self.GROUP:
                out.append(self.group)
                self.group = ""
        if final and self.group:
            out.append(self.group)
            self.group = ""
        return out

    def feed(self, text: str) -> list[str]:
        if self.closed:
            return []
        self.buf += text
        if m := re.search(r"(?:^|\n)[ \t]*-{3,}", self.buf):
            head, self.buf, self.closed = self.buf[:m.start()], "", True
            return self._emit(self.BOUNDARY.split(head), final=True)
        # конец буфера может оказаться началом разделителя «---» — придерживаем его
        tail = re.search(r"\n[ \t]*-{0,2}[ \t]*$", self.buf)
        work, hold = (self.buf[:tail.start()], self.buf[tail.start():]) if tail else (self.buf, "")
        parts = self.BOUNDARY.split(work)
        rest = parts.pop()  # незаконченное предложение ждёт продолжения
        if len(rest) > 160:  # очень длинная фраза без точки — режем по последней запятой
            cut = rest.rfind(", ", 0, 160)
            if cut > 40:
                parts.append(rest[:cut + 1])
                rest = rest[cut + 2:]
        self.buf = rest + hold
        return self._emit(parts, final=False)

    def finish(self) -> list[str]:
        if self.closed:
            return self._emit([], final=True)
        parts = self.BOUNDARY.split(self.buf)
        self.buf = ""
        return self._emit(parts, final=True)


def split_reply(text: str) -> tuple[str, str]:
    """Возвращает (что сказать вслух, что показать на экране)."""
    text = text.strip()
    parts = re.split(r"\n\s*-{3,}\s*\n?", text, maxsplit=1)
    speech = parts[0].strip()
    display = text if len(parts) == 1 else f"{speech}\n\n{parts[1].strip()}"
    return speech, display


def make_reply(text: str, actions: list[dict], mode: str) -> dict:
    speech, display = split_reply(text)
    timers, pc.STATE["timers"] = pc.STATE["timers"], []
    presentation, pc.STATE["presentation"] = pc.STATE.get("presentation", False), False
    return {"speech": speech, "display": display, "lang": detect_lang(speech or display),
            "actions": actions, "guest": pc.STATE["guest"], "mode": mode, "timers": timers,
            "presentation": presentation}


def action(tool: str, output: str) -> dict:
    return {"tool": tool, "label": ACTION_LABELS.get(tool, tool),
            "ok": not output.startswith(("Ошибка", "Не выполнено")), "detail": output}


def now_local() -> dt.datetime:
    return dt.datetime.now(ZoneInfo(load_settings()["city"]["timezone"]))

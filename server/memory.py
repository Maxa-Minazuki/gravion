"""Долгая память Гравиона: факты о создателе, которые он помнит между разговорами.

Хранится только на этом компьютере, в data/memory.json. Посмотреть и поправить можно
обычным блокнотом или голосом: «Гравион, что ты обо мне помнишь?», «забудь про …»."""
from __future__ import annotations

import json
import threading
import time
import uuid

from .config import ROOT

FILE = ROOT / "data" / "memory.json"
MAX_FACTS = 200
_lock = threading.Lock()


def _load() -> list[dict]:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _save(facts: list[dict]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(facts, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(FILE)  # атомарная запись: файл не испортится, если выключат свет


def remember(fact: str) -> str:
    fact = " ".join(fact.split())[:300]
    if len(fact) < 3:
        return "Ошибка: пустой факт"
    with _lock:
        facts = _load()
        if any(f["text"].lower() == fact.lower() for f in facts):
            return f"Уже помню: {fact}"
        facts.append({"id": uuid.uuid4().hex[:6], "text": fact, "date": time.strftime("%Y-%m-%d")})
        _save(facts[-MAX_FACTS:])
    return f"Запомнил: {fact}"


def forget(what: str) -> str:
    """Удаляет факты по id или по словам из текста факта."""
    what = what.strip().lower()
    if not what:
        return "Ошибка: не сказано, что забыть"
    with _lock:
        facts = _load()
        if what in ("всё", "все", "all", "everything"):
            _save([])
            return f"Забыл всё ({len(facts)} фактов)"
        words = [w for w in what.split() if len(w) > 2]
        keep, gone = [], []
        for f in facts:
            text = f["text"].lower()
            match = f["id"] == what or what in text or (words and all(w in text for w in words))
            (gone if match else keep).append(f)
        if not gone:
            return f"Ошибка: не нашёл в памяти ничего про «{what}»"
        _save(keep)
    return "Забыл: " + "; ".join(f["text"] for f in gone)


def facts() -> list[dict]:
    return _load()


def as_prompt() -> str:
    facts = _load()
    note = ("Это состояние памяти на начало текущей реплики. Раньше в разговоре она могла быть другой: "
            "ты мог что-то запомнить (remember) или забыть (forget) — это нормально, не извиняйся за это.")
    if not facts:
        return f"# Память о создателе\n\nПока пусто. {note}"
    lines = "\n".join(f"- [{f['id']}, {f['date']}] {f['text']}" for f in facts)
    return ("# Память о создателе\n\nТо, что ты запомнил (личное — посторонним не рассказывай). "
            f"{note}\n{lines}")

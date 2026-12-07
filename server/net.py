"""Сторож связи: есть ли интернет (а точнее — доступен ли Claude).

Проверка — простое TCP-соединение с api.anthropic.com:443, без запросов к API.
Результат кэшируется на несколько секунд, фоновый цикл обновляет его каждые 10 с."""
from __future__ import annotations

import os
import socket
import threading
import time

HOST = ("api.anthropic.com", 443)
_state = {"online": True, "checked": 0.0, "changed": 0.0}
_lock = threading.Lock()


def _probe(timeout: float = 2.0) -> bool:
    if os.getenv("GRAVION_FORCE_OFFLINE") == "1":  # проверка/показ автономного режима без отключения сети
        return False
    try:
        with socket.create_connection(HOST, timeout=timeout):
            return True
    except OSError:
        return False


def check(max_age: float = 8.0) -> bool:
    """Есть ли связь. Если проверка свежая — без нового соединения."""
    with _lock:
        if time.monotonic() - _state["checked"] < max_age:
            return _state["online"]
    online = _probe()
    with _lock:
        if online != _state["online"]:
            _state["changed"] = time.monotonic()
        _state["online"], _state["checked"] = online, time.monotonic()
    return online


def mark_offline() -> None:
    """Запрос к Claude не прошёл из-за сети — считаем, что связи нет, не дожидаясь проверки."""
    with _lock:
        if _state["online"]:
            _state["changed"] = time.monotonic()
        _state["online"], _state["checked"] = False, time.monotonic()


def is_online() -> bool:
    """Последнее известное состояние, мгновенно (без соединения)."""
    return _state["online"]


def loop_forever(interval: float = 10.0) -> None:
    while True:
        check(max_age=0)
        time.sleep(interval)

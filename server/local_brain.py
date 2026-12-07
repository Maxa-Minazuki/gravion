"""Мозг без интернета: локальная нейросеть через Ollama (на этом компьютере).

Работает так же, как основной мозг: отдаёт фразы по мере готовности и умеет вызывать
инструменты — но только те, которым не нужен интернет. Характер — короткий
(config/personality_offline.md): маленькой модели длинные инструкции только мешают."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import httpx

from . import memory, pc, planner
from .config import CONFIG_DIR
from .reply import SpeechSplitter, action, make_reply, now_local

OLLAMA = "http://127.0.0.1:11434"
MODEL = os.getenv("GRAVION_LOCAL_MODEL", "qwen3:4b-instruct")  # быстрая, целиком на видеокарте рядом с Whisper

OPTIONS = {"temperature": 0.6, "num_ctx": 8192}

# инструменты, которым не нужен интернет
OFFLINE_TOOLS = {
    "open_app", "open_folder", "show_projects", "volume", "media", "screenshot", "lock_pc", "power",
    "cancel_power", "system_status", "set_timer", "set_guest", "remember", "forget", "read_clipboard",
    "add_task", "complete_task", "remove_task", "set_reminder", "cancel_reminder",
}


def _ollama_exe() -> str | None:
    p = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    return str(p) if p.exists() else shutil.which("ollama")


def available() -> bool:
    """Ollama запущена и нужная модель скачана. Если Ollama установлена, но не запущена — запускаем."""
    for attempt in range(2):
        try:
            tags = httpx.get(f"{OLLAMA}/api/tags", timeout=1.5).json()
            names = {m["name"] for m in tags.get("models", [])}
            return MODEL in names or f"{MODEL}:latest" in names
        except httpx.HTTPError:
            exe = _ollama_exe()
            if attempt or not exe:
                return False
            subprocess.Popen([exe, "serve"], creationflags=subprocess.CREATE_NO_WINDOW)
            time.sleep(3)
    return False


def _tools() -> list[dict]:
    from .brain import TOOLS  # здесь, а не наверху: brain сам импортирует этот модуль

    return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                              "parameters": t["input_schema"]}}
            for t in TOOLS if t["name"] in OFFLINE_TOOLS]


def _system() -> str:
    t = now_local()
    guest = pc.STATE["guest"] or "нет (говорит создатель)"
    return ((CONFIG_DIR / "personality_offline.md").read_text(encoding="utf-8")
            + f"\n\nСейчас {t:%d.%m.%Y %H:%M}. Гость: {guest}.\n\n"
            + memory.as_prompt() + "\n\n" + planner.planner_prompt()
            # «думающие» версии Qwen 3 иначе рассуждают вслух, а это ушло бы в голос
            + ("\n\n/no_think" if MODEL.startswith("qwen3") and "instruct" not in MODEL else ""))


class LocalBrain:
    MAX_TOOL_ROUNDS = 5

    def __init__(self) -> None:
        self.messages: list[dict] = []

    def reset(self) -> None:
        self.messages = []

    def prewarm(self) -> None:
        """Загрузить модель в видеопамять заранее (первый ответ иначе ждёт пару секунд).
        Настройки — те же, что у настоящего запроса (контекст, инструменты): при других
        Ollama перезагрузит модель заново, и прогрев пропадёт зря."""
        try:
            httpx.post(f"{OLLAMA}/api/chat", json={
                "model": MODEL, "messages": [{"role": "system", "content": _system()},
                                             {"role": "user", "content": "привет"}],
                "tools": _tools(), "stream": False, "think": False, "keep_alive": "30m",
                "options": {**OPTIONS, "num_predict": 1},
            }, timeout=60)
        except httpx.HTTPError:
            pass

    def stream(self, text: str) -> Iterator[dict]:
        actions: list[dict] = []
        spoken: list[str] = []
        self.messages = self.messages[-16:]  # маленькой модели — короткая история
        self.messages.append({"role": "user", "content": text})
        splitter = SpeechSplitter()
        try:
            for _ in range(self.MAX_TOOL_ROUNDS):
                content, calls = "", []
                with httpx.stream("POST", f"{OLLAMA}/api/chat", json={
                    "model": MODEL,
                    "messages": [{"role": "system", "content": _system()}] + self.messages,
                    "tools": _tools(), "stream": True, "think": False, "keep_alive": "30m",
                    "options": OPTIONS,
                }, timeout=httpx.Timeout(60, connect=3)) as r:
                    r.raise_for_status()
                    for line in r.iter_lines():
                        if not line:
                            continue
                        chunk = json.loads(line)
                        msg = chunk.get("message", {})
                        if msg.get("content"):
                            content += msg["content"]
                            for s in splitter.feed(msg["content"]):
                                spoken.append(s)
                                yield {"type": "speech", "text": s}
                        calls += msg.get("tool_calls") or []
                for s in splitter.finish():
                    spoken.append(s)
                    yield {"type": "speech", "text": s}
                self.messages.append({"role": "assistant", "content": content, "tool_calls": calls} if calls
                                     else {"role": "assistant", "content": content})
                if not calls:
                    break
                splitter = SpeechSplitter()
                splitter.sent_any = True
                from .brain import execute_tool

                for call in calls:
                    fn = call.get("function", {})
                    name, args = fn.get("name", ""), fn.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except json.JSONDecodeError:
                            args = {}
                    if name not in OFFLINE_TOOLS:
                        output = "Ошибка: без интернета этот инструмент недоступен"
                    else:
                        try:
                            output = execute_tool(name, args)
                        except Exception as e:  # noqa: BLE001 — ошибка инструмента уходит модели
                            output = f"Ошибка: {e}"
                    act = action(name, output)
                    actions.append(act)
                    yield {"type": "action", **act}
                    self.messages.append({"role": "tool", "content": output, "tool_name": name})
        except httpx.HTTPError as e:
            msg = "Без интернета я сейчас не могу думать, Сэр: локальная нейросеть не отвечает."
            yield {"type": "speech", "text": msg}
            yield {"type": "done", **make_reply(msg, actions, "offline")}
            return
        final = " ".join(spoken).strip() or "Готово, Сэр."
        if not spoken:
            yield {"type": "speech", "text": final}
        yield {"type": "done", **make_reply(final, actions, "offline")}

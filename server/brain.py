"""Мозг Гравиона: Claude API + инструменты управления ПК. Без ключа — демо-режим."""
from __future__ import annotations

import re
import time
from collections.abc import Iterator

import anthropic

from . import memory, net, pc, planner
from .local_brain import LocalBrain
from . import local_brain
from .config import EFFORT, MODEL, has_api_key, load_settings, load_system_prompt
from .demo import demo_reply
from .reply import SpeechSplitter, action, make_reply, now_local

# Если модель откажется отвечать, сервер Anthropic сам переспросит запасную модель.
# У Haiku такой страховки нет — для неё параметры не отправляем.
FALLBACK_ARGS = (
    {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    if MODEL.startswith(("claude-opus-5", "claude-sonnet-5-5", "claude-fable-5"))
    else {}
)

# Для разговора и команд глубокие размышления не нужны — отвечаем сразу, это заметно быстрее.
# Sonnet 5.5 выключает их через between_tools, Haiku — через disabled; у Opus 5.5 их не выключить.
THINKING_ARGS = (
    {"thinking": {"type": "between_tools"}} if MODEL.startswith("claude-sonnet-5-5")
    else {"thinking": {"type": "disabled"}} if MODEL.startswith("claude-haiku-5-5")
    else {}
)

# ---------------------------------------------------------------- инструменты


# Строгая проверка параметров (strict) доступна максимум для 20 инструментов —
# включаем её там, где ошибка в параметрах стоит дороже всего.
STRICT = {"power", "cancel_power", "lock_pc", "volume", "media", "set_timer", "set_reminder",
          "cancel_reminder", "complete_task", "remove_task", "forget", "open_app", "open_folder"}


def _tool(name: str, description: str, properties: dict | None = None) -> dict:
    properties = properties or {}
    return {
        "name": name,
        "description": description,
        "strict": name in STRICT,
        "eager_input_streaming": True,  # параметры инструмента приходят сразу, по мере генерации
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


TOOLS = [
    _tool("open_app", "Запустить программу на компьютере (VS Code, Telegram, Spotify, Steam, калькулятор и т.д.).",
          {"name": {"type": "string", "description": "Название программы, как его назвал пользователь"}}),
    _tool("open_website", "Открыть сайт в браузере по названию (youtube, github) или адресу.",
          {"site": {"type": "string", "description": "Название сайта или URL"}}),
    _tool("open_search", "Открыть в браузере страницу поиска Google или YouTube (показать результаты на экране). "
                         "Чтобы самому узнать свежую информацию, используй web_search.",
          {"query": {"type": "string"}, "where": {"type": "string", "enum": ["google", "youtube"]}}),
    _tool("open_folder", "Открыть папку: рабочий стол, загрузки, документы, картинки, музыка, видео или полный путь.",
          {"name": {"type": "string"}}),
    _tool("show_projects", "Проекты создателя. name пустое — получить список с описаниями (покажи его на экране "
                           "после «---» и спроси, какой открыть). name — открыть проект: what=demo — демо-видео или "
                           "скриншоты (для гостей), what=folder — папку с кодом. Только по просьбе.",
          {"name": {"type": "string"}, "what": {"type": "string", "enum": ["demo", "folder"]}}),
    _tool("volume", "Изменить громкость системы. Один шаг = 2%.",
          {"action": {"type": "string", "enum": ["up", "down", "mute"]},
           "steps": {"type": "integer", "description": "Сколько шагов (1-50). Для mute ставь 1."}}),
    _tool("media", "Управление музыкой/видео: пауза-воспроизведение, следующий, предыдущий трек.",
          {"action": {"type": "string", "enum": ["play_pause", "next", "previous"]}}),
    _tool("screenshot", "Сделать скриншот экрана и сохранить в Картинки/Gravion."),
    _tool("lock_pc", "Заблокировать компьютер (экран блокировки)."),
    _tool("power", "Выключить, перезагрузить или усыпить компьютер. Сначала спроси пользователя; "
                   "confirmed=true только после его явного «да» в отдельной реплике.",
          {"action": {"type": "string", "enum": ["shutdown", "restart", "sleep"]},
           "confirmed": {"type": "boolean"}}),
    _tool("cancel_power", "Отменить запланированное выключение или перезагрузку."),
    _tool("system_status", "Узнать загрузку процессора, памяти, диска, заряд батареи, время работы ПК."),
    _tool("weather", "Текущая погода и прогноз на завтра.",
          {"city": {"type": "string", "description": "Город. Пустая строка — родной город создателя."}}),
    _tool("set_timer", "Поставить таймер или напоминание: по истечении Гравион скажет об этом вслух.",
          {"seconds": {"type": "integer", "description": "Через сколько секунд (1-86400)"},
           "label": {"type": "string", "description": "О чём напомнить, коротко. Можно пустую строку."}}),
    _tool("remember", "Запомнить надолго важный факт о создателе: планы, даты, предпочтения, что его волнует, "
                      "о чём он просил помнить. Пиши коротко, от третьего лица, с датой, если она важна.",
          {"fact": {"type": "string", "description": "Например: «Экзамен по алгоритмам в пятницу, 4 декабря»"}}),
    _tool("forget", "Удалить факт из памяти по его id или по словам из текста. «всё» — очистить память.",
          {"what": {"type": "string"}}),
    _tool("look_at_screen", "Посмотреть на экран создателя (снимок всех мониторов): чтобы объяснить ошибку, "
                            "текст, задание, картинку — когда он просит посмотреть, что у него на экране."),
    _tool("set_guest", "Включить режим гостя (имя гостя) или выключить его (пустая строка), "
                       "когда создатель снова говорит сам.",
          {"name": {"type": "string"}}),
    _tool("play_music", "Включить песню, исполнителя, плейлист или видео на YouTube — сразу начнёт играть.",
          {"query": {"type": "string", "description": "Что искать, например «Imagine Dragons Believer»"}}),
    _tool("read_clipboard", "Прочитать текст, который создатель скопировал (буфер обмена): чтобы перевести, "
                            "объяснить, сократить, исправить — когда он говорит «это», «то, что я скопировал»."),
    _tool("exchange_rates", "Курс тенге: доллар, евро, рубль."),
    _tool("briefing", "Сводка на сегодня одним вызовом: дата, погода сегодня и завтра, дела, напоминания, курс валют. "
                      "Для «что у меня сегодня?», «доброе утро», «введи в курс дела»."),
    _tool("add_task", "Добавить дело в список дел («запиши в дела…», «надо не забыть…» без конкретного времени).",
          {"text": {"type": "string"}}),
    _tool("complete_task", "Отметить дело выполненным (done=true) или вернуть в список (done=false). "
                           "what — id или слова из текста дела.",
          {"what": {"type": "string"}, "done": {"type": "boolean"}}),
    _tool("remove_task", "Удалить дело из списка. what — id, слова из текста или «выполненные».",
          {"what": {"type": "string"}}),
    _tool("set_reminder", "Напоминание на конкретное время («напомни завтра в 9 про созвон»). Сохранится, даже если "
                          "компьютер перезагрузят; придёт голосом и уведомлением Windows. Для «через N минут» — set_timer.",
          {"at": {"type": "string", "description": "Местное время: ГГГГ-ММ-ДД ЧЧ:ММ (посчитай из служебной даты)"},
           "text": {"type": "string", "description": "О чём напомнить"}}),
    _tool("cancel_reminder", "Отменить напоминание по id или словам из текста.",
          {"what": {"type": "string"}}),
    _tool("start_presentation", "Провести презентацию о себе: рассказать, кто ты и что умеешь, подсвечивая части "
                                "интерфейса. Для «проведи презентацию», «расскажи о себе гостям», «покажи, что умеешь». "
                                "Перед вызовом скажи одну короткую фразу вроде «С удовольствием»."),
]

# Поиск в интернете — встроенный инструмент Claude: ищет сам, на серверах Anthropic.
WEB_SEARCH = {
    "type": "web_search_20260209",
    "name": "web_search",
    "max_uses": 3,
    # страну KZ поиск не принимает (400 «Country code KZ is not supported») — только город и пояс
    "user_location": {"type": "approximate", "city": "Almaty", "timezone": "Asia/Almaty"},
}
ALL_TOOLS = TOOLS + [WEB_SEARCH]

SEARCH_FILLER = "Сейчас поищу, Сэр."
# модель иногда сама начинает ответ с «Сейчас поищу…» — если фраза уже прозвучала, убираем повтор
FILLER_RE = re.compile(r"^\s*(Сейчас|Секунду|Минуту)[^.!?]{0,40}(поищу|посмотрю|проверю|узнаю)[^.!?]*[.!?]\s*", re.I)


def briefing() -> str:
    t = now_local()
    days = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
    parts = [f"Сегодня {days[t.weekday()]}, {t:%d.%m.%Y}, сейчас {t:%H:%M}.", pc.weather_text()]
    parts += [planner.tasks_text(), planner.reminders_text()]
    try:
        parts.append(pc.exchange_rates())
    except Exception:  # noqa: BLE001 — без курса тоже сводка
        pass
    return "\n".join(parts)



def execute_tool(name: str, args: dict) -> str:
    match name:
        case "open_app": return pc.open_app(args["name"])
        case "open_website": return pc.open_url(args["site"])
        case "open_search": return pc.web_search(args["query"], args.get("where", "google"))
        case "play_music": return pc.play_youtube(args["query"])
        case "read_clipboard": return pc.read_clipboard()
        case "exchange_rates": return pc.exchange_rates()
        case "briefing": return briefing()
        case "add_task": return planner.add_task(args["text"])
        case "complete_task": return planner.complete_task(args["what"], args.get("done", True))
        case "remove_task": return planner.remove_task(args["what"])
        case "set_reminder": return planner.set_reminder(args["at"], args["text"])
        case "cancel_reminder": return planner.cancel_reminder(args["what"])
        case "start_presentation":
            pc.STATE["presentation"] = True
            return "Презентация начнётся сразу после твоей фразы. Больше ничего не добавляй."
        case "open_folder": return pc.open_folder(args["name"])
        case "show_projects": return pc.show_projects(args.get("name", ""), args.get("what", "demo"))
        case "volume": return pc.volume(args["action"], args.get("steps", 5))
        case "media": return pc.media(args["action"])
        case "screenshot": return pc.screenshot()
        case "lock_pc": return pc.lock_pc()
        case "power": return pc.power(args["action"], bool(args.get("confirmed")))
        case "cancel_power": return pc.cancel_power()
        case "system_status": return pc.system_status_text()
        case "weather": return pc.weather_text(args.get("city") or None)
        case "set_timer": return pc.set_timer(args["seconds"], args.get("label", ""))
        case "set_guest": return pc.set_guest(args.get("name", ""))
        case "remember": return memory.remember(args["fact"])
        case "forget": return memory.forget(args["what"])
    return f"Ошибка: неизвестный инструмент {name}"


# ---------------------------------------------------------------- Claude


def _api_error_text(e: Exception) -> str:
    if isinstance(e, anthropic.AuthenticationError):
        return "Ключ API не подходит, Сэр. Проверьте файл точка env."
    if isinstance(e, anthropic.PermissionDeniedError):
        return "У ключа API нет доступа к этой модели, Сэр."
    if isinstance(e, anthropic.RateLimitError):
        return "Слишком много запросов, Сэр. Дайте мне минуту."
    if isinstance(e, anthropic.BadRequestError):
        msg = str(e.message).lower()
        if "credit" in msg or "balance" in msg:
            return "На балансе Anthropic закончились средства, Сэр."
        return f"Запрос отклонён сервером, Сэр.\n---\n{e.message}"
    if isinstance(e, anthropic.APIConnectionError):
        return "Нет связи с сервером, Сэр. Проверьте интернет."
    if isinstance(e, anthropic.APIStatusError):
        return f"Сервер ответил ошибкой {e.status_code}, Сэр. Попробуйте ещё раз."
    return "Что-то пошло не так, Сэр. Попробуйте ещё раз."


def _speak_all(reply: dict) -> Iterator[dict]:
    """Готовый ответ (демо или ошибка) → события «фраза» + «готово»."""
    sp = SpeechSplitter()
    for s in sp.feed(reply["speech"]) + sp.finish():
        yield {"type": "speech", "text": s, "lang": reply["lang"]}
    yield {"type": "done", **reply}


class Brain:
    IDLE_RESET_SEC = 30 * 60
    MAX_TOOL_ROUNDS = 8

    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.last_activity = time.time()
        self._client: anthropic.Anthropic | None = None
        self._system: str | None = None
        self.local = LocalBrain()  # мозг без интернета (Ollama)

    @property
    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            self._client = anthropic.Anthropic()
        return self._client

    def reset(self) -> None:
        self.messages = []
        self.local.reset()
        self._system = None  # перечитать личность, если файл поменяли
        pc.STATE["guest"] = None
        pc.STATE["pending_power"] = None

    def _context_line(self, lang_hint: str) -> str:
        t = now_local()
        guest = pc.STATE["guest"] or "нет (говорит создатель)"
        return (f"[Служебно: {t:%d.%m.%Y}, {t:%H:%M}, {load_settings()['city']['name']}. "
                f"Язык распознавания речи: {lang_hint}. Гость: {guest}]")

    def _system_blocks(self) -> list[dict]:
        if self._system is None:
            self._system = load_system_prompt()
        # личность неизменна — кэшируется; память меняется — идёт после неё, отдельным блоком
        # снимок памяти берётся один раз на реплику: иначе после remember модель увидела бы
        # «уже записанный» факт в следующем обращении той же реплики и решила бы, что это дубликат
        mem = getattr(self, "_turn_memory", None) or (memory.as_prompt() + "\n\n" + planner.planner_prompt())
        return [{"type": "text", "text": self._system, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": mem}]

    def stream(self, text: str, lang_hint: str = "ru") -> Iterator[dict]:
        """Разговор потоком. События:
        {"type": "speech", "text"} — готовая фраза, её можно сразу озвучивать;
        {"type": "action", ...}   — выполнено действие на компьютере;
        {"type": "done", ...}     — итог: полный текст для экрана, действия, таймеры, гость."""
        if time.time() - self.last_activity > self.IDLE_RESET_SEC:
            self.reset()
        self.last_activity = time.time()
        self._warmed = time.time()  # настоящий запрос и так обновляет кэш
        self._turn_memory = memory.as_prompt() + "\n\n" + planner.planner_prompt()
        pc.STATE["turn"] += 1

        if not has_api_key():
            yield from _speak_all(demo_reply(text))
            return
        if not net.check():  # нет связи — думаем локально
            yield from self._offline(text)
            return

        snapshot = len(self.messages)
        self.messages.append({"role": "user", "content": f"{self._context_line(lang_hint)}\n{text}"})
        actions: list[dict] = []
        texts: list[str] = []
        splitter = SpeechSplitter()
        said_search = False
        try:
            for _ in range(self.MAX_TOOL_ROUNDS):
                round_text = ""
                for attempt in range(3):
                    try:
                        with self.client.beta.messages.stream(
                            model=MODEL,
                            max_tokens=4000,
                            system=self._system_blocks(),
                            tools=ALL_TOOLS,
                            messages=self.messages,
                            output_config={"effort": EFFORT},
                            **THINKING_ARGS,
                            **FALLBACK_ARGS,
                        ) as stream:
                            # Текст после шага поиска придерживаем: если за ним идёт ещё шаг, это была
                            # «болтовня» о технических деталях — её не озвучиваем и не показываем.
                            held: str | None = None
                            for event in stream:
                                if event.type == "content_block_start":
                                    bt = event.content_block.type
                                    if bt == "server_tool_use" or bt.endswith("_tool_result"):
                                        held = ""
                                        if bt == "server_tool_use" and not splitter.sent_any:
                                            # поиск занимает 5–15 с — сразу даём понять, что Гравион занят
                                            for s in splitter.finish():
                                                yield {"type": "speech", "text": s}
                                            if not splitter.sent_any:
                                                splitter.sent_any = True
                                                said_search = True
                                                yield {"type": "speech", "text": SEARCH_FILLER}
                                elif event.type == "text":
                                    if held is not None:
                                        held += event.text
                                        continue
                                    round_text += event.text
                                    for s in splitter.feed(event.text):
                                        yield {"type": "speech", "text": s}
                                elif event.type == "content_block_stop" and held is None:
                                    # конец куска текста = конец фразы (куски приходят без пробела между ними)
                                    for s in splitter.feed("\n"):
                                        yield {"type": "speech", "text": s}
                            response = stream.get_final_message()
                            if held:  # последний текст после поиска — это и есть ответ
                                if said_search:  # «Сейчас поищу» уже прозвучало — не повторяем
                                    held = FILLER_RE.sub("", held, count=1)
                                round_text += "\n" + held
                                for s in splitter.feed(held):
                                    yield {"type": "speech", "text": s}
                        break
                    except ValueError:
                        # параметры инструмента пришли битым JSON — переспрашиваем этот шаг,
                        # но только если вслух ещё ничего не сказано (иначе фраза повторится)
                        if attempt == 2 or round_text:
                            raise
                if round_text.strip():
                    texts.append(round_text.strip())
                # ответ добавляем целиком, как есть — так требует API
                self.messages.append({"role": "assistant", "content": response.content})
                for b in response.content:  # поиск в интернете идёт на серверах Anthropic — покажем его в журнале
                    if b.type == "server_tool_use" and b.name == "web_search":
                        q = b.input.get("query", "") if isinstance(b.input, dict) else ""
                        act = {**action("internet", f"Искал в интернете: {q}"), "ok": True}
                        actions.append(act)
                        yield {"type": "action", **act}

                if response.stop_reason == "refusal":
                    for s in splitter.finish():
                        yield {"type": "speech", "text": s}
                    refusal = "Боюсь, с этим я помочь не могу, Сэр."
                    yield {"type": "speech", "text": refusal}
                    yield {"type": "done", **make_reply("\n\n".join(texts + [refusal]), actions, "claude")}
                    return
                if response.stop_reason == "pause_turn":
                    continue

                tool_uses = [b for b in response.content if b.type == "tool_use"]
                if not tool_uses or response.stop_reason == "max_tokens":
                    for s in splitter.finish():
                        yield {"type": "speech", "text": s}
                    final = "\n\n".join(texts) or "Готово, Сэр."
                    if not texts:
                        yield {"type": "speech", "text": final}
                    yield {"type": "done", **make_reply(final, actions, "claude")}
                    return

                # перед действиями договариваем начатую фразу («Сейчас открою…»)
                for s in splitter.finish():
                    yield {"type": "speech", "text": s}
                splitter = SpeechSplitter()
                splitter.sent_any = True  # продолжение ответа — склеиваем в крупные куски

                results = []
                for block in tool_uses:
                    try:
                        if not isinstance(block.input, dict):
                            raise ValueError("параметры не распознаны")
                        if block.name == "look_at_screen":
                            mime, data = pc.screen_for_ai()
                            output, is_error = "Снимок экрана сделан", False
                            content = [{"type": "text", "text": "Вот снимок экрана создателя."},
                                       {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}}]
                        else:
                            output = execute_tool(block.name, block.input)
                            is_error = output.startswith(("Ошибка", "Не выполнено"))
                            content = output
                    except Exception as e:  # noqa: BLE001 — любая ошибка инструмента уходит модели
                        output, is_error = f"Ошибка: {e}", True
                    act = {**action(block.name, output), "ok": not is_error}
                    actions.append(act)
                    yield {"type": "action", **act}
                    results.append({"type": "tool_result", "tool_use_id": block.id,
                                    "content": content if not is_error else output, "is_error": is_error})
                self.messages.append({"role": "user", "content": results})
            msg = "Задача оказалась длиннее, чем я рассчитывал, Сэр. Давайте разобьём её на части."
            yield {"type": "speech", "text": msg}
            yield {"type": "done", **make_reply("\n\n".join(texts + [msg]), actions, "claude")}
        except anthropic.APIConnectionError:
            # связь пропала посреди ответа — договариваем локально
            del self.messages[snapshot:]
            net.mark_offline()
            yield {"type": "speech", "text": "Связь пропала, Сэр. Перехожу в автономный режим.", "lang": "ru"}
            yield from self._offline(text)
        except (anthropic.APIError, ValueError) as e:
            # незавершённый шаг убираем из истории целиком, чтобы следующий запрос был корректным
            del self.messages[snapshot:]
            yield from _speak_all(make_reply(_api_error_text(e), actions, "error"))

    def _offline(self, text: str) -> Iterator[dict]:
        """Без интернета: локальная нейросеть, а если её нет — команды демо-режима."""
        if local_brain.available():
            yield from self.local.stream(text)
        else:
            reply = demo_reply(text)
            reply["mode"] = "offline"
            yield from _speak_all(reply)

    def prewarm(self) -> None:
        """Прогрев: соединение с Claude + кэш личности. Запрос с max_tokens=0 ничего не
        генерирует — только запоминает начало запроса. Кэш живёт 5 минут, поэтому
        не прогреваем чаще, чем раз в 4 минуты."""
        if not has_api_key() or time.time() - getattr(self, "_warmed", 0) < 240:
            return
        self._warmed = time.time()
        try:
            self.client.messages.create(
                model=MODEL,
                max_tokens=0,
                system=self._system_blocks(),
                tools=ALL_TOOLS,
                messages=[{"role": "user", "content": "warmup"}],
                output_config={"effort": EFFORT},
                **THINKING_ARGS,
            )
        except anthropic.APIError:
            pass  # прогрев необязателен

    def chat(self, text: str, lang_hint: str = "ru") -> dict:
        """Ответ целиком (для тестов и простых вызовов)."""
        result: dict = {}
        for event in self.stream(text, lang_hint):
            if event["type"] == "done":
                result = event
        result.pop("type", None)
        return result



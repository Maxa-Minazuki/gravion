"""Сервер Гравиона: отдаёт HUD-интерфейс и API для разговора, голоса и данных."""
from __future__ import annotations

import asyncio
import json
import os
import random
import secrets
import threading
import time

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import greetings, memory, net, pc, planner, show, voice
from .brain import SEARCH_FILLER, Brain
from .config import HOST, MODEL, PORT, WEB_DIR, has_api_key, load_settings
from .reply import make_reply, now_local
from .ears import EARS, Listener
from .voice import detect_lang, log

app = FastAPI(title="Gravion", docs_url=None, redoc_url=None)
brain = Brain()
brain_lock = asyncio.Lock()

# Токен защищает API от чужих сайтов: страница в браузере может отправить запрос
# на localhost, но прочитать наш index.html с токеном она не сможет.
TOKEN = secrets.token_urlsafe(24)
ALLOWED_ORIGINS = {f"http://{HOST}:{PORT}", f"http://localhost:{PORT}"}

# Короткие фразы, которые Гравион говорит сразу, если ответ готовится дольше обычного.
# Озвучиваются один раз и дальше берутся из кэша — звучат мгновенно.
FILLERS = {
    "ru": ["Секунду, Сэр.", "Сейчас посмотрю.", "Одну минуту, Сэр.", "Так, сейчас."],
    "kk": ["Бір сәт, Сэр.", "Қазір қараймын."],
    "en": ["One moment, Sir.", "Let me check."],
}


def check(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin and origin not in ALLOWED_ORIGINS:
        raise HTTPException(403, "Чужой источник")
    if request.headers.get("x-gravion-token") != TOKEN:
        raise HTTPException(403, "Нет токена")


class ChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    lang: str = "ru"


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=3000)
    lang: str | None = None


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    # версия файлов = время их изменения: браузер не возьмёт устаревший app.js из кэша
    version = str(int(max(p.stat().st_mtime for p in WEB_DIR.iterdir())))
    return html.replace("{{GRAVION_TOKEN}}", TOKEN).replace("{{V}}", version)


# ---------------------------------------------------------------- озвучка фраз


class SpeechJob:
    """Озвучка одной фразы. Начинается сразу, как только готов текст, и копит звук в буфере;
    браузер забирает его потоком (и может забрать повторно, если связь сорвалась)."""

    def __init__(self, text: str, lang: str | None, cache: bool = False) -> None:
        self.cache = cache
        self.chunks: list[bytes] = []
        self.mime = "audio/mpeg"
        self.done = False
        self.ready = asyncio.Event()  # пришёл первый звук (или озвучка не удалась)
        self.cond = asyncio.Condition()
        self.task = asyncio.create_task(self._run(text, lang))

    async def _run(self, text: str, lang: str | None) -> None:
        try:
            async for mime, chunk in voice.speak_stream(text, lang, cache=self.cache):
                async with self.cond:
                    if not self.chunks:
                        self.mime = mime
                    self.chunks.append(chunk)
                    self.ready.set()
                    self.cond.notify_all()
        finally:
            async with self.cond:
                self.done = True
                self.ready.set()
                self.cond.notify_all()

    async def iterate(self):
        i = 0
        while True:
            async with self.cond:
                await self.cond.wait_for(lambda: i < len(self.chunks) or self.done)
                if i >= len(self.chunks):
                    return
                chunk = self.chunks[i]
            i += 1
            yield chunk


class FileJob:
    """Заранее записанная фраза (режим «Стенд»): звук уже готов, ждать нечего."""

    def __init__(self, data: bytes) -> None:
        self.chunks = [data]
        self.mime = "audio/mpeg"
        self.done = True
        self.ready = asyncio.Event()
        self.ready.set()
        self.task = None

    async def iterate(self):
        yield self.chunks[0]


SPEECH: dict[str, SpeechJob | FileJob] = {}  # id → озвучка фразы


def _remember(job: SpeechJob | FileJob) -> str:
    sid = secrets.token_urlsafe(9)
    SPEECH[sid] = job
    while len(SPEECH) > 60:
        old = SPEECH.pop(next(iter(SPEECH)))
        if old.task:
            old.task.cancel()
    return sid


def queue_speech(text: str, lang: str | None, cache: bool = False) -> str:
    return _remember(SpeechJob(text, lang, cache))


@app.get("/api/voice/{sid}")
async def voice_stream(sid: str, token: str = "") -> StreamingResponse:
    # <audio> не умеет слать заголовки, поэтому токен приходит в адресе
    if token != TOKEN or sid not in SPEECH:
        raise HTTPException(404)
    job = SPEECH[sid]
    try:
        await asyncio.wait_for(job.ready.wait(), timeout=30)  # тип звука известен по первому куску
    except asyncio.TimeoutError:
        raise HTTPException(503, "Озвучка не успела") from None
    if not job.chunks:
        raise HTTPException(503, "Озвучка не удалась")
    # не удаляем: браузер может повторить запрос, и звук отдастся из готового буфера
    return StreamingResponse(job.iterate(), media_type=job.mime, headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- разговор


@app.post("/api/chat")
async def chat(body: ChatIn, request: Request) -> StreamingResponse:
    """Ответ потоком (по строке JSON на событие): фразы приходят по мере готовности,
    у каждой — свой id озвучки, которая уже началась на сервере."""
    check(request)
    loop = asyncio.get_running_loop()
    events: asyncio.Queue = asyncio.Queue()
    text, lang_hint = body.text.strip(), body.lang

    def worker() -> None:
        try:
            for ev in brain.stream(text, lang_hint):
                loop.call_soon_threadsafe(events.put_nowait, ev)
        except Exception as e:  # noqa: BLE001 — сбой не должен оставить браузер без ответа
            log(f"ошибка мозга: {e.__class__.__name__}: {e}")
            msg = "Что-то пошло не так, Сэр. Попробуйте ещё раз."
            loop.call_soon_threadsafe(events.put_nowait, {"type": "speech", "text": msg})
            loop.call_soon_threadsafe(events.put_nowait, {"type": "done", **make_reply(msg, [], "error")})
        finally:
            loop.call_soon_threadsafe(events.put_nowait, None)

    async def run() -> None:
        async with brain_lock:  # одна реплика за раз — история разговора общая
            await loop.run_in_executor(None, worker)

    asyncio.create_task(run())  # живёт до конца, даже если браузер закрыл соединение

    async def ndjson():
        t0 = time.monotonic()
        spoken = ""
        while (ev := await events.get()) is not None:
            if ev["type"] == "speech":
                spoken += " " + ev["text"]
                lang = ev.get("lang") or detect_lang(spoken)  # язык по всему ответу, а не по фразе
                ev["lang"] = lang
                ev["audio_id"] = queue_speech(ev["text"], lang)
                if spoken.strip() == ev["text"]:
                    log(f"первая фраза через {time.monotonic() - t0:.1f} с: {ev['text'][:60]}")
            elif ev["type"] == "done":
                PANEL_VERSION[0] += 1  # голосом могли поменять дела или память
                log(f"ответ ({ev['mode']}) целиком за {time.monotonic() - t0:.1f} с")
            yield json.dumps(ev, ensure_ascii=False) + "\n"

    return StreamingResponse(ndjson(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


@app.post("/api/warm")
async def warm(request: Request) -> dict:
    """Пользователь начал говорить — пока он договаривает, прогреваем Claude и голос."""
    check(request)
    if net.is_online():
        asyncio.create_task(asyncio.to_thread(brain.prewarm))
    else:
        asyncio.create_task(asyncio.to_thread(brain.local.prewarm))
    asyncio.create_task(voice.warm_connection())
    return {"ok": True}


@app.get("/api/filler")
async def filler(request: Request, lang: str = "ru") -> dict:
    check(request)
    phrases = FILLERS.get(lang) or FILLERS["ru"]
    return {"audio_id": queue_speech(random.choice(phrases), lang)}


@app.get("/api/greeting")
async def greeting(request: Request) -> dict:
    """Приветствие при запуске — каждый раз разное (см. greetings.py). Без Claude — мгновенно."""
    check(request)
    s = await run_in_threadpool(pc.system_status)
    try:
        w = await asyncio.wait_for(run_in_threadpool(pc.weather), timeout=3)
    except Exception:  # noqa: BLE001 — без погоды тоже нормально
        w = None
    text = await run_in_threadpool(greetings.compose, now_local(), s, w)
    return {"text": text, "lang": "ru", "audio_id": queue_speech(text, "ru")}


# ---------------------------------------------------------------- презентация
# spot — что подсветить в интерфейсе, пока Гравион об этом говорит.

PRESENTATION = [
    ("core", "ru", "Позвольте представиться. Я Гравион, личный ИИ-ассистент. "
                   "Меня назвали так, потому что я притягиваю ответы, как гравитация."),
    ("core", "ru", "Меня создал Махамбет. Я понимаю живую речь и отвечаю голосом примерно за две секунды: "
                   "начинаю говорить, пока ещё договариваю мысль."),
    ("core", "kk", "Қазақ тілінде де еркін сөйлесе аламын."),
    ("system", "ru", None),  # живые данные: загрузка компьютера и погода — собираются в момент показа
    ("notes", "ru", "Справа — дела, напоминания и моя память. Я помню важное о своём создателе, "
                    "но гостям личное не рассказываю."),
    ("command", "ru", "Я управляю компьютером: открываю программы и сайты, включаю музыку, ставлю таймеры, "
                      "ищу свежую информацию в интернете и могу посмотреть на экран, чтобы помочь с ошибкой в коде."),
    ("log", "ru", "Под ними — журнал разговора. Здесь видно всё, что я сказал и сделал."),
    ("core", "ru", "Если нужно что-то выключить или удалить, я сначала переспрошу. Безопасность прежде всего."),
    ("core", "ru", "На этом всё. Буду рад ответить на ваши вопросы."),
]


@app.get("/api/presentation")
async def presentation(request: Request) -> dict:
    """Шаги презентации. Озвучка всех шагов начинается сразу — пока идёт первый, готовятся следующие."""
    check(request)
    s = await run_in_threadpool(pc.system_status)
    live = f"Слева — состояние компьютера и погода. Сейчас процессор загружен на {s['cpu']} процентов"
    try:
        w = await asyncio.wait_for(run_in_threadpool(pc.weather), timeout=3)
        if "error" not in w:
            t = w["temp"]
            sign = "плюс " if t > 0 else "минус " if t < 0 else ""
            live += f", а в городе {w['city']} {sign}{abs(t)}, {w['desc']}"
    except Exception:  # noqa: BLE001 — без погоды тоже нормально
        pass
    steps = []
    for spot, lang, text in PRESENTATION:
        cache = text is not None  # постоянный текст — в кэш: со второго показа звучит бесплатно
        text = text or live + "."
        steps.append({"spot": spot, "lang": lang, "text": text, "audio_id": queue_speech(text, lang, cache=cache)})
    return {"steps": steps}


# ---------------------------------------------------------------- режим «Стенд»


@app.post("/api/show/mode")
async def show_mode(request: Request, on: bool = False) -> dict:
    """Включили «Стенд»: заранее поднимаем Maxa World и вешаем F9 «вернуть Гравиона»."""
    check(request)
    show.set_hotkey(on)
    maxa = await run_in_threadpool(show.ensure_maxa_server) if on else None
    return {"on": on, "maxa": maxa}


@app.get("/api/show/line/{name}")
async def show_line(name: str, request: Request) -> dict:
    check(request)
    line = show.LINES.get(name)
    if not line:
        raise HTTPException(404)
    data = await run_in_threadpool(show.line_audio, name)
    # файла нет — озвучиваем текст обычной цепочкой (хуже, но не тишина)
    sid = _remember(FileJob(data)) if data else queue_speech(line["text"], line["lang"], cache=True)
    return {"audio_id": sid, "text": line["text"], "lang": line["lang"], "then": line.get("then")}


@app.post("/api/show/maxa")
async def show_maxa(request: Request) -> dict:
    check(request)
    return {"result": await run_in_threadpool(show.open_maxa)}


@app.post("/api/announce")
async def announce(body: SpeakIn, request: Request) -> dict:
    """Фраза, которую Гравион скажет сам (например, когда сработал таймер)."""
    check(request)
    return {"audio_id": queue_speech(body.text, body.lang)}


@app.post("/api/reset")
async def reset(request: Request) -> dict:
    check(request)
    async with brain_lock:
        brain.reset()
    return {"ok": True}


@app.get("/api/status")
async def status(request: Request) -> dict:
    check(request)
    _alive()
    t = now_local()
    return {
        "time": t.strftime("%H:%M:%S"),
        "date": t.strftime("%d.%m.%Y"),
        "weekday": t.weekday(),
        "system": await run_in_threadpool(pc.system_status),
        "guest": pc.STATE["guest"],
        "mode": "claude" if has_api_key() else "demo",
        "model": MODEL if has_api_key() else None,
        "reminders": _take_reminders(),  # сработавшие напоминания — окно скажет их голосом
        "panel_version": PANEL_VERSION[0],  # изменились дела или память — окно перерисует панель
        "net": "online" if net.is_online() else "offline",  # нет связи — работает автономный режим
        "ears": EARS.status,  # loading / ready / off — свои уши (Whisper) или распознавание Chrome
        "ears_device": EARS.device,
    }


# ---------------------------------------------------------------- напоминания

DUE: list[dict] = []  # сработали, но окно их ещё не забрало
PANEL_VERSION = [0]


def _take_reminders() -> list[dict]:
    out = DUE[:]
    DUE.clear()
    return out


async def _reminder_loop() -> None:
    """Раз в 5 секунд: пришло время напоминания — уведомление Windows + голос в окне."""
    while True:
        try:
            for r in await asyncio.to_thread(planner.take_due):
                title = "Гравион — пропущенное напоминание" if r.get("late") else "Гравион — напоминание"
                pc.toast(title, f"{r['at'][-5:]} · {r['text']}")
                DUE.append(r)
                PANEL_VERSION[0] += 1
                log(f"напоминание: {r['text']}")
        except Exception as e:  # noqa: BLE001 — цикл не должен умирать
            log(f"напоминания: ошибка {e.__class__.__name__}: {e}")
        await asyncio.sleep(5)


# ---------------------------------------------------------------- связь


async def _net_watch() -> None:
    """Раз в 10 с проверяем связь. Пропала — заранее загружаем локальную нейросеть в видеокарту."""
    was = True
    while True:
        online = await asyncio.to_thread(net.check, 0)
        if online != was:
            log("связь восстановлена — снова Claude" if online else "связи нет — автономный режим")
            if not online:
                from . import local_brain

                if await asyncio.to_thread(local_brain.available):
                    asyncio.create_task(asyncio.to_thread(brain.local.prewarm))
            was = online
        await asyncio.sleep(10)


# ---------------------------------------------------------------- панели «Дела» и «Память»


@app.get("/api/panel")
async def panel(request: Request) -> dict:
    check(request)
    return {"tasks": planner.tasks(), "reminders": planner.pending(), "memory": memory.facts(),
            "version": PANEL_VERSION[0]}


@app.post("/api/tasks/{task_id}/toggle")
async def toggle_task(task_id: str, request: Request) -> dict:
    check(request)
    t = next((t for t in planner.tasks() if t["id"] == task_id), None)
    if not t:
        raise HTTPException(404)
    planner.complete_task(task_id, done=not t["done"])
    PANEL_VERSION[0] += 1
    return {"ok": True}


@app.delete("/api/tasks/{task_id}")
async def delete_task(task_id: str, request: Request) -> dict:
    check(request)
    planner.remove_task(task_id)
    PANEL_VERSION[0] += 1
    return {"ok": True}


@app.delete("/api/reminders/{rid}")
async def delete_reminder(rid: str, request: Request) -> dict:
    check(request)
    planner.cancel_reminder(rid)
    PANEL_VERSION[0] += 1
    return {"ok": True}


@app.delete("/api/memory/{fact_id}")
async def delete_fact(fact_id: str, request: Request) -> dict:
    check(request)
    memory.forget(fact_id)
    PANEL_VERSION[0] += 1
    return {"ok": True}


# ---------------------------------------------------------------- уши (свой распознаватель речи)


@app.websocket("/ws/ears")
async def ears_ws(ws: WebSocket, token: str = "") -> None:
    """Звук микрофона из окна Гравиона → фразы текстом. Только для нашего окна (токен + источник)."""
    if token != TOKEN or ws.headers.get("origin") not in ALLOWED_ORIGINS:
        await ws.close(code=4403)
        return
    await ws.accept()
    if EARS.status != "ready":
        await ws.send_json({"type": "status", "status": EARS.status})
        await ws.close()
        return
    listener = Listener()
    log("уши: окно подключилось")
    stats = {"bytes": 0, "t": time.monotonic()}

    async def recognize(audio, ptt: bool = False, voiced_ms: int | None = None) -> None:
        t0 = time.monotonic()
        text = await asyncio.to_thread(EARS.transcribe, audio, listener.lang, voiced_ms)
        log(f"уши ({EARS.device}): «{text[:70]}» за {time.monotonic() - t0:.2f} с")
        try:
            await ws.send_json({"type": "text", "text": text, "ptt": ptt})
        except (WebSocketDisconnect, RuntimeError):
            pass

    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes"):
                stats["bytes"] += len(msg["bytes"])
                if os.getenv("GRAVION_EARS_DUMP"):  # отладка: сохранить присланный звук
                    with open(os.getenv("GRAVION_EARS_DUMP"), "ab") as f:
                        f.write(msg["bytes"])
                if time.monotonic() - stats["t"] > 10:  # раз в 10 с — сколько звука и какой уровень голоса
                    log(f"уши: получено {stats['bytes'] / 32000:.0f} с звука, макс. вероятность речи {listener.max_prob:.2f}")
                    stats["t"], listener.max_prob = time.monotonic(), 0.0
                for ev in listener.feed(msg["bytes"]):
                    if ev["type"] == "segment":
                        asyncio.create_task(recognize(ev["audio"], voiced_ms=ev["voiced_ms"]))
                    else:
                        await ws.send_json(ev)
            elif msg.get("text"):
                cmd = json.loads(msg["text"])
                if cmd.get("type") == "lang":
                    listener.lang = cmd.get("lang", "ru")[:2]
                elif cmd.get("type") == "ptt_start":
                    listener.ptt_start()
                elif cmd.get("type") == "ptt_stop":
                    got = listener.ptt_stop()
                    if got is not None:
                        asyncio.create_task(recognize(got[0], ptt=True, voiced_ms=got[1]))
                    else:
                        await ws.send_json({"type": "text", "text": "", "ptt": True})
    except WebSocketDisconnect:
        pass


@app.get("/api/weather")
async def weather(request: Request) -> dict:
    check(request)
    try:
        return await run_in_threadpool(pc.weather)
    except Exception as e:  # noqa: BLE001 — нет интернета и т.п.: панель просто покажет прочерк
        return {"error": str(e.__class__.__name__), "city": load_settings()["city"]["name"]}


# ---------------------------------------------------------------- запуск


async def _prepare() -> None:
    """При запуске: загружаем локальный голос и заранее озвучиваем короткие фразы-заглушки."""
    await asyncio.to_thread(voice.preload_piper)
    for lang, phrases in {**FILLERS, "ru": FILLERS["ru"] + [SEARCH_FILLER]}.items():
        for phrase in phrases:
            async for _ in voice.speak_stream(phrase, lang):
                pass
    await voice.warm_connection()
    log("голос готов")


# ---------------------------------------------------------------- режим программы
# Запущен с ярлыка (launch.pyw) — сервер живёт, пока открыто окно Гравиона.

APP_MODE = os.getenv("GRAVION_APP") == "1"
_ping = {"last": 0.0, "bye_at": 0.0}


def _alive() -> None:
    _ping["last"] = time.monotonic()
    _ping["bye_at"] = 0.0  # окно на месте (например, это была перезагрузка страницы)


@app.post("/api/bye")
async def bye(token: str = "") -> dict:
    """Окно закрывается. sendBeacon не умеет слать заголовки — токен в адресе."""
    if token != TOKEN:
        raise HTTPException(403)
    _ping["bye_at"] = time.monotonic()
    return {"ok": True}


async def _watchdog() -> None:
    while True:
        await asyncio.sleep(2)
        now = time.monotonic()
        closed = _ping["bye_at"] and now - _ping["bye_at"] > 4
        # свёрнутое окно Chrome «засыпает» и стучится редко — поэтому запас 2,5 минуты
        silent = _ping["last"] and now - _ping["last"] > 150
        if closed or silent:
            log("окно закрыто — выключаюсь")
            os._exit(0)


@app.on_event("startup")
async def startup() -> None:
    asyncio.create_task(_prepare())
    asyncio.create_task(_reminder_loop())
    asyncio.create_task(_net_watch())
    threading.Thread(target=EARS.load, daemon=True, name="ears").start()  # Whisper грузится ~10 с
    if APP_MODE:
        asyncio.create_task(_watchdog())


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

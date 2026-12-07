"""Голос Гравиона: цепочка озвучки ElevenLabs → Microsoft (edge-tts) → Piper (локально).

Каждый следующий голос — запасной для предыдущего: если сервис не начал отдавать звук
вовремя, фраза уходит дальше по цепочке. Piper работает на самом ноутбуке и не зависит
от интернета, поэтому Гравион не промолчит. Короткие фразы кэшируются на диске."""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import sys
import time
import wave

import edge_tts
import httpx

from .config import ROOT, load_settings

CACHE_DIR = ROOT / "cache" / "tts"
PIPER_DIR = ROOT / "models" / "piper"
CACHE_MAX_CHARS = 90          # кэшируем только короткие частые фразы
KAZAKH_LETTERS = set("әғқңөұүһіӘҒҚҢӨҰҮҺІ")


def log(msg: str) -> None:
    line = f"  [{time.strftime('%H:%M:%S')}] {msg}"
    try:
        print(line, flush=True)
    except UnicodeEncodeError:  # консоль в cp1251 не знает казахских букв — запись в журнал не должна ронять ответ
        enc = getattr(sys.stdout, "encoding", None) or "ascii"
        print(line.encode(enc, "replace").decode(enc), flush=True)


def detect_lang(text: str) -> str:
    if any(ch in KAZAKH_LETTERS for ch in text):
        return "kk"
    latin = len(re.findall(r"[A-Za-z]", text))
    cyr = len(re.findall(r"[А-Яа-яЁё]", text))
    return "en" if latin > cyr else "ru"


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_#`>|~]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


# ---------------------------------------------------------------- ElevenLabs

_http: httpx.AsyncClient | None = None
_eleven_down_until = 0.0  # после ошибки квоты/ключа не дёргаем сервис какое-то время


def _client() -> httpx.AsyncClient:
    # одно соединение на всё время работы: не тратим время на рукопожатие TLS каждый раз
    global _http
    if _http is None:
        # read=6: если сервис замолчал, быстро переходим к запасному голосу
        # http2: все фразы идут по одному прогретому соединению — без лишних ~0,5 с на каждую
        # keepalive_expiry: по умолчанию httpx закрывает соединение через 5 с простоя,
        # и после паузы в разговоре первая фраза ждала лишние ~0,6 с на новое соединение
        _http = httpx.AsyncClient(http2=True, timeout=httpx.Timeout(connect=4, read=6, write=5, pool=5),
                                  limits=httpx.Limits(keepalive_expiry=300))
    return _http


def eleven_key() -> str:
    key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    return "" if not key or "ВСТАВЬ" in key else key


_eleven_slots: asyncio.Semaphore | None = None


def eleven_model(lang: str) -> str:
    """Модель ElevenLabs для языка: быстрая flash для ru/en, Eleven v3 для казахского (flash его не знает)."""
    cfg = load_settings()["elevenlabs"]
    return cfg.get("models", {}).get(lang, cfg["model"])


async def _eleven(text: str, lang: str):
    """ElevenLabs. На бесплатном тарифе одновременно можно ~2 запроса (иначе 429
    concurrent_limit_exceeded) — остальные фразы ждут своей очереди здесь."""
    global _eleven_down_until, _eleven_slots
    if _eleven_slots is None:
        _eleven_slots = asyncio.Semaphore(2)
    cfg = load_settings()["elevenlabs"]
    model = eleven_model(lang)
    v3 = model.startswith("eleven_v3")
    body = {
        "text": text, "model_id": model, "language_code": lang,
        # v3 (казахский) принимает стабильность только 0 / 0.5 / 1
        "voice_settings": {"stability": 0.5 if v3 else cfg["stability"],
                           "similarity_boost": cfg["similarity_boost"], "speed": cfg["speed"]},
    }
    first_wait = 8 if v3 else 4  # v3 качественнее, но первый звук приходит позже (~3 с)
    try:
        await asyncio.wait_for(_eleven_slots.acquire(), timeout=15)
    except asyncio.TimeoutError:
        raise RuntimeError("ElevenLabs: очередь слишком длинная") from None
    try:
        for attempt in range(3):
            async with _client().stream(
                "POST", f"https://api.elevenlabs.io/v1/text-to-speech/{cfg['voice_id']}/stream",
                params={"output_format": "mp3_44100_128"}, headers={"xi-api-key": eleven_key()}, json=body,
            ) as r:
                if r.status_code != 200:
                    detail = (await r.aread()).decode(errors="replace")[:200]
                    if "concurrent_limit" in detail and attempt < 2:
                        await asyncio.sleep(0.6)  # кто-то ещё говорит — подождём и повторим
                        continue
                    if r.status_code in (401, 402, 403) or "quota" in detail:
                        _eleven_down_until = time.monotonic() + 600  # ключ/квота — 10 минут не пробуем
                    raise RuntimeError(f"ElevenLabs {r.status_code}: {detail}")
                chunks = r.aiter_bytes()
                yield "audio/mpeg", await asyncio.wait_for(anext(chunks), timeout=first_wait)
                async for chunk in chunks:
                    yield "audio/mpeg", chunk
                return
    finally:
        _eleven_slots.release()


# ---------------------------------------------------------------- Microsoft (edge-tts)

_DONE = object()


async def _edge_try(text: str, voice: str, rate: str, pitch: str, q: asyncio.Queue) -> None:
    try:
        async for chunk in edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).stream():
            if chunk["type"] == "audio":
                await q.put(chunk["data"])
        await q.put(_DONE)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 — edge-tts бросает разные исключения
        await q.put(e)


async def _edge(text: str, lang: str):
    """Сервер Microsoft иногда молчит. Если звук не пошёл за 2 с — параллельно ещё одна попытка."""
    voices = load_settings()["voices"]
    cfg = voices.get(lang) or voices["ru"]
    tries: list[tuple[asyncio.Task, asyncio.Queue]] = []

    def launch() -> None:
        q: asyncio.Queue = asyncio.Queue()
        tries.append((asyncio.create_task(_edge_try(text, cfg["voice"], cfg["rate"], cfg["pitch"], q)), q))

    winner = None
    first = None
    t0 = time.monotonic()
    try:
        launch()
        while winner is None and time.monotonic() - t0 < 6:
            live = [q for _, q in tries if not getattr(q, "dead", False)]
            if not live:
                if len(tries) >= 3:
                    break
                launch()
                continue
            getters = {asyncio.ensure_future(q.get()): q for q in live}
            done, pending = await asyncio.wait(getters, timeout=2, return_when=asyncio.FIRST_COMPLETED)
            for g in pending:
                g.cancel()
            for g in done:
                q, item = getters[g], g.result()
                if isinstance(item, bytes):
                    if winner is None:
                        winner, first = q, item
                else:
                    q.dead = True
            if winner is None and not done and len(tries) < 3:
                launch()
        if winner is None:
            raise RuntimeError("Microsoft не отдал звук")
        for t, q in tries:
            if q is not winner:
                t.cancel()
        yield "audio/mpeg", first
        while True:
            item = await asyncio.wait_for(winner.get(), timeout=15)
            if not isinstance(item, bytes):
                return
            yield "audio/mpeg", item
    finally:
        for t, _ in tries:
            t.cancel()


# ---------------------------------------------------------------- Piper (локально)

_piper_voices: dict = {}


def _piper_voice(model: str):
    if model not in _piper_voices:
        from piper import PiperVoice  # тяжёлый импорт — только когда нужен

        _piper_voices[model] = PiperVoice.load(PIPER_DIR / f"{model}.onnx")
    return _piper_voices[model]


def _piper_wav(text: str, lang: str) -> bytes:
    from piper import SynthesisConfig

    cfgs = load_settings()["piper"]
    cfg = cfgs.get(lang) or cfgs["ru"]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        _piper_voice(cfg["model"]).synthesize_wav(
            text, wav, syn_config=SynthesisConfig(speaker_id=cfg.get("speaker"), length_scale=cfg.get("length_scale")))
    return buf.getvalue()


async def _piper(text: str, lang: str):
    yield "audio/wav", await asyncio.to_thread(_piper_wav, text, lang)


def preload_piper() -> None:
    """Загружаем локальные голоса заранее, чтобы запасной голос срабатывал мгновенно."""
    for cfg in load_settings()["piper"].values():
        try:
            _piper_voice(cfg["model"])
        except Exception as e:  # noqa: BLE001 — нет модели — просто не будет локального голоса
            log(f"Piper: не загрузил {cfg['model']} ({e.__class__.__name__})")


# ---------------------------------------------------------------- цепочка


PROVIDERS = {"elevenlabs": _eleven, "edge": _edge, "piper": _piper}


def chain(lang: str) -> list[str]:
    from . import net

    if not net.is_online():
        return ["piper"]  # без интернета облачные голоса только тратили бы время на таймауты
    s = load_settings()
    out = []
    for name in s.get("tts_order", ["edge", "piper"]):
        if name == "elevenlabs" and (not eleven_key() or lang not in s["elevenlabs"]["languages"]
                                     or time.monotonic() < _eleven_down_until):
            continue
        if name == "piper" and lang not in s.get("piper", {}):
            continue
        out.append(name)
    return out


def _cache_path(text: str, lang: str, provider: str) -> str:
    s = load_settings()
    # из настроек ElevenLabs в подпись идёт только то, что меняет звук этой фразы
    # (иначе новый язык в списке обнулил бы кэш всех остальных)
    e = {k: v for k, v in (s.get("elevenlabs") or {}).items() if k not in ("languages", "models")}
    if provider == "elevenlabs" and (s.get("elevenlabs") or {}).get("models", {}).get(lang):
        e["model"] = s["elevenlabs"]["models"][lang]
    sig = json.dumps({"p": provider, "t": text, "l": lang, "e": e, "v": s.get("voices"),
                      "pi": s.get("piper")}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(sig.encode()).hexdigest()


def _cache_find(text: str, lang: str):
    # только кэш основного голоса: иначе фраза, однажды озвученная запасным голосом
    # (пока основной был недоступен), так и звучала бы им дальше
    for provider in chain(lang)[:1]:
        h = _cache_path(text, lang, provider)
        for ext, mime in ((".mp3", "audio/mpeg"), (".wav", "audio/wav")):
            p = CACHE_DIR / (h + ext)
            if p.exists():
                return mime, p.read_bytes()
    return None


async def speak_stream(text: str, lang: str | None = None, cache: bool = False):
    """Отдаёт (тип, кусок звука) по мере готовности. Тип одинаковый для всей фразы.
    cache=True — сохранить на диск даже длинную фразу (постоянный текст, например презентация)."""
    text = clean_for_speech(text)
    if not text:
        return
    lang = lang or detect_lang(text)
    short = cache or len(text) <= CACHE_MAX_CHARS
    if short and (hit := _cache_find(text, lang)):
        yield hit
        return
    t0 = time.monotonic()
    for name in chain(lang):
        got: list[bytes] = []
        mime = "audio/mpeg"
        try:
            async for mime, chunk in PROVIDERS[name](text, lang):
                if not got:
                    log(f"голос {name}: первый звук через {time.monotonic() - t0:.1f} с")
                got.append(chunk)
                yield mime, chunk
        except Exception as e:  # noqa: BLE001 — любой сбой сервиса: идём к следующему голосу
            if got:
                return  # звук уже идёт — середину другим голосом не продолжить
            log(f"голос {name}: не вышло ({e.__class__.__name__}: {str(e)[:120]})")
            continue
        if got:
            if short:
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                ext = ".wav" if mime == "audio/wav" else ".mp3"
                (CACHE_DIR / (_cache_path(text, lang, name) + ext)).write_bytes(b"".join(got))
            return
    log("голос: ни один сервис не озвучил фразу")


_last_warm = [0.0]


async def warm_connection() -> None:
    """Открывает соединение с сервисом голоса заранее (без озвучки — символы не тратятся)."""
    if time.monotonic() - _last_warm[0] < 40:
        return
    _last_warm[0] = time.monotonic()
    try:
        if "elevenlabs" in chain("ru"):
            await _client().get("https://api.elevenlabs.io/v1/models", headers={"xi-api-key": eleven_key()})
        else:
            async for _ in _edge("Да.", "ru"):
                pass
    except Exception:  # noqa: BLE001 — прогрев необязателен
        pass


async def stream(text: str, lang: str | None = None):
    """Совместимость: только байты звука."""
    async for _, chunk in speak_stream(text, lang):
        yield chunk

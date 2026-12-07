"""Уши Гравиона: распознавание речи прямо на этом компьютере.

Браузер присылает звук микрофона (16 кГц) по WebSocket. Детектор речи Silero находит,
где фраза началась и закончилась, а Whisper (на видеокарте, если есть) превращает её
в текст. Интернет не нужен; звук никуда не уходит с компьютера."""
from __future__ import annotations

import os
import re
import site
import threading
import time
from pathlib import Path

import numpy as np

from .config import ROOT
from .voice import log

SR = 16000
CHUNK = 512        # столько сэмплов (32 мс) детектор речи смотрит за раз
CONTEXT = 64
START_PROB = 0.5   # начало речи
END_PROB = 0.35    # тишина
END_SILENCE_MS = 650   # столько тишины — фраза закончилась
MIN_SPEECH_MS = 300    # короче — кашель, щелчок
MAX_SPEECH_S = 15
PREROLL_MS = 300       # начало фразы, сказанное до срабатывания детектора, не теряем

# Подсказка Whisper: редкие слова, которые он должен знать
PROMPT = "Гравион, Махамбет, Сэр. Гравион, открой YouTube. Гравион, какая погода в Алматы?"

# На тишине и шуме Whisper «повторяет» подсказку — такой текст без настоящего голоса выбрасываем
PROMPT_SENTENCES = {re.sub(r"[^\w ]", "", x).strip().lower() for x in re.split(r"[.?!]", PROMPT) if x.strip()}

# Whisper на тишине и шуме иногда «дописывает» фразы из субтитров — их выбрасываем
HALLUCINATIONS = re.compile(
    r"(продолжение следует|субтитры (сделал|создавал|подогнал|делал)|редактор субтитров|корректор|"
    r"спасибо за просмотр|подписывайтесь на канал|ставьте лайк|dimatorzok|amara\.org|"
    r"thank you for watching|субтитры подготовлены)", re.I)


def _add_cuda_dlls() -> None:
    """Библиотеки CUDA установлены как pip-пакеты nvidia-* — показываем Windows, где они."""
    dirs = site.getsitepackages() + [site.getusersitepackages()]
    for sp in dirs:
        for sub in ("nvidia/cublas/bin", "nvidia/cudnn/bin", "nvidia/cuda_nvrtc/bin"):
            d = Path(sp) / sub
            if d.exists():
                try:
                    os.add_dll_directory(str(d))
                except OSError:
                    pass
                os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


class Ears:
    """Модель Whisper — одна на весь сервер. Загружается в фоне при запуске."""

    def __init__(self) -> None:
        self.model = None
        self.device = None
        self.status = "loading"
        self.lock = threading.Lock()  # видеокарта распознаёт по одной фразе за раз
        self.vad_path = None

    # Модели по порядку предпочтения: (имя, устройство, точность). Первая, что загрузилась
    # и прошла самопроверку, — работает. Сборка mobiuslabs turbo на ctranslate2 4.9 выдаёт мусор.
    CANDIDATES = [
        ("deepdml/faster-whisper-large-v3-turbo-ct2", "cuda", "int8_float16", "GPU"),
        ("small", "cuda", "float16", "GPU"),
        ("small", "cpu", "int8", "CPU"),
    ]

    def _self_test(self) -> bool:
        """Озвучиваем контрольную фразу локальным голосом и распознаём её: модель должна вернуть
        осмысленный русский текст, а не набор чужих символов."""
        import io
        import wave

        from .voice import _piper_wav

        wav = _piper_wav("Привет, это проверка слуха.", "ru")
        with wave.open(io.BytesIO(wav)) as w:
            sr = w.getframerate()
            a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        a = np.interp(np.linspace(0, len(a) - 1, int(len(a) * SR / sr)), np.arange(len(a)), a).astype(np.float32)
        text = self._transcribe(a, "ru").lower()
        letters = re.findall(r"\w", text)
        cyr = sum(1 for ch in letters if "а" <= ch <= "я" or ch == "ё")
        ok = len(letters) >= 5 and cyr / len(letters) > 0.8 and len(text) < 80
        log(f"уши: самопроверка «{text[:60]}» — {'ок' if ok else 'мусор'}")
        return ok

    def load(self) -> None:
        try:
            _add_cuda_dlls()
            import faster_whisper
            from faster_whisper import WhisperModel

            self.vad_path = Path(faster_whisper.__file__).parent / "assets" / "silero_vad_v6.onnx"
            root = str(ROOT / "models" / "whisper")
            for name, device, compute, label in self.CANDIDATES:
                try:
                    self.model = WhisperModel(name, device=device, compute_type=compute, download_root=root)
                    self.device = label
                    if self._self_test():
                        self.status = "ready"
                        log(f"уши готовы: Whisper {name} на {label}")
                        return
                except Exception as e:  # noqa: BLE001 — нет видеокарты/модели: пробуем следующую
                    log(f"уши: {name} на {label} не вышло ({e.__class__.__name__}: {str(e)[:100]})")
                self.model = None
            self.status = "off"
            log("уши: ни одна модель не прошла проверку — остаётся распознавание Chrome")
        except Exception as e:  # noqa: BLE001 — без своих ушей работает распознавание Chrome
            self.status = "off"
            log(f"уши: не загрузились ({e.__class__.__name__}: {e}) — остаётся распознавание Chrome")

    def _transcribe(self, audio: np.ndarray, lang: str) -> str:
        segments, _ = self.model.transcribe(
            audio, language=lang if lang in ("ru", "kk", "en") else None, beam_size=1,
            initial_prompt=PROMPT, condition_on_previous_text=False, without_timestamps=True,
            vad_filter=False, no_speech_threshold=0.6, log_prob_threshold=-1.0,
        )
        parts = []
        for s in segments:
            if s.no_speech_prob > 0.6 and s.avg_logprob < -0.8:
                continue  # Whisper сам сомневается, что это речь
            parts.append(s.text.strip())
        text = " ".join(parts).strip()
        if HALLUCINATIONS.search(text) or text.strip(" .,!?…") == PROMPT.strip(" .,!?"):
            return ""
        return text

    def transcribe(self, audio: np.ndarray, lang: str, voiced_ms: int | None = None) -> str:
        with self.lock:
            text = self._transcribe(audio, lang)
        # текст = фраза из подсказки, а голоса почти не было → это эхо подсказки, а не речь
        norm = re.sub(r"[^\w ]", "", text).strip().lower()
        if voiced_ms is not None and voiced_ms < 800 and norm in PROMPT_SENTENCES:
            return ""
        return text


EARS = Ears()


class Listener:
    """Одно подключение микрофона: детектор речи + сбор фразы + режим рации (Ctrl+Пробел)."""

    def __init__(self) -> None:
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = opts.intra_op_num_threads = 1
        opts.log_severity_level = 4
        self.vad = ort.InferenceSession(str(EARS.vad_path), providers=["CPUExecutionProvider"], sess_options=opts)
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros((1, 1, 128), dtype=np.float32)
        self.context = np.zeros(CONTEXT, dtype=np.float32)
        self.pending = np.zeros(0, dtype=np.float32)
        self.preroll: list[np.ndarray] = []
        self.speech: list[np.ndarray] = []
        self.in_speech = False
        self.silence_ms = 0
        self.voiced = 0  # сколько кусков (по 32 мс) в текущей фразе были голосом
        self.max_prob = 0.0  # для журнала: насколько похоже на речь было самое «громкое» место
        self.ptt = False
        self.ptt_audio: list[np.ndarray] = []
        self.lang = "ru"

    def _prob(self, chunk: np.ndarray) -> float:
        row = np.concatenate([self.context, chunk])[None, :]
        out, self.h, self.c = self.vad.run(None, {"input": row, "h": self.h, "c": self.c})
        self.context = chunk[-CONTEXT:]
        return float(np.asarray(out).reshape(-1)[0])

    def feed(self, pcm16: bytes) -> list[dict]:
        """Новый кусок звука. Возвращает события: начало речи и готовые фразы (для распознавания)."""
        events: list[dict] = []
        audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        if self.ptt:
            self.ptt_audio.append(audio)
            return events
        self.pending = np.concatenate([self.pending, audio])
        while len(self.pending) >= CHUNK:
            chunk, self.pending = self.pending[:CHUNK], self.pending[CHUNK:]
            p = self._prob(chunk)
            self.max_prob = max(self.max_prob, p)
            if not self.in_speech:
                self.preroll = (self.preroll + [chunk])[-int(PREROLL_MS / 32):]
                if p > START_PROB:
                    self.in_speech = True
                    self.silence_ms = 0
                    self.voiced = 1
                    self.speech = list(self.preroll)
                    events.append({"type": "speech_start"})
                continue
            self.speech.append(chunk)
            self.voiced += p > START_PROB
            self.silence_ms = self.silence_ms + 32 if p < END_PROB else 0
            dur = len(self.speech) * 32
            if self.silence_ms >= END_SILENCE_MS or dur >= MAX_SPEECH_S * 1000:
                self.in_speech = False
                speech_ms = dur - self.silence_ms
                audio_seg = np.concatenate(self.speech)
                self.speech, self.preroll = [], []
                events.append({"type": "speech_end"})
                if speech_ms >= MIN_SPEECH_MS:
                    events.append({"type": "segment", "audio": audio_seg, "voiced_ms": self.voiced * 32})
        return events

    def ptt_start(self) -> None:
        self.ptt = True
        self.ptt_audio = []
        self.in_speech = False
        self.speech, self.preroll = [], []

    def ptt_stop(self) -> tuple[np.ndarray, int] | None:
        """Рация отпущена: весь записанный звук + сколько в нём было голоса."""
        self.ptt = False
        if not self.ptt_audio:
            return None
        audio = np.concatenate(self.ptt_audio)
        self.ptt_audio = []
        if len(audio) < SR * 0.3:
            return None
        voiced = sum(self._prob(audio[i:i + CHUNK]) > START_PROB for i in range(0, len(audio) - CHUNK + 1, CHUNK))
        return (audio, voiced * 32) if voiced >= 5 else None  # меньше 160 мс голоса — ничего не сказали

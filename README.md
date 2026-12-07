<p align="center">
  <img src="assets/gravion.png" width="120" alt="Gravion icon">
</p>

<h1 align="center">GRAVION</h1>

<p align="center">
  A personal voice AI assistant for Windows — with a black-hole HUD, streaming speech,<br>
  long-term memory, PC control, and a full offline mode.
</p>

<p align="center">
  <b>Russian · Kazakh · English</b> &nbsp;|&nbsp; Python · FastAPI · JavaScript · Canvas &nbsp;|&nbsp;
  Claude · Whisper · ElevenLabs · Ollama
</p>

<p align="center"><a href="README.ru.md">Инструкция на русском →</a></p>

---

![Gravion HUD](docs/screenshots/04_conversation.png)

> *“They named me Gravion because I attract answers the way gravity does.”*

Gravion is a JARVIS-style assistant I built as a personal project: you talk to it, it answers by voice in about **two seconds**, it can open apps, set reminders, search the web, look at your screen and remember what matters to you — and when the internet goes down, it **keeps working on the laptop’s own GPU**.

## Highlights

- **~2 s voice response.** Claude’s reply is streamed and cut into sentences; the first sentence is already being spoken while the rest is still being written. Measured end-to-end (Enter → first audio): 4–15 s before streaming, **2.2–2.6 s** after.
- **Local ears.** Speech recognition runs on the laptop: Silero VAD finds where a phrase starts and ends, **Whisper large-v3-turbo on an RTX 3050** turns it into text in ~0.4 s. The wake word is matched by *sound*, not spelling, so “Гравиан”, “гравий он” or “Кравион” still wake it — 44/44 on the test set.
- **Never silent.** Each sentence goes through a voice chain — ElevenLabs → Microsoft neural voices → local Piper — with hedged parallel requests, a disk cache, and HTTP/2 keep-alive (first audio 0.4–0.5 s).
- **Offline mode.** A connectivity watchdog switches the brain to a local **Qwen 3 4B** via Ollama (100 % on GPU next to Whisper, 1–2 s answers) and the voice to Piper — and announces it out loud. When the network returns, it switches back.
- **29 tools.** Apps, sites, folders, volume and media keys, screenshots, a screen-reading tool (vision), clipboard, YouTube playback, weather, exchange rates, built-in web search, timers, tasks, persistent reminders with Windows toast notifications, long-term memory, guest mode and a scripted self-presentation.
- **Safety by design.** Shutdown/restart require a *separate* spoken “yes” — enforced on the server, not just in the prompt. The API listens on 127.0.0.1 only and every request carries a per-page token, so a random website can’t drive the PC. Personal data (memory, tasks) stays local and is hidden from guests.
- **A HUD with character.** A Canvas black hole with an accretion disk, gravitational lensing of the starfield and Doppler beaming. It breathes with your voice while listening, burns with plasma arcs while thinking and pulses to its own voice while speaking.

| Boot | Thinking |
|---|---|
| ![Boot animation](docs/screenshots/01_boot.png) | ![Thinking state](docs/screenshots/05_thinking.png) |

## Architecture

```
┌──────────────── Gravion window (Chrome app mode) ────────────────┐
│ Canvas HUD · mic → AudioWorklet → 16 kHz PCM ─────┐               │
│ sentence queue ← NDJSON stream ←───────┐          │ WebSocket     │
└────────────────────────────────────────┼──────────┼───────────────┘
                                         │          ▼
┌──────────────── Python server (FastAPI, 127.0.0.1) ───────────────┐
│ ears.py    Silero VAD + Whisper (GPU) → text                     │
│ brain.py   Claude Sonnet, streaming, tool loop, prompt cache     │
│ local_brain.py   Qwen 3 4B via Ollama when offline               │
│ voice.py   ElevenLabs → Microsoft → Piper, cache, HTTP/2         │
│ pc.py      Windows control, weather, screen, clipboard, toasts   │
│ memory.py · planner.py · greetings.py · net.py · demo.py         │
└──────────────────────────────────────────────────────────────────┘
```

**How a turn flows.** Speech → VAD segment → Whisper text → fuzzy wake-word match → `POST /api/chat` → Claude streams tokens → a sentence splitter emits the first sentence immediately (later ones grouped into ~100-char chunks) → each sentence starts TTS on the server right away and is buffered → the browser plays the queue gaplessly. Speaking about to start? The server already pre-warmed Claude’s prompt cache and the TTS connection while you were still talking.

## Engineering notes

Things that broke, and what fixed them:

- **`load()` cancels a queued `pause` event.** Stopping speech with `pause()` + `load()` left a promise waiting forever, so the queue silently hung. Now playback also resolves on `emptied`/`abort` — but only when the speech was actually interrupted (a new `src` fires `emptied` too).
- **Free-tier ElevenLabs allows ~2 concurrent requests.** A 9-step presentation triggered 429s and tripped a circuit breaker. An `asyncio.Semaphore` queues requests instead; only auth/quota errors open the breaker.
- **One Whisper turbo build produced garbage** (Hangul tokens) with ctranslate2 4.9 on both GPU and CPU. After isolating features → tokenizer → a smaller model, another build worked. Now every launch runs a **self-test** (Piper speaks a known phrase, Whisper must transcribe it) and falls back down a model list automatically.
- **Whisper hallucinates its own prompt on silence.** Text that equals a prompt sentence is dropped unless the VAD measured ≥ 0.8 s of real voice.
- **A “thinking” Qwen variant narrated its reasoning** — which would have been read aloud. Switched to the instruct build; `/no_think` is added for thinking variants.
- **Ollama reloaded the model on the first real request** because the warm-up used different options. Same `num_ctx` + tools in both → first offline answer 6.6 s → 3.5 s.
- `\b` in JavaScript regexes doesn’t understand Cyrillic; the stop-word matcher uses a lookahead instead.

## Running it

Windows 10/11, Python 3.12+, Chrome or Edge. An NVIDIA GPU is optional (Whisper falls back to CPU).

```bat
install.bat          :: Python dependencies
copy .env.example .env   :: then add ANTHROPIC_API_KEY (and optionally ELEVENLABS_API_KEY)
start.bat            :: or launch.pyw for the app window
```

Without an API key Gravion runs in a rule-based **demo mode** (Russian and Kazakh commands). For offline mode install [Ollama](https://ollama.com) and run `ollama pull qwen3:4b-instruct`. Whisper and Piper models are downloaded on first use.

## Project layout

```
server/   brain · local_brain · ears · voice · pc · memory · planner · greetings · net · demo · main
web/      index.html · style.css · app.js (UI, speech queue, ears) · singularity.js (black hole) · ears-worklet.js
config/   personality.md · personality_offline.md · creator.md · settings.json
```

The assistant’s character, voices, cities, apps and projects live in `config/` — no code changes needed to make it someone else’s.

---

<p align="center">Built by <b>Makhambet</b> · Almaty, 2026</p>

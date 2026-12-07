/* GRAVION — логика интерфейса: голос, слово-активатор, разговор, панели. */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const TOKEN = document.querySelector('meta[name="gravion-token"]').content;
  const core = new window.Singularity($("space"));

  const store = {
    get(k, d) { try { const v = localStorage.getItem("gravion:" + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem("gravion:" + k, JSON.stringify(v)); } catch { /* приватный режим */ } },
  };

  // режим «Стенд» (F2): показ на выставке — см. блок «Стенд» ниже
  let showMode = store.get("show", false);

  // ------------------------------------------------------------ API
  async function api(path, opts = {}) {
    const res = await fetch(path, {
      ...opts,
      headers: { "Content-Type": "application/json", "X-Gravion-Token": TOKEN, ...(opts.headers || {}) },
    });
    if (!res.ok) throw new Error(`${path}: ${res.status}`);
    return res;
  }

  // ------------------------------------------------------------ состояние UI
  const LABELS = {
    idle: ["ОЖИДАНИЕ", ""],
    listening: ["СЛУШАЮ", "Говорите…"],
    awake: ["СЛУШАЮ, СЭР", "Говорите команду"],
    thinking: ["ОБРАБОТКА", "Гравион думает…"],
    speaking: ["ОТВЕЧАЮ", "Нажмите на ядро или Esc, чтобы прервать"],
  };
  let uiState = "idle";
  function setState(s, hint) {
    uiState = s;
    document.body.dataset.state = s;
    core.setState(s);
    $("status-label").textContent = LABELS[s][0];
    $("status-hint").textContent = hint ?? (s === "idle" ? idleHint() : showMode ? "" : LABELS[s][1]);
  }
  function idleHint() {
    if (showMode) return "";  // на стенде подсказки гостям не нужны
    if (!SR) return "Голосовой ввод работает в Chrome или Edge. Можно писать текстом.";
    if (!wakeEnabled) return "Включите микрофон или удерживайте Ctrl+Пробел";
    return earsOn ? `Скажите «Гравион…» · слышу сам (${earsDevice || "Whisper"})` : "Скажите «Гравион…»";
  }

  function subtitle(text, interim = false) {
    const el = $("subtitle");
    el.textContent = text || "";
    el.classList.toggle("interim", interim);
  }

  // ------------------------------------------------------------ журнал
  const esc = (s) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  function md(text) {
    const blocks = [];
    let html = esc(text).replace(/```(\w*)\n?([\s\S]*?)```/g, (_, __, code) => {
      blocks.push(`<pre>${code.trim()}</pre>`);
      return `\u0000${blocks.length - 1}\u0000`;
    });
    html = html
      .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/^#{1,4}\s*(.+)$/gm, "<b>$1</b>");
    const out = [];
    let list = null;
    for (const line of html.split("\n")) {
      const m = line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)/);
      if (m) { (list ??= []).push(`<li>${m[1]}</li>`); continue; }
      if (list) { out.push(`<ul>${list.join("")}</ul>`); list = null; }
      if (line.trim()) out.push(`<p>${line}</p>`);
    }
    if (list) out.push(`<ul>${list.join("")}</ul>`);
    return out.join("").replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[+i]);
  }

  function addMessage(who, text, actions = []) {
    const log = $("log");
    log.querySelector(".log-empty")?.remove();
    const el = document.createElement("div");
    el.className = `msg ${who}`;
    const name = who === "user" ? (currentGuest ? currentGuest.toUpperCase() : "ВЫ") : "ГРАВИОН";
    el.innerHTML = `<div class="msg-who">${esc(name)}</div><div class="msg-body">${md(text)}</div>`;
    if (actions.length) {
      const chips = document.createElement("div");
      chips.className = "chips";
      for (const a of actions) {
        const c = document.createElement("span");
        c.className = "chip" + (a.ok ? "" : " fail");
        c.textContent = (a.ok ? "✓ " : "✕ ") + a.label;
        c.title = a.detail;
        chips.appendChild(c);
      }
      el.appendChild(chips);
    }
    log.appendChild(el);
    log.scrollTop = log.scrollHeight;
  }

  let currentGuest = null;
  function setGuest(name) {
    const changed = (name || null) !== currentGuest;
    currentGuest = name || null;
    $("guest-badge").hidden = !currentGuest;
    $("guest-name").textContent = currentGuest || "";
    if (changed && typeof renderPanel === "function") renderPanel();  // память прячется при госте
  }

  // ------------------------------------------------------------ голос (озвучка)
  const audio = $("voice");
  let audioCtx = null, analyser = null, levelData = null;
  function ensureAudioGraph() {
    if (audioCtx) return;
    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    const src = audioCtx.createMediaElementSource(audio);
    analyser = audioCtx.createAnalyser();
    analyser.fftSize = 512;
    levelData = new Uint8Array(analyser.fftSize);
    src.connect(analyser);
    analyser.connect(audioCtx.destination);
    const rms = (an, data) => {
      an.getByteTimeDomainData(data);
      let sum = 0;
      for (const v of data) { const x = (v - 128) / 128; sum += x * x; }
      return Math.sqrt(sum / data.length);
    };
    (function meter() {
      if (!audio.paused) {
        core.setLevel(Math.min(1, rms(analyser, levelData) * 4));
      } else if (micAnalyser && (uiState === "listening" || uiState === "awake")) {
        core.setLevel(Math.min(1, rms(micAnalyser, micData) * 7));  // ядро «дышит» твоим голосом
      } else core.setLevel(0);
      requestAnimationFrame(meter);
    })();
  }

  // Chrome разрешает звук только после действия пользователя. Аудио-движок
  // (для пульсации ядра) включаем на любом клике или нажатии клавиши.
  function unlockAudio() {
    try {
      ensureAudioGraph();
      if (audioCtx.state !== "running") audioCtx.resume();
    } catch { /* без движка — голос пойдёт напрямую */ }
  }
  addEventListener("pointerdown", unlockAudio, { capture: true });
  addEventListener("keydown", unlockAudio, { capture: true });

  // ------------------------------------------------------------ очередь речи
  // Гравион говорит фразами: каждая играет, как только готова, следующая — сразу за ней.
  let speakToken = 0;
  let player = audio;      // текущий проигрыватель (обычно — через аудио-движок)
  const queue = [];        // {audioId, text, lang, filler}
  let pumping = false;     // идёт проигрывание очереди
  let streamOpen = false;  // ответ ещё приходит с сервера
  let wakePump = null;     // разбудить очередь, когда придёт новая фраза
  let blockedHint = null;

  // Запасной голос: встроенный синтез речи браузера/Windows — если все голоса сервера подвели.
  const LANG_CODES = { ru: "ru-RU", kk: "kk-KZ", en: "en-GB" };
  function browserSpeak(text, lang, my) {
    return new Promise((resolve) => {
      if (!window.speechSynthesis || !text || my !== speakToken) return resolve();
      const code = LANG_CODES[lang] || "ru-RU";
      const voices = speechSynthesis.getVoices();
      const u = new SpeechSynthesisUtterance(text);
      u.lang = code;
      // Гравион — мужчина: сначала ищем мужской голос, потом любой на этом языке
      const same = voices.filter((v) => v.lang === code || v.lang.startsWith(code.slice(0, 2)));
      u.voice = same.find((v) => /pavel|dmitr|daulet|ryan|george|male|мужск/i.test(v.name)) || same[0] || null;
      u.rate = 0.95;
      // у Chrome бывает, что синтез забывает сообщить о конце фразы — страхуемся таймером
      const guard = setTimeout(resolve, 3000 + text.length * 110);
      const poll = setInterval(() => { if (my !== speakToken) { speechSynthesis.cancel(); finish(); } }, 200);
      const finish = () => { clearTimeout(guard); clearInterval(poll); resolve(); };
      u.onend = u.onerror = finish;
      speechSynthesis.cancel();
      speechSynthesis.speak(u);
    });
  }

  const VOICE_WAIT_MS = 7000;  // столько ждём звук от сервера, потом говорим запасным голосом
  async function playOne(item, my) {
    unlockAudio();
    if (audioCtx && audioCtx.state !== "running") {
      await Promise.race([audioCtx.resume(), new Promise((r) => setTimeout(r, 300))]);
    }
    // если движок так и не запустился, через него будет тишина — играем напрямую
    player = audioCtx && audioCtx.state === "running" ? audio : new Audio();
    let started = false;
    const deadline = Date.now() + VOICE_WAIT_MS;
    for (let attempt = 0; item.audioId && attempt < 2 && my === speakToken && Date.now() < deadline; attempt++) {
      player.src = `/api/voice/${encodeURIComponent(item.audioId)}?token=${encodeURIComponent(TOKEN)}&try=${attempt}`;
      const done = new Promise((resolve) => {
        player.onended = () => resolve(started ? "ok" : "error");
        player.onpause = () => resolve(started ? "ok" : "timeout");
        // остановка делает pause() и сразу load(), а load() по стандарту отменяет уже
        // запланированное событие pause — поэтому ловим и события самого load()
        // (но смена фразы тоже шлёт emptied — поэтому учитываем их, только если речь действительно прервали)
        player.onemptied = player.onabort = () => { if (my !== speakToken) resolve(started ? "ok" : "timeout"); };
        player.onerror = () => resolve(player.currentTime > 0.3 ? "ok" : "error");
      });
      player.onplaying = () => {
        if (!started && my === speakToken) core.shockwave();
        started = true;
      };
      const timer = setTimeout(() => { if (!started) player.pause(); }, Math.max(0, deadline - Date.now()));
      try {
        await player.play();
      } catch (e) {
        if (e.name === "NotAllowedError") { clearTimeout(timer); return "blocked"; }
      }
      const result = await done;
      clearTimeout(timer);
      if (result === "ok") return "ok";
      if (result === "timeout") break;
    }
    if (my !== speakToken) return "stopped";
    if (player.getAttribute("src")) { player.removeAttribute("src"); player.load(); }
    if (item.filler) return "ok";  // заглушку запасным голосом не повторяем
    console.warn("Голос сервера не ответил — говорю запасным голосом");
    await browserSpeak(item.text, item.lang, my);
    return "ok";
  }

  // Один проигрыватель очереди на всё время. Если Гравиона прервали и сразу дали новые фразы,
  // он не останавливается, а просто переходит к ним (иначе новая фраза могла бы не прозвучать).
  let pumpPromise = null;
  function pump() {
    if (pumpPromise) return pumpPromise;
    pumping = true;
    // микрофон слушает и во время речи, но реагирует только на «стоп» (см. checkBargeIn)
    paused = false;
    if (wakeEnabled) startWake();
    pumpPromise = (async () => {
      try {
        for (;;) {
          const my = speakToken;
          const item = queue.shift();
          if (!item) {
            console.debug("[gravion] очередь пуста, streamOpen =", streamOpen);
            if (!streamOpen) break;
            // фраз пока нет, а ответ ещё идёт (например, Гравион выполняет действие)
            setState("thinking");
            await new Promise((r) => { wakePump = r; });
            continue;
          }
          console.debug("[gravion] играю", item.text || "(заглушка)");
          if (item.text) subtitle(item.text);
          setState("speaking");
          lastBlocked = false;
          if ((await playOne(item, my)) === "blocked") {
            lastBlocked = true;
            blockedHint = "Chrome заблокировал звук — нажмите в любом месте страницы";
            queue.length = 0;
            break;
          }
        }
      } finally {
        pumping = false;
        pumpPromise = null;
        if (!streamOpen) finishSpeaking();
      }
    })();
    return pumpPromise;
  }

  let lastBlocked = false;
  function enqueue(item) {
    queue.push(item);
    wakePump?.();
    wakePump = null;
    return pump();
  }

  // договорил: снова слушаем, а несколько секунд — даже без слова «Гравион»
  function finishSpeaking() {
    const hint = blockedHint;
    blockedHint = null;
    lastSpeakEnd = Date.now();
    restartRecognition();  // сбрасываем «эхо» его собственного голоса
    if (!hint && wakeEnabled && SR && !showMode) {
      awakeUntil = Date.now() + FOLLOW_UP_MS;
      setState("awake", "Можете продолжать…");
      clearTimeout(followUpTimer);
      followUpTimer = setTimeout(() => {
        if (uiState === "awake" && Date.now() >= awakeUntil) setState("idle");
      }, FOLLOW_UP_MS + 100);
    } else {
      setState("idle", hint || undefined);
    }
  }
  const FOLLOW_UP_MS = 7000;
  let followUpTimer = null;

  // одна фраза вне разговора (таймер, приветствие)
  // Фраза вне разговора (приветствие, напоминание, таймер, шаг презентации).
  // Если Гравион сейчас отвечает — не перебиваем его, а ставим фразу в очередь следом.
  function speak(audioId, text, lang) {
    if (!busy && !pumping) {
      stopSpeaking();
      streamOpen = false;
    }
    return enqueue({ audioId, text, lang });
  }

  function stopSpeaking() {
    speakToken++;
    queue.length = 0;
    wakePump?.();
    wakePump = null;
    try { window.speechSynthesis?.cancel(); } catch { /* нет синтеза */ }
    for (const p of new Set([audio, player])) {
      if (!p.paused) p.pause();
      if (p.getAttribute("src")) { p.removeAttribute("src"); p.load(); }  // обрываем поток
    }
  }

  // ------------------------------------------------------------ прогрев
  // Как только пользователь начал говорить или печатать, будим Claude и голос:
  // пока он договаривает, соединения уже готовы.
  let lastWarm = 0;
  function warmUp() {
    if (Date.now() - lastWarm < 60000) return;
    lastWarm = Date.now();
    api("/api/warm", { method: "POST" }).catch(() => {});
  }

  // ------------------------------------------------------------ разговор
  let busy = false;
  let sendSeq = 0;  // номер текущего разговора
  const FILLER_MS = 2000;  // если за это время нет ни одной фразы — «Секунду, Сэр»
  async function send(text) {
    text = text.trim();
    if (!text || busy) return;
    busy = true;
    const mySend = ++sendSeq;
    clearTimeout(silenceTimer);
    awakeUntil = 0;
    pauseRecognition();
    stopSpeaking();
    const my = speakToken;
    const lang = recLang.slice(0, 2);
    addMessage("user", text);
    subtitle("");
    setState("thinking");
    streamOpen = true;
    let gotSpeech = false;
    const fillerTimer = setTimeout(async () => {
      if (gotSpeech || my !== speakToken) return;
      try {
        const r = await (await api(`/api/filler?lang=${lang}`)).json();
        if (!gotSpeech && my === speakToken) enqueue({ audioId: r.audio_id, text: "", lang, filler: true });
      } catch { /* без заглушки */ }
    }, FILLER_MS);
    try {
      const res = await api("/api/chat", { method: "POST", body: JSON.stringify({ text, lang }) });
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let nl;
        while ((nl = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, nl).trim();
          buf = buf.slice(nl + 1);
          if (!line) continue;
          if (my !== speakToken) { console.debug("[gravion] событие пропущено: разговор прерван", line.slice(0, 80)); continue; }
          const ev = JSON.parse(line);
          console.debug("[gravion] событие", ev.type, ev.text || "");
          if (ev.type === "speech") {
            if (!gotSpeech) {
              gotSpeech = true;
              // заглушка ещё не заиграла, а ответ уже есть — она не нужна
              for (let i = queue.length - 1; i >= 0; i--) if (queue[i].filler) queue.splice(i, 1);
            }
            enqueue({ audioId: ev.audio_id, text: ev.text, lang: ev.lang });
          } else if (ev.type === "done") {
            setGuest(ev.guest);
            addMessage("gravion", ev.display, ev.actions);
            for (const t of ev.timers || []) addTimer(t.seconds, t.label, ev.lang);
            if (ev.presentation) wantPresentation = true;
          }
        }
      }
    } catch (e) {
      console.error(e);
      addMessage("gravion", "Связь с сервером потеряна. Проверьте, что Гравион запущен.");
    } finally {
      clearTimeout(fillerTimer);
      busy = false;
      if (mySend === sendSeq) {
        // ответ пришёл целиком (или его прервали) — очередь больше ничего не ждёт
        streamOpen = false;
        wakePump?.();
        wakePump = null;
        if (!pumping) finishSpeaking();
      }
      if (wantPresentation) {
        wantPresentation = false;
        // дождёмся, пока Гравион договорит «С удовольствием», и начнём
        (pumpPromise || Promise.resolve()).then(runPresentation);
      }
    }
  }

  // ------------------------------------------------------------ презентация
  // Гравион по шагам рассказывает о себе и подсвечивает то, о чём говорит.
  let wantPresentation = false;
  let presenting = false;
  const SPOTS = {
    system: () => document.querySelector(".panel-left .card"),
    notes: () => $("notes-card"),
    command: () => document.querySelector(".command"),
    log: () => document.querySelector(".card-log"),
    core: () => null,
  };
  async function runPresentation() {
    if (presenting) return;
    presenting = true;
    try {
      const { steps } = await (await api("/api/presentation")).json();
      for (const st of steps) {
        if (!presenting) break;
        const el = SPOTS[st.spot]?.();
        el?.classList.add("spotlight");
        if (st.spot === "core") core.shockwave();
        await speak(st.audio_id, st.text, st.lang);
        el?.classList.remove("spotlight");
        if (!presenting) break;
        await new Promise((r) => setTimeout(r, 300));
      }
    } catch (e) {
      console.warn("Презентация прервалась:", e);
    } finally {
      presenting = false;
      document.querySelectorAll(".spotlight").forEach((el) => el.classList.remove("spotlight"));
    }
  }

  // ------------------------------------------------------------ таймеры
  const timers = [];
  let timerSeq = 0;
  const fmt = (ms) => {
    const s = Math.max(0, Math.ceil(ms / 1000));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    const mm = String(m).padStart(2, "0"), ss = String(sec).padStart(2, "0");
    return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
  };
  function addTimer(seconds, label, lang) {
    timers.push({ id: ++timerSeq, end: Date.now() + seconds * 1000, label: label || "", lang });
    renderTimers();
  }
  function renderTimers() {
    const box = $("timers");
    box.innerHTML = "";
    for (const t of timers) {
      const left = t.end - Date.now();
      const el = document.createElement("div");
      el.className = "timer" + (left < 10000 ? " soon" : "");
      el.innerHTML = `<b>${fmt(left)}</b>${t.label ? `<span>${esc(t.label)}</span>` : ""}<button title="Отменить таймер" aria-label="Отменить таймер">×</button>`;
      el.querySelector("button").onclick = () => { timers.splice(timers.indexOf(t), 1); renderTimers(); };
      box.appendChild(el);
    }
  }
  function chime() {
    try {
      ensureAudioGraph();
      const now = audioCtx.currentTime;
      [880, 1320].forEach((f, i) => {
        const o = audioCtx.createOscillator(), g = audioCtx.createGain();
        o.frequency.value = f; o.type = "sine";
        g.gain.setValueAtTime(0, now + i * 0.18);
        g.gain.linearRampToValueAtTime(0.18, now + i * 0.18 + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, now + i * 0.18 + 0.5);
        o.connect(g).connect(audioCtx.destination);
        o.start(now + i * 0.18); o.stop(now + i * 0.18 + 0.55);
      });
    } catch { /* звук недоступен */ }
  }
  async function fireTimer(t) {
    const kk = t.lang === "kk";
    const text = kk
      ? `Сэр, уақыт бітті.${t.label ? " Еске салу: " + t.label + "." : ""}`
      : `Сэр, время вышло.${t.label ? " Вы просили напомнить: " + t.label + "." : ""}`;
    core.shockwave("255,122,89");
    chime();
    addMessage("gravion", text);
    subtitle(text);
    try {
      const r = await (await api("/api/announce", { method: "POST", body: JSON.stringify({ text, lang: t.lang }) })).json();
      await new Promise((res) => setTimeout(res, 900));  // дать прозвучать сигналу
      await speak(r.audio_id, text, t.lang);
    } catch { /* сервер недоступен — остаётся сигнал и текст */ }
  }
  setInterval(() => {
    if (!timers.length) return;
    for (const t of [...timers]) {
      if (Date.now() >= t.end && !busy) { timers.splice(timers.indexOf(t), 1); fireTimer(t); }
    }
    renderTimers();
  }, 500);

  $("text-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = $("text-input");
    send(input.value);
    input.value = "";
  });
  $("text-input").addEventListener("input", warmUp);  // начал печатать — прогреваем заранее
  // пользователь прервал Гравиона: замолкаем и снова слушаем
  function interrupt() {
    if (!pumping && uiState !== "speaking" && !presenting) return;
    presenting = false;  // «стоп» прерывает и презентацию
    showCut = true;
    stopSpeaking();
    streamOpen = false;
    subtitle("");
    resumeRecognition();
    setState("idle");
  }
  $("reset-btn").addEventListener("click", async () => {
    interrupt();
    await api("/api/reset", { method: "POST" }).catch(() => {});
    $("log").innerHTML = '<div class="log-empty">Новый разговор. Гравион всё забыл, кроме своего характера.</div>';
    setGuest(null);
    subtitle("");
  });
  $("core-hit").addEventListener("click", () => {
    if (pumping || uiState === "speaking") interrupt();
    else if (SR && !wakeEnabled) setWake(true);
  });
  addEventListener("keydown", (e) => { if (e.key === "Escape") interrupt(); });

  // ------------------------------------------------------------ распознавание речи
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;

  // ---- узнавание имени «Гравион» по звучанию
  // Chrome не знает этого слова и пишет что-то похожее: «гравиан», «гравий он», «кравион»,
  // «Гравиона». Сравниваем не буквы, а звучание: глухие/звонкие и похожие гласные — одно и то же.
  const WAKE_KEY = "гравиан";  // «гравион» в упрощённом звучании
  const ALIAS_RE = /(?:^|[\s,.!?])(?:эй|хей|слушай|окей|ok),?\s+грав\S*/i;  // запасное: «Эй, Грав»
  function soundKey(w) {
    return w.toLowerCase()
      .replace(/ё/g, "е").replace(/[ьъ\-]/g, "")
      .replace(/[^a-zа-яәғқңөұүһі]/g, "")
      // латиница, если Chrome написал имя английскими буквами
      .replace(/gr/g, "гр").replace(/a/g, "а").replace(/v|w/g, "в").replace(/i|y/g, "и").replace(/o/g, "о").replace(/n/g, "н").replace(/k|c/g, "к").replace(/r/g, "р").replace(/g/g, "г")
      // звонкие = глухие, похожие гласные — одинаково
      .replace(/к|х|қ|ғ/g, "г").replace(/т/g, "д").replace(/п/g, "б").replace(/ф/g, "в").replace(/с/g, "з")
      .replace(/о|ө|ұ|у|ү/g, "а").replace(/[еыйэі]/g, "и").replace(/ә/g, "а")
      .replace(/(.)\1+/g, "$1");
  }
  function editDistance(a, b) {
    const d = Array.from({ length: a.length + 1 }, (_, i) => [i]);
    for (let j = 1; j <= b.length; j++) d[0][j] = j;
    for (let i = 1; i <= a.length; i++) {
      for (let j = 1; j <= b.length; j++) {
        d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      }
    }
    return d[a.length][b.length];
  }
  function isWakeWord(raw) {
    let k = soundKey(raw);
    if (k.length > 7) k = k.replace(/(ам|а|и)$/, "");  // падежи: «Гравиона», «Гравиону», «Гравионе»
    if (k.length < 5 || k.length > 9) return false;
    if (!/[нм]$/.test(k)) return false;  // имя кончается на «-он»: отсекает «гравий», «Гравити»
    const dist = editDistance(k, WAKE_KEY);
    if (k[0] === "г") return dist <= 2;
    if (k[0] === "д") return dist <= 1;  // «травион» (т звучит как д) — только если остальное совпало
    return false;
  }
  // ищет имя в тексте; возвращает {start, end} — где оно стоит (чтобы отрезать команду после него)
  function findWake(text) {
    const alias = text.match(ALIAS_RE);
    if (alias) return { start: alias.index, end: alias.index + alias[0].length };
    const words = [...text.matchAll(/[^\s,.!?:;]+/g)];
    for (let i = 0; i < words.length; i++) {
      for (const span of [1, 2]) {  // «гравий он» — Chrome иногда рвёт имя на два слова
        const group = words.slice(i, i + span);
        if (group.length < span) continue;
        // вторая половина разорванного имени — только «он/ан/ен/ион» (а не «на», «не»…)
        if (span === 2 && !/^(о|а|е|ё|и|ио|иа)н$/i.test(group[1][0])) continue;
        if (isWakeWord(group.map((w) => w[0]).join(""))) {
          const last = group[group.length - 1];
          return { start: group[0].index, end: last.index + last[0].length };
        }
      }
    }
    return null;
  }
  // из вариантов распознавания берём тот, где есть имя (иначе — самый вероятный)
  function pickAlternative(res) {
    for (let a = 0; a < res.length; a++) {
      if (findWake(res[a].transcript)) return res[a].transcript.trim();
    }
    return res[0].transcript.trim();
  }
  function stripWake(text) {
    const w = findWake(text);
    return (w ? text.slice(0, w.start) + text.slice(w.end) : text).replace(/^[\s,.!?]+/, "").trim();
  }
  let recLang = store.get("lang", "ru-RU");
  let wakeEnabled = false;
  let rec = null;
  let recMode = null;        // "wake" | "ptt"
  let paused = false;        // пока Гравион говорит
  let awakeUntil = 0;        // после «Гравион» без команды ждём её несколько секунд
  let pttText = "";
  let restartTimer = null;

  function makeRecognizer(mode) {
    const r = new SR();
    r.lang = recLang;
    r.continuous = true;
    r.interimResults = true;
    r.maxAlternatives = 3;  // несколько вариантов услышанного — имя ищем в каждом
    r.onresult = (e) => (mode === "wake" ? onWakeResult(e) : onPttResult(e));
    r.onerror = (e) => {
      if (e.error === "not-allowed" || e.error === "service-not-allowed") {
        setWake(false);
        setState("idle", "Нет доступа к микрофону. Разрешите его в настройках сайта (значок замка в адресной строке).");
      }
    };
    r.onend = () => {
      if (rec !== r) return;
      rec = null;
      if (mode === "ptt") { finishPtt(); return; }
      // Chrome сам останавливает распознавание после тишины — перезапускаем
      if (wakeEnabled && !paused) restartTimer = setTimeout(startWake, 250);
    };
    return r;
  }

  function startWake() {
    clearTimeout(restartTimer);
    if (!SR || !wakeEnabled || paused || rec || earsOn) return;
    rec = makeRecognizer("wake");
    recMode = "wake";
    try { rec.start(); } catch { rec = null; }
  }
  function stopRec() {
    clearTimeout(restartTimer);
    if (rec) { const r = rec; rec = null; try { r.abort(); } catch { /* уже остановлен */ } }
  }
  function pauseRecognition() { paused = true; stopRec(); }
  function restartRecognition() {
    paused = false;
    stopRec();
    if (wakeEnabled) restartTimer = setTimeout(startWake, 150);
  }
  function resumeRecognition() { paused = false; if (wakeEnabled) startWake(); }

  // Фраза обращена к Гравиону, если в ней есть его имя — или он только что ответил
  // и ещё несколько секунд слушает продолжение.
  function commandFrom(text) {
    const w = findWake(text);
    if (w) return { woke: true, cmd: text.slice(w.end).replace(/^[\s,.!?]+/, "").trim() };
    if (Date.now() < awakeUntil) return { woke: false, cmd: text.trim() };
    return null;
  }

  // Chrome признаёт фразу законченной с заметной задержкой. Если человек замолчал
  // на 0,9 с — отправляем сами, не дожидаясь его.
  const SILENCE_MS = 900;
  let silenceTimer = null;

  // Перебить голосом: пока Гравион говорит, слушаем только короткие стоп-фразы.
  // Его собственный голос из динамиков сюда тоже попадает — поэтому всё остальное игнорируем.
  // (?=…) вместо \b: в JS \b не понимает кириллицу
  const STOP_RE = /^(стоп|хватит|подожди|замолчи|тихо|стой|достаточно|остановись|тоқта|жетеді|stop)(?=$|[\s.,!?])/i;
  function isStopPhrase(text) {
    const t = stripWake(text.toLowerCase());
    return !!t && t.split(/\s+/).length <= 4 && STOP_RE.test(t);
  }
  function checkBargeIn(e) {
    for (let i = e.resultIndex; i < e.results.length; i++) {
      if (isStopPhrase(e.results[i][0].transcript)) { interrupt(); return; }
    }
  }

  function onWakeResult(e) {
    if (showMode) return;  // на стенде — только рация: имя «Гравион» звучит в речи ведущего
    if (pumping || uiState === "speaking") { checkBargeIn(e); return; }
    if (busy) return;
    let interim = "";
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const res = e.results[i];
      const text = pickAlternative(res);
      if (!res.isFinal) { interim += text + " "; continue; }
      clearTimeout(silenceTimer);
      const c = commandFrom(text);
      if (!c) continue;
      if (c.woke) core.shockwave();
      if (c.cmd.length > 2) { send(c.cmd); return; }
      if (c.woke) {
        warmUp();
        awakeUntil = Date.now() + 8000;
        setState("awake");
        subtitle("");
      }
    }
    interim = interim.trim();
    const c = interim ? commandFrom(interim) : null;
    if (c) {
      warmUp();
      if (uiState === "idle" || uiState === "awake") setState("listening");
      subtitle(c.cmd, true);
      clearTimeout(silenceTimer);
      if (c.cmd.length > 2) silenceTimer = setTimeout(() => { if (!busy) send(c.cmd); }, SILENCE_MS);
    } else if (!interim && uiState === "awake" && Date.now() > awakeUntil) {
      setState("idle");
    }
  }

  // Ctrl+Пробел: говорить, пока клавиша зажата
  function startPtt() {
    if (earsOn && earsWs?.readyState === 1) {
      if (recMode === "ptt-ears") return;
      stopSpeaking();
      warmUp();
      recMode = "ptt-ears";
      earsWs.send(JSON.stringify({ type: "ptt_start" }));
      setState("listening");
      subtitle("Говорите…", true);
      return;
    }
    if (!SR || recMode === "ptt" && rec) return;
    stopSpeaking();
    stopRec();
    warmUp();
    pttText = "";
    rec = makeRecognizer("ptt");
    recMode = "ptt";
    setState("listening");
    subtitle("", true);
    try { rec.start(); } catch { rec = null; }
  }
  function onPttResult(e) {
    let finalText = "", interim = "";
    for (let i = 0; i < e.results.length; i++) {
      const t = e.results[i][0].transcript;
      if (e.results[i].isFinal) finalText += t + " "; else interim += t + " ";
    }
    pttText = finalText.trim();
    subtitle((finalText + interim).trim(), true);
  }
  function stopPtt() {
    if (recMode === "ptt-ears") {
      recMode = null;
      earsWs?.send(JSON.stringify({ type: "ptt_stop" }));
      setState("thinking", "Распознаю…");
      return;
    }
    if (rec && recMode === "ptt") rec.stop();
  }
  function finishPtt() {
    recMode = null;
    const text = stripWake(pttText || $("subtitle").textContent);
    if (text) send(text); else { setState("idle"); subtitle(""); resumeRecognition(); }
  }

  addEventListener("keydown", (e) => {
    if (e.code === "Space" && e.ctrlKey && !e.repeat) { e.preventDefault(); startPtt(); }
  });
  addEventListener("keyup", (e) => {
    if (e.code === "Space" || e.key === "Control") {
      if (recMode === "ptt" || recMode === "ptt-ears") { e.preventDefault(); stopPtt(); }
    }
  });

  // кнопка микрофона: постоянное ожидание слова «Гравион»
  function setWake(on) {
    wakeEnabled = on && !!SR;
    store.set("wake", wakeEnabled);
    $("mic-btn").setAttribute("aria-pressed", String(wakeEnabled));
    if (wakeEnabled) {
      startMicMeter();
      if (earsStatus === "ready") startEars().then((ok) => { if (!ok) startWake(); });
      else startWake();
    } else {
      stopRec();
      stopEars();
    }
    if (uiState === "idle") setState("idle");
  }

  // уровень громкости твоего голоса — для анимации ядра (звук никуда не отправляется)
  let micAnalyser = null, micData = null, micStarting = false;
  async function startMicMeter() {
    if (micAnalyser || micStarting || !navigator.mediaDevices?.getUserMedia) return;
    micStarting = true;
    try {
      ensureAudioGraph();
      const stream = await getMic();
      const src = audioCtx.createMediaStreamSource(stream);
      micAnalyser = audioCtx.createAnalyser();
      micAnalyser.fftSize = 512;
      micData = new Uint8Array(micAnalyser.fftSize);
      src.connect(micAnalyser);  // только анализ, в динамики не идёт
    } catch { /* нет доступа — ядро просто не реагирует на голос */ }
    micStarting = false;
  }
  $("mic-btn").addEventListener("click", () => {
    // первый клик заодно «разблокирует» звук в браузере
    ensureAudioGraph();
    audioCtx.resume?.();
    setWake(!wakeEnabled);
  });

  // язык распознавания
  document.querySelectorAll(".lang button").forEach((b) => {
    b.classList.toggle("active", b.dataset.lang === recLang);
    b.addEventListener("click", () => {
      recLang = b.dataset.lang;
      store.set("lang", recLang);
      document.querySelectorAll(".lang button").forEach((x) => x.classList.toggle("active", x === b));
      if (rec && recMode === "wake") { stopRec(); startWake(); }
      if (earsWs?.readyState === 1) earsWs.send(JSON.stringify({ type: "lang", lang: recLang.slice(0, 2) }));
    });
  });

  // ------------------------------------------------------------ свои уши (Whisper на этом компьютере)
  // Звук микрофона уходит на сервер Гравиона (только на этот компьютер, не в интернет):
  // там детектор речи находит фразы, а Whisper переводит их в текст — точнее Chrome,
  // знает слово «Гравион» и работает без интернета. Распознавание Chrome — запасное.
  let earsStatus = "off";   // loading / ready / off — приходит в /api/status
  let earsOn = false, earsWs = null, earsNode = null, earsDevice = null;
  let micStream = null;
  let lastSpeakEnd = 0;

  async function getMic() {
    if (!micStream) {
      micStream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
    }
    return micStream;
  }

  // 48 кГц браузера → 16 кГц для Whisper (линейная интерполяция), пачками по 100 мс
  let rsPos = 0, rsPrev = 0, outLen = 0;
  const outBuf = new Int16Array(1600);
  function pushAudio(f32) {
    const ratio = audioCtx.sampleRate / 16000;
    const n = f32.length;
    let pos = rsPos;
    while (pos < n - 1) {
      const i = Math.floor(pos), frac = pos - i;
      const a = i < 0 ? rsPrev : f32[i];
      const v = a * (1 - frac) + f32[i + 1] * frac;
      outBuf[outLen++] = Math.max(-1, Math.min(1, v)) * 32767;
      if (outLen === outBuf.length) {
        if (earsWs?.readyState === 1) earsWs.send(outBuf.slice(0).buffer);
        outLen = 0;
      }
      pos += ratio;
    }
    rsPos = pos - n;
    rsPrev = f32[n - 1];
  }

  async function startEars() {
    if (earsOn) return true;
    earsOn = true;
    try {
      ensureAudioGraph();
      const stream = await getMic();
      await audioCtx.audioWorklet.addModule("/static/ears-worklet.js");
      const src = audioCtx.createMediaStreamSource(stream);
      earsNode = new AudioWorkletNode(audioCtx, "ears-tap");
      const mute = audioCtx.createGain();
      mute.gain.value = 0;  // узел должен быть подключён к выходу, чтобы работать, но звук не нужен
      src.connect(earsNode).connect(mute).connect(audioCtx.destination);
      earsNode.port.onmessage = (e) => pushAudio(e.data);
      const ws = new WebSocket(`ws://${location.host}/ws/ears?token=${encodeURIComponent(TOKEN)}`);
      ws.binaryType = "arraybuffer";
      ws.onopen = () => ws.send(JSON.stringify({ type: "lang", lang: recLang.slice(0, 2) }));
      ws.onmessage = (m) => onEarsEvent(JSON.parse(m.data));
      ws.onclose = () => {
        if (earsWs !== ws) return;
        stopEars();
        if (wakeEnabled) startWake();  // свои уши отвалились — слушаем через Chrome
      };
      earsWs = ws;
      stopRec();  // Chrome больше не нужен
      if (uiState === "idle") setState("idle");
      return true;
    } catch (e) {
      console.warn("Свои уши не запустились — работает распознавание Chrome:", e);
      stopEars();
      return false;
    }
  }

  function stopEars() {
    earsOn = false;
    const ws = earsWs;
    earsWs = null;
    try { ws?.close(); } catch { /* уже закрыт */ }
    try { earsNode?.disconnect(); } catch { /* уже отключён */ }
    earsNode = null;
    if (recMode === "ptt-ears") recMode = null;
  }

  function onEarsEvent(ev) {
    if (ev.type === "speech_start") {
      if (!busy && !pumping && Date.now() < awakeUntil) setState("listening");
      return;
    }
    if (ev.type !== "text") return;
    const text = (ev.text || "").trim();
    if (ev.ptt) {  // рация: всё сказанное — команда, имя не обязательно
      const cmd = stripWake(text);
      if (cmd) { subtitle(cmd, true); send(cmd); } else { setState("idle"); subtitle(""); }
      return;
    }
    if (showMode) return;  // на стенде — только рация
    if (!text) {
      if (uiState === "listening") setState(Date.now() < awakeUntil ? "awake" : "idle");
      return;
    }
    if (pumping || uiState === "speaking") {  // Гравион говорит — слушаем только «стоп»
      if (isStopPhrase(text)) interrupt();
      return;
    }
    if (busy) return;
    // хвост его собственного голоса сразу после ответа — не команда (если в нём нет имени)
    if (Date.now() - lastSpeakEnd < 900 && !findWake(text)) return;
    const c = commandFrom(text);
    if (!c) { if (uiState === "listening") setState("idle"); return; }
    if (c.woke) core.shockwave();
    if (c.cmd.length > 2) { subtitle(c.cmd, true); send(c.cmd); return; }
    if (c.woke) {
      warmUp();
      awakeUntil = Date.now() + 8000;
      setState("awake");
      subtitle("");
    }
  }

  // ------------------------------------------------------------ панели
  const WEEKDAYS = ["ПОНЕДЕЛЬНИК", "ВТОРНИК", "СРЕДА", "ЧЕТВЕРГ", "ПЯТНИЦА", "СУББОТА", "ВОСКРЕСЕНЬЕ"];
  function meter(key, value) {
    $(key).textContent = value == null ? "—" : value + "%";
    $(key + "-bar").style.width = (value || 0) + "%";
    $(key).closest(".meter").classList.toggle("hot", value >= 85);
  }
  async function refreshStatus() {
    try {
      const s = await (await api("/api/status")).json();
      $("clock-date").textContent = `${WEEKDAYS[s.weekday]} · ${s.date}`;
      meter("cpu", s.system.cpu);
      meter("ram", s.system.ram);
      meter("disk", s.system.disk);
      if (s.system.battery != null) {
        $("battery-row").hidden = false;
        $("battery").textContent = s.system.battery + "%" + (s.system.charging ? " ⚡" : "");
      }
      $("uptime").textContent = s.system.uptime_h + " ч";
      const mode = $("mode");
      const offline = s.net === "offline";
      mode.textContent = offline ? "АВТОНОМНО" : s.mode === "claude" ? "ОНЛАЙН" : "ДЕМО";
      mode.classList.toggle("live", s.mode === "claude" && !offline);
      mode.classList.toggle("offline", offline);
      mode.title = offline ? "Нет интернета: думает локальная нейросеть, говорит локальный голос"
        : s.mode === "claude" ? `Модель: ${s.model}` : "Вставьте ключ Anthropic в .env, чтобы включить ИИ";
      // связь пропала или вернулась — Гравион говорит об этом вслух
      if (lastNet && s.net && s.net !== lastNet) {
        announceText(offline ? "Связь потеряна, Сэр. Перехожу в автономный режим."
                             : "Связь восстановлена, Сэр. Я снова в полной силе.");
      }
      lastNet = s.net;
      if (!busy) setGuest(s.guest);
      earsStatus = s.ears || "off";
      earsDevice = s.ears_device;
      // Whisper догрузился — переходим со слуха Chrome на свои уши
      if (earsStatus === "ready" && wakeEnabled && !earsOn) startEars();
      for (const r of s.reminders || []) announceReminder(r);
      if (s.panel_version !== panelVersion) refreshPanel();
    } catch { /* сервер перезапускается */ }
  }

  // ------------------------------------------------------------ 03: дела и память
  let panelVersion = -1;
  let panelData = { tasks: [], reminders: [], memory: [] };
  let activeTab = store.get("tab", "tasks");

  function noteRow(cls, text, { check, when, onCheck, onDelete } = {}) {
    const el = document.createElement("div");
    el.className = "note " + cls;
    const left = check === undefined ? '<i class="dot"></i>' : '<button class="check" aria-label="Отметить"></button>';
    el.innerHTML = `${left}<div class="note-text">${when ? `<span class="when">${esc(when)}</span> ` : ""}${esc(text)}</div>`
      + '<button class="x" title="Удалить" aria-label="Удалить">×</button>';
    if (onCheck) el.querySelector(".check").onclick = onCheck;
    el.querySelector(".x").onclick = onDelete;
    return el;
  }

  function renderPanel() {
    const { tasks, reminders, memory } = panelData;
    const open = tasks.filter((t) => !t.done);
    $("tasks-count").textContent = open.length + reminders.length ? ` ${open.length + reminders.length}` : "";
    $("memory-count").textContent = memory.length ? ` ${memory.length}` : "";

    const tBox = $("tab-tasks");
    tBox.innerHTML = "";
    const act = (url, method) => () => api(url, { method }).then(refreshPanel).catch(() => {});
    for (const r of reminders) {
      const [d, t] = r.at.split(" ");
      const when = d === new Date().toLocaleDateString("sv-SE") ? t : `${d.slice(8)}.${d.slice(5, 7)} ${t}`;
      tBox.appendChild(noteRow("reminder", r.text, { when, onDelete: act(`/api/reminders/${r.id}`, "DELETE") }));
    }
    for (const t of [...open, ...tasks.filter((x) => x.done)]) {
      tBox.appendChild(noteRow(t.done ? "done" : "", t.text, {
        check: t.done,
        onCheck: act(`/api/tasks/${t.id}/toggle`, "POST"),
        onDelete: act(`/api/tasks/${t.id}`, "DELETE"),
      }));
    }
    if (!tasks.length && !reminders.length) tBox.innerHTML = '<div class="notes-empty">Скажите: «Гравион, запиши в дела…» или «напомни завтра в 9…»</div>';

    const mBox = $("tab-memory");
    mBox.innerHTML = "";
    if (currentGuest) {
      // при госте личное на экран не выводим
      mBox.innerHTML = '<div class="notes-empty">Скрыто, пока в гостях. Скажите «Гравион, это снова я».</div>';
    } else if (!memory.length) {
      mBox.innerHTML = '<div class="notes-empty">Скажите: «Гравион, запомни, что…»</div>';
    } else {
      for (const f of [...memory].reverse()) {
        mBox.appendChild(noteRow("fact", f.text, { onDelete: act(`/api/memory/${f.id}`, "DELETE") }));
      }
    }
  }

  async function refreshPanel() {
    try {
      panelData = await (await api("/api/panel")).json();
      panelVersion = panelData.version;
      renderPanel();
    } catch { /* сервер перезапускается */ }
  }

  function showTab(name) {
    activeTab = name;
    store.set("tab", name);
    document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    $("tab-tasks").hidden = name !== "tasks";
    $("tab-memory").hidden = name !== "memory";
  }
  document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
  showTab(activeTab);

  let lastNet = null;
  // фраза от самого Гравиона (смена связи и т.п.): в журнал и голосом, когда он не занят
  function announceText(text) {
    if (showMode) return;  // не перебиваем выступление служебными фразами
    core.shockwave(text.startsWith("Связь потеряна") ? "255,122,89" : "169,139,255");
    addMessage("gravion", text);
    reminderQueue.push(text);
    sayReminders();
  }

  // напоминание сработало: сигнал, строка в журнале и голос (если Гравион сейчас не занят)
  const reminderQueue = [];
  function announceReminder(r) {
    if (showMode) return;
    const text = r.late ? `Сэр, пропущенное напоминание на ${r.at.slice(11)}: ${r.text}.` : `Сэр, напоминаю: ${r.text}.`;
    core.shockwave("255,122,89");
    chime();
    addMessage("gravion", text);
    reminderQueue.push(text);
    sayReminders();
  }
  async function sayReminders() {
    if (busy || pumping || !reminderQueue.length) {
      if (reminderQueue.length) setTimeout(sayReminders, 1500);  // подождём, пока Гравион договорит
      return;
    }
    const text = reminderQueue.shift();
    subtitle(text);
    try {
      const r = await (await api("/api/announce", { method: "POST", body: JSON.stringify({ text, lang: "ru" }) })).json();
      await new Promise((res) => setTimeout(res, 900));
      await speak(r.audio_id, text, "ru");
    } catch { /* остаётся уведомление Windows и строка в журнале */ }
    if (reminderQueue.length) setTimeout(sayReminders, 500);
  }

  async function refreshWeather() {
    try {
      const w = await (await api("/api/weather")).json();
      $("w-city").textContent = w.city || "—";
      if (w.error) { $("w-desc").textContent = "нет данных"; return; }
      $("w-temp").textContent = (w.temp > 0 ? "+" : "") + w.temp + "°";
      $("w-desc").textContent = w.desc;
      $("w-feels").textContent = (w.feels > 0 ? "+" : "") + w.feels + "°";
      $("w-wind").textContent = w.wind + " м/с";
      $("w-tomorrow").textContent = `${w.tomorrow[0]}…${w.tomorrow[1]}° · ${w.tomorrow[2]}`;
    } catch { /* нет интернета */ }
  }
  function tickClock() {
    const now = new Date();
    $("clock-time").textContent = now.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  }

  tickClock(); setInterval(tickClock, 1000);
  refreshStatus(); setInterval(refreshStatus, 3000);
  refreshWeather(); setInterval(refreshWeather, 10 * 60 * 1000);

  setState("idle");
  if (store.get("wake", false)) setWake(true);

  // отладка внешнего вида: /#state=thinking | speaking | listening
  const dbg = location.hash.match(/state=(\w+)/);
  if (dbg && LABELS[dbg[1]]) {
    setState(dbg[1]);
    if (dbg[1] === "speaking") setInterval(() => core.setLevel(0.3 + Math.random() * 0.6), 120);
  }

  // ------------------------------------------------------------ Стенд
  // Показ на выставке. Реплики Гравиона заранее озвучены (show/*.mp3): ни интернет, ни уши не нужны.
  //   F2 — включить/выключить «Стенд» (Гравион перестаёт реагировать на голос, кроме рации Ctrl+Пробел)
  //   1  — приветствие гостям;  2 — мост: реплика и Maxa World во весь экран
  //   PageDown / → (кликер) — следующий шаг;  Esc — прервать;  F9 (из любого окна) — закрыть Maxa World
  const SHOW_STEPS = ["greeting", "bridge"];
  let showStep = 0;
  let showBusy = false;
  let showCut = false;  // реплику прервали (Esc) — Maxa World не открываем

  function applyShowMode(on, announce) {
    showMode = on;
    store.set("show", on);
    let badge = $("show-badge");
    if (!badge) {
      badge = document.createElement("span");
      badge.id = "show-badge";
      badge.className = "brand-mode show";
      badge.textContent = "СТЕНД";
      $("mode").after(badge);
    }
    badge.hidden = !on;
    if (on) {
      awakeUntil = 0;
      if (SR && !wakeEnabled) setWake(true);  // микрофон нужен для рации (Whisper), имя он игнорирует
      if (uiState !== "speaking") setState("idle");
    }
    else if (uiState === "idle") setState("idle");
    api(`/api/show/mode?on=${on}`, { method: "POST" }).catch(() => {});
    if (announce) subtitle(on ? "Режим «Стенд» включён" : "Режим «Стенд» выключен", true);
    if (announce) setTimeout(() => { if (uiState === "idle") subtitle(""); }, 1500);
  }

  async function playShowLine(name) {
    if (showBusy) return;
    showBusy = true;
    showStep = SHOW_STEPS.indexOf(name) + 1;
    try {
      ensureAudioGraph();
      audioCtx.resume?.();
      if (busy || pumping) interrupt();
      const line = await (await api(`/api/show/line/${name}`)).json();
      core.shockwave();
      addMessage("gravion", line.text);
      showCut = false;
      await speak(line.audio_id, line.text, line.lang);
      if (line.then === "maxa" && !showCut && showMode) {
        await api("/api/show/maxa", { method: "POST" });
        setTimeout(() => subtitle(""), 1200);
      }
    } catch (e) {
      console.warn("Стенд: реплика не прозвучала", e);
    } finally {
      showBusy = false;
    }
  }

  addEventListener("keydown", (e) => {
    const typing = e.target.closest?.("input, textarea, [contenteditable]");
    if (e.key === "F2") { e.preventDefault(); applyShowMode(!showMode, true); return; }
    if (!showMode || typing || e.ctrlKey || e.altKey || e.metaKey || e.repeat) return;
    if (e.key === "1") { e.preventDefault(); playShowLine("greeting"); }
    else if (e.key === "2") { e.preventDefault(); playShowLine("bridge"); }
    else if (e.key === "3") { e.preventDefault(); playShowLine("intro_en"); }  // для англоязычных гостей
    else if (e.key === "PageDown" || e.key === "ArrowRight") {
      e.preventDefault();
      playShowLine(SHOW_STEPS[showStep % SHOW_STEPS.length]);
    } else if (e.key === "PageUp" || e.key === "ArrowLeft") {
      e.preventDefault();
      showStep = 0;  // кликер «назад» — следующий шаг снова приветствие
    }
  });
  // вернулись в окно после Maxa World — следующий шаг снова приветствие
  addEventListener("focus", () => { if (showMode && !showBusy && !pumping) showStep = 0; });
  applyShowMode(showMode, false);

  // ------------------------------------------------------------ включение
  // Ядро собирается из частиц, панели проявляются, Гравион здоровается (один раз за запуск окна).
  core.boot();
  (async () => {
    let greeted = false;
    try { greeted = sessionStorage.getItem("gravion:greeted") === "1"; } catch { /* приватный режим */ }
    if (greeted || dbg || showMode) return;  // на стенде здоровается только по кнопке
    try { sessionStorage.setItem("gravion:greeted", "1"); } catch { /* приватный режим */ }
    await new Promise((r) => setTimeout(r, 2300));  // после того как ядро собралось
    try {
      if (busy || pumping) return;  // пользователь уже заговорил — не перебиваем приветствием
      const g = await (await api("/api/greeting")).json();
      if (busy || pumping) return;
      await speak(g.audio_id, g.text, g.lang);
      // браузер не дал звук без клика (обычная вкладка) — поздороваемся при первом касании
      if (lastBlocked) {
        addEventListener("pointerdown", () => speak(g.audio_id, g.text, g.lang), { once: true });
      }
    } catch { /* без приветствия */ }
  })();

  // окно закрывают — сообщаем серверу (в режиме программы он выключится вместе с окном)
  addEventListener("pagehide", () => {
    try { navigator.sendBeacon(`/api/bye?token=${encodeURIComponent(TOKEN)}`); } catch { /* не важно */ }
  });
})();

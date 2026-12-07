/* Сингулярность — живое ядро Гравиона.
   Состояния: idle, listening/awake, thinking, speaking. Громкость голоса — setLevel(0..1). */
(() => {
  "use strict";

  const TAU = Math.PI * 2;
  const lerp = (a, b, t) => a + (b - a) * t;
  const rand = (a, b) => a + Math.random() * (b - a);

  // целевые параметры для каждого состояния; текущие значения плавно к ним тянутся
  const STATES = {
    idle:      { spin: 1.0, glow: 0.55, inflow: 0.0, heat: 0.08, pulse: 0.0 },
    listening: { spin: 1.5, glow: 0.95, inflow: 0.9, heat: 0.05, pulse: 0.8 },
    awake:     { spin: 1.8, glow: 1.05, inflow: 1.2, heat: 0.05, pulse: 0.6 },
    thinking:  { spin: 3.2, glow: 0.85, inflow: 0.3, heat: 0.85, pulse: 0.0 },
    speaking:  { spin: 1.6, glow: 0.9,  inflow: 0.0, heat: 0.25, pulse: 1.0 },
  };

  class Singularity {
    constructor(canvas) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.state = "idle";
      this.p = { ...STATES.idle };
      this.level = 0;        // сглаженная громкость голоса
      this.rawLevel = 0;
      this.mouse = { x: 0, y: 0, tx: 0, ty: 0 };
      this.waves = [];       // кольцевые волны
      this.t = 0;
      this.reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

      this.resize();
      addEventListener("resize", () => this.resize());
      addEventListener("pointermove", (e) => {
        this.mouse.tx = e.clientX / innerWidth - 0.5;
        this.mouse.ty = e.clientY / innerHeight - 0.5;
      });
      this.last = performance.now();
      requestAnimationFrame((now) => this.frame(now));
    }

    setState(s) { if (STATES[s]) this.state = s; }
    setLevel(v) { this.rawLevel = Math.max(0, Math.min(1, v)); }
    shockwave(color = "169,139,255") { this.waves.push({ r: 0, a: 1, color }); }

    // эффектное включение: ядро «собирается» из разлетевшихся частиц
    boot(ms = 2600) { this.bootStart = performance.now(); this.bootMs = ms; this.bootDone = false; }
    bootEase() {
      if (!this.bootStart || this.reduced) return 1;
      const k = Math.min(1, (performance.now() - this.bootStart) / this.bootMs);
      if (k >= 1 && !this.bootDone) { this.bootDone = true; this.shockwave(); }
      return 1 - Math.pow(1 - k, 3);
    }

    resize() {
      const dpr = Math.min(devicePixelRatio || 1, 2);
      this.dpr = dpr;
      this.w = innerWidth;
      this.h = innerHeight;
      this.canvas.width = this.w * dpr;
      this.canvas.height = this.h * dpr;
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      this.cx = this.w / 2;
      this.cy = this.h * (this.w < 900 ? 0.32 : 0.46);
      this.R = Math.min(this.w, this.h) * (this.w < 900 ? 0.1 : 0.095);
      this.makeStars();
      this.makeDisk();
    }

    makeStars() {
      const n = Math.round((this.w * this.h) / 3800);
      this.stars = Array.from({ length: n }, () => ({
        x: Math.random() * this.w,
        y: Math.random() * this.h,
        s: Math.random() < 0.08 ? rand(1.2, 1.8) : rand(0.4, 1.1),
        tw: rand(0, TAU),
        sp: rand(0.4, 1.6),
        hue: Math.random() < 0.15 ? "255,200,180" : Math.random() < 0.3 ? "200,190,255" : "235,235,255",
      }));
    }

    makeDisk() {
      const n = this.w < 900 ? 1400 : 2600;
      this.inner = this.R * 1.35;
      this.outer = this.R * 3.4;
      this.disk = Array.from({ length: n }, () => this.spawn(true));
    }

    spawn(anywhere) {
      // больше частиц ближе к центру — диск плотнее у горизонта
      const u = Math.pow(Math.random(), 1.6);
      const r = anywhere ? lerp(this.inner, this.outer, u) : this.outer * rand(0.95, 1.08);
      return {
        r, a: rand(0, TAU),
        size: rand(0.6, 1.9),
        spark: Math.random() < 0.035,   // редкие горячие искры плазмы
        jitter: rand(-1, 1),
        z: rand(-1, 1),                 // толщина диска
      };
    }

    frame(now) {
      const dt = Math.min(0.05, (now - this.last) / 1000);
      this.last = now;
      this.t += dt;
      const target = STATES[this.state];
      const k = 1 - Math.pow(0.02, dt);  // плавность переходов
      for (const key in target) this.p[key] = lerp(this.p[key], target[key], k);
      this.level = lerp(this.level, this.rawLevel, 1 - Math.pow(0.0005, dt));
      this.mouse.x = lerp(this.mouse.x, this.mouse.tx, k * 0.5);
      this.mouse.y = lerp(this.mouse.y, this.mouse.ty, k * 0.5);
      this.draw(dt);
      requestAnimationFrame((n) => this.frame(n));
    }

    // гравитационная линза: точки около дыры отталкиваются наружу (кольцо Эйнштейна)
    lens(x, y) {
      const dx = x - this.cx, dy = y - this.cy;
      const d2 = dx * dx + dy * dy;
      const d = Math.sqrt(d2) || 1;
      const push = (this.R * this.R * 2.2) / d;
      return [x + (dx / d) * push, y + (dy / d) * push, d];
    }

    draw(dt) {
      const { ctx, w, h, cx, cy, R, p } = this;
      const speed = this.reduced ? 0.25 : 1;
      const voice = this.level * p.pulse;

      // фон
      ctx.globalCompositeOperation = "source-over";
      ctx.fillStyle = "#05040a";
      ctx.fillRect(0, 0, w, h);
      const neb = ctx.createRadialGradient(cx, cy, R, cx, cy, Math.max(w, h) * 0.7);
      neb.addColorStop(0, `rgba(70,45,140,${0.22 + p.glow * 0.1})`);
      neb.addColorStop(0.35, "rgba(40,20,80,0.10)");
      neb.addColorStop(1, "rgba(5,4,10,0)");
      ctx.fillStyle = neb;
      ctx.fillRect(0, 0, w, h);

      // звёзды с линзированием
      for (const s of this.stars) {
        const [x, y, d] = this.lens(s.x, s.y);
        if (d < R * 1.05) continue;
        const tw = 0.55 + 0.45 * Math.sin(this.t * s.sp + s.tw);
        ctx.fillStyle = `rgba(${s.hue},${tw * (s.s > 1.1 ? 0.95 : 0.6)})`;
        ctx.fillRect(x, y, s.s, s.s);
      }

      const tilt = 0.26 + this.mouse.y * 0.12;            // наклон диска
      const roll = this.mouse.x * 0.18;                   // лёгкий крен за мышью
      const cosR = Math.cos(roll), sinR = Math.sin(roll);
      const ringPulse = 1 + voice * 0.12;
      // включение: частицы слетаются издалека, ядро и кольца постепенно проявляются
      const boot = this.bootEase();
      const spread = 1 + (1 - boot) * 4.5;

      // обновление частиц
      for (const q of this.disk) {
        const omega = 0.9 * Math.pow(this.inner / q.r, 1.5); // кеплеровская скорость
        q.a += omega * p.spin * dt * speed;
        if (p.inflow > 0.01) q.r -= p.inflow * dt * (q.r - this.R * 0.9) * 0.35 * speed;
        if (q.r < this.inner * 0.92) Object.assign(q, this.spawn(false));
      }

      const project = (q) => {
        const rr = (q.r * ringPulse + voice * q.jitter * R * 0.08) * spread;
        const lx = Math.cos(q.a) * rr;
        const ly = Math.sin(q.a) * rr * tilt + q.z * R * 0.05;
        return [cx + lx * cosR - ly * sinR, cy + lx * sinR + ly * cosR];
      };

      const drawParticle = (q, alphaMul) => {
        const [x, y] = project(q);
        const t = (q.r - this.inner) / (this.outer - this.inner); // 0 у горизонта, 1 снаружи
        const doppler = 0.55 + 0.45 * Math.cos(q.a);                // приближающаяся сторона ярче
        let a = (1 - t) * 0.85 * doppler * (0.55 + p.glow * 0.6) * alphaMul;
        let col;
        if (q.spark || Math.random() < p.heat * 0.25) {
          col = q.jitter > 0 ? "255,122,89" : "255,92,154";
          a = Math.min(1, a * 1.6 + 0.15);
        } else {
          const white = Math.max(0, 1 - t * 1.8);
          const r = Math.round(lerp(150, 255, white));
          const g = Math.round(lerp(115, 245, white));
          col = `${r},${g},255`;
        }
        if (a < 0.02) return;
        ctx.fillStyle = `rgba(${col},${a})`;
        const s = q.size * (1 + (1 - t) * 0.6);
        ctx.fillRect(x - s / 2, y - s / 2, s, s);
      };

      ctx.globalCompositeOperation = "lighter";

      // сплошное свечение диска: набор эллипсов; back=true — дальняя (верхняя) половина
      const drawBand = (back) => {
        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(roll);
        const steps = 22;
        for (let i = 0; i < steps; i++) {
          const t = i / (steps - 1);
          const rr = lerp(this.inner * 0.98, this.outer * 0.92, Math.pow(t, 1.3)) * ringPulse;
          const fade = Math.pow(1 - t, 1.7);
          const alpha = (back ? 0.13 : 0.2) * fade * (0.6 + p.glow * 0.7) + voice * 0.08 * fade;
          // эффект Доплера: правая (приближающаяся) сторона ярче
          const g = ctx.createLinearGradient(-rr, 0, rr, 0);
          const hot = p.heat;
          const c1 = `rgba(${Math.round(lerp(150, 255, hot))},${Math.round(lerp(120, 110, hot))},255,${alpha * 0.45})`;
          const c2 = `rgba(${Math.round(lerp(240, 255, hot))},${Math.round(lerp(230, 170, hot))},255,${alpha * 1.5})`;
          g.addColorStop(0, c1);
          g.addColorStop(1, c2);
          ctx.strokeStyle = g;
          ctx.lineWidth = lerp(R * 0.12, R * 0.2, t);
          ctx.beginPath();
          ctx.ellipse(0, 0, rr, rr * tilt, 0, back ? Math.PI : 0, back ? TAU : Math.PI);
          ctx.stroke();
        }
        ctx.restore();
      };

      // дальняя половина диска (за дырой)
      ctx.globalAlpha = boot;
      drawBand(true);
      ctx.globalAlpha = 1;
      for (const q of this.disk) if (Math.sin(q.a) < 0) drawParticle(q, 0.75);
      ctx.globalAlpha = boot;  // всё ядро ниже проявляется при включении

      // гравитационная линза: свет дальней части диска огибает дыру и виден
      // как яркая дуга над ней (и более слабая — под ней)
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(roll);
      for (let i = 0; i < 14; i++) {
        const t = i / 13;
        const rr = R * (1.07 + t * 0.55) * ringPulse;
        const fade = Math.pow(1 - t, 2);
        const g = ctx.createLinearGradient(-rr, 0, rr, 0);
        g.addColorStop(0, `rgba(170,140,255,${0.05 * fade * (0.6 + p.glow)})`);
        g.addColorStop(0.5, `rgba(235,225,255,${0.10 * fade * (0.6 + p.glow)})`);
        g.addColorStop(1, `rgba(255,245,255,${0.14 * fade * (0.6 + p.glow)})`);
        ctx.strokeStyle = g;
        ctx.lineWidth = R * 0.07 + voice * 2;  // шире шага между дугами — без полос
        ctx.beginPath(); ctx.ellipse(0, 0, rr, rr * 0.96, 0, Math.PI * 1.02, Math.PI * 1.98); ctx.stroke();
        ctx.globalAlpha = 0.45 * boot;
        ctx.beginPath(); ctx.ellipse(0, 0, rr * 0.98, rr * 0.9, 0, Math.PI * 0.08, Math.PI * 0.92); ctx.stroke();
        ctx.globalAlpha = boot;
      }
      ctx.restore();

      // свечение вокруг горизонта
      ctx.globalCompositeOperation = "lighter";
      const glowR = R * (2.0 + p.glow * 0.5 + voice * 0.6);
      const halo = ctx.createRadialGradient(cx, cy, R * 0.9, cx, cy, glowR);
      halo.addColorStop(0, `rgba(210,190,255,${0.35 * p.glow + voice * 0.25})`);
      halo.addColorStop(0.25, `rgba(150,110,255,${0.16 * p.glow})`);
      halo.addColorStop(0.6, `rgba(255,110,120,${0.05 * p.heat})`);
      halo.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = halo;
      ctx.beginPath(); ctx.arc(cx, cy, glowR, 0, TAU); ctx.fill();

      // горизонт событий — абсолютная тьма
      ctx.globalCompositeOperation = "source-over";
      const shadow = ctx.createRadialGradient(cx, cy, R * 0.6, cx, cy, R * 1.12);
      shadow.addColorStop(0, "#000");
      shadow.addColorStop(0.86, "#000");
      shadow.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = shadow;
      ctx.beginPath(); ctx.arc(cx, cy, R * 1.12, 0, TAU); ctx.fill();

      // фотонное кольцо
      ctx.globalCompositeOperation = "lighter";
      const pr = R * 1.02 * ringPulse;
      ctx.lineWidth = 1 + p.glow * 0.6 + voice * 2.2;
      const heatMix = p.heat;
      const ringCol = `rgba(${Math.round(lerp(235, 255, heatMix))},${Math.round(lerp(225, 150, heatMix))},${Math.round(lerp(255, 130, heatMix))},`;
      ctx.strokeStyle = ringCol + (0.3 + p.glow * 0.3 + voice * 0.4) + ")";
      ctx.shadowColor = heatMix > 0.4 ? "rgba(255,122,89,.9)" : "rgba(180,150,255,.9)";
      ctx.shadowBlur = 18 + voice * 30;
      ctx.beginPath(); ctx.arc(cx, cy, pr, 0, TAU); ctx.stroke();
      ctx.shadowBlur = 0;

      // во время размышлений по кольцу бегут дуги плазмы
      if (p.heat > 0.3) {
        ctx.lineWidth = 2;
        for (let i = 0; i < 3; i++) {
          const start = this.t * (2.2 + i * 0.7) + (i * TAU) / 3;
          ctx.strokeStyle = `rgba(255,${110 + i * 30},${100 + i * 30},${(p.heat - 0.3) * 0.9})`;
          ctx.beginPath(); ctx.arc(cx, cy, pr * (1.06 + i * 0.05), start, start + 0.7); ctx.stroke();
        }
      }

      // ближняя половина диска (перед дырой) перекрывает горизонт
      drawBand(false);
      ctx.globalAlpha = 1;
      for (const q of this.disk) if (Math.sin(q.a) >= 0) drawParticle(q, 1);

      // кольцевые волны (пробуждение, начало ответа)
      for (let i = this.waves.length - 1; i >= 0; i--) {
        const wv = this.waves[i];
        wv.r += dt * R * 4.5;
        wv.a -= dt * 0.9;
        if (wv.a <= 0) { this.waves.splice(i, 1); continue; }
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = `rgba(${wv.color},${wv.a * 0.6})`;
        ctx.beginPath(); ctx.ellipse(cx, cy, R * 1.1 + wv.r, (R * 1.1 + wv.r) * (0.35 + 0.65 * (1 - wv.a)), roll, 0, TAU); ctx.stroke();
      }
      ctx.globalCompositeOperation = "source-over";
    }
  }

  window.Singularity = Singularity;
})();

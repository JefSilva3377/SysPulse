/* ==========================================================================
   SysPulse – speedtest.js
   Aba "Velocidade": teste de internet (ping, oscilação, download, upload).
   Backend: speed_start / speed_status / speed_cancel (speedtest.py).
   Injeta o item de navegação (após "Rede") e a seção #page-speed.
   ========================================================================== */
(function () {
  'use strict';

  const PAGE = 'speed';
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const isNum = (v) => typeof v === 'number' && isFinite(v);
  const NF = {};
  const nf = (d) => NF[d] || (NF[d] = new Intl.NumberFormat('pt-BR', { minimumFractionDigits: d, maximumFractionDigits: d }));
  const fmtMbps = (v) => !isNum(v) ? '—' : nf(v >= 100 ? 0 : 1).format(v);
  const fmtMs = (v) => !isNum(v) ? '—' : nf(v >= 100 ? 0 : 1).format(v);
  const REDUCED = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : { matches: false };

  /* ---- backend (pywebview ou demonstração no navegador) -------------------- */
  let isMock = false;
  const ready = new Promise((res) => {
    if (window.pywebview && window.pywebview.api) return res();
    window.addEventListener('pywebviewready', () => res(), { once: true });
    setTimeout(() => { if (!(window.pywebview && window.pywebview.api)) { isMock = true; res(); } }, 1500);
  });
  const mock = (() => {
    let st = { running: false, phase: 'idle', phase_label: 'Pronto', progress: 0, live_mbps: 0, ping_ms: null, jitter_ms: null,
      down_mbps: null, up_mbps: null, server: 'Cloudflare · São Paulo', error: '', samples: [], history: [] };
    let t0 = 0;
    function step() {
      if (!st.running) return;
      const e = (performance.now() - t0) / 1000;
      if (e < 1.5) { st.phase = 'ping'; st.phase_label = 'Medindo ping…'; st.ping_ms = 12 + Math.random() * 3; st.progress = e / 15; }
      else if (e < 8) { st.phase = 'down'; st.phase_label = 'Medindo download…'; st.jitter_ms = 1.8; st.live_mbps = 560 + Math.random() * 90; st.samples.push(['down', st.live_mbps]); st.progress = 0.1 + (e - 1.5) / 6.5 * 0.45; }
      else if (e < 14) { if (st.down_mbps == null) st.down_mbps = 598; st.phase = 'up'; st.phase_label = 'Medindo upload…'; st.live_mbps = 95 + Math.random() * 20; st.samples.push(['up', st.live_mbps]); st.progress = 0.55 + (e - 8) / 6 * 0.45; }
      else { st.up_mbps = 104; st.running = false; st.phase = 'done'; st.phase_label = 'Concluído'; st.progress = 1; st.live_mbps = 0;
        st.history.unshift({ t: Date.now() / 1000, ping_ms: st.ping_ms, jitter_ms: st.jitter_ms, down_mbps: st.down_mbps, up_mbps: st.up_mbps, server: st.server }); }
    }
    return {
      speed_start() { st = Object.assign(st, { running: true, samples: [], down_mbps: null, up_mbps: null, ping_ms: null, jitter_ms: null, error: '' }); t0 = performance.now(); return Promise.resolve({ ok: true }); },
      speed_status() { step(); return Promise.resolve(JSON.parse(JSON.stringify(st))); },
      speed_cancel() { st.running = false; st.phase = 'cancelled'; st.phase_label = 'Teste cancelado'; return Promise.resolve({ ok: true }); },
    };
  })();
  async function call(m, ...a) {
    await ready;
    const b = (!isMock && window.pywebview && window.pywebview.api) ? window.pywebview.api : mock;
    if (typeof b[m] !== 'function') throw new Error('Atualize o SysPulse: teste de velocidade indisponível.');
    return b[m](...a);
  }

  /* ---- estilos --------------------------------------------------------------- */
  const CSS = `
  #page-speed .sp-wrap { display: grid; grid-template-columns: minmax(340px, 1.1fr) 1fr; gap: 16px; }
  @media (max-width: 1250px) { #page-speed .sp-wrap { grid-template-columns: 1fr; } }
  #page-speed .sp-hero { display: flex; flex-direction: column; align-items: center; padding: 22px 18px 20px; position: relative; overflow: hidden; }
  #page-speed .sp-hero::before { content: ""; position: absolute; inset: -40% -20% auto; height: 70%; background: radial-gradient(closest-side, rgba(34,211,238,.10), transparent); pointer-events: none; }
  #page-speed .sp-gauge { position: relative; width: 320px; max-width: 100%; aspect-ratio: 1 / .82; }
  #page-speed .sp-gauge svg { width: 100%; height: 100%; overflow: visible; }
  #page-speed .sp-trk { fill: none; stroke: rgba(255,255,255,.06); stroke-width: 16; stroke-linecap: round; }
  #page-speed .sp-val { fill: none; stroke: url(#sp-grad); stroke-width: 16; stroke-linecap: round; filter: drop-shadow(0 0 10px rgba(34,211,238,.35)); }
  #page-speed .sp-tick { fill: var(--muted-2); font-size: 10.5px; font-weight: 600; text-anchor: middle; dominant-baseline: middle; }
  #page-speed .sp-center { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; padding-top: 18px; }
  #page-speed .sp-num { font-size: 58px; font-weight: 800; letter-spacing: -.03em; line-height: 1; color: var(--text); font-variant-numeric: tabular-nums; }
  #page-speed .sp-unit { font-size: 13px; color: var(--muted); margin-top: 6px; letter-spacing: .06em; }
  #page-speed .sp-phase { font-size: 12px; margin-top: 10px; padding: 4px 10px; border-radius: 999px; background: rgba(255,255,255,.05); color: var(--muted); display: inline-flex; gap: 6px; align-items: center; }
  #page-speed .sp-phase i { width: 7px; height: 7px; border-radius: 50%; background: var(--muted-2); }
  #page-speed .sp-phase.down i { background: #22d3ee; box-shadow: 0 0 8px #22d3ee; animation: sp-pulse 1s infinite; }
  #page-speed .sp-phase.up i { background: #a78bfa; box-shadow: 0 0 8px #a78bfa; animation: sp-pulse 1s infinite; }
  #page-speed .sp-phase.ping i { background: #fbbf24; box-shadow: 0 0 8px #fbbf24; animation: sp-pulse 1s infinite; }
  #page-speed .sp-phase.done i { background: #34d399; }
  #page-speed .sp-phase.error i { background: #f87171; }
  @keyframes sp-pulse { 50% { opacity: .35; } }
  #page-speed .sp-go { margin-top: 18px; min-width: 210px; justify-content: center; font-size: 14px; padding: 11px 22px; }
  #page-speed .sp-bar { width: 100%; max-width: 360px; height: 4px; border-radius: 4px; background: rgba(255,255,255,.06); margin-top: 16px; overflow: hidden; }
  #page-speed .sp-bar i { display: block; height: 100%; width: 0; background: linear-gradient(90deg, #22d3ee, #a78bfa); transition: width .35s linear; }
  #page-speed .sp-server { font-size: 12px; color: var(--muted-2); margin-top: 10px; }
  #page-speed .sp-err { color: #fca5a5; font-size: 12.5px; margin-top: 8px; text-align: center; max-width: 380px; }
  #page-speed .sp-side { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
  #page-speed .sp-stats { display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; }
  #page-speed .sp-stat { padding: 16px 18px; border-radius: 14px; background: var(--card); border: 1px solid rgba(255,255,255,.06); position: relative; overflow: hidden; }
  #page-speed .sp-stat::after { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 3px; background: var(--c, #22d3ee); opacity: .85; }
  #page-speed .sp-stat .k { font-size: 11px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; color: var(--muted-2); }
  #page-speed .sp-stat .v { font-size: 30px; font-weight: 800; margin-top: 6px; color: var(--text); font-variant-numeric: tabular-nums; letter-spacing: -.02em; }
  #page-speed .sp-stat .v small { font-size: 13px; font-weight: 600; color: var(--muted); margin-left: 4px; letter-spacing: 0; }
  #page-speed .sp-stat.live .v { color: var(--c); }
  #page-speed .sp-chart { padding: 14px 16px 10px; }
  #page-speed .sp-chart canvas { width: 100%; height: 150px; display: block; }
  #page-speed .sp-legend { display: flex; gap: 14px; font-size: 11.5px; color: var(--muted); }
  #page-speed .sp-legend i { display: inline-block; width: 10px; height: 3px; border-radius: 2px; margin-right: 5px; vertical-align: middle; }
  #page-speed .sp-hist { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  #page-speed .sp-hist th { text-align: left; font-size: 11px; color: var(--muted-2); font-weight: 700; letter-spacing: .06em; text-transform: uppercase; padding: 6px 8px; }
  #page-speed .sp-hist td { padding: 8px; border-top: 1px solid rgba(255,255,255,.05); color: var(--text); font-variant-numeric: tabular-nums; }
  #page-speed .sp-hist td.m { color: var(--muted); }
  #page-speed .sp-empty { color: var(--muted-2); font-size: 12.5px; padding: 8px; }
  #page-speed .sp-note { font-size: 12px; color: var(--muted-2); line-height: 1.5; }
  `;

  /* ---- marcação --------------------------------------------------------------- */
  const ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 14l4-6"/><path d="M3.5 18a9 9 0 1 1 17 0"/><circle cx="12" cy="14" r="1.6"/></svg>';
  /* arco de 240° (de 150° a 390°), escala não linear para caber 1 Mbps e 1 Gbps */
  const A0 = 150, SWEEP = 240, R = 120, CX = 160, CY = 150;
  const MARKS = [0, 5, 10, 50, 100, 250, 500, 1000];
  function frac(v) {
    v = Math.max(0, v || 0);
    for (let i = 1; i < MARKS.length; i++) {
      if (v <= MARKS[i]) return ((i - 1) + (v - MARKS[i - 1]) / (MARKS[i] - MARKS[i - 1])) / (MARKS.length - 1);
    }
    return 1;
  }
  function pt(f, r) {
    const a = (A0 + SWEEP * f) * Math.PI / 180;
    return [CX + r * Math.cos(a), CY + r * Math.sin(a)];
  }
  function arc(f) {
    const [x0, y0] = pt(0, R), [x1, y1] = pt(Math.max(0.0001, f), R);
    const large = SWEEP * f > 180 ? 1 : 0;
    return `M${x0.toFixed(2)},${y0.toFixed(2)} A${R},${R} 0 ${large} 1 ${x1.toFixed(2)},${y1.toFixed(2)}`;
  }

  function skeleton() {
    const ticks = MARKS.map((m, i) => { const [x, y] = pt(i / (MARKS.length - 1), R - 30); return `<text class="sp-tick" x="${x.toFixed(1)}" y="${y.toFixed(1)}">${m >= 1000 ? '1G' : m}</text>`; }).join('');
    return `
      <header class="page-head">
        <div><h1>Velocidade da internet</h1><p class="sub">Ping, oscilação, download e upload · servidor de teste mais próximo (Cloudflare)</p></div>
      </header>
      <div class="sp-wrap">
        <section class="card sp-hero">
          <div class="sp-gauge">
            <svg viewBox="0 0 320 262" aria-hidden="true">
              <defs><linearGradient id="sp-grad" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#22d3ee"/><stop offset="1" stop-color="#a78bfa"/></linearGradient></defs>
              <path class="sp-trk" d="${arc(1)}"/>
              <path class="sp-val" id="sp-arc" d="${arc(0)}"/>
              ${ticks}
            </svg>
            <div class="sp-center">
              <div class="sp-num" id="sp-num">0</div>
              <div class="sp-unit">Mbps</div>
              <div class="sp-phase" id="sp-phase"><i></i><span id="sp-phase-t">Pronto para testar</span></div>
            </div>
          </div>
          <button class="btn primary sp-go" id="sp-go">${ICON}<span>Iniciar teste</span></button>
          <div class="sp-bar"><i id="sp-bar"></i></div>
          <div class="sp-server" id="sp-server">Servidor: escolhido automaticamente</div>
          <div class="sp-err hidden" id="sp-err"></div>
        </section>
        <div class="sp-side">
          <div class="sp-stats">
            <div class="sp-stat" id="sp-s-down" style="--c:#22d3ee"><div class="k">Download</div><div class="v"><span id="sp-down">—</span><small>Mbps</small></div></div>
            <div class="sp-stat" id="sp-s-up" style="--c:#a78bfa"><div class="k">Upload</div><div class="v"><span id="sp-up">—</span><small>Mbps</small></div></div>
            <div class="sp-stat" style="--c:#fbbf24"><div class="k">Ping</div><div class="v"><span id="sp-ping">—</span><small>ms</small></div></div>
            <div class="sp-stat" style="--c:#34d399"><div class="k">Oscilação (jitter)</div><div class="v"><span id="sp-jit">—</span><small>ms</small></div></div>
          </div>
          <section class="card sp-chart">
            <div class="card-title"><span>Durante o teste</span><span class="sp-legend"><span><i style="background:#22d3ee"></i>Download</span><span><i style="background:#a78bfa"></i>Upload</span></span></div>
            <canvas id="sp-canvas" height="150"></canvas>
          </section>
          <section class="card" style="padding:14px 16px">
            <div class="card-title"><span>Últimos testes</span></div>
            <div id="sp-hist"></div>
            <p class="sp-note">O teste usa várias conexões ao mesmo tempo e ignora os primeiros 1,5 s de cada etapa, como os medidores profissionais. Para o resultado mais fiel, pause downloads e streaming durante o teste.</p>
          </section>
        </div>
      </div>`;
  }

  function inject() {
    if (!$('#sp-css')) { const st = document.createElement('style'); st.id = 'sp-css'; st.textContent = CSS; document.head.appendChild(st); }
    const nav = $('#nav');
    if (nav && !$(`.nav-item[data-page="${PAGE}"]`, nav)) {
      const b = document.createElement('button');
      b.className = 'nav-item';
      b.dataset.page = PAGE;
      b.title = 'Teste de velocidade da internet';
      b.innerHTML = `${ICON}<span class="label">Velocidade</span>`;
      const net = $('.nav-item[data-page="network"]', nav);
      if (net) net.after(b); else nav.appendChild(b);
    }
    const main = $('#main');
    if (main && !$('#page-speed')) {
      const s = document.createElement('section');
      s.className = 'page';
      s.dataset.page = PAGE;
      s.id = 'page-speed';
      s.innerHTML = skeleton();
      main.appendChild(s);
    }
  }

  /* ---- navegação ---------------------------------------------------------------- */
  const isActive = () => { const s = $('#page-speed'); return !!(s && s.classList.contains('active')); };
  function activate() {
    $$('.page').forEach((p) => p.classList.toggle('active', p.dataset.page === PAGE));
    $$('.nav-item[data-page]').forEach((b) => b.classList.toggle('active', b.dataset.page === PAGE));
    try { localStorage.setItem('syspulse.xpage', ''); } catch (e) { /* */ }
    const main = $('#main'); if (main) main.scrollTop = 0;
    poll();
  }

  /* ---- estado + desenho suave ------------------------------------------------- */
  const S = { st: null, shown: 0, target: 0, raf: 0, timer: 0, chartN: -1 };

  function animate() {
    if (S.raf) return;
    const loop = () => {
      S.raf = 0;
      const k = REDUCED.matches ? 1 : 0.14;
      S.shown += (S.target - S.shown) * k;
      if (Math.abs(S.target - S.shown) < 0.05) S.shown = S.target;
      $('#sp-arc').setAttribute('d', arc(frac(S.shown)));
      $('#sp-num').textContent = S.shown >= 100 ? Math.round(S.shown) : nf(1).format(S.shown);
      if (S.shown !== S.target && !document.hidden) S.raf = requestAnimationFrame(loop);
    };
    S.raf = requestAnimationFrame(loop);
  }

  function drawChart(samples) {
    const c = $('#sp-canvas');
    if (!c || !isActive()) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.floor(c.getBoundingClientRect().width), h = 150;
    if (!w) return;
    if (c.width !== Math.round(w * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
    const ctx = c.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const T = 8, B = 6, ph = h - T - B;
    ctx.strokeStyle = 'rgba(255,255,255,.05)';
    for (let i = 1; i <= 3; i++) { const y = Math.round(T + ph * i / 4) + 0.5; ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); }
    if (!samples || samples.length < 2) return;
    const max = Math.max(10, ...samples.map((s) => s[1])) * 1.15;
    const N = Math.max(samples.length, 80);
    const step = w / (N - 1);
    for (const [kind, color] of [['down', '#22d3ee'], ['up', '#a78bfa']]) {
      const pts = [];
      samples.forEach((s, i) => { if (s[0] === kind) pts.push([i * step, T + ph - clamp(s[1] / max, 0, 1) * ph]); });
      if (pts.length < 2) continue;
      const g = ctx.createLinearGradient(0, T, 0, T + ph);
      g.addColorStop(0, color + '55'); g.addColorStop(1, color + '00');
      ctx.beginPath(); ctx.moveTo(pts[0][0], T + ph);
      pts.forEach((p) => ctx.lineTo(p[0], p[1]));
      ctx.lineTo(pts[pts.length - 1][0], T + ph); ctx.closePath(); ctx.fillStyle = g; ctx.fill();
      ctx.beginPath(); pts.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
      ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.lineJoin = 'round'; ctx.stroke();
    }
  }

  function render() {
    const st = S.st;
    if (!st) return;
    const running = !!st.running;
    const go = $('#sp-go');
    go.innerHTML = running ? `${ICON}<span>Cancelar</span>` : `${ICON}<span>${st.phase === 'done' ? 'Testar de novo' : 'Iniciar teste'}</span>`;
    go.classList.toggle('primary', !running);
    const ph = $('#sp-phase');
    ph.className = 'sp-phase ' + (st.phase || '');
    $('#sp-phase-t').textContent = st.phase === 'idle' ? 'Pronto para testar' : (st.phase_label || '');
    $('#sp-bar').style.width = Math.round((st.progress || 0) * 100) + '%';
    $('#sp-server').textContent = st.server ? 'Servidor: ' + st.server : 'Servidor: escolhido automaticamente';
    const err = $('#sp-err');
    err.classList.toggle('hidden', !st.error);
    err.textContent = st.error || '';
    $('#sp-down').textContent = fmtMbps(st.phase === 'down' ? st.live_mbps : st.down_mbps);
    $('#sp-up').textContent = fmtMbps(st.phase === 'up' ? st.live_mbps : st.up_mbps);
    $('#sp-ping').textContent = fmtMs(st.ping_ms);
    $('#sp-jit').textContent = fmtMs(st.jitter_ms);
    $('#sp-s-down').classList.toggle('live', st.phase === 'down');
    $('#sp-s-up').classList.toggle('live', st.phase === 'up');
    /* ponteiro: ao vivo durante a medição; ao terminar mostra o download */
    S.target = running ? (st.live_mbps || 0) : (st.phase === 'done' ? (st.down_mbps || 0) : 0);
    animate();
    if (st.samples && st.samples.length !== S.chartN) { S.chartN = st.samples.length; drawChart(st.samples); }
    renderHist(st.history || []);
  }

  let histKey = '';
  function renderHist(h) {
    const key = h.map((r) => r.t).join(',');
    if (key === histKey) return;
    histKey = key;
    const el = $('#sp-hist');
    if (!h.length) { el.innerHTML = '<div class="sp-empty">Nenhum teste ainda.</div>'; return; }
    const df = new Intl.DateTimeFormat('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
    el.innerHTML = `<table class="sp-hist"><thead><tr><th>Quando</th><th>Download</th><th>Upload</th><th>Ping</th></tr></thead><tbody>${
      h.slice(0, 8).map((r) => `<tr><td class="m">${df.format(new Date(r.t * 1000))}</td><td>${fmtMbps(r.down_mbps)} Mbps</td><td>${fmtMbps(r.up_mbps)} Mbps</td><td>${fmtMs(r.ping_ms)} ms</td></tr>`).join('')
    }</tbody></table>`;
  }

  async function poll() {
    clearTimeout(S.timer);
    try { S.st = await call('speed_status'); } catch (e) { S.st = { phase: 'error', error: e.message || String(e), history: [] }; }
    render();
    if (S.st && S.st.running) S.timer = setTimeout(poll, 200);
  }

  async function toggle() {
    const running = S.st && S.st.running;
    try { await call(running ? 'speed_cancel' : 'speed_start'); } catch (e) { /* mostrado no próximo poll */ }
    S.chartN = -1;
    setTimeout(poll, 120);
  }

  function boot() {
    inject();
    const btn = $(`.nav-item[data-page="${PAGE}"]`);
    if (btn) btn.addEventListener('click', activate);
    $('#sp-go').addEventListener('click', toggle);
    const sec = $('#page-speed');
    new MutationObserver(() => { if (isActive()) { poll(); drawChart(S.st && S.st.samples); } })
      .observe(sec, { attributes: true, attributeFilter: ['class'] });
    window.addEventListener('resize', () => { if (isActive()) drawChart(S.st && S.st.samples); });
    window.SysPulseSpeed = { open: activate };
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();

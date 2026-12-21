/* ==========================================================================
   SysPulse – extras.js
   Abas "Temperaturas" e "Benchmark" (ADENDO 2 do CONTRACT.md).
   Carregado com defer ANTES de app.js. Injeta navegação, seções e o
   mini-stat #side-temp; controla o próprio polling e usa
   window.pywebview.api (ou um mock completo quando aberto no navegador).
   Sem bibliotecas. ES2020.
   ========================================================================== */
(function () {
  'use strict';

  /* =========================================================================
   * 1. Utilidades
   * ======================================================================= */
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const isNum = (v) => typeof v === 'number' && isFinite(v);
  const nowS = () => Date.now() / 1000;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  /* Intl.NumberFormat em cache: toLocaleString(…, opções) cria um formatador novo a cada chamada
     (~20–40 µs); com centenas de células por atualização isso pesava. Saída idêntica. */
  const NUM_FMT = {};
  const numFmt = (d) => NUM_FMT[d] || (NUM_FMT[d] = new Intl.NumberFormat('pt-BR', { minimumFractionDigits: d, maximumFractionDigits: d }));

  function fmtN(v, dec) {
    if (!isNum(v)) return '—';
    const d = dec == null ? 0 : dec;
    return numFmt(d).format(v);
  }

  /* casas decimais automáticas para métricas de benchmark */
  function fmtAuto(v) {
    if (!isNum(v)) return v == null ? '—' : String(v);
    const a = Math.abs(v);
    if (Number.isInteger(v)) return fmtN(v, 0);
    return fmtN(v, a >= 100 ? 0 : a >= 10 ? 1 : 2);
  }

  const UNIT_DEC = { '°C': 1, 'W': 1, '%': 0, 'RPM': 0, 'MHz': 0, 'V': 3, 'MB': 0 };
  function fmtVal(v, unit) {
    if (!isNum(v)) return '—';
    let d = UNIT_DEC[unit] != null ? UNIT_DEC[unit] : 1;
    if (unit === 'W' && Math.abs(v) >= 100) d = 0;
    return `${fmtN(v, d)}${unit ? (unit === '%' ? '%' : ' ' + unit) : ''}`;
  }

  function fmtBytes(b) {
    if (!isNum(b)) return '—';
    const u = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    let v = b;
    while (Math.abs(v) >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return `${fmtN(v, i === 0 ? 0 : 1)} ${u[i]}`;
  }

  function fmtDur(s) {
    if (!isNum(s) || s < 0) return '—';
    s = Math.round(s);
    if (s < 60) return `${s} s`;
    const m = Math.floor(s / 60);
    const r = s % 60;
    if (m < 60) return r ? `${m} min ${String(r).padStart(2, '0')} s` : `${m} min`;
    return `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')} min`;
  }

  function fmtClock(s) {
    if (!isNum(s) || s < 0) return '--:--';
    s = Math.round(s);
    const m = Math.floor(s / 60);
    return `${String(m).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
  }

  function fmtDate(ts) {
    if (!isNum(ts)) return '—';
    return new Date(ts * 1000).toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', year: '2-digit', hour: '2-digit', minute: '2-digit' });
  }

  function fmtTime(ts, withSec) {
    const o = { hour: '2-digit', minute: '2-digit' };
    if (withSec) o.second = '2-digit';
    return new Date(ts * 1000).toLocaleTimeString('pt-BR', o);
  }

  function fmtAgo(ts) {
    if (!isNum(ts)) return '';
    const d = Math.max(0, nowS() - ts);
    if (d < 60) return 'agora';
    if (d < 3600) return `há ${Math.round(d / 60)} min`;
    return `há ${fmtN(d / 3600, 1)} h`;
  }

  /* "1 arquivo" / "2 arquivos" */
  function plural(n, one, many) { return n === 1 ? one : many; }
  const nPl = (n, one, many) => `${fmtN(n, 0)} ${plural(n, one, many)}`;

  function lsGet(k, def) { try { const v = localStorage.getItem(k); return v == null ? def : v; } catch (e) { return def; } }
  function lsSet(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* ignore */ } }

  /* ---------- cores de temperatura (ciano → verde → âmbar → vermelho) ---------- */
  const C_CYAN = [34, 211, 238], C_GREEN = [52, 211, 153], C_AMBER = [251, 191, 36], C_RED = [248, 113, 113];
  function mixRGB(a, b, t) { return a.map((x, i) => Math.round(x + (b[i] - x) * t)); }
  function tempRGB(v, warn, crit) {
    const w = isNum(warn) ? warn : 80;
    const c = isNum(crit) && crit > w ? crit : w + 10;
    const stops = [[w * 0.45, C_CYAN], [w * 0.72, C_GREEN], [w, C_AMBER], [c, C_RED]];
    if (!isNum(v) || v <= stops[0][0]) return C_CYAN;
    for (let i = 1; i < stops.length; i++) {
      if (v <= stops[i][0]) {
        const t = (v - stops[i - 1][0]) / (stops[i][0] - stops[i - 1][0]);
        return mixRGB(stops[i - 1][1], stops[i][1], t);
      }
    }
    return C_RED;
  }
  const rgbStr = (c, a) => (a == null ? `rgb(${c[0]},${c[1]},${c[2]})` : `rgba(${c[0]},${c[1]},${c[2]},${a})`);
  function tempColor(v, warn, crit) { return rgbStr(tempRGB(v, warn, crit)); }

  /* ---------- ícones ---------- */
  function svgI(paths, cls) {
    return `<svg${cls ? ` class="${cls}"` : ''} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
  }
  /* sprite do index.html */
  function useI(name, cls) { return svgI(`<use href="#${name}"/>`, cls); }

  const P = {
    thermo: '<path d="M14 14.8V4a2 2 0 0 0-4 0v10.8a4 4 0 1 0 4 0z"/><path d="M12 10v6"/>',
    gauge: '<path d="M4.9 19.1a10 10 0 1 1 14.2 0"/><path d="M12 13l4.2-4.2"/><circle cx="12" cy="13" r="1.6"/><path d="M12 5.6v1.6M6.8 8.1l1.1 1.1M17.2 8.1l-1.1 1.1M5 13h1.6M17.4 13H19"/>',
    cpu: '<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
    cores: '<rect x="3" y="3" width="8" height="8" rx="1.6"/><rect x="13" y="3" width="8" height="8" rx="1.6"/><rect x="3" y="13" width="8" height="8" rx="1.6"/><rect x="13" y="13" width="8" height="8" rx="1.6"/>',
    ram: '<rect x="2" y="7" width="20" height="10" rx="2"/><path d="M6 11h2v2H6zM11 11h2v2h-2zM16 11h2v2h-2zM6 17v2M10 17v2M14 17v2M18 17v2"/>',
    disk: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><circle cx="12" cy="11" r="4"/><circle cx="12" cy="11" r=".6"/><path d="M7 17.2h.01M17 17.2h-3"/>',
    shuffle: '<path d="M16 3h5v5M4 20L21 3M21 16v5h-5M15 15l6 6M4 4l5 5"/>',
    gpu: '<rect x="2" y="6" width="20" height="12" rx="2"/><circle cx="9" cy="12" r="3"/><path d="M15 10h4M15 14h4M6 18v2M10 18v2M14 18v2"/>',
    board: '<rect x="3" y="3" width="18" height="18" rx="2.5"/><rect x="7" y="7" width="6" height="6" rx="1"/><path d="M16 7h2M16 10.5h2M7 16.5h4M14 16.5h4"/>',
    mem: '<rect x="3" y="8" width="18" height="8" rx="1.5"/><path d="M7 16v3M12 16v3M17 16v3M7 12h.01M12 12h.01M17 12h.01"/>',
    flame: '<path d="M12 22c4 0 7-2.7 7-6.8 0-3.6-2.4-6-4.2-8.2-.5 2-1.6 3.2-2.8 3.6.3-3.3-1-6.5-3.5-8.6C8.8 5.8 5 8.6 5 15.2 5 19.3 8 22 12 22z"/>',
    edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
    trophy: '<path d="M8 21h8M12 17v4M7 4h10v4a5 5 0 0 1-10 0z"/><path d="M17 5h3v2a3 3 0 0 1-3 3M7 5H4v2a3 3 0 0 0 3 3"/>',
    history: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5M12 7v5l3 2"/>',
    suite: '<path d="M5 3l14 9-14 9z"/><path d="M19 4v16"/>',
    chart: '<path d="M3 3v18h18"/><path d="M7 15l4-5 4 3 5-7"/>',
  };

  const HW_LABEL = { cpu: 'CPU', gpu: 'GPU', disk: 'Discos', board: 'Placa-mãe', memory: 'Memória' };
  const HW_ICON = { cpu: P.cpu, gpu: P.gpu, disk: P.disk, board: P.board, memory: P.mem };
  const HW_ORDER = { cpu: 0, gpu: 1, disk: 2, board: 3, memory: 4 };
  const KIND_LABEL = { temp: 'Temperatura', fan: 'Ventoinha', power: 'Potência', load: 'Carga', clock: 'Frequência', voltage: 'Tensão', data: 'Dados' };
  const KIND_ORDER = { temp: 0, load: 1, power: 2, fan: 3, clock: 4, voltage: 5, data: 6 };
  const LVL_LABEL = { ok: 'Normal', warn: 'Atenção', crit: 'Crítico' };
  const SERIES_COLORS = ['#22d3ee', '#a78bfa', '#34d399', '#fbbf24', '#f472b6', '#60a5fa', '#fb923c', '#2dd4bf', '#e879f9', '#a3e635', '#f87171', '#94a3b8'];

  /* =========================================================================
   * 2. Toasts e modal
   * ======================================================================= */
  const TOAST_ICON = { ok: 'i-check', danger: 'i-x', info: 'i-info', warn: 'i-warn' };
  function toast(type, title, text, ms) {
    const host = $('#toasts');
    if (!host) return;
    type = TOAST_ICON[type] ? type : 'info';
    while (host.children.length >= 5) host.firstElementChild.remove();
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.setAttribute('role', type === 'danger' ? 'alert' : 'status');
    el.innerHTML = `${useI(TOAST_ICON[type])}<div class="msg"><b>${esc(title)}</b>${esc(text || '')}</div>`;
    host.appendChild(el);
    setTimeout(() => {
      el.classList.add('out');
      setTimeout(() => el.remove(), 260);
    }, ms || 3500);
  }

  let modalCleanup = null;
  function ensureModal() {
    let ov = $('#modal');
    if (ov && $('#modal-title') && $('#modal-body') && $('#modal-actions')) {
      return { ov, title: $('#modal-title'), body: $('#modal-body'), actions: $('#modal-actions'), own: false };
    }
    ov = $('#x-modal');
    if (!ov) {
      ov = document.createElement('div');
      ov.id = 'x-modal';
      ov.className = 'modal-overlay hidden';
      ov.setAttribute('role', 'dialog');
      ov.setAttribute('aria-modal', 'true');
      ov.innerHTML = '<div class="modal"><h3 id="x-modal-title"></h3><div id="x-modal-body" class="modal-body"></div><div id="x-modal-actions" class="modal-actions"></div></div>';
      document.body.appendChild(ov);
      ov.addEventListener('mousedown', (e) => { if (e.target === ov) closeModal(); });
    }
    return { ov, title: $('#x-modal-title'), body: $('#x-modal-body'), actions: $('#x-modal-actions'), own: true };
  }

  /* o #modal é compartilhado com app.js e os outros módulos: o estilo de perigo não pode sobrar */
  function setModalDanger(m, on) {
    const box = m.ov.querySelector('.modal');
    if (box) { box.classList.toggle('danger', !!on); if (!on) box.classList.remove('strong'); }
  }
  function closeModal() {
    const m = ensureModal();
    m.ov.classList.add('hidden');
    m.ov.setAttribute('hidden', '');
    setModalDanger(m, false);
    if (modalCleanup) { const f = modalCleanup; modalCleanup = null; f(); }
  }

  /* buttons: [{label, cls, primary:bool, cancel:bool, onClick:() => bool|Promise<bool> (false mantém aberto)}]
   * danger: foco inicial em Cancelar. Enter só aciona o botão que está com o foco (regra do app.js);
   * a única exceção é Enter dentro de um campo de um formulário que não é de perigo (= Salvar). */
  function openModal(titleHtml, bodyHtml, buttons, danger) {
    const m = ensureModal();
    if (modalCleanup) { const f = modalCleanup; modalCleanup = null; f(); }
    setModalDanger(m, danger);
    m.title.innerHTML = titleHtml;
    m.body.innerHTML = bodyHtml;
    m.actions.innerHTML = '';
    let primary = null;
    let cancelBtn = null;
    buttons.forEach((b) => {
      const el = document.createElement('button');
      el.type = 'button';
      el.className = `btn ${b.cls || ''}`.trim();
      el.textContent = b.label;
      el.addEventListener('click', async () => {
        let keep = false;
        if (b.onClick) {
          try { keep = (await b.onClick()) === false; } catch (e) { keep = true; }
        }
        if (!keep) closeModal();
      });
      if (b.primary) primary = el;
      if (b.cancel) cancelBtn = el;
      m.actions.appendChild(el);
    });
    /* Escape em fase de captura: evita que o handler do app.js feche sem resolver */
    const onKey = (e) => {
      if (m.ov.classList.contains('hidden')) return;
      if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); if (cancelBtn) cancelBtn.click(); else closeModal(); }
      else if (e.key === 'Enter' && primary && !danger) {
        const a = document.activeElement;
        if (a && (a.tagName === 'INPUT' || a.tagName === 'SELECT') && m.body.contains(a)) { e.preventDefault(); e.stopImmediatePropagation(); primary.click(); }
      }
    };
    window.addEventListener('keydown', onKey, true);
    modalCleanup = () => window.removeEventListener('keydown', onKey, true);
    m.ov.classList.remove('hidden');
    m.ov.removeAttribute('hidden');
    setTimeout(() => {
      const first = m.body.querySelector('input, select');
      if (first) { first.focus(); if (first.select) first.select(); } else if (danger && cancelBtn) cancelBtn.focus(); else if (primary) primary.focus();
    }, 40);
  }

  function confirmModal(title, html, okLabel, danger) {
    return new Promise((resolve) => {
      let done = false;
      const fin = (v) => { if (!done) { done = true; resolve(v); } };
      openModal(`${useI('i-warn')}${esc(title)}`, html, [
        { label: 'Cancelar', cls: 'ghost', cancel: true, onClick: () => fin(false) },
        { label: okLabel || 'Confirmar', cls: danger ? 'danger' : 'primary', primary: true, onClick: () => fin(true) },
      ], !!danger);
      const prev = modalCleanup;
      modalCleanup = () => { if (prev) prev(); fin(false); };
    });
  }

  /* =========================================================================
   * 3. Camada de API (pywebview ou mock)
   * ======================================================================= */
  let backend = null;
  let isMock = false;
  let readyResolve;
  const ready = new Promise((r) => { readyResolve = r; });

  function tryReal() {
    if (backend && !isMock) return true;
    if (window.pywebview && window.pywebview.api) {
      backend = window.pywebview.api;
      isMock = false;
      readyResolve();
      return true;
    }
    return false;
  }

  function initBackend() {
    window.addEventListener('pywebviewready', tryReal);
    setTimeout(() => {
      if (backend) return;
      if (!tryReal()) {
        backend = createMock();
        isMock = true;
        document.documentElement.classList.add('x-mock');
        readyResolve();
        $$('.x-demo').forEach((el) => el.classList.remove('hidden'));
      }
    }, 1500);
  }

  async function call(method, ...args) {
    await ready;
    /* pywebview pode anexar métodos depois; resolve dinamicamente */
    const b = (!isMock && window.pywebview && window.pywebview.api) ? window.pywebview.api : backend;
    const fn = b && b[method];
    if (typeof fn !== 'function') throw new Error(`Método ${method} indisponível nesta versão do SysPulse`);
    return fn.apply(b, args);
  }

  /* =========================================================================
   * 4. MOCK (navegador sem pywebview)
   * ======================================================================= */
  function createMock() {
    const mockCpuTemp = /[?&]cputemp=1/.test(location.search) || lsGet('syspulse.mock.cputemp', '0') === '1';
    const T0 = nowS();
    const rnd = (a) => (Math.random() - 0.5) * a;
    const ST = { stress: null, stressLast: null };
    const stressLoad = () => (ST.stress && ST.stress.cpu ? 1 : 0);

    const defs = [];
    const add = (d) => defs.push(Object.assign({ min: null, max: null, sum: 0, n: 0, value: null, since: null }, d));
    const cpuName = 'Intel Xeon E5-2680 v4 @ 2.40GHz';
    const gpuName = 'NVIDIA GeForce RTX 3060';
    const gpuLoad = (t) => clamp(18 + 14 * Math.sin(t / 97) + 8 * Math.sin(t / 23 + 1) + rnd(5), 2, 99);
    const cpuLoad = (t, s) => (s ? clamp(97 + rnd(4), 90, 100) : clamp(14 + 10 * Math.sin(t / 53) + 5 * Math.sin(t / 11) + rnd(6), 1, 100));

    add({ id: 'cpu.load', hw: 'cpu', hw_name: cpuName, kind: 'load', name: 'Carga total', unit: '%', gen: (t, s) => cpuLoad(t, s) });
    add({ id: 'cpu.clock', hw: 'cpu', hw_name: cpuName, kind: 'clock', name: 'Frequência efetiva', unit: 'MHz', gen: (t, s) => (s ? 2900 : 2400 + 400 * Math.max(0, Math.sin(t / 40))) + rnd(60) });
    if (mockCpuTemp) {
      add({ id: 'cpu.package.temp', hw: 'cpu', hw_name: cpuName, kind: 'temp', name: 'Pacote', unit: '°C', warn: 80, crit: 95, gen: (t, s) => 36 + 0.28 * cpuLoad(t, s) + (s ? 14 : 0) + 3 * Math.sin(t / 200) + rnd(1.5) });
      for (let i = 0; i < 4; i++) {
        add({ id: `cpu.core${i}.temp`, hw: 'cpu', hw_name: cpuName, kind: 'temp', name: `Núcleo #${i}`, unit: '°C', warn: 80, crit: 95, gen: (t, s) => 33 + 0.27 * cpuLoad(t, s) + (s ? 13 : 0) + i * 0.8 + rnd(2.5) });
      }
    }
    add({ id: 'gpu0.temp', hw: 'gpu', hw_name: gpuName, kind: 'temp', name: 'Núcleo da GPU', unit: '°C', warn: 80, crit: 90, gen: (t) => clamp(47 + 0.38 * gpuLoad(t) + 7 * Math.sin(t / 310) + rnd(1.2), 44, 76) });
    add({ id: 'gpu0.load', hw: 'gpu', hw_name: gpuName, kind: 'load', name: 'Uso da GPU', unit: '%', gen: (t) => gpuLoad(t) });
    add({ id: 'gpu0.fan', hw: 'gpu', hw_name: gpuName, kind: 'fan', name: 'Ventoinha', unit: '%', gen: (t) => clamp(32 + 0.5 * gpuLoad(t) + rnd(2), 30, 85) });
    add({ id: 'gpu0.power', hw: 'gpu', hw_name: gpuName, kind: 'power', name: 'Potência da placa', unit: 'W', gen: (t) => 22 + 1.45 * gpuLoad(t) + rnd(6) });
    add({ id: 'gpu0.clock_core', hw: 'gpu', hw_name: gpuName, kind: 'clock', name: 'Frequência do núcleo', unit: 'MHz', gen: (t) => 1320 + 6 * gpuLoad(t) + rnd(30) });
    add({ id: 'gpu0.clock_mem', hw: 'gpu', hw_name: gpuName, kind: 'clock', name: 'Frequência da memória', unit: 'MHz', gen: () => 7500 });
    add({ id: 'gpu0.mem_used', hw: 'gpu', hw_name: gpuName, kind: 'data', name: 'VRAM em uso', unit: 'MB', gen: (t) => 2150 + 380 * Math.sin(t / 180) + rnd(30) });
    add({ id: 'disk.S4EWNX0R.temp', hw: 'disk', hw_name: 'Samsung SSD 970 EVO Plus 1TB', kind: 'temp', name: 'Temperatura (C:)', unit: '°C', warn: 60, crit: 70, gen: (t, s) => 31 + 2 * Math.sin(t / 420 + 2) + (s ? 1.5 : 0) + rnd(0.6) });
    add({ id: 'disk.50026B77.temp', hw: 'disk', hw_name: 'Kingston SA400S37 480GB', kind: 'temp', name: 'Temperatura (D:)', unit: '°C', warn: 60, crit: 70, gen: (t) => 28 + 1.5 * Math.sin(t / 510) + rnd(0.5) });
    add({ id: 'board.acpi.tz0.temp', hw: 'board', hw_name: 'Zona térmica ACPI (\\_TZ.THRM)', kind: 'temp', name: 'Zona térmica 0', unit: '°C', warn: 80, crit: 95, gen: () => 27.8 });

    const thresholds = {};
    defs.forEach((d) => { thresholds[d.id] = { warn: d.warn == null ? null : d.warn, crit: d.crit == null ? null : d.crit }; });

    /* histórico 1 h pré-preenchido */
    const H = { t: [], series: {} };
    defs.forEach((d) => { H.series[d.id] = []; });
    for (let k = 1799; k >= 1; k--) {
      const t = T0 - k * 2;
      H.t.push(t);
      defs.forEach((d) => H.series[d.id].push(Math.round(d.gen(t - T0 + 5000, false) * 10) / 10));
    }

    function levelOf(d) {
      const th = thresholds[d.id] || {};
      if (!isNum(d.value) || d.kind !== 'temp') return 'ok';
      if (isNum(th.crit) && d.value >= th.crit) return 'crit';
      if (isNum(th.warn) && d.value >= th.warn) return 'warn';
      return 'ok';
    }

    function sample() {
      const t = nowS();
      const s = stressLoad();
      defs.forEach((d) => {
        const v = Math.round(d.gen(t - T0 + 5000, s) * 10) / 10;
        d.value = v;
        d.min = d.min == null ? v : Math.min(d.min, v);
        d.max = d.max == null ? v : Math.max(d.max, v);
        d.sum += v; d.n += 1;
        const lvl = levelOf(d);
        if (lvl !== 'ok') { if (!d.since) d.since = t; } else d.since = null;
      });
      H.t.push(t);
      defs.forEach((d) => H.series[d.id].push(d.value));
      if (H.t.length > 1800) { H.t.shift(); defs.forEach((d) => H.series[d.id].shift()); }
      /* estresse: para sozinho ao atingir crítico ou fim do tempo */
      if (ST.stress) {
        const el = t - ST.stress.start;
        const critHit = defs.find((d) => levelOf(d) === 'crit');
        if (critHit) stopStress(`Parado automaticamente: ${critHit.name} atingiu o limite crítico`);
        else if (el >= ST.stress.minutes * 60) stopStress('Tempo concluído');
      }
    }
    sample();
    setInterval(sample, 2000);

    function snapshot() {
      return {
        interval: 2,
        cpu_temp_available: mockCpuTemp,
        sources: [
          { id: 'nvidia-smi', ok: true, msg: 'nvidia-smi 551.86 · 1 GPU' },
          { id: 'storage', ok: true, msg: 'MSFT_StorageReliabilityCounter · 2 discos' },
          { id: 'lhm', ok: mockCpuTemp, msg: mockCpuTemp ? 'LibreHardwareMonitorLib 0.9.3' : 'LibreHardwareMonitorLib.dll não encontrada' },
          { id: 'acpi', ok: true, msg: 'MSAcpi_ThermalZoneTemperature · 1 zona' },
          { id: 'pdh', ok: true, msg: 'Contadores de desempenho' },
        ],
        sensors: defs.map((d) => {
          const th = thresholds[d.id] || {};
          return {
            id: d.id, hw: d.hw, hw_name: d.hw_name, kind: d.kind, name: d.name, value: d.value, unit: d.unit,
            min: d.min, max: d.max, avg: d.n ? Math.round((d.sum / d.n) * 10) / 10 : null,
            warn: d.kind === 'temp' ? th.warn : null, crit: d.kind === 'temp' ? th.crit : null, level: levelOf(d),
          };
        }),
        alerts: defs.filter((d) => levelOf(d) !== 'ok').map((d) => ({ id: d.id, name: `${HW_LABEL[d.hw] || d.hw} · ${d.name}`, value: d.value, level: levelOf(d), since: d.since })),
      };
    }

    /* ---------- benchmark ---------- */
    const LIST = [
      { id: 'cpu_single', name: 'CPU 1 núcleo', desc: 'SHA-256, compressão zlib e operações inteiras em uma única thread.', kind: 'cpu', est_s: 20, needs: [] },
      { id: 'cpu_multi', name: 'CPU todos os núcleos', desc: 'Mesma carga distribuída em todos os núcleos lógicos; mede o escalonamento.', kind: 'cpu', est_s: 25, needs: [] },
      { id: 'ram_bw', name: 'Memória RAM', desc: 'Largura de banda de leitura, gravação e cópia em blocos grandes.', kind: 'ram', est_s: 15, needs: [] },
      { id: 'disk_seq', name: 'Disco sequencial', desc: 'Leitura e gravação sequencial em blocos de 1 MB, sem cache do Windows.', kind: 'disk', est_s: 30, needs: ['drive', 'size_mb'] },
      { id: 'disk_rand', name: 'Disco aleatório 4K', desc: 'IOPS de leitura e gravação aleatória em blocos de 4 KB.', kind: 'disk', est_s: 30, needs: ['drive', 'size_mb'] },
      { id: 'gpu_webgl', name: 'GPU WebGL', desc: 'Fractal de Mandelbrot 1920×1080 com 512 iterações por pixel via WebGL2.', kind: 'gpu', est_s: 14, needs: [] },
      { id: 'suite', name: 'Suíte completa', desc: 'CPU, RAM e disco em sequência.', kind: 'suite', est_s: 120, needs: [] },
    ];
    const NAME = {}; LIST.forEach((b) => { NAME[b.id] = b.name; });
    const DUR = { cpu_single: 7, cpu_multi: 8, ram_bw: 6, disk_seq: 8, disk_rand: 8 };
    const PHASES = {
      cpu_single: ['Calculando SHA-256', 'Compressão zlib', 'Operações inteiras'],
      cpu_multi: ['SHA-256 em 28 threads', 'zlib em 28 threads', 'Inteiros em 28 threads'],
      ram_bw: ['Leitura sequencial', 'Gravação sequencial', 'Cópia de blocos'],
      disk_seq: ['Criando arquivo de teste', 'Gravação sequencial', 'Leitura sequencial', 'Removendo arquivo de teste'],
      disk_rand: ['Preparando arquivo de teste', 'Leitura aleatória 4K', 'Gravação aleatória 4K'],
    };
    const MACHINE = { cpu: cpuName, ram_gb: 32, gpu: gpuName };
    const jit = (v, p) => v * (1 + rnd(p || 0.08));
    const m = (value, unit, label) => ({ value: Math.round(value * 100) / 100, unit, label });

    function makeResult(id, opts) {
      const drive = (opts && opts.drive) || 'C:\\';
      const dk = drive[0].toUpperCase();
      let metrics, score;
      if (id === 'cpu_single') {
        metrics = { sha256_mbs: m(jit(432), 'MB/s', 'SHA-256'), zlib_mbs: m(jit(71), 'MB/s', 'Compressão zlib'), int_mops: m(jit(31.5), 'Mops/s', 'Operações inteiras') };
        score = metrics.sha256_mbs.value * 1.2 + metrics.zlib_mbs.value * 4 + metrics.int_mops.value * 7;
      } else if (id === 'cpu_multi') {
        const sc = jit(21.4, 0.05);
        metrics = { sha256_mbs: m(432 * sc, 'MB/s', 'SHA-256'), zlib_mbs: m(71 * sc, 'MB/s', 'Compressão zlib'), int_mops: m(31.5 * sc, 'Mops/s', 'Operações inteiras'), scaling: m(sc, '×', 'Escalonamento') };
        score = metrics.sha256_mbs.value * 1.2 + metrics.zlib_mbs.value * 4 + metrics.int_mops.value * 7;
      } else if (id === 'ram_bw') {
        metrics = { read_gbs: m(jit(38.5), 'GB/s', 'Leitura'), write_gbs: m(jit(21.2), 'GB/s', 'Gravação'), copy_gbs: m(jit(17.6), 'GB/s', 'Cópia') };
        score = (metrics.read_gbs.value + metrics.write_gbs.value + metrics.copy_gbs.value) * 70;
      } else if (id === 'disk_seq') {
        const base = dk === 'C' ? [3390, 2960] : dk === 'D' ? [538, 476] : [182, 171];
        metrics = { read_mbs: m(jit(base[0]), 'MB/s', 'Leitura sequencial'), write_mbs: m(jit(base[1]), 'MB/s', 'Gravação sequencial') };
        score = (metrics.read_mbs.value + metrics.write_mbs.value) / 2;
      } else {
        const base = dk === 'C' ? [14800, 41000] : dk === 'D' ? [8900, 27500] : [115, 260];
        const r = jit(base[0]), w = jit(base[1]);
        metrics = { read_iops: m(r, 'IOPS', 'Leitura 4K'), write_iops: m(w, 'IOPS', 'Gravação 4K'), read_mbs: m(r * 4 / 1024, 'MB/s', 'Leitura 4K (MB/s)'), write_mbs: m(w * 4 / 1024, 'MB/s', 'Gravação 4K (MB/s)') };
        score = (r + w) / 20;
      }
      return { id, name: NAME[id], score: Math.round(score), ts: nowS(), duration_s: DUR[id] * 3, metrics, machine: MACHINE };
    }

    let HIST = [];
    [['disk_seq', 19, { drive: 'C:\\' }], ['cpu_single', 15], ['cpu_multi', 15], ['ram_bw', 9], ['disk_rand', 6, { drive: 'C:\\' }], ['cpu_single', 2], ['disk_seq', 1, { drive: 'D:\\' }]].forEach(([id, days, o]) => {
      const r = makeResult(id, o);
      r.ts = nowS() - days * 86400 - Math.random() * 30000;
      HIST.unshift(r);
    });
    (function () {
      const fps = 228 + rnd(10);
      HIST.splice(2, 0, { id: 'gpu_webgl', name: 'GPU WebGL', score: Math.round(fps * 10), ts: nowS() - 4 * 86400, duration_s: 13.5, metrics: { fps: m(fps, 'fps', 'Quadros/s'), gflops_est: m(fps * 16.04, 'GFLOPS', 'GFLOPS estimados'), renderer: { value: 'ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)', unit: '', label: 'Renderizador' } }, machine: MACHINE });
    })();
    HIST.sort((a, b) => b.ts - a.ts);

    const B = { running: false, id: null, queue: [], qi: 0, start: 0, opts: null, result: null, error: null, suiteRes: [] };

    function startOne(id) { B.id = id; B.start = nowS(); }
    function benchStatus() {
      if (!B.running) return { running: false, id: B.id, step: null, phase: '', progress: B.result ? 1 : 0, eta_s: 0, live: {}, result: B.result, error: B.error };
      const cur = B.id;
      const dur = DUR[cur];
      let p = (nowS() - B.start) / dur;
      if (p >= 1) {
        const r = makeResult(cur, B.opts);
        HIST.unshift(r);
        B.suiteRes.push(r);
        if (B.queue.length && B.qi < B.queue.length - 1) {
          B.qi += 1;
          startOne(B.queue[B.qi]);
          return benchStatus();
        }
        B.running = false;
        if (B.queue.length) {
          const tot = B.suiteRes.reduce((a, x) => a + x.score, 0);
          const metrics = {};
          B.suiteRes.forEach((x) => { metrics[x.id] = { value: x.score, unit: 'pts', label: x.name }; });
          B.result = { id: 'suite', name: 'Suíte completa', score: Math.round(tot / B.suiteRes.length), ts: nowS(), duration_s: B.suiteRes.reduce((a, x) => a + x.duration_s, 0), metrics, machine: MACHINE };
        } else B.result = r;
        return benchStatus();
      }
      const ph = PHASES[cur];
      const pi = Math.min(ph.length - 1, Math.floor(p * ph.length));
      const live = {};
      if (cur.startsWith('cpu')) { live['SHA-256'] = `${fmtN(jit(cur === 'cpu_multi' ? 9200 : 430), 0)} MB/s`; if (pi > 0) live['zlib'] = `${fmtN(jit(cur === 'cpu_multi' ? 1500 : 70), 0)} MB/s`; live['Threads'] = cur === 'cpu_multi' ? 28 : 1; }
      if (cur === 'ram_bw') { live['Bloco'] = '256 MB'; live['Atual'] = `${fmtN(jit([38, 21, 17][pi] || 20), 1)} GB/s`; }
      if (cur === 'disk_seq') { live['Unidade'] = (B.opts && B.opts.drive) || 'C:\\'; live['Atual'] = `${fmtN(jit(pi === 2 ? 3300 : 2900), 0)} MB/s`; live['Arquivo'] = `${fmtN(((B.opts && B.opts.size_mb) || 1024) / 1024, 1)} GB`; }
      if (cur === 'disk_rand') { live['Unidade'] = (B.opts && B.opts.drive) || 'C:\\'; live['IOPS'] = fmtN(jit(pi === 2 ? 40000 : 14500), 0); }
      let total = 1, eta = dur * (1 - p);
      if (B.queue.length) {
        total = B.queue.length;
        p = (B.qi + p) / total;
        eta += B.queue.slice(B.qi + 1).reduce((a, x) => a + DUR[x], 0);
      }
      return { running: true, id: B.queue.length ? 'suite' : cur, step: B.queue.length ? `${B.qi + 1}/${total} · ${NAME[cur]}` : null, phase: ph[pi], progress: clamp(p, 0, 1), eta_s: eta, live, result: null, error: null };
    }

    function stopStress(reason) {
      if (!ST.stress) return;
      ST.stressLast = Object.assign({}, ST.stress, { end: nowS(), reason });
      ST.stress = null;
    }

    const delay = (v, ms) => new Promise((r) => setTimeout(() => r(v), ms == null ? 60 + Math.random() * 120 : ms));
    return {
      sensors: () => delay(snapshot()),
      sensor_history: (ids, seconds) => {
        const from = nowS() - (seconds || 300);
        let i0 = H.t.findIndex((t) => t >= from);
        if (i0 < 0) i0 = H.t.length;
        const series = {};
        (ids || []).forEach((id) => { if (H.series[id]) series[id] = H.series[id].slice(i0); });
        return delay({ t: H.t.slice(i0), series });
      },
      sensor_set_thresholds: (id, warn, crit) => {
        thresholds[id] = { warn: isNum(warn) ? warn : null, crit: isNum(crit) ? crit : null };
        return delay({ ok: true, msg: 'Limites salvos.' });
      },
      sensor_reset_minmax: () => { defs.forEach((d) => { d.min = d.max = d.value; d.sum = d.value || 0; d.n = 1; }); return delay({ ok: true, msg: 'Mínimos e máximos zerados.' }); },
      lhm_status: () => delay({ available: false, dll: null, msg: 'LibreHardwareMonitorLib.dll não encontrada. Baixe o LibreHardwareMonitor, copie LibreHardwareMonitorLib.dll (e HidSharp.dll) para vendor\\LibreHardwareMonitor\\ dentro da pasta do SysPulse e execute como administrador.' }),
      bench_list: () => delay(LIST),
      bench_start: (id, opts) => {
        if (B.running) return delay({ ok: false, msg: 'Já existe um teste em execução.' });
        if (!DUR[id] && id !== 'suite') return delay({ ok: false, msg: 'Teste desconhecido.' });
        B.running = true; B.result = null; B.error = null; B.opts = opts || {}; B.suiteRes = [];
        if (id === 'suite') { B.queue = ['cpu_single', 'cpu_multi', 'ram_bw', 'disk_seq', 'disk_rand']; B.qi = 0; startOne(B.queue[0]); } else { B.queue = []; startOne(id); }
        return delay({ ok: true, msg: 'Teste iniciado.' });
      },
      bench_status: () => delay(benchStatus(), 20),
      bench_cancel: () => { const was = B.running; B.running = false; B.queue = []; B.result = null; B.error = was ? 'Interrompido pelo usuário' : null; return delay({ ok: true, msg: 'Teste cancelado.' }); },
      bench_history: (id) => delay(HIST.filter((r) => !id || r.id === id).map((r) => JSON.parse(JSON.stringify(r)))),
      bench_save_result: (r) => { const x = Object.assign({ ts: nowS(), machine: MACHINE }, r); HIST.unshift(x); return delay({ ok: true }); },
      bench_clear_history: () => { HIST = []; return delay({ ok: true }); },
      disk_drives: () => delay([
        { mount: 'C:\\', label: 'Sistema', fs: 'NTFS', free: 312.4e9, total: 1000.2e9, media: 'SSD' },
        { mount: 'D:\\', label: 'Dados', fs: 'NTFS', free: 211.7e9, total: 480.1e9, media: 'SSD' },
        { mount: 'E:\\', label: 'Backup', fs: 'NTFS', free: 1104e9, total: 2000.4e9, media: 'HDD' },
      ]),
      stress_start: (o) => {
        if (ST.stress) return delay({ ok: false, msg: 'O teste de estresse já está em execução.' });
        o = o || {};
        const cores = navigator.hardwareConcurrency || 8;
        ST.stress = { start: nowS(), cpu: o.cpu !== false, ram: !!o.ram, threads: o.threads || cores, minutes: clamp(o.minutes || 10, 1, mockCpuTemp ? 60 : 10),
          note: mockCpuTemp ? null : 'Sem sensor de temperatura da CPU: duração limitada a 10 min por segurança.' };
        ST.stressLast = null;
        return delay({ ok: true, msg: 'Teste de estresse iniciado.' });
      },
      stress_status: () => {
        const s = ST.stress || ST.stressLast;
        if (!s) return delay({ running: false, elapsed_s: 0, remaining_s: 0, threads: 0, targets: [], stopped_reason: null, note: null });
        const end = s.end || nowS();
        const el = end - s.start;
        return delay({ running: !!ST.stress, elapsed_s: el, remaining_s: Math.max(0, s.minutes * 60 - el), threads: s.cpu ? s.threads : 0, targets: [s.cpu ? 'CPU' : null, s.ram ? 'RAM' : null].filter(Boolean), stopped_reason: ST.stress ? null : s.reason, note: s.note || null });
      },
      stress_stop: () => { stopStress('Interrompido pelo usuário'); return delay({ ok: true, msg: 'Teste de estresse interrompido.' }); },
    };
  }

  /* =========================================================================
   * 5. Gráfico de linhas (canvas, DPR-aware, ResizeObserver, hover)
   * ======================================================================= */
  function makeChart(canvas, tipEl, cfg) {
    const ch = { canvas, ctx: canvas.getContext('2d'), cfg: cfg || {}, data: { t: [], series: [] }, hoverX: null, raf: 0, W: null, H: null };
    /* desenho agrupado por quadro (perf): várias chamadas no mesmo quadro (dados + hover + resize) = 1 desenho */
    const draw = () => {
      if (ch.raf) return;
      ch.raf = requestAnimationFrame(() => { ch.raf = 0; drawChart(ch, tipEl); });
    };
    ch.draw = draw;
    ch.set = (data) => { ch.data = data; draw(); };
    if (window.ResizeObserver) {
      /* tamanho vindo do ResizeObserver: o desenho não precisa ler clientWidth (layout forçado) */
      new ResizeObserver((entries) => {
        const r = entries[entries.length - 1].contentRect;
        ch.W = Math.round(r.width); ch.H = Math.round(r.height);
        draw();
      }).observe(canvas);
    } else window.addEventListener('resize', draw);
    canvas.addEventListener('mousemove', (e) => { const r = canvas.getBoundingClientRect(); ch.hoverX = e.clientX - r.left; draw(); });
    canvas.addEventListener('mouseleave', () => { ch.hoverX = null; draw(); });
    return ch;
  }

  function drawChart(ch, tipEl) {
    const { canvas, ctx, cfg } = ch;
    const W = ch.W != null ? ch.W : canvas.clientWidth, Hh = ch.H != null ? ch.H : canvas.clientHeight;
    if (!W || !Hh) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(Hh * dpr)) {
      canvas.width = Math.round(W * dpr);
      canvas.height = Math.round(Hh * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, Hh);
    const t = ch.data.t || [];
    const series = (ch.data.series || []).filter((s) => !s.hidden);
    const padL = 40, padR = 14, padT = 12, padB = 24;
    const cw = W - padL - padR, chh = Hh - padT - padB;

    /* faixa Y */
    let lo, hi;
    if (cfg.yFixed) { lo = cfg.yFixed[0]; hi = cfg.yFixed[1]; }
    else {
      lo = Infinity; hi = -Infinity;
      series.forEach((s) => s.values.forEach((v) => { if (isNum(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }));
      if (!isFinite(lo)) { lo = 20; hi = 80; }
      lo = Math.floor((lo - 4) / 5) * 5;
      hi = Math.ceil((hi + 4) / 5) * 5;
      if (hi - lo < 20) { const mid = (hi + lo) / 2; lo = Math.floor((mid - 10) / 5) * 5; hi = lo + 20; }
      if (cfg.yMinZero === false && lo < 0) lo = 0;
    }
    const tMax = t.length ? t[t.length - 1] : nowS();
    const tMin = cfg.window ? tMax - cfg.window() : (t.length ? t[0] : tMax - 60);
    const span = Math.max(1, tMax - tMin);
    const X = (tt) => padL + ((tt - tMin) / span) * cw;
    const Y = (v) => padT + (1 - (v - lo) / (hi - lo)) * chh;

    /* grade */
    ctx.font = '11px "Segoe UI Variable", "Segoe UI", system-ui, sans-serif';
    ctx.textBaseline = 'middle';
    const steps = 4;
    for (let i = 0; i <= steps; i++) {
      const v = lo + ((hi - lo) * i) / steps;
      const y = Math.round(Y(v)) + 0.5;
      ctx.strokeStyle = 'rgba(255,255,255,.055)';
      ctx.lineWidth = 1;
      ctx.setLineDash(i === 0 ? [] : [3, 4]);
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(W - padR, y); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = '#5f6b80';
      ctx.textAlign = 'right';
      ctx.fillText(`${fmtN(v, 0)}${cfg.yUnit || ''}`, padL - 8, y);
    }
    /* rótulos de tempo */
    ctx.textAlign = 'center';
    ctx.textBaseline = 'alphabetic';
    const nT = Math.max(2, Math.min(6, Math.floor(cw / 110)));
    const withSec = span <= 600;
    for (let i = 0; i <= nT; i++) {
      const tt = tMin + (span * i) / nT;
      const x = X(tt);
      ctx.fillStyle = '#5f6b80';
      ctx.textAlign = i === 0 ? 'left' : i === nT ? 'right' : 'center';
      ctx.fillText(cfg.xLabel ? cfg.xLabel(tt, tMin) : fmtTime(tt, withSec), x, Hh - 6);
    }

    /* linhas de referência (limites) */
    (ch.data.refLines || []).forEach((r) => {
      if (!isNum(r.v) || r.v < lo || r.v > hi) return;
      const y = Math.round(Y(r.v)) + 0.5;
      ctx.strokeStyle = r.color;
      ctx.globalAlpha = 0.55;
      ctx.setLineDash([6, 5]);
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(W - padR, y); ctx.stroke();
      ctx.setLineDash([]);
      ctx.globalAlpha = 1;
      ctx.fillStyle = r.color;
      ctx.textAlign = 'right';
      ctx.font = '600 10.5px "Segoe UI Variable", "Segoe UI", system-ui, sans-serif';
      ctx.fillText(r.label, W - padR - 4, y - 5);
      ctx.font = '11px "Segoe UI Variable", "Segoe UI", system-ui, sans-serif';
    });

    if (!t.length || !series.length) {
      ctx.fillStyle = '#5f6b80';
      ctx.textAlign = 'center';
      ctx.font = '13px "Segoe UI Variable", "Segoe UI", system-ui, sans-serif';
      ctx.fillText(cfg.emptyText || 'Sem dados ainda', padL + cw / 2, padT + chh / 2);
      if (tipEl) tipEl.classList.remove('show');
      return;
    }

    ctx.save();
    ctx.beginPath(); ctx.rect(padL, padT - 4, cw + 4, chh + 8); ctx.clip();
    const fill = series.length <= 3;
    series.forEach((s) => {
      const pts = [];
      for (let i = 0; i < t.length; i++) {
        if (t[i] < tMin - 4) continue;
        const v = s.values[i];
        pts.push(isNum(v) ? [X(t[i]), Y(clamp(v, lo, hi))] : null);
      }
      /* área */
      if (fill) {
        const g = ctx.createLinearGradient(0, padT, 0, padT + chh);
        g.addColorStop(0, hexA(s.color, 0.20));
        g.addColorStop(1, hexA(s.color, 0));
        ctx.fillStyle = g;
        let seg = [];
        const flush = () => {
          if (seg.length > 1) {
            ctx.beginPath();
            ctx.moveTo(seg[0][0], padT + chh);
            seg.forEach((p) => ctx.lineTo(p[0], p[1]));
            ctx.lineTo(seg[seg.length - 1][0], padT + chh);
            ctx.closePath(); ctx.fill();
          }
          seg = [];
        };
        pts.forEach((p) => { if (p) seg.push(p); else flush(); });
        flush();
      }
      ctx.strokeStyle = s.color;
      ctx.lineWidth = 2;
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      ctx.shadowColor = hexA(s.color, 0.55);
      ctx.shadowBlur = 8;
      ctx.beginPath();
      let pen = false;
      pts.forEach((p) => { if (!p) { pen = false; return; } if (!pen) { ctx.moveTo(p[0], p[1]); pen = true; } else ctx.lineTo(p[0], p[1]); });
      ctx.stroke();
      ctx.shadowBlur = 0;
      /* ponto final */
      const last = [...pts].reverse().find(Boolean);
      if (last) {
        ctx.fillStyle = s.color;
        ctx.beginPath(); ctx.arc(last[0], last[1], 3.2, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = hexA(s.color, 0.25);
        ctx.beginPath(); ctx.arc(last[0], last[1], 7, 0, Math.PI * 2); ctx.fill();
      }
    });
    ctx.restore();

    /* hover */
    if (ch.hoverX != null && ch.hoverX >= padL && ch.hoverX <= W - padR) {
      const tt = tMin + ((ch.hoverX - padL) / cw) * span;
      let bi = 0, bd = Infinity;
      for (let i = 0; i < t.length; i++) { const d = Math.abs(t[i] - tt); if (d < bd) { bd = d; bi = i; } }
      const x = X(t[bi]);
      ctx.strokeStyle = 'rgba(255,255,255,.22)';
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(Math.round(x) + 0.5, padT); ctx.lineTo(Math.round(x) + 0.5, padT + chh); ctx.stroke();
      const rows = [];
      series.forEach((s) => {
        const v = s.values[bi];
        if (isNum(v)) {
          ctx.fillStyle = '#0a0e17';
          ctx.beginPath(); ctx.arc(x, Y(clamp(v, lo, hi)), 5, 0, Math.PI * 2); ctx.fill();
          ctx.fillStyle = s.color;
          ctx.beginPath(); ctx.arc(x, Y(clamp(v, lo, hi)), 3.5, 0, Math.PI * 2); ctx.fill();
        }
        rows.push(`<div class="x-tip-row"><i style="background:${esc(s.color)}"></i><span>${esc(s.name)}</span><b>${esc(fmtVal(v, s.unit))}</b></div>`);
      });
      if (tipEl) {
        tipEl.innerHTML = `<div class="x-tip-t">${esc(cfg.xLabel ? cfg.xLabel(t[bi], tMin) : fmtTime(t[bi], true))}</div>${rows.join('')}`;
        tipEl.classList.add('show');
        const tw = tipEl.offsetWidth;
        const left = x + 14 + tw > W ? x - 14 - tw : x + 14;
        tipEl.style.transform = `translate(${Math.round(left)}px, ${padT + 4}px)`;
      }
    } else if (tipEl) tipEl.classList.remove('show');
  }

  function hexA(hex, a) {
    if (hex.startsWith('rgb')) return hex.replace('rgb(', 'rgba(').replace(')', `,${a})`);
    const h = hex.replace('#', '');
    const n = parseInt(h.length === 3 ? h.split('').map((c) => c + c).join('') : h, 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
  }

  /* =========================================================================
   * 6. Injeção (nav, seções, mini-stat)
   * ======================================================================= */
  const NAV_SVG = (paths) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`;

  function inject() {
    const nav = $('#nav');
    if (nav && !$('.nav-item[data-page="temps"]', nav)) {
      const mk = (page, label, paths, title) => {
        const b = document.createElement('button');
        b.className = 'nav-item x-nav';
        b.dataset.page = page;
        b.title = title;
        b.innerHTML = `${NAV_SVG(paths)}<span class="label">${esc(label)}</span>`;
        return b;
      };
      const bT = mk('temps', 'Temperaturas', P.thermo, 'Temperaturas e sensores');
      const bB = mk('bench', 'Benchmark', P.gauge, 'Benchmark e teste de estresse');
      const perf = $('.nav-item[data-page="performance"]', nav);
      if (perf) { perf.after(bT); bT.after(bB); } else { nav.append(bT, bB); }
    }

    const main = $('#main');
    if (main && !$('#page-temps')) {
      const s1 = document.createElement('section');
      s1.className = 'page';
      s1.dataset.page = 'temps';
      s1.id = 'page-temps';
      s1.innerHTML = tempsSkeleton();
      const s2 = document.createElement('section');
      s2.className = 'page';
      s2.dataset.page = 'bench';
      s2.id = 'page-bench';
      s2.innerHTML = benchSkeleton();
      main.append(s1, s2);
    }

    const foot = $('.sidebar-foot');
    if (foot && !$('#side-temp')) {
      const d = document.createElement('div');
      d.id = 'side-temp';
      d.className = 'mini-stat x-side-temp';
      d.title = 'Maior temperatura atual';
      d.innerHTML = '<span class="k">TEMP</span><span class="v">—</span><div class="bar"><i></i></div>';
      foot.appendChild(d);
    }
  }

  function headHtml(title, sub, actions) {
    return `<header class="page-head"><div><h1>${title}</h1><p class="sub">${sub}</p></div><div class="head-actions">${actions}</div></header>`;
  }

  function tempsSkeleton() {
    const heroes = ['cpu', 'gpu', 'disk', 'board'].map((hw) => `
      <div class="card x-temp-hero" data-hw="${hw}" style="--x-c:#22d3ee">
        <div class="x-th-head">
          <span class="x-ico">${svgI(HW_ICON[hw])}</span>
          <div class="x-th-title"><span class="x-th-row"><span class="x-th-group">${HW_LABEL[hw]}</span><span class="chip x-th-chip">—</span></span><span class="x-th-name">Aguardando sensores…</span></div>
        </div>
        <div class="x-arc">
          <svg viewBox="0 0 200 152" aria-hidden="true">
            <path class="x-arc-trk" d="M30.72 140 A80 80 0 1 1 169.28 140" pathLength="100"/>
            <path class="x-arc-val" d="M30.72 140 A80 80 0 1 1 169.28 140" pathLength="100" style="stroke-dasharray:0 100"/>
            <line class="x-tick warn" x1="0" y1="0" x2="0" y2="0"/>
            <line class="x-tick crit" x1="0" y1="0" x2="0" y2="0"/>
            <g class="x-arc-knob"><circle cx="30.72" cy="140" r="6.5"/></g>
          </svg>
          <div class="x-arc-center"><div class="x-num"><span class="x-n">—</span><span class="x-u"></span></div><div class="x-lbl">&nbsp;</div></div>
          <div class="x-arc-scale"><span class="lo"></span><span class="hi"></span></div>
        </div>
        <div class="x-mmm"><div><span>Mín</span><b class="mn">—</b></div><div><span>Média</span><b class="av">—</b></div><div><span>Máx</span><b class="mx">—</b></div></div>
        <div class="x-th-extra"></div>
      </div>`).join('');

    return `${headHtml('Temperaturas', 'Sensores de CPU, GPU, discos e placa-mãe em tempo real',
      `<span class="chip violet x-demo hidden" title="Modo demonstração: dados simulados">Demonstração</span>
       <span class="chip live"><i class="dot"></i>ao vivo · 2 s</span>
       <button class="btn ghost" id="x-reset-minmax" title="Zerar mínimos, máximos e médias">${useI('i-refresh')}<span>Zerar mín/máx</span></button>`)}
      <div id="x-alerts" class="x-alerts"></div>
      <div id="x-cpu-info" class="card x-info hidden">
        <span class="x-info-ico">${useI('i-info')}</span>
        <div class="x-info-body">
          <b>Temperatura da CPU indisponível</b>
          <p class="x-info-msg">Verificando LibreHardwareMonitor…</p>
          <p class="x-info-muted">Placas X99 e processadores Xeon normalmente não expõem a temperatura da CPU ao Windows (WMI/ACPI). Para ler os sensores internos do processador é preciso o driver do LibreHardwareMonitor rodando como administrador.</p>
        </div>
      </div>
      <div class="x-hero-grid">${heroes}</div>
      <div class="card x-chart-card">
        <div class="card-title">
          <span>${svgI(P.chart)}Histórico de temperaturas</span>
          <span class="card-actions">
            <div class="x-seg" id="x-win" role="tablist" aria-label="Janela de tempo">
              <button data-win="300">5 min</button><button data-win="900">15 min</button><button data-win="3600">1 h</button>
            </div>
          </span>
        </div>
        <div class="x-legend" id="x-legend"></div>
        <div class="x-chart-wrap"><canvas id="x-temp-chart" class="x-chart"></canvas><div class="x-tip" id="x-temp-tip"></div></div>
      </div>
      <div class="card table-card x-sensor-card">
        <div class="x-table-head">
          <div><b>Todos os sensores</b><span class="sub" id="x-sensor-count"></span></div>
          <div class="x-sources" id="x-sources"></div>
        </div>
        <div class="table-wrap x-table-wrap">
          <table class="tbl x-sensor-tbl">
            <thead><tr>
              <th class="sortable" data-xsort="hw">Hardware</th>
              <th class="sortable" data-xsort="name">Sensor</th>
              <th class="sortable" data-xsort="kind">Tipo</th>
              <th class="sortable num" data-xsort="value">Atual</th>
              <th class="sortable num" data-xsort="min">Mín</th>
              <th class="sortable num" data-xsort="max">Máx</th>
              <th class="sortable num" data-xsort="avg">Média</th>
              <th class="sortable num" data-xsort="limits">Limites</th>
              <th class="x-th-act"></th>
            </tr></thead>
            <tbody id="x-sensor-body"><tr><td colspan="9"><div class="empty sm">Carregando sensores…</div></td></tr></tbody>
          </table>
        </div>
      </div>`;
  }

  function benchSkeleton() {
    return `${headHtml('Benchmark', 'Meça CPU, memória, disco e GPU e compare com seus melhores resultados',
      `<span class="chip violet x-demo hidden" title="Modo demonstração: dados simulados">Demonstração</span>
       <button class="btn ghost" id="x-hist-toggle" aria-pressed="false">${svgI(P.history)}<span>Histórico</span></button>
       <button class="btn ghost" id="x-hist-clear" title="Apagar todos os resultados salvos">${useI('i-trash')}<span>Limpar histórico</span></button>
       <button class="btn primary" id="x-suite">${useI('i-play')}<span>Executar suíte completa</span></button>`)}
      <div id="x-run" class="card x-run hidden">
        <div class="x-run-ring">
          <svg viewBox="0 0 140 140" class="x-ring" aria-hidden="true">
            <circle class="x-ring-trk" cx="70" cy="70" r="60"/>
            <circle class="x-ring-val" cx="70" cy="70" r="60" pathLength="100" style="stroke-dasharray:0 100"/>
          </svg>
          <div class="x-ring-center"><span class="x-ring-pct">0%</span><span class="x-ring-eta">—</span></div>
        </div>
        <div class="x-run-body">
          <div class="x-run-top"><span class="chip live"><i class="dot"></i>Executando</span><span class="x-run-step"></span></div>
          <h3 class="x-run-name">—</h3>
          <p class="x-run-phase">Preparando…</p>
          <div class="x-live" id="x-live"></div>
        </div>
        <div class="x-run-side">
          <div class="x-preview hidden" id="x-preview"></div>
          <button class="btn danger" id="x-cancel">${useI('i-stop')}<span>Cancelar</span></button>
        </div>
      </div>
      <div id="x-result" class="card x-result hidden"></div>
      <div id="x-history" class="card table-card x-history hidden">
        <div class="x-table-head"><div><b>Histórico de resultados</b><span class="sub" id="x-hist-count"></span></div></div>
        <div class="table-wrap x-table-wrap">
          <table class="tbl"><thead><tr><th>Data</th><th>Teste</th><th class="num">Pontuação</th><th class="num">Métrica principal</th><th>Máquina</th><th class="x-th-act"></th></tr></thead>
          <tbody id="x-hist-body"></tbody></table>
        </div>
      </div>
      <h4 class="sub-h x-sec-h">Testes disponíveis</h4>
      <div id="x-bench-grid" class="x-bench-grid">
        <div class="card skeleton-card"><div class="skeleton w40"></div><div class="skeleton w80"></div><div class="skeleton w60"></div></div>
        <div class="card skeleton-card"><div class="skeleton w40"></div><div class="skeleton w80"></div><div class="skeleton w60"></div></div>
        <div class="card skeleton-card"><div class="skeleton w40"></div><div class="skeleton w80"></div><div class="skeleton w60"></div></div>
      </div>
      <div class="card x-stress" id="x-stress">
        <div class="card-title">
          <span>${svgI(P.flame)}Teste de estresse</span>
          <span class="chip x-stress-state">Parado</span>
        </div>
        <p class="x-warnline">${useI('i-warn')}<span>O teste de estresse mantém CPU e/ou RAM em 100% e <b>aquece bastante o computador</b>. Acompanhe as temperaturas; ele para sozinho se algum sensor atingir o limite crítico.</span></p>
        <div class="x-stress-controls">
          <div class="x-checks">
            <span class="check-line"><label class="check"><input type="checkbox" id="x-st-cpu" checked></label><label for="x-st-cpu" class="check-text">CPU</label></span>
            <span class="check-line"><label class="check"><input type="checkbox" id="x-st-ram"></label><label for="x-st-ram" class="check-text">RAM</label></span>
          </div>
          <label class="x-field"><span>Threads</span><select class="select" id="x-st-threads"></select></label>
          <label class="x-field"><span>Duração</span><select class="select" id="x-st-min">
            <option value="1">1 min</option><option value="5">5 min</option><option value="10" selected>10 min</option><option value="30">30 min</option><option value="60">60 min</option>
          </select></label>
          <div class="x-stress-btns">
            <button class="btn warn" id="x-st-start">${svgI(P.flame)}<span>Iniciar estresse</span></button>
            <button class="btn danger" id="x-st-stop" disabled>${useI('i-stop')}<span>Parar</span></button>
          </div>
        </div>
        <div class="x-stress-stats">
          <div><span>Decorrido</span><b id="x-st-el">00:00</b></div>
          <div><span>Restante</span><b id="x-st-rem">—</b></div>
          <div><span>Threads</span><b id="x-st-th">—</b></div>
          <div><span>Carga CPU</span><b id="x-st-cpuv">—</b></div>
          <div><span>Mais quente</span><b id="x-st-hot">—</b></div>
        </div>
        <div class="bar x-st-bar"><i id="x-st-prog"></i></div>
        <p class="x-st-note hidden" id="x-st-note"></p>
        <div class="x-st-reason hidden" id="x-st-reason"></div>
        <div class="x-legend static" id="x-st-legend"></div>
        <div class="x-chart-wrap"><canvas id="x-stress-chart" class="x-chart sm"></canvas><div class="x-tip" id="x-stress-tip"></div></div>
      </div>`;
  }

  /* =========================================================================
   * 7. Navegação própria + observação de .active
   * ======================================================================= */
  const pageState = { temps: false, bench: false };

  function activate(page) {
    $$('.page').forEach((p) => p.classList.toggle('active', p.dataset.page === page));
    $$('.nav-item[data-page]').forEach((b) => b.classList.toggle('active', b.dataset.page === page));
    lsSet('syspulse.xpage', page);
  }

  function initNav() {
    $$('.nav-item.x-nav').forEach((b) => b.addEventListener('click', () => activate(b.dataset.page)));
    /* qualquer outro item desativa nossas seções */
    $$('.nav-item[data-page]:not(.x-nav)').forEach((b) => b.addEventListener('click', () => {
      ['page-temps', 'page-bench'].forEach((id) => { const s = document.getElementById(id); if (s) s.classList.remove('active'); });
      $$('.nav-item.x-nav').forEach((x) => x.classList.remove('active'));
      lsSet('syspulse.xpage', '');
    }));
    /* teclas 1-9 do app.js trocam de página: as nossas seções saem via toggle do app.js */
    const watch = (id, key, fn) => {
      const sec = document.getElementById(id);
      if (!sec) return;
      new MutationObserver(() => {
        const on = sec.classList.contains('active');
        if (on !== pageState[key]) { pageState[key] = on; fn(on); }
      }).observe(sec, { attributes: true, attributeFilter: ['class'] });
    };
    watch('page-temps', 'temps', onTempsActive);
    watch('page-bench', 'bench', onBenchActive);
    /* restaura a última aba própria depois que o app.js inicializar */
    const restore = () => {
      const saved = lsGet('syspulse.xpage', '');
      if (saved === 'temps' || saved === 'bench') setTimeout(() => activate(saved), 0);
    };
    if (document.readyState === 'complete') restore();
    else window.addEventListener('load', restore);
  }

  /* =========================================================================
   * 8. Sensores: polling compartilhado (sidebar sempre, página quando ativa)
   * ======================================================================= */
  const S = {
    last: null, timer: null, inflight: false, err: null,
    lhm: null, lhmAt: 0,
    sort: { key: 'hw', dir: 1 },
    win: Number(lsGet('syspulse.temps.win', '900')) || 900,
    hidden: new Set((lsGet('syspulse.temps.hidden', '') || '').split('|').filter(Boolean)),
    colors: {},
    hist: { t: [], series: {} },
    histIds: '',
    chart: null,
  };

  function fastPolling() { return pageState.temps || stressUi.running; }

  async function sensorsLoop() {
    clearTimeout(S.timer);
    if (S.inflight) { S.timer = setTimeout(sensorsLoop, 500); return; }
    /* janela minimizada/oculta: para de consultar (retoma no visibilitychange); o teste de
       estresse continua sendo amostrado porque a parada automática depende das leituras */
    if (document.hidden && !stressUi.running) { S.paused = true; return; }
    S.paused = false;
    S.inflight = true;
    try {
      const d = await call('sensors');
      S.err = null;
      onSensors(d || {});
    } catch (e) {
      S.err = e && e.message ? e.message : String(e);
      onSensorsError();
    } finally {
      S.inflight = false;
      S.timer = setTimeout(sensorsLoop, fastPolling() ? 2000 : 5000);
    }
  }

  function tempsOf(d) { return ((d && d.sensors) || []).filter((s) => s.kind === 'temp' && isNum(s.value)); }

  function onSensors(d) {
    S.last = d;
    updateSidebar(d);
    const list = (d.sensors || []);
    /* alimenta histórico local do gráfico */
    const t = nowS();
    if (S.hist.t.length) {
      S.hist.t.push(t);
      Object.keys(S.hist.series).forEach((id) => {
        const s = list.find((x) => x.id === id);
        S.hist.series[id].push(s && isNum(s.value) ? s.value : null);
      });
      const from = t - S.win;
      while (S.hist.t.length && S.hist.t[0] < from - 2) { S.hist.t.shift(); Object.values(S.hist.series).forEach((a) => a.shift()); }
    }
    stressFeed(d);
    if (pageState.temps) renderTemps(d);
  }

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && S.paused) sensorsLoop();
  });

  function onSensorsError() {
    const side = $('#side-temp');
    if (side) { setText($('.v', side), '—'); side.title = `Sensores indisponíveis: ${S.err}`; }
    if (pageState.temps) {
      const body = $('#x-sensor-body');
      if (body) body.innerHTML = `<tr><td colspan="9"><div class="empty sm">Não foi possível ler os sensores: ${esc(S.err)}</div></td></tr>`;
    }
  }

  function setText(el, txt) { if (el && el.textContent !== String(txt)) el.textContent = txt; }

  /* largura final aplicada de uma vez + transição visual por transform (compositor), sem
     layout a cada quadro; em repouso o elemento fica idêntico (sem transform) */
  function animWidth(el, pct, ms) {
    if (!el) return;
    const v = Math.round(clamp(Number(pct) || 0, 0, 100) * 10) / 10;
    const prev = el._pct;
    if (prev === v) return;
    if (prev == null) { el.style.transition = 'background .3s'; el.style.transformOrigin = 'left center'; }
    el._pct = v;
    el.style.width = v + '%';
    if (prev == null || prev < 0.5 || v < 0.5 || document.hidden || !el.animate || REDUCED_MOTION.matches) return;
    if (el._anim) el._anim.cancel();
    el._anim = el.animate([{ transform: `scaleX(${prev / v})` }, { transform: 'none' }], { duration: ms || 500, easing: 'cubic-bezier(.2, .7, .2, 1)' });
  }
  const REDUCED_MOTION = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : { matches: false };

  function updateSidebar(d) {
    const side = $('#side-temp');
    if (!side) return;
    const temps = tempsOf(d);
    const vEl = $('.v', side), bar = $('.bar', side), bi = $('.bar i', side);
    side.classList.remove('lvl-ok', 'lvl-warn', 'lvl-crit');
    if (!temps.length) {
      setText(vEl, '—');
      animWidth(bi, 0);
      side.title = 'Nenhum sensor de temperatura disponível';
      return;
    }
    const hot = temps.reduce((a, b) => (b.value > a.value ? b : a));
    const crit = isNum(hot.crit) ? hot.crit : 100;
    const lvl = hot.level || 'ok';
    setText(vEl, `${fmtN(hot.value, 0)} °C`);
    const kEl = $('.k', side);
    const SHORT = { cpu: 'CPU', gpu: 'GPU', disk: 'DISCO', memory: 'RAM', board: 'PLACA' };
    setText(kEl, `TEMP ${SHORT[hot.hw] || ''}`.trim());
    side.classList.add(`lvl-${lvl}`);
    const col = tempColor(hot.value, hot.warn, hot.crit);
    side.style.setProperty('--x-c', col);
    bar.classList.toggle('warm', lvl === 'warn');
    bar.classList.toggle('hot', lvl === 'crit');
    animWidth(bi, clamp((hot.value / crit) * 100, 2, 100));
    side.title = `Mais quente: ${HW_LABEL[hot.hw] || hot.hw} · ${hot.name} (${fmtVal(hot.value, '°C')})`;
  }

  /* =========================================================================
   * 9. Página Temperaturas
   * ======================================================================= */
  function onTempsActive(on) {
    if (on) {
      sensorsLoop();
      if (S.last) renderTemps(S.last);
      loadHistory();
      if (S.chart) requestAnimationFrame(() => S.chart.draw());
    }
  }

  function colorFor(id) {
    if (!S.colors[id]) {
      const used = Object.keys(S.colors).length;
      S.colors[id] = SERIES_COLORS[used % SERIES_COLORS.length];
    }
    return S.colors[id];
  }

  async function loadHistory() {
    const temps = tempsOf(S.last);
    if (!temps.length) {
      if (!S.last) setTimeout(() => { if (pageState.temps) loadHistory(); }, 700);
      return;
    }
    const ids = temps.map((s) => s.id);
    try {
      const h = await call('sensor_history', ids, S.win);
      S.hist = { t: (h && h.t) || [], series: {} };
      ids.forEach((id) => { S.hist.series[id] = ((h && h.series && h.series[id]) || []).slice(); while (S.hist.series[id].length < S.hist.t.length) S.hist.series[id].unshift(null); });
      S.histIds = ids.join('|');
    } catch (e) {
      S.hist = { t: [], series: {} };
      ids.forEach((id) => { S.hist.series[id] = []; });
      S.hist.t = [];
    }
    if (!S.hist.t.length) {
      /* sem histórico no backend: começa com o ponto atual */
      S.hist.t = [nowS()];
      ids.forEach((id) => { const s = temps.find((x) => x.id === id); S.hist.series[id] = [s ? s.value : null]; });
    }
    renderChart();
  }

  function renderChart() {
    if (!S.chart) return;
    const temps = ((S.last && S.last.sensors) || []).filter((s) => s.kind === 'temp');
    const series = Object.keys(S.hist.series).map((id) => {
      const s = temps.find((x) => x.id === id);
      return { id, name: s ? `${s.hw === 'disk' ? s.hw_name.split(' ').slice(0, 3).join(' ') : HW_LABEL[s.hw] || s.hw} · ${s.name}` : id, color: colorFor(id), unit: '°C', values: S.hist.series[id], hidden: S.hidden.has(id) };
    });
    const vis = series.filter((s) => !s.hidden).map((s) => temps.find((x) => x.id === s.id)).filter(Boolean);
    const warns = vis.map((s) => s.warn).filter(isNum);
    const refLines = warns.length ? [{ v: Math.min(...warns), color: '#fbbf24', label: `atenção ${fmtN(Math.min(...warns), 0)} °C` }] : [];
    S.chart.set({ t: S.hist.t, series, refLines });
  }

  function renderLegend(d) {
    const box = $('#x-legend');
    if (!box) return;
    const temps = ((d && d.sensors) || []).filter((s) => s.kind === 'temp');
    const key = temps.map((s) => s.id).join('|');
    if (box.dataset.key !== key) {
      box.dataset.key = key;
      box.innerHTML = temps.map((s) => `<button class="x-legend-item${S.hidden.has(s.id) ? ' off' : ''}" data-id="${esc(s.id)}" style="--sc:${esc(colorFor(s.id))}" title="Mostrar/ocultar no gráfico"><i></i><span class="n">${esc(HW_LABEL[s.hw] || s.hw)} · ${esc(s.name)}</span><b class="v">—</b></button>`).join('');
      /* novos sensores → recarrega histórico */
      if (key !== S.histIds && key) loadHistory();
    }
    temps.forEach((s) => {
      const el = box.querySelector(`[data-id="${CSS.escape(s.id)}"] .v`);
      if (el) { setText(el, fmtVal(s.value, '°C')); el.style.color = isNum(s.value) ? tempColor(s.value, s.warn, s.crit) : ''; }
    });
  }

  function renderAlerts(d) {
    const box = $('#x-alerts');
    if (!box) return;
    const al = (d.alerts || []);
    if (!al.length) { box.innerHTML = ''; return; }
    const crit = al.some((a) => a.level === 'crit');
    box.innerHTML = `<div class="x-alert ${crit ? 'crit' : 'warn'}" role="alert">
      <span class="x-pulse"><i></i></span>
      <div class="x-alert-body"><b>${crit ? 'Temperatura crítica' : 'Temperatura elevada'}</b>
      <div class="x-alert-list">${al.map((a) => `<span class="x-alert-item ${a.level === 'crit' ? 'crit' : 'warn'}">${esc(a.name)} <b>${esc(fmtVal(a.value, '°C'))}</b> <small>${esc(LVL_LABEL[a.level] || a.level)}${a.since ? ' · ' + esc(fmtAgo(a.since)) : ''}</small></span>`).join('')}</div></div>
    </div>`;
  }

  async function renderCpuInfo(d) {
    const card = $('#x-cpu-info');
    if (!card) return;
    if (d.cpu_temp_available) { card.classList.add('hidden'); return; }
    card.classList.remove('hidden');
    if (!S.lhm || nowS() - S.lhmAt > 60) {
      S.lhmAt = nowS();
      try { S.lhm = await call('lhm_status'); } catch (e) { S.lhm = { available: false, msg: 'Não foi possível consultar o LibreHardwareMonitor.' }; }
    }
    setText($('.x-info-msg', card), (S.lhm && S.lhm.msg) || '');
  }

  /* arco: centro (100,100), r=80, início 150°, varredura 240° */
  function arcPoint(frac, r) {
    const a = ((150 + 240 * frac) * Math.PI) / 180;
    return [100 + r * Math.cos(a), 100 + r * Math.sin(a)];
  }

  function setHero(hw, o) {
    const card = $(`.x-temp-hero[data-hw="${hw}"]`);
    if (!card) return;
    const lo = o.lo, hi = o.hi;
    const frac = isNum(o.value) ? clamp((o.value - lo) / (hi - lo), 0, 1) : 0;
    card.style.setProperty('--x-c', o.color);
    card.classList.remove('lvl-ok', 'lvl-warn', 'lvl-crit', 'is-empty');
    card.classList.add(`lvl-${o.level || 'ok'}`);
    if (!isNum(o.value)) card.classList.add('is-empty');
    setText($('.x-th-name', card), o.hwName || '—');
    $('.x-th-name', card).title = o.hwName || '';
    const chip = $('.x-th-chip', card);
    chip.className = `chip x-th-chip ${o.chipCls || ''}`;
    setText(chip, o.chip || '—');
    const val = $('.x-arc-val', card);
    val.style.strokeDasharray = `${isNum(o.value) ? Math.max(0.8, frac * 100) : 0} 100`;
    $('.x-arc-knob', card).style.transform = `rotate(${frac * 240}deg)`;
    $('.x-arc-knob', card).style.opacity = isNum(o.value) ? '1' : '0';
    const tick = (cls, v) => {
      const ln = $(`.x-tick.${cls}`, card);
      if (!isNum(v) || v <= lo || v >= hi) { ln.style.display = 'none'; return; }
      const f = (v - lo) / (hi - lo);
      const [x1, y1] = arcPoint(f, 89);
      const [x2, y2] = arcPoint(f, 97);
      ln.setAttribute('x1', x1.toFixed(1)); ln.setAttribute('y1', y1.toFixed(1));
      ln.setAttribute('x2', x2.toFixed(1)); ln.setAttribute('y2', y2.toFixed(1));
      ln.style.display = '';
    };
    tick('warn', o.warn);
    tick('crit', o.crit);
    setText($('.x-n', card), isNum(o.value) ? fmtN(o.value, o.dec == null ? 1 : o.dec) : '—');
    setText($('.x-u', card), isNum(o.value) ? o.unit : '');
    setText($('.x-lbl', card), o.label || '');
    setText($('.x-arc-scale .lo', card), `${fmtN(lo, 0)}${o.scaleUnit}`);
    setText($('.x-arc-scale .hi', card), `${fmtN(hi, 0)}${o.scaleUnit}`);
    setText($('.mn', card), o.min);
    setText($('.av', card), o.avg);
    setText($('.mx', card), o.max);
    const ex = $('.x-th-extra', card);
    if (ex.dataset.html !== o.extra) { ex.dataset.html = o.extra || ''; ex.innerHTML = o.extra || ''; }
  }

  function pickMain(list, pref) {
    if (!list.length) return null;
    for (const re of pref) { const f = list.find((s) => re.test(s.id)); if (f) return f; }
    return list.reduce((a, b) => (b.value > a.value ? b : a));
  }

  function lvlChip(level) {
    const l = level || 'ok';
    return { chip: LVL_LABEL[l], chipCls: l === 'crit' ? 'danger' : l === 'warn' ? 'warn' : 'ok' };
  }

  function tempHeroOpts(main, extra, label) {
    const crit = isNum(main.crit) ? main.crit : 90;
    return Object.assign({
      value: main.value, unit: '°C', dec: 1, scaleUnit: '°', lo: 20, hi: Math.max(60, crit + 10),
      warn: main.warn, crit: main.crit, level: main.level, color: tempColor(main.value, main.warn, main.crit),
      hwName: main.hw_name, label: label || main.name,
      min: fmtVal(main.min, '°C'), avg: fmtVal(main.avg, '°C'), max: fmtVal(main.max, '°C'), extra,
    }, lvlChip(main.level));
  }

  function renderHeroes(d) {
    const all = d.sensors || [];
    const temps = tempsOf(d);
    const by = (hw) => temps.filter((s) => s.hw === hw);
    const chipRow = (arr) => arr.filter(Boolean).map((x) => `<span class="x-mini"><span>${esc(x[0])}</span><b>${esc(x[1])}</b></span>`).join('');

    /* CPU */
    const cpuT = by('cpu');
    const cpuLoad = all.find((s) => s.hw === 'cpu' && s.kind === 'load' && /total|cpu\.load$/i.test(s.id + ' ' + s.name)) || all.find((s) => s.hw === 'cpu' && s.kind === 'load');
    const cpuClock = all.find((s) => s.hw === 'cpu' && s.kind === 'clock');
    if (d.cpu_temp_available && cpuT.length) {
      const main = pickMain(cpuT, [/package/i, /tctl|tdie/i]);
      const cores = cpuT.filter((s) => /core/i.test(s.id));
      const hotCore = cores.length ? cores.reduce((a, b) => (b.value > a.value ? b : a)) : null;
      setHero('cpu', tempHeroOpts(main, chipRow([
        cpuLoad && ['Carga', fmtVal(cpuLoad.value, '%')],
        hotCore && ['Núcleo + quente', fmtVal(hotCore.value, '°C')],
        cores.length && ['Núcleos', String(cores.length)],
        cpuClock && ['Frequência', fmtVal(cpuClock.value, 'MHz')],
      ])));
    } else {
      const v = cpuLoad ? cpuLoad.value : null;
      setHero('cpu', {
        value: v, unit: '%', dec: 0, scaleUnit: '%', lo: 0, hi: 100, warn: null, crit: null, level: 'ok',
        color: '#22d3ee', hwName: (cpuLoad && cpuLoad.hw_name) || (cpuClock && cpuClock.hw_name) || 'Processador',
        label: 'Carga · sem temperatura', chip: 'Sem sensor', chipCls: 'violet',
        min: cpuLoad ? fmtVal(cpuLoad.min, '%') : '—', avg: cpuLoad ? fmtVal(cpuLoad.avg, '%') : '—', max: cpuLoad ? fmtVal(cpuLoad.max, '%') : '—',
        extra: chipRow([cpuClock && ['Frequência', fmtVal(cpuClock.value, 'MHz')], ['Temperatura', 'requer LibreHardwareMonitor']]),
      });
    }

    /* GPU */
    const gpuT = by('gpu');
    if (gpuT.length) {
      const main = pickMain(gpuT, [/^gpu\d+\.temp$/i]);
      const pre = main.id.split('.')[0] + '.';
      const g = (k) => all.find((s) => s.id.startsWith(pre) && s.kind === k);
      const fan = g('fan'), pow = g('power'), clk = all.find((s) => s.id.startsWith(pre) && s.kind === 'clock' && /core|gpu|sm/i.test(s.id + s.name)) || g('clock'), load = g('load');
      const hot = gpuT.filter((s) => s !== main && /hot/i.test(s.id + s.name))[0];
      setHero('gpu', tempHeroOpts(main, chipRow([
        load && ['Uso', fmtVal(load.value, '%')],
        fan && ['Ventoinha', fmtVal(fan.value, fan.unit)],
        pow && ['Potência', fmtVal(pow.value, 'W')],
        clk && ['Frequência', fmtVal(clk.value, 'MHz')],
        hot && ['Hotspot', fmtVal(hot.value, '°C')],
      ])));
    } else setHero('gpu', emptyHero('Nenhuma GPU com sensor de temperatura', '°C'));

    /* Discos */
    const dT = by('disk');
    if (dT.length) {
      const main = dT.reduce((a, b) => (b.value > a.value ? b : a));
      const rows = dT.slice().sort((a, b) => b.value - a.value).map((s) => {
        const c = tempColor(s.value, s.warn, s.crit);
        const pct = clamp((s.value / (isNum(s.crit) ? s.crit : 70)) * 100, 3, 100);
        return `<div class="x-disk-row" title="${esc(s.hw_name)} · ${esc(s.name)}"><span class="n">${esc(s.hw_name)}</span><b style="color:${c}">${esc(fmtVal(s.value, '°C'))}</b><div class="x-tbar"><i style="width:${pct.toFixed(1)}%;background:${c};box-shadow:0 0 8px ${hexA(c, 0.5)}"></i></div></div>`;
      }).join('');
      const o = tempHeroOpts(main, `<div class="x-disk-list">${rows}</div>`, `Mais quente · ${main.name}`);
      o.hwName = dT.length > 1 ? `${nPl(dT.length, 'unidade monitorada', 'unidades monitoradas')}` : main.hw_name;
      setHero('disk', o);
    } else setHero('disk', emptyHero('Nenhum disco reporta temperatura', '°C'));

    /* Placa-mãe */
    const bT = by('board').concat(by('memory'));
    if (bT.length) {
      const main = pickMain(bT, [/system|mainboard|motherboard/i]);
      const others = bT.filter((s) => s !== main).slice(0, 4).map((s) => [s.name, fmtVal(s.value, '°C')]);
      const fans = all.filter((s) => s.hw === 'board' && s.kind === 'fan' && isNum(s.value)).slice(0, 2).map((s) => [s.name, fmtVal(s.value, s.unit)]);
      const o = tempHeroOpts(main, chipRow(others.concat(fans)));
      if (/acpi|thermal|tz/i.test(main.id + main.hw_name) && Math.abs(main.value - 27.8) < 0.05) {
        o.extra += '<p class="x-note">Valor fixo de 27,8 °C indica zona ACPI sem leitura real (comum em X99).</p>';
      }
      setHero('board', o);
    } else setHero('board', emptyHero('Nenhum sensor da placa-mãe exposto', '°C'));
  }

  function emptyHero(msg, unit) {
    return {
      value: null, unit, scaleUnit: '°', lo: 20, hi: 100, level: 'ok', color: '#5f6b80', hwName: msg, label: 'Sem leitura',
      chip: 'Indisponível', chipCls: '', min: '—', avg: '—', max: '—', extra: '',
    };
  }

  function limitsKey(s) { return isNum(s.warn) ? s.warn : (isNum(s.crit) ? s.crit : -1); }

  /* Reordena os filhos de `body` para ficarem exatamente como `desired`, movendo o mínimo de nós:
   * as linhas que já estão na ordem certa (maior subsequência crescente) ficam paradas. Mover um <tr>
   * obriga o navegador a refazer o layout dele; numa tabela de 240 linhas ordenada por CPU, mover
   * todas custava ~90 ms de layout por atualização. */
  function reorderChildren(body, desired) {
    const want = new Set(desired);
    for (let n = body.firstChild; n;) { const next = n.nextSibling; if (!want.has(n)) body.removeChild(n); n = next; }
    const cur = new Map();
    let i = 0;
    for (let n = body.firstChild; n; n = n.nextSibling) cur.set(n, i++);
    const len = desired.length;
    /* LIS sobre as posições atuais (−1 = linha nova) */
    const pos = new Int32Array(len);
    for (let k = 0; k < len; k++) { const p = cur.get(desired[k]); pos[k] = p == null ? -1 : p; }
    const tails = [], tailIdx = [], prev = new Int32Array(len).fill(-1);
    for (let k = 0; k < len; k++) {
      const p = pos[k];
      if (p < 0) continue;
      let lo = 0, hi = tails.length;
      while (lo < hi) { const mid = (lo + hi) >> 1; if (tails[mid] < p) lo = mid + 1; else hi = mid; }
      tails[lo] = p; tailIdx[lo] = k;
      prev[k] = lo > 0 ? tailIdx[lo - 1] : -1;
    }
    const stay = new Uint8Array(len);
    for (let k = tails.length ? tailIdx[tails.length - 1] : -1; k >= 0; k = prev[k]) stay[k] = 1;
    let anchor = null;
    for (let k = len - 1; k >= 0; k--) {
      const tr = desired[k];
      if (!stay[k] && (tr.parentNode !== body || tr.nextSibling !== anchor)) body.insertBefore(tr, anchor);
      anchor = tr;
    }
  }

  const COLL_NUM = new Intl.Collator('pt-BR', { numeric: true });
  const SENSOR_TD = ['x-hwcell', 'name', '', 'num', 'num x-dim2', 'num x-dim2', 'num x-dim2', 'num', 'x-act'];
  const SENSOR_ROWS = new Map();

  function renderTable(d) {
    const body = $('#x-sensor-body');
    if (!body) return;
    const list = (d.sensors || []).slice();
    const { key, dir } = S.sort;
    const cmpStr = (a, b) => COLL_NUM.compare(String(a || ''), String(b || ''));
    const num = (v) => (isNum(v) ? v : -Infinity);
    list.sort((a, b) => {
      let r = 0;
      switch (key) {
        case 'hw': r = (HW_ORDER[a.hw] ?? 9) - (HW_ORDER[b.hw] ?? 9) || cmpStr(a.hw_name, b.hw_name) || (KIND_ORDER[a.kind] ?? 9) - (KIND_ORDER[b.kind] ?? 9) || cmpStr(a.name, b.name); break;
        case 'name': r = cmpStr(a.name, b.name); break;
        case 'kind': r = (KIND_ORDER[a.kind] ?? 9) - (KIND_ORDER[b.kind] ?? 9) || cmpStr(a.name, b.name); break;
        case 'limits': r = limitsKey(a) - limitsKey(b); break;
        default: r = num(a[key]) - num(b[key]);
      }
      return r * dir;
    });
    $$('.x-sensor-tbl th[data-xsort]').forEach((th) => {
      th.classList.toggle('asc', th.dataset.xsort === key && dir === 1);
      th.classList.toggle('desc', th.dataset.xsort === key && dir === -1);
    });
    if (!list.length) {
      body.innerHTML = '<tr><td colspan="9"><div class="empty sm">Nenhum sensor encontrado.</div></td></tr>';
    } else {
      /* linhas reaproveitadas por id; só as células cujo HTML mudou são reescritas (perf) */
      const desired = list.map((s) => {
        const isT = s.kind === 'temp';
        const lvl = s.level || 'ok';
        const c = isT && isNum(s.value) ? tempColor(s.value, s.warn, s.crit) : '';
        const valStyle = c ? ` style="color:${c}${lvl !== 'ok' ? `;text-shadow:0 0 12px ${hexA(c, 0.6)}` : ''}"` : '';
        const lim = isT ? `<span class="x-lim"><span class="w">${isNum(s.warn) ? fmtN(s.warn, 0) : '—'}</span><span class="sep">/</span><span class="c">${isNum(s.crit) ? fmtN(s.crit, 0) : '—'}</span> °C</span>` : '<span class="x-dim">—</span>';
        const cells = [
          `<span class="x-hwtag hw-${esc(s.hw)}">${esc(HW_LABEL[s.hw] || s.hw)}</span><span class="x-dim" title="${esc(s.hw_name)}">${esc(s.hw_name)}</span>`,
          esc(s.name),
          `<span class="x-kind k-${esc(s.kind)}">${esc(KIND_LABEL[s.kind] || s.kind)}</span>`,
          `<b class="x-cur"${valStyle}>${esc(fmtVal(s.value, s.unit))}</b>${lvl !== 'ok' ? ` <span class="chip ${lvl === 'crit' ? 'danger' : 'warn'} x-lvlchip">${esc(LVL_LABEL[lvl])}</span>` : ''}`,
          esc(fmtVal(s.min, s.unit)),
          esc(fmtVal(s.max, s.unit)),
          esc(fmtVal(s.avg, s.unit)),
          lim,
          isT ? `<button class="btn ghost xs icon-btn x-edit" data-id="${esc(s.id)}" title="Editar limites">${svgI(P.edit)}</button>` : '',
        ];
        let r = SENSOR_ROWS.get(s.id);
        if (!r) {
          const tr = document.createElement('tr');
          tr.dataset.id = s.id;
          const tds = SENSOR_TD.map((cls) => { const td = document.createElement('td'); if (cls) td.className = cls; tr.appendChild(td); return td; });
          tds[1].title = s.id;
          r = { tr, tds, html: [], cls: '' };
          SENSOR_ROWS.set(s.id, r);
        }
        const cls = `x-row lvl-${lvl}`;
        if (r.cls !== cls) { r.cls = cls; r.tr.className = cls; }
        for (let i = 0; i < cells.length; i++) if (r.html[i] !== cells[i]) { r.html[i] = cells[i]; r.tds[i].innerHTML = cells[i]; }
        return r.tr;
      });
      reorderChildren(body, desired);
      if (SENSOR_ROWS.size > list.length + 32) {
        const alive = new Set(list.map((x) => x.id));
        for (const k of SENSOR_ROWS.keys()) if (!alive.has(k)) SENSOR_ROWS.delete(k);
      }
    }
    setText($('#x-sensor-count'), ` · ${nPl(list.length, 'sensor', 'sensores')}`);
    const src = $('#x-sources');
    if (src) {
      const html = (d.sources || []).map((s) => `<span class="chip ${s.ok ? 'ok' : ''} x-src" title="${esc(s.msg || '')}">${s.ok ? useI('i-check') : useI('i-x')}${esc(s.id)}</span>`).join('');
      if (src.dataset.html !== html) { src.dataset.html = html; src.innerHTML = html; }
    }
  }

  function renderTemps(d) {
    renderAlerts(d);
    renderCpuInfo(d);
    renderHeroes(d);
    renderLegend(d);
    renderChart();
    renderTable(d);
  }

  function editThresholds(id) {
    const s = ((S.last && S.last.sensors) || []).find((x) => x.id === id);
    if (!s) return;
    const body = `<p>Limites de <b>${esc(HW_LABEL[s.hw] || s.hw)} · ${esc(s.name)}</b><br><span class="x-dim">${esc(s.hw_name)}</span></p>
      <div class="x-form">
        <label><span><i class="x-dot warn"></i>Atenção (°C)</span><input class="input" type="number" step="1" min="0" max="150" id="x-th-warn" value="${isNum(s.warn) ? s.warn : ''}"></label>
        <label><span><i class="x-dot crit"></i>Crítico (°C)</span><input class="input" type="number" step="1" min="0" max="150" id="x-th-crit" value="${isNum(s.crit) ? s.crit : ''}"></label>
      </div>
      <p class="x-form-hint">Atual: <b>${esc(fmtVal(s.value, '°C'))}</b> · máx. registrado ${esc(fmtVal(s.max, '°C'))}. Deixe em branco para desativar o limite.</p>
      <p class="x-form-err hidden" id="x-th-err"></p>`;
    openModal(`${svgI(P.thermo)}Editar limites`, body, [
      { label: 'Cancelar', cls: 'ghost', cancel: true },
      {
        label: 'Salvar', cls: 'primary', primary: true,
        onClick: async () => {
          const pw = $('#x-th-warn').value.trim(), pc = $('#x-th-crit').value.trim();
          const w = pw === '' ? null : Number(pw.replace(',', '.'));
          const c = pc === '' ? null : Number(pc.replace(',', '.'));
          const err = $('#x-th-err');
          const fail = (m) => { err.textContent = m; err.classList.remove('hidden'); return false; };
          if ((w != null && !isFinite(w)) || (c != null && !isFinite(c))) return fail('Valores inválidos.');
          if (w != null && c != null && w >= c) return fail('O limite de atenção deve ser menor que o crítico.');
          try {
            const r = await call('sensor_set_thresholds', id, w, c);
            if (r && r.ok === false) { toast('danger', 'Erro', r.msg || 'Não foi possível salvar.'); return false; }
            toast('ok', 'Limites salvos', `${s.name}: ${w == null ? '—' : fmtN(w, 0)} / ${c == null ? '—' : fmtN(c, 0)} °C`);
            sensorsLoop();
            return true;
          } catch (e) { toast('danger', 'Erro', e && e.message ? e.message : String(e)); return false; }
        },
      },
    ]);
  }

  function initTemps() {
    const page = $('#page-temps');
    if (!page) return;
    S.chart = makeChart($('#x-temp-chart'), $('#x-temp-tip'), { window: () => S.win, yUnit: '°', emptyText: 'Coletando histórico…' });
    const seg = $('#x-win');
    const syncSeg = () => $$('button', seg).forEach((b) => b.classList.toggle('active', Number(b.dataset.win) === S.win));
    syncSeg();
    seg.addEventListener('click', (e) => {
      const b = e.target.closest('button[data-win]');
      if (!b) return;
      S.win = Number(b.dataset.win);
      lsSet('syspulse.temps.win', String(S.win));
      syncSeg();
      loadHistory();
    });
    $('#x-legend').addEventListener('click', (e) => {
      const b = e.target.closest('.x-legend-item');
      if (!b) return;
      const id = b.dataset.id;
      if (S.hidden.has(id)) S.hidden.delete(id); else S.hidden.add(id);
      b.classList.toggle('off', S.hidden.has(id));
      lsSet('syspulse.temps.hidden', Array.from(S.hidden).join('|'));
      renderChart();
    });
    $('#x-reset-minmax').addEventListener('click', async () => {
      try {
        const r = await call('sensor_reset_minmax');
        if (r && r.ok === false) toast('danger', 'Erro', r.msg || 'Falha ao zerar.');
        else toast('ok', 'Mín/máx zerados', (r && r.msg) || 'Estatísticas reiniciadas.');
        sensorsLoop();
      } catch (e) { toast('danger', 'Erro', e && e.message ? e.message : String(e)); }
    });
    $$('.x-sensor-tbl th[data-xsort]').forEach((th) => th.addEventListener('click', () => {
      const k = th.dataset.xsort;
      if (S.sort.key === k) S.sort.dir *= -1;
      else S.sort = { key: k, dir: ['value', 'max', 'avg', 'min', 'limits'].includes(k) ? -1 : 1 };
      if (S.last) renderTable(S.last);
    }));
    $('#x-sensor-body').addEventListener('click', (e) => {
      const b = e.target.closest('.x-edit');
      if (b) editThresholds(b.dataset.id);
    });
  }

  /* =========================================================================
   * 10. Página Benchmark
   * ======================================================================= */
  const BENCH_ICON = { cpu_single: P.cpu, cpu_multi: P.cores, ram_bw: P.ram, disk_seq: P.disk, disk_rand: P.shuffle, gpu_webgl: P.gpu, suite: P.suite };
  const MAIN_METRIC = { cpu_single: 'sha256_mbs', cpu_multi: 'sha256_mbs', ram_bw: 'copy_gbs', disk_seq: 'read_mbs', disk_rand: 'read_iops', gpu_webgl: 'fps' };
  const FALLBACK_LIST = [
    { id: 'cpu_single', name: 'CPU 1 núcleo', desc: 'Desempenho de uma única thread.', kind: 'cpu', est_s: 20 },
    { id: 'cpu_multi', name: 'CPU todos os núcleos', desc: 'Desempenho com todas as threads.', kind: 'cpu', est_s: 25 },
    { id: 'ram_bw', name: 'Memória RAM', desc: 'Largura de banda da memória.', kind: 'ram', est_s: 15 },
    { id: 'disk_seq', name: 'Disco sequencial', desc: 'Leitura e gravação sequencial.', kind: 'disk', est_s: 30 },
    { id: 'disk_rand', name: 'Disco aleatório 4K', desc: 'IOPS aleatórios em blocos de 4 KB.', kind: 'disk', est_s: 30 },
    { id: 'gpu_webgl', name: 'GPU WebGL', desc: 'Fractal de Mandelbrot 1920×1080 via WebGL2.', kind: 'gpu', est_s: 14 },
  ];
  /* valores de referência (típicos de desktop) – rotulados "referência" */
  const REFS = {
    disk_seq: {
      read_mbs: [['HDD 7200 rpm', 180], ['SSD SATA', 550], ['NVMe PCIe 3.0', 3500], ['NVMe PCIe 4.0', 7000]],
      write_mbs: [['HDD 7200 rpm', 170], ['SSD SATA', 500], ['NVMe PCIe 3.0', 3000], ['NVMe PCIe 4.0', 6000]],
    },
    disk_rand: {
      read_iops: [['HDD 7200 rpm', 120], ['SSD SATA', 9000], ['NVMe PCIe 3.0', 15000]],
      write_iops: [['HDD 7200 rpm', 250], ['SSD SATA', 30000], ['NVMe PCIe 3.0', 45000]],
      read_mbs: [['HDD 7200 rpm', 0.5], ['SSD SATA', 35], ['NVMe PCIe 3.0', 60]],
      write_mbs: [['HDD 7200 rpm', 1], ['SSD SATA', 120], ['NVMe PCIe 3.0', 180]],
    },
    ram_bw: {
      read_gbs: [['DDR3 dual-channel', 15], ['DDR4 dual-channel', 25], ['DDR5 dual-channel', 50]],
      write_gbs: [['DDR3 dual-channel', 12], ['DDR4 dual-channel', 20], ['DDR5 dual-channel', 40]],
      copy_gbs: [['DDR3 dual-channel', 10], ['DDR4 dual-channel', 18], ['DDR5 dual-channel', 35]],
    },
    gpu_webgl: {
      gflops_est: [['GTX 1060 · pico teórico', 4375], ['RTX 3060 · pico teórico', 12740]],
    },
  };

  const B = {
    list: [], history: [], drives: [], loaded: false,
    opts: {}, /* por teste: {drive, size_mb} */
    running: false, runId: null, pollTimer: null, gpu: null,
    histOpen: false,
  };

  function benchName(id) { const b = B.list.find((x) => x.id === id) || FALLBACK_LIST.find((x) => x.id === id); return b ? b.name : id; }

  async function loadBench(full) {
    try {
      if (full || !B.list.length) {
        const [list, drives] = await Promise.all([
          call('bench_list').catch(() => FALLBACK_LIST),
          call('disk_drives').catch(() => []),
        ]);
        B.list = Array.isArray(list) && list.length ? list : FALLBACK_LIST;
        if (!B.list.find((x) => x.id === 'gpu_webgl')) B.list.push(FALLBACK_LIST[5]);
        B.drives = Array.isArray(drives) ? drives : [];
      }
      await loadHistoryBench();
      B.loaded = true;
      renderBenchGrid();
    } catch (e) {
      const g = $('#x-bench-grid');
      if (g) g.innerHTML = `<div class="empty span-all"><p>Não foi possível carregar os testes</p><small>${esc(e && e.message ? e.message : e)}</small></div>`;
    }
  }

  async function loadHistoryBench() {
    try { const h = await call('bench_history', null); B.history = Array.isArray(h) ? h : []; } catch (e) { B.history = []; }
    renderHistory();
  }

  function bestOf(id) {
    const h = B.history.filter((r) => r.id === id && isNum(r.score));
    return h.length ? h.reduce((a, b) => (b.score > a.score ? b : a)) : null;
  }
  function lastOf(id) { return B.history.find((r) => r.id === id) || null; }

  function driveOptions(sel) {
    if (!B.drives.length) return '<option value="C:\\">C:\\</option>';
    return B.drives.map((d) => {
      const lbl = `${d.mount}${d.label ? ' · ' + d.label : ''}${d.media && d.media !== '?' ? ' · ' + d.media : ''} · ${fmtBytes(d.free)} livres`;
      return `<option value="${esc(d.mount)}"${d.mount === sel ? ' selected' : ''}>${esc(lbl)}</option>`;
    }).join('');
  }

  function renderBenchGrid() {
    const g = $('#x-bench-grid');
    if (!g) return;
    const tests = B.list.filter((b) => b.id !== 'suite');
    g.innerHTML = tests.map((b) => {
      const last = lastOf(b.id), best = bestOf(b.id);
      const isDisk = b.kind === 'disk' || /^disk/.test(b.id);
      const o = B.opts[b.id] || (B.opts[b.id] = { drive: (B.drives[0] && B.drives[0].mount) || 'C:\\', size_mb: 1024 });
      const mainK = MAIN_METRIC[b.id];
      const bestMain = best && best.metrics && mainK && best.metrics[mainK];
      const pct = last && best && best.score ? clamp((last.score / best.score) * 100, 2, 100) : 0;
      return `<div class="card x-bench-card k-${esc(b.kind)}" data-id="${esc(b.id)}">
        <div class="x-bc-head">
          <span class="x-ico">${svgI(BENCH_ICON[b.id] || P.gauge)}</span>
          <div class="x-bc-title"><b>${esc(b.name)}</b><span>${useI('i-clock')}~${esc(fmtDur(b.est_s))}</span></div>
          ${best ? `<span class="x-best-badge" title="Melhor pontuação">${svgI(P.trophy)}${esc(fmtN(best.score))}</span>` : ''}
        </div>
        <p class="x-bc-desc">${esc(b.desc || '')}</p>
        ${isDisk ? `<div class="x-bc-opts">
          <label class="x-field"><span>Unidade</span><select class="select xs" data-opt="drive">${driveOptions(o.drive)}</select></label>
          <label class="x-field"><span>Tamanho</span><select class="select xs" data-opt="size_mb">
            ${[[256, '256 MB'], [1024, '1 GB'], [4096, '4 GB']].map(([v, l]) => `<option value="${v}"${o.size_mb === v ? ' selected' : ''}>${l}</option>`).join('')}
          </select></label>
        </div>` : ''}
        <div class="x-bc-stats">
          <div><span>Último</span><b>${last ? esc(fmtN(last.score)) : '—'}</b><small>${last ? esc(fmtDate(last.ts)) : 'nunca executado'}</small></div>
          <div><span>Melhor</span><b class="x-grad-txt">${best ? esc(fmtN(best.score)) : '—'}</b><small>${bestMain && isNum(bestMain.value) ? esc(`${fmtAuto(bestMain.value)} ${bestMain.unit || ''}`) : (best ? esc(fmtDate(best.ts)) : '&nbsp;')}</small></div>
        </div>
        <div class="x-bc-meter" title="Último em relação ao melhor"><i style="width:${pct.toFixed(1)}%"></i></div>
        <div class="x-bc-foot">
          ${last ? `<button class="btn ghost xs x-show-last" data-id="${esc(b.id)}">Ver último</button>` : '<span></span>'}
          <button class="btn x-start" data-id="${esc(b.id)}">${useI('i-play')}<span>Iniciar</span></button>
        </div>
      </div>`;
    }).join('');
    syncBenchButtons();
  }

  function renderHistory() {
    const body = $('#x-hist-body');
    if (!body) return;
    setText($('#x-hist-count'), ` · ${nPl(B.history.length, 'resultado', 'resultados')}`);
    if (!B.history.length) {
      body.innerHTML = '<tr><td colspan="6"><div class="empty sm">Nenhum resultado salvo ainda.</div></td></tr>';
      return;
    }
    body.innerHTML = B.history.map((r, i) => {
      const k = MAIN_METRIC[r.id];
      let mm = k && r.metrics && r.metrics[k];
      if (!mm && r.metrics) mm = Object.values(r.metrics).find((x) => x && isNum(x.value));
      const best = bestOf(r.id);
      const isBest = best && best === r;
      return `<tr data-i="${i}">
        <td>${esc(fmtDate(r.ts))}</td>
        <td class="name"><span class="x-hist-ico">${svgI(BENCH_ICON[r.id] || P.gauge)}</span>${esc(r.name || benchName(r.id))}</td>
        <td class="num"><b>${esc(fmtN(r.score))}</b>${isBest ? ` <span class="x-best-badge sm" title="Melhor">${svgI(P.trophy)}</span>` : ''}</td>
        <td class="num">${mm ? `${esc(fmtAuto(mm.value))} <span class="x-dim">${esc(mm.unit || '')}</span>` : '—'}</td>
        <td class="x-dim" title="${esc(r.machine ? [r.machine.cpu, r.machine.gpu].filter(Boolean).join(' · ') : '')}">${esc(r.machine && r.machine.cpu ? r.machine.cpu : '—')}</td>
        <td class="x-act"><button class="btn ghost xs x-hist-open" data-i="${i}">Detalhes</button></td>
      </tr>`;
    }).join('');
  }

  function syncBenchButtons() {
    const busy = B.running || stressUi.running;
    $$('.x-start').forEach((b) => { b.disabled = busy; });
    const suite = $('#x-suite');
    if (suite) suite.disabled = busy;
    const stStart = $('#x-st-start');
    if (stStart) stStart.disabled = stressUi.running || B.running;
    const clear = $('#x-hist-clear');
    if (clear) clear.disabled = B.running;
  }

  /* ---------- painel de execução ---------- */
  function showRun(on) {
    const run = $('#x-run');
    if (run) run.classList.toggle('hidden', !on);
  }

  function updateRun(st) {
    const run = $('#x-run');
    if (!run) return;
    const p = clamp(Number(st.progress) || 0, 0, 1);
    $('.x-ring-val', run).style.strokeDasharray = `${(p * 100).toFixed(2)} 100`;
    setText($('.x-ring-pct', run), `${Math.round(p * 100)}%`);
    setText($('.x-ring-eta', run), isNum(st.eta_s) && st.eta_s > 0 ? `ETA ${fmtDur(st.eta_s)}` : (p >= 1 ? 'finalizando' : 'calculando…'));
    setText($('.x-run-name', run), benchName(st.id));
    setText($('.x-run-step', run), st.step ? `Etapa ${st.step}` : '');
    setText($('.x-run-phase', run), st.phase || 'Executando…');
    const live = st.live || {};
    const html = Object.keys(live).map((k) => {
      const v = live[k];
      return `<div class="x-live-item"><span>${esc(k)}</span><b>${esc(isNum(v) ? fmtAuto(v) : v)}</b></div>`;
    }).join('');
    const box = $('#x-live');
    if (box.innerHTML !== html) box.innerHTML = html || '<div class="x-live-item ghost"><span>Métricas</span><b>aguardando…</b></div>';
  }

  async function startBench(id) {
    if (B.running) return;
    if (id === 'gpu_webgl') { runGpuBench(); return; }
    let opts = {};
    if (/^disk/.test(id)) opts = Object.assign({}, B.opts[id]);
    if (id === 'suite') {
      const d = B.opts.disk_seq || B.opts.disk_rand;
      if (d) opts = { drive: d.drive, size_mb: d.size_mb };
    }
    try {
      const r = await call('bench_start', id, opts);
      if (r && r.ok === false) { toast('danger', 'Não foi possível iniciar', r.msg || ''); return; }
      B.running = true;
      B.runId = id;
      hideResult();
      syncBenchButtons();
      $('#x-preview').classList.add('hidden');
      $('#x-preview').innerHTML = '';
      updateRun({ id, progress: 0, phase: 'Iniciando…' });
      showRun(true);
      toast('info', 'Benchmark iniciado', benchName(id));
      pollBench();
    } catch (e) { toast('danger', 'Erro', e && e.message ? e.message : String(e)); }
  }

  async function pollBench() {
    clearTimeout(B.pollTimer);
    let st;
    try { st = await call('bench_status'); } catch (e) { st = null; }
    if (!st) {
      /* backend sem resposta: só insiste enquanto a aba Benchmark estiver aberta ou houver execução */
      if (pageState.bench || B.running) B.pollTimer = setTimeout(pollBench, 1000);
      return;
    }
    if (st.running) {
      B.running = true;
      if (st.id) B.runId = st.id;
      showRun(true);
      updateRun(st);
      syncBenchButtons();
      B.pollTimer = setTimeout(pollBench, 500);
      return;
    }
    /* terminou */
    const was = B.running;
    B.running = false;
    showRun(false);
    syncBenchButtons();
    if (!was) return;
    if (st.error) {
      const cancelled = /cancel|interromp/i.test(st.error);
      toast(cancelled ? 'info' : 'danger', cancelled ? 'Benchmark cancelado' : 'Falha no benchmark', st.error);
    } else if (st.result) {
      toast('ok', 'Benchmark concluído', `${st.result.name || benchName(st.result.id)}: ${fmtN(st.result.score)} pontos`);
    }
    await loadHistoryBench();
    renderBenchGrid();
    if (st.result && !st.error) showResult(st.result);
  }

  async function cancelBench() {
    if (B.gpu) { B.gpu.cancel = true; return; }
    try {
      const r = await call('bench_cancel');
      if (r && r.ok === false) toast('danger', 'Erro', r.msg || '');
    } catch (e) { toast('danger', 'Erro', e && e.message ? e.message : String(e)); }
  }

  /* ---------- resultados ---------- */
  function hideResult() { const r = $('#x-result'); if (r) { r.classList.add('hidden'); r.innerHTML = ''; } }

  function showResult(res) {
    const box = $('#x-result');
    if (!box || !res) return;
    const id = res.id;
    const prev = B.history.filter((r) => r.id === id && !(r.ts === res.ts && r.score === res.score));
    const prevBest = prev.length ? prev.reduce((a, b) => (b.score > a.score ? b : a)) : null;
    let badge = '';
    if (!prevBest) badge = '<span class="chip accent">Primeiro resultado</span>';
    else if (res.score >= prevBest.score) badge = `<span class="chip ok">${svgI(P.trophy)}Novo recorde · +${fmtN(((res.score / prevBest.score) - 1) * 100, 1)}%</span>`;
    else badge = `<span class="chip">${fmtN((res.score / prevBest.score) * 100, 0)}% do seu melhor (${fmtN(prevBest.score)})</span>`;

    const metrics = res.metrics || {};
    const rows = Object.keys(metrics).map((k) => {
      const m = metrics[k] || {};
      if (!isNum(m.value)) {
        return `<div class="x-metric text"><div class="x-metric-h"><span>${esc(m.label || k)}</span><b class="selectable" title="${esc(m.value)}">${esc(m.value == null ? '—' : m.value)}</b></div></div>`;
      }
      const bars = [{ label: 'Este teste', v: m.value, cls: 'this' }];
      const bestV = prev.reduce((a, r) => { const x = r.metrics && r.metrics[k]; return x && isNum(x.value) && (a == null || x.value > a) ? x.value : a; }, null);
      if (bestV != null) bars.push({ label: 'Seu melhor', v: bestV, cls: 'best' });
      ((REFS[id] && REFS[id][k]) || []).forEach(([l, v]) => bars.push({ label: l, v, cls: 'ref' }));
      const max = Math.max(...bars.map((b) => b.v)) * 1.04 || 1;
      return `<div class="x-metric">
        <div class="x-metric-h"><span>${esc(m.label || k)}</span><b>${esc(fmtAuto(m.value))} <small>${esc(m.unit || '')}</small></b></div>
        <div class="x-ref-bars">${bars.map((b, i) => `${b.cls === 'ref' && (!bars[i - 1] || bars[i - 1].cls !== 'ref') ? '<div class="x-ref-sep">referência · valores típicos</div>' : ''}<div class="x-ref-bar ${b.cls}">
          <span class="l" title="${esc(b.label)}">${esc(b.label)}</span>
          <div class="t"><i style="width:${clamp((b.v / max) * 100, 0.6, 100).toFixed(2)}%"></i></div>
          <span class="v">${esc(fmtAuto(b.v))}</span>
        </div>`).join('')}</div>
      </div>`;
    }).join('');

    box.innerHTML = `
      <div class="x-res-side">
        <div class="x-res-top"><span class="x-ico big">${svgI(BENCH_ICON[id] || P.gauge)}</span><div><b>${esc(res.name || benchName(id))}</b><small>${esc(fmtDate(res.ts))} · ${esc(fmtDur(res.duration_s))}</small></div></div>
        <div class="hero-number">${esc(fmtN(res.score))}</div>
        <p class="sub">pontos</p>
        <div class="x-res-badge">${badge}</div>
        ${res.machine ? `<div class="kv compact x-res-machine">
          ${res.machine.cpu ? `<div class="kv-row"><span>CPU</span><b title="${esc(res.machine.cpu)}">${esc(res.machine.cpu)}</b></div>` : ''}
          ${isNum(res.machine.ram_gb) ? `<div class="kv-row"><span>RAM</span><b>${esc(fmtN(res.machine.ram_gb, 0))} GB</b></div>` : ''}
          ${res.machine.gpu ? `<div class="kv-row"><span>GPU</span><b title="${esc(res.machine.gpu)}">${esc(res.machine.gpu)}</b></div>` : ''}
        </div>` : ''}
      </div>
      <div class="x-res-main">
        <div class="x-res-head"><span class="x-res-title">Métricas</span><span class="x-legend-mini"><i class="this"></i>Este teste<i class="best"></i>Seu melhor<i class="ref"></i>Referência</span>
          <button class="btn ghost xs icon-btn x-res-close" title="Fechar">${useI('i-x')}</button></div>
        <div class="x-metrics">${rows || '<div class="empty sm">Sem métricas.</div>'}</div>
      </div>`;
    box.classList.remove('hidden');
    $('.x-res-close', box).addEventListener('click', hideResult);
    box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }

  /* =========================================================================
   * 11. GPU WebGL benchmark (front-end)
   * -------------------------------------------------------------------------
   * Fragment shader: Mandelbrot 1920×1080, 512 iterações FIXAS por pixel
   * (sem break; pixels que escapam continuam computando com máscara) para
   * que o custo seja determinístico. Contagem por iteração (FLOPs):
   *   z.x*z.x, z.y*z.y, sub, z.x*z.y, *2, +c.x, +c.y        = 7
   *   dot(z,z) (2 mul + 1 add)                             = 3
   *   step (comparação), alive*=, n+=, z*=alive (2)         = 5
   *   total ≈ 15 FLOP/iteração → 512 × 15 = 7680 FLOP/pixel
   *   + ~40 FLOP de mapeamento de coordenadas e cor por pixel = 7720.
   * GFLOPS estimados = 7720 × 1920 × 1080 × fps / 1e9 (≈ 16,0 × fps).
   * Pontuação = round(fps × 10).
   * ======================================================================= */
  const GPU_W = 1920, GPU_H = 1080, GPU_ITER = 512;
  const GPU_FLOP_PER_PX = GPU_ITER * 15 + 40;
  const GPU_WARM_S = 1.5, GPU_MEASURE_S = 12;

  const GPU_VS = `#version 300 es
in vec2 aPos;
void main() { gl_Position = vec4(aPos, 0.0, 1.0); }`;

  const GPU_FS = `#version 300 es
precision highp float;
uniform vec2 uRes;
uniform float uTime;
out vec4 outColor;
void main() {
  vec2 uv = (gl_FragCoord.xy - 0.5 * uRes) / uRes.y;
  float zoom = 0.0105 * (1.0 + 0.35 * sin(uTime * 0.31));
  float a = uTime * 0.05;
  mat2 rot = mat2(cos(a), -sin(a), sin(a), cos(a));
  vec2 c = vec2(-0.743643887, 0.131825904) + rot * uv * zoom;
  vec2 z = vec2(0.0);
  float alive = 1.0;
  float n = 0.0;
  for (int i = 0; i < ${GPU_ITER}; i++) {
    z = vec2(z.x * z.x - z.y * z.y, 2.0 * z.x * z.y) + c;
    alive *= step(dot(z, z), 4.0);
    n += alive;
    z *= alive;
  }
  float t = n / float(${GPU_ITER});
  float s = sqrt(t);
  vec3 cyan = vec3(0.133, 0.827, 0.933);
  vec3 violet = vec3(0.655, 0.545, 0.980);
  vec3 col = mix(cyan, violet, 0.5 + 0.5 * sin(s * 14.0 + uTime * 0.8)) * pow(s, 0.55) * 1.35;
  col = mix(col, vec3(0.03, 0.045, 0.08), step(0.999, t));
  outColor = vec4(col, 1.0);
}`;

  function gpuCompile(gl, type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      const log = gl.getShaderInfoLog(sh);
      gl.deleteShader(sh);
      throw new Error(`Falha ao compilar shader: ${log}`);
    }
    return sh;
  }

  /* "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 (0x00002487) Direct3D11 vs_5_0 ps_5_0, D3D11)" → "NVIDIA GeForce RTX 3060 · D3D11" */
  function prettyRenderer(r) {
    const m = /^ANGLE \((.*)\)$/.exec(String(r || ''));
    if (!m) return String(r || '—');
    const parts = m[1].split(',').map((x) => x.trim());
    const name = (parts[1] || parts[0] || '').replace(/\(0x[0-9a-f]+\)/i, '').replace(/\s*(Direct3D|OpenGL|Vulkan).*$/i, '').trim();
    return parts[2] ? `${name} · ${parts[2]}` : name;
  }

  async function runGpuBench() {
    if (B.running) return;
    const canvas = document.createElement('canvas');
    canvas.width = GPU_W;
    canvas.height = GPU_H;
    canvas.className = 'x-preview-canvas';
    let gl = null;
    try { gl = canvas.getContext('webgl2', { antialias: false, depth: false, stencil: false, alpha: false, preserveDrawingBuffer: false, powerPreference: 'high-performance' }); } catch (e) { gl = null; }
    if (!gl) { toast('danger', 'WebGL2 indisponível', 'Este ambiente não oferece WebGL2 acelerado.'); return; }

    const job = { cancel: false, lost: false };
    B.gpu = job;
    B.running = true;
    B.runId = 'gpu_webgl';
    hideResult();
    syncBenchButtons();
    const prev = $('#x-preview');
    prev.innerHTML = '';
    prev.appendChild(canvas);
    prev.classList.remove('hidden');
    showRun(true);
    updateRun({ id: 'gpu_webgl', progress: 0, phase: 'Compilando shaders…', live: {} });
    canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); job.lost = true; });

    let renderer = '';
    try {
      const ext = gl.getExtension('WEBGL_debug_renderer_info');
      renderer = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
    } catch (e) { renderer = ''; }
    renderer = String(renderer || 'Desconhecido');

    const finish = () => {
      try { const lc = gl.getExtension('WEBGL_lose_context'); if (lc) lc.loseContext(); } catch (e) { /* ignore */ }
      B.gpu = null;
      B.running = false;
      showRun(false);
      prev.classList.add('hidden');
      prev.innerHTML = '';
      syncBenchButtons();
    };

    try {
      const prog = gl.createProgram();
      gl.attachShader(prog, gpuCompile(gl, gl.VERTEX_SHADER, GPU_VS));
      gl.attachShader(prog, gpuCompile(gl, gl.FRAGMENT_SHADER, GPU_FS));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(`Falha ao vincular o programa de shader: ${gl.getProgramInfoLog(prog)}`);
      gl.useProgram(prog);
      const buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
      const loc = gl.getAttribLocation(prog, 'aPos');
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
      gl.viewport(0, 0, GPU_W, GPU_H);
      gl.uniform2f(gl.getUniformLocation(prog, 'uRes'), GPU_W, GPU_H);
      const uTime = gl.getUniformLocation(prog, 'uTime');
      const px = new Uint8Array(4);

      let batch = 1;
      let frame = 0;
      let measFrames = 0, measTime = 0;
      const t0 = performance.now();
      let lastUi = 0;
      const total = GPU_WARM_S + GPU_MEASURE_S;
      for (;;) {
        if (job.cancel) { finish(); toast('info', 'Benchmark cancelado', 'GPU WebGL'); return; }
        if (job.lost) throw new Error('O contexto WebGL foi perdido (driver reiniciado?).');
        const el = (performance.now() - t0) / 1000;
        if (el >= total) break;
        const bs = performance.now();
        for (let k = 0; k < batch; k++) {
          gl.uniform1f(uTime, frame * 0.05);
          gl.drawArrays(gl.TRIANGLES, 0, 3);
          frame++;
        }
        gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px); /* sincroniza */
        const dt = performance.now() - bs;
        if (el >= GPU_WARM_S) { measFrames += batch; measTime += dt; }
        /* lotes de ~70 ms mantêm a UI responsiva */
        batch = clamp(Math.round(batch * (70 / Math.max(dt, 1))), 1, 64);
        const now = performance.now();
        if (now - lastUi > 250) {
          lastUi = now;
          const fps = measTime > 0 ? measFrames / (measTime / 1000) : frame / Math.max(0.001, el);
          updateRun({
            id: 'gpu_webgl', progress: el / total, eta_s: total - el,
            phase: el < GPU_WARM_S ? 'Aquecendo a GPU…' : `Renderizando Mandelbrot ${GPU_W}×${GPU_H} · ${GPU_ITER} iterações/pixel`,
            live: { 'Quadros/s': `${fmtN(fps, 1)} fps`, 'GFLOPS est.': fmtN((GPU_FLOP_PER_PX * GPU_W * GPU_H * fps) / 1e9, 0), 'Quadros': fmtN(frame), 'Renderizador': prettyRenderer(renderer) },
          });
        }
        await new Promise((r) => setTimeout(r, 0));
      }
      const fps = measTime > 0 ? measFrames / (measTime / 1000) : 0;
      const dur = (performance.now() - t0) / 1000;
      const gflops = (GPU_FLOP_PER_PX * GPU_W * GPU_H * fps) / 1e9;
      const result = {
        id: 'gpu_webgl', name: 'GPU WebGL', score: Math.round(fps * 10), duration_s: Math.round(dur * 10) / 10,
        metrics: {
          fps: { value: Math.round(fps * 100) / 100, unit: 'fps', label: 'Quadros/s' },
          gflops_est: { value: Math.round(gflops * 10) / 10, unit: 'GFLOPS', label: 'GFLOPS estimados' },
          renderer: { value: renderer, unit: '', label: 'Renderizador' },
        },
      };
      finish();
      try {
        const r = await call('bench_save_result', result);
        if (r && r.ok === false) toast('danger', 'Resultado não salvo', r.msg || '');
      } catch (e) { toast('danger', 'Resultado não salvo', e && e.message ? e.message : String(e)); }
      toast('ok', 'Benchmark concluído', `GPU WebGL: ${fmtN(result.score)} pontos (${fmtN(fps, 1)} fps)`);
      await loadHistoryBench();
      renderBenchGrid();
      const saved = B.history.find((r) => r.id === 'gpu_webgl' && r.score === result.score) || Object.assign({ ts: nowS() }, result);
      showResult(saved);
    } catch (e) {
      finish();
      toast('danger', 'Falha no benchmark de GPU', e && e.message ? e.message : String(e));
    }
  }

  /* =========================================================================
   * 12. Teste de estresse
   * ======================================================================= */
  const stressUi = { running: false, timer: null, data: { t: [], cpu: [], gpu: [], hot: [] }, chart: null, last: null, minutes: 10 };

  function stressFeed(d) {
    if (!stressUi.running) return;
    const all = (d && d.sensors) || [];
    const cpu = all.find((s) => s.hw === 'cpu' && s.kind === 'load' && /total|cpu\.load$/i.test(s.id + ' ' + s.name)) || all.find((s) => s.hw === 'cpu' && s.kind === 'load');
    const gpuT = all.find((s) => /^gpu\d+\.temp$/i.test(s.id)) || all.find((s) => s.hw === 'gpu' && s.kind === 'temp');
    const temps = tempsOf(d);
    const hot = temps.length ? temps.reduce((a, b) => (b.value > a.value ? b : a)) : null;
    const D = stressUi.data;
    D.t.push(nowS());
    D.cpu.push(cpu && isNum(cpu.value) ? cpu.value : null);
    D.gpu.push(gpuT && isNum(gpuT.value) ? gpuT.value : null);
    D.hot.push(hot ? hot.value : null);
    if (D.t.length > 1900) { D.t.shift(); D.cpu.shift(); D.gpu.shift(); D.hot.shift(); }
    setText($('#x-st-cpuv'), cpu ? fmtVal(cpu.value, '%') : '—');
    const hv = $('#x-st-hot');
    if (hv) { setText(hv, hot ? `${fmtVal(hot.value, '°C')}` : '—'); hv.style.color = hot ? tempColor(hot.value, hot.warn, hot.crit) : ''; hv.title = hot ? `${hot.hw_name} · ${hot.name}` : ''; }
    renderStressChart();
  }

  function renderStressChart() {
    if (!stressUi.chart) return;
    const D = stressUi.data;
    stressUi.chart.set({
      t: D.t,
      series: [
        { id: 'cpu', name: 'Carga da CPU', color: '#22d3ee', unit: '%', values: D.cpu },
        { id: 'gpu', name: 'Temperatura da GPU', color: '#a78bfa', unit: '°C', values: D.gpu },
        { id: 'hot', name: 'Mais quente', color: '#fb923c', unit: '°C', values: D.hot },
      ],
    });
  }

  function updateStressUi(st) {
    const card = $('#x-stress');
    if (!card || !st) return;
    stressUi.last = st;
    const run = !!st.running;
    const state = $('.x-stress-state', card);
    state.className = `chip x-stress-state ${run ? 'danger' : ''}`;
    state.innerHTML = run ? '<i class="dot"></i>Em execução' : 'Parado';
    card.classList.toggle('running', run);
    setText($('#x-st-el'), fmtClock(st.elapsed_s));
    setText($('#x-st-rem'), run ? fmtClock(st.remaining_s) : '—');
    setText($('#x-st-th'), st.threads ? `${st.threads}${st.targets && st.targets.length ? ' · ' + st.targets.join(' + ') : ''}` : (st.targets && st.targets.length ? st.targets.join(' + ') : '—'));
    const tot = (Number(st.elapsed_s) || 0) + (Number(st.remaining_s) || 0);
    $('#x-st-prog').style.width = `${tot > 0 ? clamp(((st.elapsed_s || 0) / tot) * 100, 0, 100) : 0}%`;
    $('#x-st-stop').disabled = !run;
    ['#x-st-cpu', '#x-st-ram', '#x-st-threads', '#x-st-min'].forEach((s) => { const el = $(s); if (el) el.disabled = run; });
    const note = $('#x-st-note');
    if (note) {
      const nt = typeof st.note === 'string' ? st.note.trim() : '';
      note.classList.toggle('hidden', !nt);
      if (nt && note.dataset.html !== nt) { note.dataset.html = nt; note.innerHTML = `${useI('i-info')}<span>${esc(nt)}</span>`; }
    }
    const reason = $('#x-st-reason');
    if (!run && st.stopped_reason) {
      const auto = /autom|crít|crit|limite/i.test(st.stopped_reason);
      const done = !auto && !/interromp|usu[aá]rio|cancel/i.test(st.stopped_reason) && !(Number(st.remaining_s) > 0);
      reason.className = `x-st-reason ${auto ? 'danger' : ''}`;
      reason.innerHTML = `${useI(auto ? 'i-warn' : 'i-info')}<span>${/^interromp/i.test(st.stopped_reason) ? '' : `<b>${done ? 'Teste concluído' : 'Teste interrompido'}:</b> `}${esc(st.stopped_reason)} · duração ${esc(fmtDur(st.elapsed_s))}</span>`;
    } else reason.className = 'x-st-reason hidden';
  }

  async function pollStress() {
    clearTimeout(stressUi.timer);
    let st = null;
    try { st = await call('stress_status'); } catch (e) { st = null; }
    if (st) {
      const was = stressUi.running;
      stressUi.running = !!st.running;
      updateStressUi(st);
      if (was && !st.running) {
        const auto = st.stopped_reason && /autom|crít|crit|limite/i.test(st.stopped_reason);
        const done = !auto && !/interromp|usu[aá]rio|cancel/i.test(st.stopped_reason || '') && !(Number(st.remaining_s) > 0);
        toast(auto ? 'danger' : 'info', done ? 'Teste de estresse concluído' : 'Teste de estresse interrompido', st.stopped_reason || '');
        sensorsLoop();
      }
      if (!was && st.running) sensorsLoop();
    }
    syncBenchButtons();
    if (stressUi.running) stressUi.timer = setTimeout(pollStress, 2000);
  }

  async function startStress() {
    const cpu = $('#x-st-cpu').checked, ram = $('#x-st-ram').checked;
    if (!cpu && !ram) { toast('danger', 'Selecione um alvo', 'Marque CPU e/ou RAM.'); return; }
    const threads = Number($('#x-st-threads').value) || 0;
    const minutes = Number($('#x-st-min').value) || 10;
    let cpuTemp = S.last ? !!S.last.cpu_temp_available : null;
    if (cpuTemp == null) { try { const d = await call('sensors'); cpuTemp = !!(d && d.cpu_temp_available); } catch (e) { cpuTemp = false; } }
    const ok = await confirmModal('Iniciar teste de estresse',
      `<p>O teste de estresse deixa a CPU em 100% e esquenta o processador. Ele para sozinho se a temperatura passar do limite crítico.</p>${cpuTemp ? '' : '<p class="x-form-hint">Sem sensor de temperatura da CPU: a duração fica limitada a 10 min.</p>'}`,
      'Iniciar estresse', true);
    if (!ok) return;
    try {
      const r = await call('stress_start', { cpu, ram, threads, minutes });
      if (r && r.ok === false) { toast('danger', 'Não foi possível iniciar', r.msg || ''); return; }
      stressUi.data = { t: [], cpu: [], gpu: [], hot: [] };
      stressUi.running = true;
      toast('info', 'Teste de estresse iniciado', `${[cpu && 'CPU', ram && 'RAM'].filter(Boolean).join(' + ')} · ${minutes} min`);
      syncBenchButtons();
      pollStress();
      sensorsLoop();
    } catch (e) { toast('danger', 'Erro', e && e.message ? e.message : String(e)); }
  }

  async function stopStress() {
    try {
      const r = await call('stress_stop');
      if (r && r.ok === false) toast('danger', 'Erro', r.msg || '');
      pollStress();
    } catch (e) { toast('danger', 'Erro', e && e.message ? e.message : String(e)); }
  }

  /* ---------- init benchmark ---------- */
  function initBench() {
    const page = $('#page-bench');
    if (!page) return;
    const cores = navigator.hardwareConcurrency || 0;
    const half = Math.max(1, Math.floor(cores / 2));
    $('#x-st-threads').innerHTML = `<option value="0">Todos${cores ? ` (${cores})` : ''}</option><option value="${half}">Metade${cores ? ` (${half})` : ''}</option><option value="1">1 thread</option>`;
    $('#x-st-legend').innerHTML = [['#22d3ee', 'Carga da CPU (%)'], ['#a78bfa', 'Temperatura da GPU (°C)'], ['#fb923c', 'Mais quente (°C)']]
      .map(([c, l]) => `<span class="x-legend-item static" style="--sc:${c}"><i></i><span class="n">${esc(l)}</span></span>`).join('');
    stressUi.chart = makeChart($('#x-stress-chart'), $('#x-stress-tip'), {
      yFixed: [0, 100], yUnit: '',
      emptyText: 'Inicie o teste para ver CPU e temperaturas ao vivo',
      xLabel: (t, tMin) => fmtClock(t - (stressUi.data.t[0] || tMin)),
    });
    $('#x-st-start').addEventListener('click', startStress);
    $('#x-st-stop').addEventListener('click', stopStress);
    $('#x-suite').addEventListener('click', () => startBench('suite'));
    $('#x-cancel').addEventListener('click', cancelBench);
    $('#x-hist-toggle').addEventListener('click', (e) => {
      B.histOpen = !B.histOpen;
      const btn = e.currentTarget;
      btn.setAttribute('aria-pressed', String(B.histOpen));
      btn.classList.toggle('active', B.histOpen);
      $('#x-history').classList.toggle('hidden', !B.histOpen);
      if (B.histOpen) loadHistoryBench();
    });
    $('#x-hist-clear').addEventListener('click', async () => {
      const ok = await confirmModal('Limpar histórico', `<p>Apagar <b>${B.history.length === 1 ? 'o único resultado' : `todos os ${nPl(B.history.length, 'resultado', 'resultados')}`}</b> de benchmark ${plural(B.history.length, 'salvo', 'salvos')}?</p><p>Esta ação não pode ser desfeita.</p>`, 'Limpar histórico', true);
      if (!ok) return;
      try {
        const r = await call('bench_clear_history');
        if (r && r.ok === false) { toast('danger', 'Erro', r.msg || ''); return; }
        toast('ok', 'Histórico apagado', 'Todos os resultados foram removidos.');
        hideResult();
        await loadHistoryBench();
        renderBenchGrid();
      } catch (e) { toast('danger', 'Erro', e && e.message ? e.message : String(e)); }
    });
    const grid = $('#x-bench-grid');
    grid.addEventListener('click', (e) => {
      const st = e.target.closest('.x-start');
      if (st) { startBench(st.dataset.id); return; }
      const sl = e.target.closest('.x-show-last');
      if (sl) { const r = lastOf(sl.dataset.id); if (r) showResult(r); }
    });
    grid.addEventListener('change', (e) => {
      const sel = e.target.closest('select[data-opt]');
      if (!sel) return;
      const id = sel.closest('.x-bench-card').dataset.id;
      const o = B.opts[id] || (B.opts[id] = {});
      o[sel.dataset.opt] = sel.dataset.opt === 'size_mb' ? Number(sel.value) : sel.value;
    });
    $('#x-hist-body').addEventListener('click', (e) => {
      const b = e.target.closest('.x-hist-open');
      if (b) { const r = B.history[Number(b.dataset.i)]; if (r) showResult(r); }
    });
  }

  function onBenchActive(on) {
    if (!on) return;
    if (!B.loaded) loadBench(true); else loadHistoryBench().then(renderBenchGrid);
    /* retoma execução em andamento (ex.: iniciada antes de trocar de aba) */
    if (!B.gpu) pollBench();
    pollStress();
    requestAnimationFrame(() => { if (stressUi.chart) stressUi.chart.draw(); });
  }

  /* =========================================================================
   * 13. Boot
   * ======================================================================= */
  function boot() {
    inject();
    initNav();
    initTemps();
    initBench();
    initBackend();
    sensorsLoop();
    window.SysPulseExtras = { call, get mock() { return isMock; } };
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();

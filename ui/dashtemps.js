/* SysPulse – temperatura nos cartões da Visão geral (CPU, GPU, disco e RAM).
   Lê api.sensors() a cada 2 s, só enquanto a Visão geral está visível. */
(() => {
  'use strict';

  const css = `
  .dt-temp { white-space: nowrap; max-width: 100%; overflow: hidden; text-overflow: ellipsis; display: inline-flex; align-items: center; gap: 6px; margin-top: 8px; padding: 3px 10px 3px 8px; line-height: 1.3;
    border-radius: 999px; font-size: 12px; font-weight: 700; font-variant-numeric: tabular-nums;
    border: 1px solid rgba(52,211,153,.28); background: rgba(52,211,153,.08); color: var(--ok, #34d399);
    transition: color .3s, background-color .3s, border-color .3s; }
  .dt-temp svg { width: 13px; height: 13px; flex: none; }
  .dt-temp.warn { color: var(--warn, #fbbf24); border-color: rgba(251,191,36,.32); background: rgba(251,191,36,.09); }
  .dt-temp.crit { color: #f87171; border-color: rgba(248,113,113,.38); background: rgba(248,113,113,.10); }
  .dt-temp.na { color: var(--muted, #8b95a7); border-color: rgba(139,149,167,.22); background: rgba(139,149,167,.06); font-weight: 600; }
  .dt-temp.na.click { cursor: pointer; }
  .dt-temp.na.click:hover { color: var(--warn, #fbbf24); border-color: rgba(251,191,36,.32); }
`;
  const st = document.createElement('style');
  st.textContent = css;
  document.head.appendChild(st);

  const ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 14.76V3.5a2.5 2.5 0 0 0-5 0v11.26a4.5 4.5 0 1 0 5 0z"/></svg>';
  const CARDS = { cpu: '#gauge-cpu', gpu: '#gauge-gpu', disk: '#gauge-disk', mem: '#gauge-mem' };
  const last = {};

  const fmt = (v) => v.toLocaleString('pt-BR', { minimumFractionDigits: 0, maximumFractionDigits: 1 });

  function chip(key) {
    const card = document.querySelector(CARDS[key]);
    const info = card && card.querySelector('.gauge-info');
    if (!info) return null;
    let el = info.querySelector('.dt-temp');
    if (!el) {
      el = document.createElement('div');
      el.className = 'dt-temp';
      el.addEventListener('click', () => {
        if (el.classList.contains('click')) call('relaunch_as_admin');
      });
      info.appendChild(el);
    }
    return el;
  }

  function set(key, html, cls, title) {
    const sig = html + '|' + cls;
    if (last[key] === sig) return;
    last[key] = sig;
    const el = chip(key);
    if (!el) return;
    if (!html) { el.style.display = 'none'; return; }
    el.style.display = '';
    el.className = 'dt-temp ' + (cls || '');
    el.title = title || '';
    el.innerHTML = ICON + html;
  }

  function hottest(list) {
    let best = null;
    for (const s of list) if (s.value != null && (!best || s.value > best.value)) best = s;
    return best;
  }

  function show(key, s, label) {
    set(key, `${fmt(s.value)} °C`, s.level === 'crit' ? 'crit' : s.level === 'warn' ? 'warn' : '',
      `${label} · ${s.hw_name || ''} – ${s.name || ''}`.replace(/ – $/, ''));
  }

  function render(data, admin) {
    const temps = (data.sensors || []).filter((s) => s.kind === 'temp' && s.value != null);
    const by = (hw) => temps.filter((s) => s.hw === hw);

    const cpu = by('cpu');
    const pkg = cpu.find((s) => /package/i.test(s.id)) || cpu.find((s) => /coremax/i.test(s.id)) || hottest(cpu);
    if (pkg) show('cpu', pkg, 'Temperatura da CPU');
    else if (!admin) set('cpu', '—', 'na click', 'Temperatura da CPU: clique para abrir o SysPulse como administrador');
    else set('cpu', '—', 'na', 'Temperatura da CPU indisponível – veja a aba Temperaturas');

    const gpu = by('gpu').find((s) => /gpu\d+\.temp$/.test(s.id)) || hottest(by('gpu'));
    if (gpu) show('gpu', gpu, 'Temperatura da GPU');
    else set('gpu', '', '');

    const disk = hottest(by('disk'));
    if (disk) show('disk', disk, 'Disco mais quente');
    else if (!admin) set('disk', '—', 'na click', 'Temperatura dos discos: clique para abrir o SysPulse como administrador');
    else set('disk', '', '');

    const mem = hottest(by('memory'));
    if (mem) show('mem', mem, 'Temperatura da memória');
    else set('mem', '', '');
  }

  // ---- ponte com o backend (ou simulação no navegador) ----
  const hasApi = () => !!(window.pywebview && window.pywebview.api);
  async function call(name, ...args) {
    if (hasApi()) {
      const fn = window.pywebview.api[name];
      return typeof fn === 'function' ? fn(...args) : null;
    }
    if (name === 'sensors') {
      const j = () => (Math.random() - 0.5) * 2;
      return { sensors: [
        { id: 'cpu.package.temp', hw: 'cpu', hw_name: 'CPU', name: 'CPU Package', kind: 'temp', value: 49 + j(), level: 'ok' },
        { id: 'gpu0.temp', hw: 'gpu', hw_name: 'GPU', name: 'Temperatura', kind: 'temp', value: 55 + j(), level: 'ok' },
        { id: 'disk.a.temp', hw: 'disk', hw_name: 'Disco', name: 'Temperatura', kind: 'temp', value: 30, level: 'ok' },
      ] };
    }
    return null;
  }

  let busy = false, admin = null;
  async function tick() {
    const page = document.getElementById('page-dashboard');
    if (busy || document.visibilityState === 'hidden' || !page || !page.classList.contains('active')) return;
    busy = true;
    try {
      if (admin === null) {
        const ov = await call('overview');
        if (ov) admin = !!ov.is_admin; else if (!hasApi()) admin = true;
      }
      const data = await call('sensors');
      if (data) render(data, admin);
    } catch (e) { /* silencioso: o cartão continua com o último valor */ } finally { busy = false; }
  }

  let started = false;
  function start() {
    if (started) return;
    started = true;
    setTimeout(tick, 600);
    setInterval(tick, 2000);
    document.addEventListener('visibilitychange', tick);
  }
  if (hasApi()) start();
  else window.addEventListener('pywebviewready', start, { once: true });
  // sem backend (prévia no navegador): começa mesmo assim
  if (!hasApi()) setTimeout(() => { if (!hasApi()) start(); }, 1500);
})();

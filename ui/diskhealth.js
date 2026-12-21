/* ==========================================================================
   SysPulse – diskhealth.js
   Aba "Saúde dos discos": S.M.A.R.T. dos SSDs/HDs (backend disk_health).
   Injeta o item de navegação (após "Velocidade"/"Rede") e a seção #page-disks.
   ========================================================================== */
(function () {
  'use strict';

  const PAGE = 'disks';
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const isNum = (v) => typeof v === 'number' && isFinite(v);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const NF = {};
  const nf = (d) => NF[d] || (NF[d] = new Intl.NumberFormat('pt-BR', { minimumFractionDigits: d, maximumFractionDigits: d }));
  function fmtSize(b) {
    if (!isNum(b)) return '—';
    return b >= 1e12 ? nf(1).format(b / 1e12) + ' TB' : nf(0).format(b / 1e9) + ' GB';
  }
  function fmtHours(h) {
    if (!isNum(h)) return '—';
    const d = h / 24;
    return nf(0).format(h) + ' h' + (d >= 2 ? ` (${d >= 365 ? nf(1).format(d / 365) + ' anos' : nf(0).format(d) + ' dias'})` : '');
  }
  function fmtTB(gb) {
    if (!isNum(gb)) return '—';
    return gb >= 1000 ? nf(1).format(gb / 1000) + ' TB' : nf(0).format(gb) + ' GB';
  }

  /* ---- backend -------------------------------------------------------------- */
  let isMock = false;
  const ready = new Promise((res) => {
    if (window.pywebview && window.pywebview.api) return res();
    window.addEventListener('pywebviewready', () => res(), { once: true });
    setTimeout(() => { if (!(window.pywebview && window.pywebview.api)) { isMock = true; res(); } }, 1500);
  });
  const MOCK = { ok: true, admin: true, disks: [
    { id: '0', name: 'KINGSTON SA400S37480G', media: 'SSD', bus: 'SATA', size: 480e9, letters: ['C'], status: 'ok', reasons: ['Nenhum problema encontrado.'],
      life_pct: 92, health_pct: 92, temp_c: 33, hours: 14820, written_gb: 21400, read_gb: 25300, power_cycles: 1804, unsafe_shutdowns: 61, rotation: 'SSD (sem rotação)', features: ['S.M.A.R.T.', 'TRIM', 'GPT'], interface: 'SATA', serial: '50026B7XXXXXXXXX', has_smart: true, firmware: 'SBFK71F1',
      attrs: [{ id: 5, name: 'Setores realocados', value: 100, worst: 100, raw: 0, threshold: 0, state: 'ok' }, { id: 9, name: 'Horas ligado', value: 100, worst: 100, raw: 14820 },
        { id: 194, name: 'Temperatura', value: 33, worst: 50, raw: 33 }, { id: 231, name: 'Vida útil restante', value: 92, worst: 92, raw: 92, threshold: 0 }, { id: 241, name: 'Total gravado', value: 100, worst: 100, raw: 21400 }] },
    { id: '1', name: 'KINGSTON SA400S37960G', media: 'SSD', bus: 'SATA', size: 960e9, letters: ['D'], status: 'warn', reasons: ['Setores realocados: 4'],
      life_pct: 78, health_pct: 70, temp_c: 30, hours: 9100, written_gb: 48200, rotation: 'SSD (sem rotação)', features: ['TRIM'], interface: 'SATA', has_smart: true, attrs: [] }] };
  async function call(m, ...a) {
    await ready;
    if (isMock || !(window.pywebview && window.pywebview.api) || typeof window.pywebview.api[m] !== 'function') return MOCK;
    return window.pywebview.api[m](...a);
  }

  /* ---- estilos ---------------------------------------------------------------- */
  const CSS = `
  #page-disks .dk-pills { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 16px; }
  #page-disks .dk-pill { display: flex; align-items: center; gap: 10px; padding: 9px 14px 9px 12px; border-radius: 12px; cursor: pointer;
    background: var(--card); border: 1px solid rgba(255,255,255,.06); color: var(--text); font: inherit; text-align: left;
    transition: border-color .25s, background .25s, transform .2s; }
  #page-disks .dk-pill:hover { transform: translateY(-1px); border-color: rgba(255,255,255,.14); }
  #page-disks .dk-pill.on { border-color: var(--c); background: color-mix(in srgb, var(--c) 10%, var(--card)); }
  #page-disks .dk-pill i { width: 10px; height: 10px; border-radius: 50%; background: var(--c); box-shadow: 0 0 8px var(--c); flex: none; }
  #page-disks .dk-pill b { display: block; font-size: 13px; }
  #page-disks .dk-pill span { display: block; font-size: 11.5px; color: var(--muted); margin-top: 1px; }
  #page-disks .dk-title { font-size: 17px; font-weight: 800; color: var(--text); margin: 0 0 14px; letter-spacing: -.01em; }
  #page-disks .dk-title small { font-size: 13px; font-weight: 600; color: var(--muted); margin-left: 8px; }
  #page-disks .dk-main { display: grid; grid-template-columns: 220px 1fr; gap: 16px; }
  @media (max-width: 1100px) { #page-disks .dk-main { grid-template-columns: 1fr; } }
  #page-disks .dk-left { display: flex; flex-direction: column; gap: 12px; }
  #page-disks .dk-box { border-radius: 14px; padding: 14px 16px; text-align: center; border: 1px solid color-mix(in srgb, var(--c) 45%, transparent);
    background: linear-gradient(160deg, color-mix(in srgb, var(--c) 20%, transparent), color-mix(in srgb, var(--c) 6%, transparent)); }
  #page-disks .dk-box .l { font-size: 11px; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; color: var(--muted); }
  #page-disks .dk-box .s { font-size: 26px; font-weight: 800; color: var(--c); margin-top: 6px; line-height: 1.1; }
  #page-disks .dk-box .p { font-size: 15px; font-weight: 700; color: var(--text); margin-top: 2px; font-variant-numeric: tabular-nums; }
  #page-disks .dk-box .t { font-size: 30px; font-weight: 800; color: var(--c); margin-top: 6px; font-variant-numeric: tabular-nums; }
  #page-disks .dk-info { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 22px; padding: 6px 18px; }
  #page-disks .dk-row { display: flex; justify-content: space-between; gap: 12px; padding: 9px 0; border-bottom: 1px solid rgba(255,255,255,.05); font-size: 13px; min-width: 0; }
  #page-disks .dk-row span { color: var(--muted); flex: none; }
  #page-disks .dk-row b { color: var(--text); font-weight: 600; text-align: right; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-variant-numeric: tabular-nums; }
  #page-disks .dk-row b.reveal { cursor: pointer; color: var(--accent); }
  #page-disks .dk-reasons { margin: 14px 0 0; padding: 12px 16px; list-style: none; font-size: 12.5px; color: var(--muted); border-radius: 12px; background: rgba(255,255,255,.03); }
  #page-disks .dk-reasons li { padding: 3px 0 3px 16px; position: relative; }
  #page-disks .dk-reasons li::before { content: ""; position: absolute; left: 2px; top: 10px; width: 6px; height: 6px; border-radius: 50%; background: var(--c); }
  #page-disks .dk-tablecard { margin-top: 16px; padding: 4px 0 6px; overflow: hidden; }
  #page-disks .dk-tablehead { display: flex; justify-content: space-between; align-items: center; padding: 12px 18px 6px; }
  #page-disks .dk-tablehead b { font-size: 12px; letter-spacing: .08em; text-transform: uppercase; color: var(--muted); }
  #page-disks .dk-tablehead label { font-size: 12px; color: var(--muted); display: flex; gap: 6px; align-items: center; cursor: pointer; }
  #page-disks .dk-attrs { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  #page-disks .dk-attrs th { text-align: left; font-size: 10.5px; color: var(--muted-2); text-transform: uppercase; letter-spacing: .06em; padding: 8px 10px; font-weight: 700;
    position: sticky; top: 0; background: var(--card); }
  #page-disks .dk-attrs td { padding: 7px 10px; border-top: 1px solid rgba(255,255,255,.045); color: var(--text); font-variant-numeric: tabular-nums; }
  #page-disks .dk-attrs td:first-child { padding-left: 18px; width: 16px; }
  #page-disks .dk-attrs td.m { color: var(--muted); }
  #page-disks .dk-attrs td.mono { font-family: "Cascadia Mono", Consolas, monospace; font-size: 12px; }
  #page-disks .dk-attrs tr:hover td { background: rgba(255,255,255,.025); }
  #page-disks .dk-dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; background: #34d399; }
  #page-disks .dk-dot.warn { background: #fbbf24; } #page-disks .dk-dot.bad { background: #f87171; }
  #page-disks .dk-note { font-size: 12px; color: var(--muted-2); margin: 14px 2px 0; line-height: 1.5; }
  #page-disks .dk-empty { padding: 30px; text-align: center; color: var(--muted); }
  #page-disks .dk-detail { animation: dk-in .35s ease; }
  @keyframes dk-in { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
  `;

  const ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 15h.01M11 15h6"/><path d="M3 11h18"/></svg>';
  const COLORS = { ok: '#34d399', warn: '#fbbf24', critical: '#f87171' };
  const LABEL = { ok: 'Saudável', warn: 'Atenção', critical: 'Crítico' };

  function skeleton() {
    return `
      <header class="page-head">
        <div><h1>Saúde dos discos</h1><p class="sub">SSDs e HDs · dados S.M.A.R.T. lidos direto do disco</p></div>
        <div class="head-actions"><button class="btn" id="dk-refresh"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg><span>Atualizar</span></button></div>
      </header>
      <div class="ao-banner hidden" id="dk-admin"><div class="ao-banner-txt"><b>Abra como administrador para ver todos os detalhes</b><p>Sem administrador o Windows só informa o estado geral; vida útil, horas ligado, temperatura e setores exigem elevação.</p></div></div>
      <div class="dk-pills" id="dk-pills"></div>
      <div id="dk-list"><div class="dk-empty">Lendo os discos…</div></div>
      <p class="dk-note">Vida útil = quanto o fabricante estima que ainda resta antes do desgaste da memória do SSD. Setores realocados, pendentes ou irrecuperáveis acima de 0 indicam começo de defeito: mantenha um backup dos seus arquivos.</p>`;
  }

  function inject() {
    if (!$('#dk-css')) { const st = document.createElement('style'); st.id = 'dk-css'; st.textContent = CSS; document.head.appendChild(st); }
    const nav = $('#nav');
    if (nav && !$(`.nav-item[data-page="${PAGE}"]`, nav)) {
      const b = document.createElement('button');
      b.className = 'nav-item';
      b.dataset.page = PAGE;
      b.title = 'Saúde dos SSDs e HDs (S.M.A.R.T.)';
      b.innerHTML = `${ICON}<span class="label">Discos</span>`;
      const after = $('.nav-item[data-page="speed"]', nav) || $('.nav-item[data-page="network"]', nav);
      if (after) after.after(b); else nav.appendChild(b);
    }
    const main = $('#main');
    if (main && !$('#page-disks')) {
      const s = document.createElement('section');
      s.className = 'page';
      s.dataset.page = PAGE;
      s.id = 'page-disks';
      s.innerHTML = skeleton();
      main.appendChild(s);
    }
  }

  const isActive = () => { const s = $('#page-disks'); return !!(s && s.classList.contains('active')); };
  function activate() {
    $$('.page').forEach((p) => p.classList.toggle('active', p.dataset.page === PAGE));
    $$('.nav-item[data-page]').forEach((b) => b.classList.toggle('active', b.dataset.page === PAGE));
    try { localStorage.setItem('syspulse.xpage', ''); } catch (e) { /* */ }
    const main = $('#main'); if (main) main.scrollTop = 0;
    load(false);
  }

  const TEMP_C = (t, ssd) => !isNum(t) ? '#8a97ad' : t >= (ssd ? 70 : 55) ? '#f87171' : t >= (ssd ? 55 : 45) ? '#fbbf24' : '#34d399';
  let sel = null, showHex = true, disks = [], serialShown = false;

  function pills() {
    $('#dk-pills').innerHTML = disks.map((d) => {
      const c = COLORS[d.status] || COLORS.ok;
      const t = isNum(d.temp_c) ? d.temp_c + ' °C' : '— °C';
      const l = d.letters && d.letters.length ? d.letters.map((x) => x + ':').join(' ') : 'Disco ' + d.id;
      return `<button class="dk-pill${String(d.id) === String(sel) ? ' on' : ''}" style="--c:${c}" data-id="${esc(d.id)}"><i></i><div><b>${LABEL[d.status] || 'Saudável'} · ${t}</b><span>${esc(l)} ${esc(fmtSize(d.size))}</span></div></button>`;
    }).join('');
    $$('#dk-pills .dk-pill').forEach((b) => b.addEventListener('click', () => { sel = b.dataset.id; serialShown = false; pills(); detail(); }));
  }

  function row(k, v, cls) { return `<div class="dk-row"><span>${k}</span><b${cls ? ` class="${cls}"` : ''} title="${esc(v)}">${esc(v)}</b></div>`; }

  function detail() {
    const d = disks.find((x) => String(x.id) === String(sel)) || disks[0];
    if (!d) return;
    const c = COLORS[d.status] || COLORS.ok;
    const ssd = d.media === 'SSD';
    const hp = isNum(d.health_pct) ? d.health_pct : null;
    const serial = d.serial ? (serialShown ? d.serial : 'clique para mostrar') : '—';
    const attrs = (d.attrs || []).map((a) => `<tr><td><span class="dk-dot ${a.state || 'ok'}"></span></td><td class="m">${showHex ? a.id.toString(16).toUpperCase().padStart(2, '0') : a.id}</td><td>${esc(a.name)}</td><td>${a.value}</td><td class="m">${a.worst}</td><td class="m">${a.threshold == null ? '—' : a.threshold}</td><td class="mono">${showHex ? (a.hex || a.raw.toString(16).toUpperCase()) : nf(0).format(a.raw)}</td></tr>`).join('');
    $('#dk-list').innerHTML = `
      <div class="dk-detail">
        <h2 class="dk-title">${esc(d.name)}<small>${esc(fmtSize(d.size))}</small></h2>
        <div class="dk-main">
          <div class="dk-left">
            <div class="dk-box" style="--c:${c}"><div class="l">Estado de saúde</div><div class="s">${LABEL[d.status] || 'Saudável'}</div><div class="p">${hp == null ? '' : hp + ' %'}</div></div>
            <div class="dk-box" style="--c:${TEMP_C(d.temp_c, ssd)}"><div class="l">Temperatura</div><div class="t">${isNum(d.temp_c) ? d.temp_c + ' °C' : '—'}</div></div>
          </div>
          <section class="card dk-info">
            ${row('Firmware', d.firmware || '—')}
            ${row('Número de série', serial, d.serial ? 'reveal' : '')}
            ${row('Interface', d.interface || d.bus || '—')}
            ${row('Rotação', d.rotation || '—')}
            ${row('Unidades', d.letters && d.letters.length ? d.letters.map((x) => x + ':').join(' ') : '—')}
            ${row('Recursos', d.features && d.features.length ? d.features.join(', ') : '—')}
            ${row('Vida útil restante', isNum(d.life_pct) ? d.life_pct + ' %' : '—')}
            ${row('Ligado (vezes)', isNum(d.power_cycles) ? nf(0).format(d.power_cycles) + ' vezes' : '—')}
            ${row('Horas ligado', fmtHours(d.hours))}
            ${row('Desligamentos inesperados', isNum(d.unsafe_shutdowns) ? nf(0).format(d.unsafe_shutdowns) : '—')}
            ${row('Total lido', fmtTB(d.read_gb))}
            ${row('Total gravado', fmtTB(d.written_gb))}
          </section>
        </div>
        <ul class="dk-reasons" style="--c:${c}">${(d.reasons || []).map((r) => `<li>${esc(r)}</li>`).join('')}</ul>
        ${attrs ? `<section class="card dk-tablecard"><div class="dk-tablehead"><b>Atributos S.M.A.R.T. (${d.attrs.length})</b><label><input type="checkbox" id="dk-hex" ${showHex ? 'checked' : ''}> Valores em hexadecimal</label></div>
          <table class="dk-attrs"><thead><tr><th></th><th>ID</th><th>Atributo</th><th>Atual</th><th>Pior</th><th>Limite</th><th>Valor bruto</th></tr></thead><tbody>${attrs}</tbody></table></section>`
        : '<p class="dk-note">Os atributos S.M.A.R.T. aparecem quando o SysPulse está aberto como administrador.</p>'}
      </div>`;
    const rv = $('#dk-list .dk-row b.reveal');
    if (rv) rv.addEventListener('click', () => { serialShown = !serialShown; detail(); });
    const hx = $('#dk-hex');
    if (hx) hx.addEventListener('change', () => { showHex = hx.checked; detail(); });
  }

  let busy = false, lastKey = '';
  async function load(refresh) {
    if (busy) return;
    busy = true;
    const btn = $('#dk-refresh'); if (btn) btn.disabled = true;
    let r;
    try { r = await call('disk_health', !!refresh); } catch (e) { r = { ok: false, msg: e.message || String(e), disks: [] }; }
    busy = false; if (btn) btn.disabled = false;
    const list = $('#dk-list');
    $('#dk-admin').classList.toggle('hidden', !(r && r.admin === false));
    if (!r || !r.ok) { list.innerHTML = `<div class="dk-empty">${esc((r && r.msg) || 'Não foi possível ler os discos.')}</div>`; return; }
    if (!r.disks.length) { list.innerHTML = '<div class="dk-empty">Nenhum disco encontrado.</div>'; return; }
    const key = JSON.stringify(r.disks);
    if (key === lastKey && list.children.length) return;
    lastKey = key;
    disks = r.disks;
    if (!disks.some((d) => String(d.id) === String(sel))) {
      const sys = disks.find((d) => (d.letters || []).includes('C'));
      sel = (sys || disks[0]).id;
    }
    pills();
    detail();
  }

  function boot() {
    inject();
    const btn = $(`.nav-item[data-page="${PAGE}"]`);
    if (btn) btn.addEventListener('click', activate);
    $('#dk-refresh').addEventListener('click', () => load(true));
    new MutationObserver(() => { if (isActive()) load(false); })
      .observe($('#page-disks'), { attributes: true, attributeFilter: ['class'] });
    window.SysPulseDisks = { open: activate };
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();

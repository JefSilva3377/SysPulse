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
      life_pct: 92, temp_c: 33, hours: 14820, written_gb: 21400, has_smart: true, firmware: 'SBFK71F1',
      attrs: [{ id: 5, name: 'Setores realocados', value: 100, worst: 100, raw: 0, threshold: 0 }, { id: 9, name: 'Horas ligado', value: 100, worst: 100, raw: 14820 },
        { id: 194, name: 'Temperatura', value: 33, worst: 50, raw: 33 }, { id: 231, name: 'Vida útil restante', value: 92, worst: 92, raw: 92, threshold: 0 }, { id: 241, name: 'Total gravado', value: 100, worst: 100, raw: 21400 }] },
    { id: '1', name: 'KINGSTON SA400S37960G', media: 'SSD', bus: 'SATA', size: 960e9, letters: ['D'], status: 'warn', reasons: ['Setores realocados: 4'],
      life_pct: 78, temp_c: 30, hours: 9100, written_gb: 48200, has_smart: true, attrs: [] }] };
  async function call(m, ...a) {
    await ready;
    if (isMock || !(window.pywebview && window.pywebview.api) || typeof window.pywebview.api[m] !== 'function') return MOCK;
    return window.pywebview.api[m](...a);
  }

  /* ---- estilos ---------------------------------------------------------------- */
  const CSS = `
  #page-disks .dk-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(460px, 1fr)); gap: 16px; }
  #page-disks .dk-card { padding: 18px 20px; position: relative; overflow: hidden; }
  #page-disks .dk-card::before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 4px; background: var(--c); }
  #page-disks .dk-top { display: flex; gap: 18px; align-items: center; }
  #page-disks .dk-ring { width: 104px; height: 104px; flex: none; position: relative; }
  #page-disks .dk-ring svg { width: 100%; height: 100%; transform: rotate(-90deg); }
  #page-disks .dk-ring .t { fill: none; stroke: rgba(255,255,255,.07); stroke-width: 9; }
  #page-disks .dk-ring .v { fill: none; stroke: var(--c); stroke-width: 9; stroke-linecap: round; transition: stroke-dasharray 1.2s cubic-bezier(.4,0,.2,1); filter: drop-shadow(0 0 6px var(--c)); }
  #page-disks .dk-ring .n { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; }
  #page-disks .dk-ring .n b { font-size: 24px; font-weight: 800; color: var(--text); }
  #page-disks .dk-ring .n span { font-size: 10px; letter-spacing: .08em; text-transform: uppercase; color: var(--muted-2); }
  #page-disks .dk-name { font-size: 15px; font-weight: 700; color: var(--text); }
  #page-disks .dk-sub { font-size: 12px; color: var(--muted); margin-top: 3px; }
  #page-disks .dk-badge { display: inline-flex; align-items: center; gap: 6px; margin-top: 8px; font-size: 12px; font-weight: 700; padding: 4px 10px; border-radius: 999px; background: color-mix(in srgb, var(--c) 16%, transparent); color: var(--c); }
  #page-disks .dk-badge i { width: 7px; height: 7px; border-radius: 50%; background: var(--c); }
  #page-disks .dk-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-top: 16px; }
  #page-disks .dk-k { padding: 10px 12px; border-radius: 10px; background: rgba(255,255,255,.03); border: 1px solid rgba(255,255,255,.05); min-width: 0; }
  #page-disks .dk-k span { display: block; font-size: 10.5px; letter-spacing: .06em; text-transform: uppercase; color: var(--muted-2); font-weight: 700; }
  #page-disks .dk-k b { display: block; margin-top: 4px; font-size: 14px; color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-variant-numeric: tabular-nums; }
  #page-disks .dk-reasons { margin: 14px 0 0; padding: 0; list-style: none; font-size: 12.5px; color: var(--muted); }
  #page-disks .dk-reasons li { padding: 3px 0 3px 16px; position: relative; }
  #page-disks .dk-reasons li::before { content: ""; position: absolute; left: 2px; top: 10px; width: 6px; height: 6px; border-radius: 50%; background: var(--c); }
  #page-disks details { margin-top: 12px; }
  #page-disks summary { cursor: pointer; font-size: 12px; color: var(--accent); user-select: none; }
  #page-disks .dk-attrs { width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 12px; }
  #page-disks .dk-attrs th { text-align: left; font-size: 10.5px; color: var(--muted-2); text-transform: uppercase; letter-spacing: .06em; padding: 5px 6px; }
  #page-disks .dk-attrs td { padding: 5px 6px; border-top: 1px solid rgba(255,255,255,.05); color: var(--text); font-variant-numeric: tabular-nums; }
  #page-disks .dk-attrs td.m { color: var(--muted); }
  #page-disks .dk-attrs tr.bad td { color: #fca5a5; }
  #page-disks .dk-note { font-size: 12px; color: var(--muted-2); margin: 14px 2px 0; line-height: 1.5; }
  #page-disks .dk-empty { padding: 30px; text-align: center; color: var(--muted); }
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
      <div class="dk-list" id="dk-list"><div class="dk-empty">Lendo os discos…</div></div>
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

  function card(d) {
    const c = COLORS[d.status] || COLORS.ok;
    const life = isNum(d.life_pct) ? d.life_pct : null;
    const C = 2 * Math.PI * 44;
    const dash = life == null ? 0 : (life / 100) * C;
    const sub = [d.media, d.bus, fmtSize(d.size), d.letters && d.letters.length ? 'Unidade ' + d.letters.map((l) => l + ':').join(' ') : ''].filter(Boolean).join(' · ');
    const attrs = (d.attrs || []).map((a) => {
      const bad = ([5, 187, 196, 197, 198].includes(a.id) && a.raw > 0) || (a.threshold && a.value <= a.threshold);
      return `<tr class="${bad ? 'bad' : ''}"><td class="m">${a.id}</td><td>${esc(a.name)}</td><td>${a.value}</td><td class="m">${a.worst}</td><td class="m">${a.threshold == null ? '—' : a.threshold}</td><td>${nf(0).format(a.raw)}</td></tr>`;
    }).join('');
    return `
      <section class="card dk-card" style="--c:${c}">
        <div class="dk-top">
          <div class="dk-ring"><svg viewBox="0 0 104 104"><circle class="t" cx="52" cy="52" r="44"/><circle class="v" cx="52" cy="52" r="44" style="stroke-dasharray:0 ${C.toFixed(1)}" data-dash="${dash.toFixed(1)} ${C.toFixed(1)}"/></svg>
            <div class="n"><b>${life == null ? '—' : life + '%'}</b><span>vida útil</span></div></div>
          <div style="min-width:0">
            <div class="dk-name">${esc(d.name)}</div>
            <div class="dk-sub">${esc(sub)}</div>
            <div class="dk-badge"><i></i>${LABEL[d.status] || 'Saudável'}</div>
          </div>
        </div>
        <div class="dk-grid">
          <div class="dk-k"><span>Temperatura</span><b>${isNum(d.temp_c) ? d.temp_c + ' °C' : '—'}</b></div>
          <div class="dk-k"><span>Horas ligado</span><b title="${fmtHours(d.hours)}">${fmtHours(d.hours)}</b></div>
          <div class="dk-k"><span>Total gravado</span><b>${fmtTB(d.written_gb)}</b></div>
          <div class="dk-k"><span>Firmware</span><b>${esc(d.firmware || '—')}</b></div>
        </div>
        <ul class="dk-reasons">${(d.reasons || []).map((r) => `<li>${esc(r)}</li>`).join('')}</ul>
        ${attrs ? `<details><summary>Ver atributos S.M.A.R.T. (${d.attrs.length})</summary><table class="dk-attrs"><thead><tr><th>ID</th><th>Atributo</th><th>Atual</th><th>Pior</th><th>Limite</th><th>Bruto</th></tr></thead><tbody>${attrs}</tbody></table></details>` : ''}
      </section>`;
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
    list.innerHTML = r.disks.map(card).join('');
    /* anel enche suavemente */
    requestAnimationFrame(() => requestAnimationFrame(() => $$('.dk-ring .v', list).forEach((c) => { c.style.strokeDasharray = c.dataset.dash; })));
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

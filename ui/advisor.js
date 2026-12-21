/* ==========================================================================
   SysPulse – advisor.js
   Aba "Análise": diagnóstico completo do PC feito em segundo plano ao abrir
   o app (advisor.py) com sugestões priorizadas.
   Carregado com defer logo depois de extras.js (antes de app.js). Injeta o
   item de navegação (após "Visão geral") e a seção #page-analysis, observa a
   classe .active da seção e usa window.pywebview.api (advisor_status /
   advisor_rerun) ou um mock quando aberto no navegador. Sem bibliotecas.
   ========================================================================== */
(function () {
  'use strict';

  /* =========================================================================
   * 1. Utilidades
   * ======================================================================= */
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const isNum = (v) => typeof v === 'number' && isFinite(v);
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const nowS = () => Date.now() / 1000;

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
  function fmtBytes(b) {
    if (!isNum(b)) return '—';
    const u = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    let v = b;
    while (Math.abs(v) >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return `${fmtN(v, i < 3 ? 0 : 1)} ${u[i]}`;
  }
  function fmtWhen(ts) {
    if (!isNum(ts)) return '—';
    const d = new Date(ts * 1000);
    const hm = d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
    const today = new Date();
    if (d.toDateString() === today.toDateString()) return `hoje às ${hm}`;
    return `${d.toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' })} às ${hm}`;
  }
  function plural(n, one, many) { return n === 1 ? one : many; }
  function lsGet(k, def) { try { const v = localStorage.getItem(k); return v == null ? def : v; } catch (e) { return def; } }
  function lsSet(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* ignore */ } }

  function svgI(paths, cls) {
    return `<svg${cls ? ` class="${cls}"` : ''} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
  }
  const useI = (name, cls) => svgI(`<use href="#${name}"/>`, cls);

  const P = {
    analysis: '<rect x="4.5" y="4" width="15" height="17" rx="2.4"/><path d="M9 4.6V3h6v1.6"/><path d="M7.5 13h2.2l1.6-3.2 2.2 6.2 1.6-3H16.5"/>',
    bolt: '<path d="M13 2.5L4.5 13.5h6.5l-1 8 8.5-11h-6.5z"/>',
    ram: '<rect x="2" y="7" width="20" height="10" rx="2"/><path d="M6 11h2v2H6zM11 11h2v2h-2zM16 11h2v2h-2zM6 17v2M10 17v2M14 17v2M18 17v2"/>',
    disk: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><circle cx="12" cy="11" r="4"/><circle cx="12" cy="11" r=".6"/><path d="M7 17.2h.01M17 17.2h-3"/>',
    broom: '<path d="M20 3.5l-7.2 7.2"/><path d="M10.2 8.6l5.2 5.2"/><path d="M3.5 20.5c.4-4.6 2.6-8.3 6.7-11.9l5.2 5.2c-3.6 4.1-7.3 6.3-11.9 6.7z"/><path d="M7.5 16.5l2-2"/>',
    rocket: '<path d="M5.2 14.8C3.6 16.4 3 20.9 3 20.9s4.5-.6 6.1-2.2"/><path d="M9.2 14.8l-1.9-1.9c1.6-4.8 5.5-9.4 13.4-9.4 0 7.9-4.6 11.8-9.4 13.4z"/><circle cx="15.1" cy="8.9" r="1.7"/>',
    thermo: '<path d="M14 14.8V4a2 2 0 0 0-4 0v10.8a4 4 0 1 0 4 0z"/><path d="M12 10v6"/>',
    shield: '<path d="M12 3l7.5 3v5.6c0 4.6-3.2 8.4-7.5 9.4-4.3-1-7.5-4.8-7.5-9.4V6z"/><path d="M9 12.2l2.1 2.1 4-4.3"/>',
    windows: '<rect x="3" y="4" width="18" height="12.5" rx="2"/><path d="M8.5 20.5h7M12 16.5v4"/>',
    chevron: '<path d="M6 9l6 6 6-6"/>',
    arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
    spark: '<path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M5.6 18.4l2.1-2.1M16.3 7.7l2.1-2.1"/>',
    party: '<path d="M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z"/><path d="M8 12.5l2.8 2.8L16.5 9.5"/>',
  };

  const SEV = {
    critical: { label: 'Crítico', group: 'Críticos', icon: 'i-x', cls: 'danger', hint: 'resolva primeiro' },
    warning: { label: 'Atenção', group: 'Avisos', icon: 'i-warn', cls: 'warn', hint: 'recomendado' },
    info: { label: 'Sugestão', group: 'Sugestões', icon: 'i-info', cls: 'info', hint: 'opcional' },
    ok: { label: 'OK', group: 'Tudo certo', icon: 'i-check', cls: 'ok', hint: '' },
  };
  const SEV_ORDER = ['critical', 'warning', 'info', 'ok'];
  const CAT = {
    desempenho: { name: 'Desempenho', icon: P.bolt },
    memoria: { name: 'Memória', icon: P.ram },
    armazenamento: { name: 'Armazenamento', icon: P.disk },
    limpeza: { name: 'Limpeza', icon: P.broom },
    inicializacao: { name: 'Inicialização', icon: P.rocket },
    temperatura: { name: 'Temperatura', icon: P.thermo },
    seguranca: { name: 'Segurança', icon: P.shield },
    sistema: { name: 'Sistema', icon: P.windows },
  };
  const PAGE_LABEL = {
    dashboard: 'Visão geral', processes: 'Processos', performance: 'Desempenho', network: 'Rede',
    services: 'Serviços', startup: 'Inicialização', cleanup: 'Limpeza', optimize: 'Otimizar', system: 'Sistema',
    temps: 'Temperaturas', bench: 'Benchmark', advanced: 'Avançado',
  };
  const GRADE_CLS = { 'Ótimo': 'ok', 'Bom': 'info', 'Atenção': 'warn', 'Crítico': 'danger' };

  const PAGE = 'analysis';
  const LS_PAGE = 'syspulse.advpage';
  const LS_OK_OPEN = 'syspulse.adv.okopen';

  /* =========================================================================
   * 2. Toasts e modal (#toasts / #modal compartilhados com app.js)
   * ======================================================================= */
  const TOAST_ICON = { ok: 'i-check', danger: 'i-x', info: 'i-info', warn: 'i-warn' };
  /* btn: {label, onClick} opcional */
  function toast(type, title, text, ms, btn) {
    const host = $('#toasts');
    if (!host) return null;
    type = TOAST_ICON[type] ? type : 'info';
    while (host.children.length >= 5) host.firstElementChild.remove();
    const el = document.createElement('div');
    el.className = `toast ${type}${btn ? ' adv-toast' : ''}`;
    el.setAttribute('role', type === 'danger' ? 'alert' : 'status');
    el.innerHTML = `${useI(TOAST_ICON[type])}<div class="msg"><b>${esc(title)}</b>${esc(text || '')}` +
      `${btn ? `<div class="adv-toast-actions"><button class="btn xs primary adv-toast-btn">${esc(btn.label)}${svgI(P.arrow)}</button></div>` : ''}</div>` +
      `${btn ? `<button class="close" title="Fechar" aria-label="Fechar">${useI('i-x')}</button>` : ''}`;
    host.appendChild(el);
    let timer = null;
    const close = () => {
      if (!el.isConnected || el.classList.contains('out')) return;
      clearTimeout(timer);
      el.classList.add('out');
      setTimeout(() => el.remove(), 260);
    };
    const arm = () => { clearTimeout(timer); timer = setTimeout(close, ms || 3800); };
    if (btn) {
      $('.adv-toast-btn', el).addEventListener('click', () => { close(); btn.onClick(); });
      $('.close', el).addEventListener('click', close);
      el.addEventListener('mouseenter', () => clearTimeout(timer));
      el.addEventListener('mouseleave', arm);
    }
    arm();
    return el;
  }

  let modalCleanup = null;
  function ensureModal() {
    let ov = $('#modal');
    if (ov && $('#modal-title') && $('#modal-body') && $('#modal-actions')) {
      return { ov, title: $('#modal-title'), body: $('#modal-body'), actions: $('#modal-actions') };
    }
    ov = $('#adv-modal');
    if (!ov) {
      ov = document.createElement('div');
      ov.id = 'adv-modal';
      ov.className = 'modal-overlay hidden';
      ov.setAttribute('role', 'dialog');
      ov.setAttribute('aria-modal', 'true');
      ov.innerHTML = '<div class="modal"><h3 id="adv-modal-title"></h3><div id="adv-modal-body" class="modal-body"></div><div id="adv-modal-actions" class="modal-actions"></div></div>';
      document.body.appendChild(ov);
      ov.addEventListener('mousedown', (e) => { if (e.target === ov) closeModal(); });
    }
    return { ov, title: $('#adv-modal-title'), body: $('#adv-modal-body'), actions: $('#adv-modal-actions') };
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
  function confirmModal(title, html, okLabel, danger) {
    return new Promise((resolve) => {
      const m = ensureModal();
      if (modalCleanup) { const f = modalCleanup; modalCleanup = null; f(); }
      let done = false;
      const fin = (v) => { if (!done) { done = true; resolve(v); } };
      m.title.innerHTML = `${useI('i-warn')}${esc(title)}`;
      m.body.innerHTML = html;
      m.actions.innerHTML = '';
      const mk = (label, cls, val) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = `btn ${cls}`;
        b.textContent = label;
        b.addEventListener('click', () => { fin(val); closeModal(); });
        m.actions.appendChild(b);
        return b;
      };
      const cancel = mk('Cancelar', 'ghost', false);
      const ok = mk(okLabel || 'Confirmar', danger ? 'danger' : 'primary', true);
      /* captura: evita que o handler de teclado do app.js feche sem resolver */
      const onKey = (e) => {
        if (m.ov.classList.contains('hidden')) return;
        /* Enter não é interceptado: só aciona o botão que está com o foco (regra do app.js) */
        if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); cancel.click(); }
      };
      window.addEventListener('keydown', onKey, true);
      modalCleanup = () => { window.removeEventListener('keydown', onKey, true); fin(false); };
      setModalDanger(m, danger);
      m.ov.classList.remove('hidden');
      m.ov.removeAttribute('hidden');
      /* perigo: foco inicial em Cancelar, Enter nunca confirma sem o usuário ir até o botão */
      setTimeout(() => (danger ? cancel : ok).focus(), 40);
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
      const wasMock = isMock;
      backend = window.pywebview.api;
      isMock = false;
      readyResolve();
      if (wasMock) {  /* a API real chegou depois do fallback: descarta o estado simulado */
        $$('.adv-demo').forEach((el) => el.classList.add('hidden'));
        A.st = null; A.lastFinished = undefined; A.kicked = false; A.listKey = null;
        setTimeout(poll, 0);
      }
      return true;
    }
    return false;
  }
  function initBackend() {
    window.addEventListener('pywebviewready', tryReal);
    if (tryReal()) return;
    setTimeout(() => {
      if (backend) return;
      if (!tryReal()) {
        backend = createMock();
        isMock = true;
        readyResolve();
        $$('.adv-demo').forEach((el) => el.classList.remove('hidden'));
      }
    }, 1500);
  }
  async function call(method, ...args) {
    await ready;
    const b = (!isMock && window.pywebview && window.pywebview.api) ? window.pywebview.api : backend;
    const fn = b && b[method];
    if (typeof fn !== 'function') throw new Error(`Método ${method} indisponível nesta versão do SysPulse`);
    return fn.apply(b, args);
  }

  /* =========================================================================
   * 4. MOCK (navegador sem pywebview)
   * ======================================================================= */
  function createMock() {
    const GB = 1024 ** 3;
    const PHASES = ['Medindo CPU e memória…', 'Verificando espaço em disco…', 'Calculando o que pode ser limpo…',
      'Analisando a inicialização…', 'Lendo temperaturas e saúde dos discos…', 'Conferindo assinaturas dos processos…',
      'Verificando energia e antivírus…', 'Verificando o Windows…'];
    const clean = !/[?&]advok=1/.test(location.search);
    const items = [
      { id: 'disk-C', category: 'armazenamento', severity: 'critical', title: 'Disco C: quase cheio',
        detail: 'C: 18,4 GB livres de 237,9 GB (7,7% livre) · SSD. Com o disco do sistema cheio, o Windows fica lento e as atualizações falham. A Limpeza pode liberar cerca de 64,4 GB.',
        action: { label: 'Abrir Limpeza', page: 'cleanup' } },
      { id: 'cleanup', category: 'limpeza', severity: 'warning', title: '64,4 GB podem ser liberados',
        detail: 'Arquivos temporários e caches somam 64,4 GB. Maiores: Cache de shaders DirectX / NVIDIA (59,3 GB), Cache de navegadores (2,5 GB) e Temporários do usuário (%TEMP%) (2,2 GB). O cache de shaders é recriado pelos jogos e volta a crescer; depois de limpá-lo, as primeiras partidas podem ter pequenos travamentos enquanto ele é refeito.',
        action: { label: 'Limpar agora', page: 'cleanup', call: 'cleanup_run', args: [['user_temp', 'dx_cache', 'browsers']],
          confirm: 'Serão apagados cerca de 64,1 GB de: Temporários do usuário (%TEMP%), Cache de shaders DirectX / NVIDIA e Cache de navegadores. Arquivos em uso são pulados. Lixeira, itens recentes e despejos de memória não são tocados.' } },
      { id: 'av', category: 'seguranca', severity: 'warning', title: 'Microsoft Defender desativado',
        detail: 'O serviço do Microsoft Defender (WinDefend) está parado (inicialização: desativado) e nenhum outro antivírus ativo foi encontrado. Se foi intencional, use um antivírus alternativo ou ao menos verifique os arquivos baixados.',
        action: { label: 'Ver serviços', page: 'services' } },
      { id: 'winver', category: 'seguranca', severity: 'warning', title: 'Windows 10 sem suporte',
        detail: 'Windows 10 Pro 22H2 (build 19045.6466). O suporte do Windows 10 terminou em 14/10/2025 e o programa de atualizações estendidas (ESU) para uso doméstico acabou em 13/10/2026. Sem correções de segurança, o PC fica mais exposto; considere migrar para o Windows 11 se o hardware for compatível.',
        action: { label: 'Ver sistema', page: 'system' } },
      { id: 'startup', category: 'inicializacao', severity: 'info', title: '7 programas iniciam com o Windows',
        detail: '7 de 9 itens estão habilitados (6 de terceiros). Os que mais costumam pesar: Steam, Discord e Google Chrome. Desative o que não precisa abrir sozinho: o boot tende a ficar mais rápido e sobra mais memória livre.',
        action: { label: 'Gerenciar inicialização', page: 'startup' } },
      { id: 'boot', category: 'inicializacao', severity: 'info', title: '3 ajustes de boot seguros não aplicados',
        detail: 'Ajustes de baixo risco do gerenciador de boot (bcdedit): Desativar dynamic tick, Timeout do menu de boot = 0 e Desativar animação da tela de boot. Exigem reinicialização. Ajustes de risco médio ou alto não são recomendados pela análise.',
        action: { label: 'Aplicar ajustes seguros', page: 'optimize', call: 'boot_tweaks_apply_safe', args: [],
          confirm: 'Aplica os 3 ajustes de baixo risco que faltam via bcdedit (reversíveis na aba Otimizar). Reinicie o PC para terem efeito.' } },
      { id: 'cpu-temp', category: 'temperatura', severity: 'info', title: 'Temperatura da CPU indisponível',
        detail: 'O Windows não informa a temperatura do processador sem um driver de sensores (LibreHardwareMonitor, como administrador). Veja na aba Temperaturas como ativar e acompanhe a CPU em jogos e cargas pesadas.',
        action: { label: 'Ver temperaturas', page: 'temps' } },
      { id: 'sig-unsigned', category: 'seguranca', severity: 'info', title: '2 programas sem assinatura digital em execução',
        detail: 'Sem assinatura: FaceLift_x64.exe e VampireSurvivors.exe. É comum em ferramentas pequenas, mods e jogos independentes, mas confira se reconhece todos.',
        action: { label: 'Ver processos', page: 'processes' } },
      { id: 'cpu-load', category: 'desempenho', severity: 'ok', title: 'Uso da CPU normal',
        detail: '20% de uso no momento da análise. Maiores consumidores: VampireSurvivors.exe (7%), chrome.exe (4%) e python.exe (2%).', action: null },
      { id: 'ram', category: 'memoria', severity: 'ok', title: 'Memória RAM com folga',
        detail: '10,8 GB de 29,9 GB em uso (36%), 19,1 GB disponíveis. Maiores consumidores: chrome.exe (2,3 GB, 18 processos) e VampireSurvivors.exe (1,2 GB).', action: null },
      { id: 'commit', category: 'memoria', severity: 'ok', title: 'Memória virtual com folga',
        detail: 'Carga confirmada de 13,5 GB de um limite de 31,8 GB (42%). Arquivo de paginação: 247 MB de 1,9 GB em uso.', action: null },
      { id: 'disk-ok', category: 'armazenamento', severity: 'ok', title: 'Espaço em disco adequado', detail: 'D: 571,9 GB livres (64%).', action: null },
      { id: 'temps-ok', category: 'temperatura', severity: 'ok', title: 'Temperaturas normais', detail: 'GPU 57 °C e Disco Samsung SSD 980 41 °C.', action: null },
      { id: 'power', category: 'desempenho', severity: 'ok', title: 'Plano de energia: Alto desempenho', detail: 'A CPU fica pronta para responder rápido, sem economia agressiva.', action: null },
      { id: 'uptime', category: 'sistema', severity: 'ok', title: 'Reiniciado recentemente', detail: 'Ligado há 22 h e 35 min.', action: null },
      { id: 'reboot-pending', category: 'sistema', severity: 'ok', title: 'Nenhuma reinicialização pendente', detail: 'Não há atualizações esperando reinício.', action: null },
    ].filter((it) => clean || it.severity === 'ok');
    const counts = { critical: 0, warning: 0, info: 0, ok: 0 };
    items.forEach((it) => { counts[it.severity]++; });
    const PEN = { critical: 45, warning: 20, info: 5, ok: 0 };
    const cats = Object.keys(CAT).map((id) => {
      const ci = items.filter((it) => it.category === id);
      const cc = { critical: 0, warning: 0, info: 0, ok: 0 };
      ci.forEach((it) => { cc[it.severity]++; });
      let score = ci.length ? Math.max(0, 100 - ci.reduce((s, it) => s + PEN[it.severity], 0)) : null;
      if (cc.critical) score = Math.min(score, 40);
      return { id, name: CAT[id].name, score, counts: cc, worst: SEV_ORDER.find((s) => cc[s]) || null };
    });
    let score = 100 - counts.critical * 20 - counts.warning * 8 - Math.min(9, counts.info * 1.5);
    if (counts.critical) score = Math.min(score, 64);
    score = Math.round(clamp(score, 0, 100));
    const grade = score >= 85 ? 'Ótimo' : score >= 70 ? 'Bom' : score >= 50 ? 'Atenção' : 'Crítico';
    const summary = counts.critical + counts.warning
      ? `Encontramos ${[counts.critical ? `${counts.critical} ${plural(counts.critical, 'ponto crítico', 'pontos críticos')}` : '', counts.warning ? `${counts.warning} ${plural(counts.warning, 'aviso', 'avisos')}` : ''].filter(Boolean).join(' e ')}; comece por “${items[0].title}”.`
      : 'Tudo certo: nenhum problema encontrado no seu PC.';
    const report = { score, grade, summary, categories: cats, items, counts, checks: 18, errors: {} };

    const S = { running: true, progress: 0, phase: 'Preparando a análise…', started: nowS(), finished: null,
      duration_s: null, score: null, grade: null, summary: '', categories: [], items: [],
      counts: { critical: 0, warning: 0, info: 0, ok: 0 }, checks: 0, error: null, runs: 0 };
    let t0 = nowS() + 1.2; /* "delay" inicial do backend */
    const DUR = 3.4;
    function tick() {
      if (!S.running) return;
      const el = nowS() - t0;
      if (el < 0) { S.progress = 0; S.phase = 'Preparando a análise…'; return; }
      if (el >= DUR) {
        Object.assign(S, JSON.parse(JSON.stringify(report)), { running: false, progress: 100, phase: 'Concluída',
          started: t0, finished: nowS(), duration_s: DUR, runs: S.runs + 1 });
        return;
      }
      const f = el / DUR;
      S.progress = Math.round(f * 99);
      S.phase = PHASES[Math.min(PHASES.length - 1, Math.floor(f * PHASES.length))];
    }
    const later = (v, ms) => new Promise((r) => setTimeout(() => r(v), ms || 250));
    return {
      advisor_status() { tick(); return later(JSON.parse(JSON.stringify(S)), 30); },
      advisor_rerun() {
        tick();
        if (S.running) return later({ ok: false, msg: 'Uma análise já está em andamento.' });
        S.running = true; S.progress = 0; S.phase = 'Iniciando…'; t0 = nowS(); S.started = t0;
        return later({ ok: true, msg: 'Análise iniciada.' });
      },
      cleanup_run(ids) { return later({ results: (ids || []).map((id) => ({ id, label: id, freed: 1, deleted: 1, errors: 0 })), total: 64.1 * GB }, 900); },
      free_memory() { return later({ ok: true, freed: 1.3 * GB }, 700); },
      boot_tweaks_apply_safe() { return later({ ok: true, msg: '(demonstração) 3 ajustes aplicados. Reinicie para ter efeito.' }, 600); },
      run_tool(name) { return later({ ok: true, msg: `(demonstração) Abrindo ${name}` }); },
      relaunch_as_admin() { return later({ ok: false, msg: '(demonstração) Elevação indisponível no navegador.' }); },
    };
  }

  /* =========================================================================
   * 5. Injeção (nav + seção)
   * ======================================================================= */
  const NAV_SVG = (paths) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`;

  function inject() {
    const nav = $('#nav');
    if (nav && !$(`.nav-item[data-page="${PAGE}"]`, nav)) {
      const b = document.createElement('button');
      b.className = 'nav-item adv-nav';
      b.dataset.page = PAGE;
      b.title = 'Análise completa do PC com sugestões';
      b.innerHTML = `${NAV_SVG(P.analysis)}<span class="label">Análise</span><span class="adv-badge hidden" aria-live="polite"></span>`;
      const dash = $('.nav-item[data-page="dashboard"]', nav);
      if (dash) dash.after(b); else nav.prepend(b);
    }
    const main = $('#main');
    if (main && !$('#page-analysis')) {
      const s = document.createElement('section');
      s.className = 'page';
      s.dataset.page = PAGE;
      s.id = 'page-analysis';
      s.innerHTML = skeleton();
      main.appendChild(s);
    }
  }

  function skeleton() {
    return `
      <header class="page-head">
        <div><h1>Análise do sistema</h1><p class="sub">Diagnóstico completo do PC com sugestões priorizadas · feito automaticamente ao abrir o SysPulse</p></div>
        <div class="head-actions">
          <span class="chip violet adv-demo hidden" title="Modo demonstração: dados simulados">Demonstração</span>
          <button class="btn primary" id="adv-rerun">${useI('i-refresh')}<span>Analisar novamente</span></button>
        </div>
      </header>
      <div class="card hero-card adv-hero" id="adv-hero">
        <div class="adv-ring" id="adv-ring">
          <svg viewBox="0 0 160 160" aria-hidden="true">
            <circle class="adv-ring-trk" cx="80" cy="80" r="66"/>
            <circle class="adv-ring-val" cx="80" cy="80" r="66" pathLength="100" style="stroke-dasharray:0 100"/>
          </svg>
          <div class="adv-ring-center"><span class="adv-score" id="adv-score">—</span><span class="adv-score-lbl" id="adv-score-lbl">saúde</span></div>
        </div>
        <div class="adv-hero-body">
          <div class="adv-hero-top">
            <span class="adv-eyebrow">Saúde do sistema</span>
            <span class="chip adv-grade" id="adv-grade">Analisando…</span>
          </div>
          <p class="adv-summary" id="adv-summary">Preparando a análise…</p>
          <div class="adv-counts" id="adv-counts"></div>
          <div class="adv-run hidden" id="adv-run">
            <div class="adv-run-row"><span class="adv-phase" id="adv-phase">—</span><b class="adv-pct" id="adv-pct">0%</b></div>
            <div class="bar adv-run-bar"><i id="adv-bar"></i></div>
          </div>
          <div class="adv-meta" id="adv-meta"></div>
        </div>
      </div>
      <div class="adv-cats" id="adv-cats" role="toolbar" aria-label="Filtrar por categoria"></div>
      <div class="adv-list" id="adv-list"></div>`;
  }

  /* =========================================================================
   * 6. Navegação própria
   * ======================================================================= */
  const isActive = () => { const s = $('#page-analysis'); return !!(s && s.classList.contains('active')); };

  function activate() {
    $$('.page').forEach((p) => p.classList.toggle('active', p.dataset.page === PAGE));
    $$('.nav-item[data-page]').forEach((b) => b.classList.toggle('active', b.dataset.page === PAGE));
    lsSet('syspulse.xpage', ''); /* extras.js não deve restaurar Temperaturas/Benchmark por cima */
    const main = $('#main');
    if (main) main.scrollTop = 0;
  }

  function openPage(page) {
    if (!page) return;
    if (page === PAGE) { activate(); return; }
    const b = $(`.nav-item[data-page="${page}"]`);
    if (b) { b.click(); const main = $('#main'); if (main) main.scrollTop = 0; }
  }

  function initNav() {
    const btn = $(`.nav-item[data-page="${PAGE}"]`);
    if (btn) btn.addEventListener('click', activate);
    const sec = $('#page-analysis');
    if (sec) {
      let on = false;
      new MutationObserver(() => {
        const now = sec.classList.contains('active');
        if (now === on) return;
        on = now;
        lsSet(LS_PAGE, now ? '1' : '');
        if (now) { render(); if (A.st && A.st.running) schedule(150); }
      }).observe(sec, { attributes: true, attributeFilter: ['class'] });
    }
    const restore = () => { if (lsGet(LS_PAGE, '') === '1') setTimeout(activate, 0); };
    if (document.readyState === 'complete') restore();
    else window.addEventListener('load', restore);
  }

  /* =========================================================================
   * 7. Estado + polling
   * ======================================================================= */
  const A = { st: null, timer: null, inflight: false, lastFinished: undefined, filter: null, items: [],
    unavailable: false, kicked: false, dirty: true, busy: new Set(), listKey: null };

  function schedule(ms) {
    clearTimeout(A.timer);
    A.timer = setTimeout(poll, ms);
  }

  async function poll() {
    clearTimeout(A.timer);
    if (A.inflight) return;
    /* janela minimizada/oculta: suspende o polling (retomado no visibilitychange) */
    if (document.hidden) { A.paused = true; return; }
    A.paused = false;
    A.inflight = true;
    let st = null;
    try {
      st = await call('advisor_status');
    } catch (e) {
      A.inflight = false;
      setUnavailable(e && e.message ? e.message : String(e));
      return;
    }
    A.inflight = false;
    if (!st || typeof st !== 'object') { setUnavailable('Resposta inválida do SysPulse.'); return; }
    A.unavailable = false;
    applyStatus(st);
    if (st.running) schedule(isActive() ? 350 : 800);
    else if (!st.finished && !A.kicked) {
      /* backend não iniciou a análise sozinho: inicia uma vez */
      A.kicked = true;
      try { await call('advisor_rerun'); } catch (e) { /* ignore */ }
      schedule(400);
    }
  }

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && A.paused) poll();
  });

  function applyStatus(st) {
    const prev = A.lastFinished;
    A.st = st;
    A.dirty = true;
    if (!st.running && isNum(st.finished) && st.finished !== prev) {
      A.lastFinished = st.finished;
      onCompleted(st);
    }
    updateBadge();
    if (isActive()) render();
  }

  function issues(st) {
    const c = (st && st.counts) || {};
    return (c.critical || 0) + (c.warning || 0);
  }

  function onCompleted(st) {
    const n = issues(st);
    if (st.error) { toast('danger', 'Análise falhou', st.error); return; }
    if (n > 0 && !isActive()) {
      const crit = (st.counts && st.counts.critical) || 0;
      toast(crit ? 'danger' : 'warn', `Análise concluída: ${n} ${plural(n, 'sugestão', 'sugestões')}`,
        crit ? `${crit} ${plural(crit, 'ponto crítico precisa', 'pontos críticos precisam')} de atenção.` : (st.summary || ''),
        12000, { label: 'Ver análise', onClick: activate });
    }
  }

  function setUnavailable(msg) {
    A.unavailable = msg || true;
    updateBadge();
    if (isActive()) render();
  }

  /* =========================================================================
   * 8. Renderização
   * ======================================================================= */
  function updateBadge() {
    const b = $('.adv-nav .adv-badge');
    if (!b) return;
    const st = A.st;
    b.className = 'adv-badge';
    if (!st || A.unavailable) { b.classList.add('hidden'); return; }
    const n = issues(st);
    if (st.running && !isNum(st.finished)) {
      b.classList.add('busy');
      b.textContent = '';
      b.title = 'Analisando…';
      return;
    }
    if (!n) { b.classList.add('hidden'); b.textContent = ''; return; }
    const crit = (st.counts && st.counts.critical) || 0;
    b.classList.add(crit ? 'sev-critical' : 'sev-warning');
    b.textContent = n > 99 ? '99+' : String(n);
    b.title = `${n} ${plural(n, 'sugestão importante', 'sugestões importantes')}`;
  }

  function render() {
    if (!$('#page-analysis')) return;
    const st = A.st;
    renderHero(st);
    /* lista e categorias só são refeitas quando o resultado muda (evita piscar durante o polling) */
    const res = st && isNum(st.finished) ? st.finished : (st && st.items && st.items.length ? 'items' : 'none');
    const key = [res, (st && st.items || []).length, !!(st && st.running && !(st.items || []).length), A.filter,
      [...A.busy].join('|'), String(A.unavailable)].join('§');
    if (key !== A.listKey) {
      A.listKey = key;
      renderCats(st);
      renderList(st);
    }
    A.dirty = false;
  }

  function renderHero(st) {
    const hero = $('#adv-hero');
    const rerun = $('#adv-rerun');
    const score = st && isNum(st.score) ? st.score : null;
    const running = !!(st && st.running);
    const prog = st && isNum(st.progress) ? clamp(st.progress, 0, 100) : 0;
    rerun.disabled = running || !!A.unavailable;
    rerun.classList.toggle('spinning', running);

    const gradeEl = $('#adv-grade');
    const ringVal = $('.adv-ring-val', hero);
    let ringPct;
    if (A.unavailable) {
      ringPct = 0;
      $('#adv-score').textContent = '—';
      $('#adv-score-lbl').textContent = 'indisponível';
      gradeEl.className = 'chip adv-grade';
      gradeEl.textContent = 'Indisponível';
      $('#adv-summary').textContent = 'A análise não está disponível nesta versão do SysPulse.';
      hero.dataset.grade = '';
    } else if (score == null) {
      ringPct = prog;
      $('#adv-score').innerHTML = `${Math.round(prog)}<small>%</small>`;
      $('#adv-score-lbl').textContent = 'analisando';
      gradeEl.className = 'chip adv-grade info';
      gradeEl.innerHTML = '<i class="adv-spin"></i>Analisando…';
      $('#adv-summary').textContent = (st && st.error) ? `A análise falhou: ${st.error}` : 'Verificando desempenho, memória, discos, limpeza, inicialização, temperaturas, segurança e Windows. Leva poucos segundos.';
      hero.dataset.grade = '';
    } else {
      ringPct = score;
      $('#adv-score').textContent = String(score);
      $('#adv-score-lbl').textContent = 'de 100';
      gradeEl.className = `chip adv-grade ${GRADE_CLS[st.grade] || 'info'}`;
      gradeEl.textContent = st.grade || '—';
      $('#adv-summary').textContent = st.summary || '';
      hero.dataset.grade = GRADE_CLS[st.grade] || '';
    }
    ringVal.style.strokeDasharray = `${clamp(ringPct, 0, 100).toFixed(1)} 100`;

    const c = (st && st.counts) || null;
    const counts = $('#adv-counts');
    if (c && score != null) {
      counts.innerHTML = SEV_ORDER.map((s) => {
        const n = c[s] || 0;
        const lbl = { critical: plural(n, 'crítico', 'críticos'), warning: plural(n, 'aviso', 'avisos'), info: plural(n, 'sugestão', 'sugestões'), ok: plural(n, 'verificação ok', 'verificações ok') }[s];
        return `<span class="adv-count sev-${s}${n ? '' : ' zero'}">${useI(SEV[s].icon)}<b>${n}</b>${lbl}</span>`;
      }).join('');
    } else counts.innerHTML = '';

    const run = $('#adv-run');
    run.classList.toggle('hidden', !running);
    if (running) {
      $('#adv-phase').textContent = st.phase || 'Analisando…';
      $('#adv-pct').textContent = `${Math.round(prog)}%`;
      $('#adv-bar').style.width = `${Math.max(3, prog)}%`;
    }
    const meta = $('#adv-meta');
    if (st && isNum(st.finished) && score != null) {
      const parts = [`Última análise ${fmtWhen(st.finished)}`];
      if (isNum(st.duration_s)) parts.push(`${fmtN(st.duration_s, 1)} s`);
      if (st.checks) parts.push(`${st.checks} verificações`);
      meta.innerHTML = `${useI('i-clock')}<span>${esc(parts.join(' · '))}</span>${running ? '<span class="adv-meta-run">· atualizando…</span>' : ''}`;
    } else meta.innerHTML = '';
  }

  function scoreCls(v) {
    if (!isNum(v)) return 'none';
    if (v >= 85) return 'ok';
    if (v >= 60) return 'warn';
    return 'danger';
  }

  function renderCats(st) {
    const host = $('#adv-cats');
    const cats = (st && st.categories) || [];
    if (!cats.length || A.unavailable) {
      host.innerHTML = Object.keys(CAT).map(() => '<div class="adv-cat skel"><div class="skeleton w60"></div><div class="skeleton w40"></div></div>').join('');
      host.classList.toggle('loading', !A.unavailable);
      if (A.unavailable) host.innerHTML = '';
      return;
    }
    host.classList.remove('loading');
    if (A.filter && !cats.some((c) => c.id === A.filter)) A.filter = null;
    host.innerHTML = cats.map((c) => {
      const meta = CAT[c.id] || { name: c.name, icon: P.spark };
      const cc = c.counts || {};
      const n = (cc.critical || 0) + (cc.warning || 0) + (cc.info || 0);
      const cls = scoreCls(c.score);
      const sub = !isNum(c.score) ? 'sem dados' : n ? `${n} ${plural(n, 'sugestão', 'sugestões')}` : 'tudo certo';
      return `<button class="adv-cat s-${cls}${c.worst ? ` w-${c.worst}` : ''}${A.filter === c.id ? ' on' : ''}" data-cat="${esc(c.id)}" ${isNum(c.score) ? '' : 'disabled'} title="${esc(meta.name)}: ${isNum(c.score) ? `${c.score}/100` : 'sem dados'} · clique para filtrar">
        <span class="adv-cat-ico">${svgI(meta.icon)}</span>
        <span class="adv-cat-main"><span class="adv-cat-name">${esc(c.name || meta.name)}</span><span class="adv-cat-sub">${esc(sub)}</span></span>
        <span class="adv-cat-score">${isNum(c.score) ? c.score : '—'}</span>
        <span class="adv-cat-bar"><i style="width:${isNum(c.score) ? c.score : 0}%"></i></span>
      </button>`;
    }).join('');
  }

  function itemCard(it, idx) {
    const sev = SEV[it.severity] || SEV.info;
    const cat = CAT[it.category] || { name: it.category, icon: P.spark };
    const a = it.action;
    let actions = '';
    if (a) {
      const busy = A.busy.has(it.id);
      const pageLbl = PAGE_LABEL[a.page] || '';
      if (a.call) {
        const primary = it.severity === 'critical' || it.severity === 'warning' ? 'primary' : '';
        actions += `<button class="btn ${primary} adv-act${busy ? ' busy' : ''}" data-i="${idx}" data-act="call" ${busy ? 'disabled' : ''}>${busy ? '<i class="adv-spin"></i>' : useI('i-play')}<span>${esc(a.label)}</span></button>`;
        if (a.page && pageLbl) actions += `<button class="btn ghost adv-act" data-i="${idx}" data-act="page" title="Abrir ${esc(pageLbl)}"><span>${esc(pageLbl)}</span>${svgI(P.arrow)}</button>`;
      } else if (a.page) {
        actions += `<button class="btn ${it.severity === 'critical' ? 'primary' : ''} adv-act" data-i="${idx}" data-act="page"><span>${esc(a.label || `Abrir ${pageLbl}`)}</span>${svgI(P.arrow)}</button>`;
      }
    }
    return `<article class="card adv-item sev-${esc(it.severity)}" data-id="${esc(it.id)}">
      <span class="adv-item-ico" title="${esc(cat.name)}">${svgI(cat.icon)}<i class="adv-sev-dot">${useI(sev.icon)}</i></span>
      <div class="adv-item-body">
        <div class="adv-item-top">
          <h3 class="adv-item-title">${esc(it.title)}</h3>
          <span class="chip ${sev.cls}">${esc(sev.label)}</span>
          <span class="chip adv-cat-chip">${esc(cat.name)}</span>
        </div>
        <p class="adv-item-detail selectable">${esc(it.detail)}</p>
      </div>
      ${actions ? `<div class="adv-actions">${actions}</div>` : ''}
    </article>`;
  }

  function renderList(st) {
    const host = $('#adv-list');
    if (A.unavailable) {
      host.innerHTML = `<div class="card adv-empty">${useI('i-info')}<div><b>Análise indisponível</b><p>${esc(typeof A.unavailable === 'string' ? A.unavailable : 'O SysPulse não respondeu.')} Atualize o SysPulse para ter a aba Análise completa.</p></div></div>`;
      return;
    }
    const items = (st && st.items) || [];
    if (!items.length) {
      if (st && !st.running && isNum(st.finished)) {
        host.innerHTML = `<div class="card adv-empty">${useI('i-info')}<div><b>Sem resultados</b><p>${esc(st.summary || 'Não foi possível coletar dados.')}</p></div></div>`;
      } else {
        host.innerHTML = `<h4 class="sub-h adv-group-h"><span>Sugestões</span></h4>` +
          [0, 1, 2].map(() => '<div class="card adv-item adv-skel"><span class="adv-item-ico skeleton"></span><div class="adv-item-body"><div class="skeleton w40"></div><div class="skeleton w80"></div><div class="skeleton w60"></div></div></div>').join('');
      }
      A.items = [];
      return;
    }
    A.items = items;
    const vis = items.map((it, i) => ({ it, i })).filter((x) => !A.filter || x.it.category === A.filter);
    const groups = SEV_ORDER.slice(0, 3).map((s) => ({ s, list: vis.filter((x) => x.it.severity === s) })).filter((g) => g.list.length);
    const oks = vis.filter((x) => x.it.severity === 'ok');
    let html = '';
    if (A.filter) {
      const name = (CAT[A.filter] || {}).name || A.filter;
      html += `<div class="adv-filter-bar"><span>Mostrando: <b>${esc(name)}</b></span><button class="btn xs ghost" id="adv-clear-filter">${useI('i-x')}<span>Limpar filtro</span></button></div>`;
    }
    if (!groups.length) {
      html += `<div class="card adv-allgood">${svgI(P.party)}<div><b>${A.filter ? 'Nada a sugerir nesta categoria' : 'Nenhum problema encontrado'}</b><p>${A.filter ? 'Todas as verificações desta categoria passaram.' : 'Seu PC passou em todas as verificações. Execute a análise de novo de vez em quando ou depois de instalar programas.'}</p></div></div>`;
    }
    groups.forEach((g) => {
      html += `<h4 class="sub-h adv-group-h g-${g.s}"><i class="adv-dot"></i><span>${SEV[g.s].group}</span><span class="adv-group-n">${g.list.length}</span><span class="adv-group-hint">${SEV[g.s].hint}</span></h4>`;
      html += g.list.map((x) => itemCard(x.it, x.i)).join('');
    });
    if (oks.length) {
      const open = lsGet(LS_OK_OPEN, '0') === '1';
      html += `<details class="card adv-ok"${open ? ' open' : ''} id="adv-ok">
        <summary><span class="adv-ok-ico">${useI('i-check')}</span><span class="adv-ok-title">Tudo certo</span><span class="chip ok">${oks.length} ${plural(oks.length, 'verificação', 'verificações')}</span><span class="adv-ok-hint">o que foi analisado e está em ordem</span>${svgI(P.chevron, 'adv-chev')}</summary>
        <div class="adv-ok-grid">${oks.map((x) => {
          const cat = CAT[x.it.category] || { name: x.it.category, icon: P.spark };
          return `<div class="adv-ok-row"><span class="adv-ok-cat" title="${esc(cat.name)}">${svgI(cat.icon)}</span><div><b>${esc(x.it.title)}</b><p class="selectable">${esc(x.it.detail)}</p></div></div>`;
        }).join('')}</div>
      </details>`;
    }
    host.innerHTML = html;
    const det = $('#adv-ok');
    if (det) det.addEventListener('toggle', () => lsSet(LS_OK_OPEN, det.open ? '1' : '0'));
  }

  /* =========================================================================
   * 9. Ações
   * ======================================================================= */
  function resultToast(method, r) {
    if (r == null) { toast('ok', 'Concluído', ''); return true; }
    if (method === 'cleanup_run' && Array.isArray(r.results)) {
      const errs = r.results.reduce((s, x) => s + (x.errors || 0), 0);
      const skipped = r.results.filter((x) => x.skipped).map((x) => x.label);
      toast('ok', 'Limpeza concluída', `${fmtBytes(r.total || 0)} liberados${errs ? ` · ${errs} ${plural(errs, 'arquivo em uso foi pulado', 'arquivos em uso foram pulados')}` : ''}.${skipped.length ? ` Pulado (navegador aberto): ${skipped.join(', ')}.` : ''}`, skipped.length ? 7000 : 5000);
      return true;
    }
    if (method === 'free_memory' && isNum(r.freed)) {
      toast('ok', 'Memória liberada', `${fmtBytes(r.freed)} de RAM devolvidos ao sistema.`, 4500);
      return true;
    }
    if (r.ok === false) { toast('danger', 'Não foi possível', r.msg || 'A ação falhou.', 6000); return false; }
    toast('ok', 'Pronto', r.msg || 'Ação concluída.', 4500);
    return true;
  }

  async function runAction(it) {
    const a = it.action;
    if (!a || !a.call || A.busy.has(it.id)) return;
    const ok = await confirmModal(a.label, `<p>${esc(a.confirm || 'Deseja executar esta ação?')}</p><p class="adv-modal-ctx">${esc(it.title)}</p>`, a.label, false);
    if (!ok) return;
    A.busy.add(it.id);
    render();
    let success = false;
    try {
      const r = await call(a.call, ...(Array.isArray(a.args) ? a.args : []));
      success = resultToast(a.call, r);
    } catch (e) {
      toast('danger', 'Erro', e && e.message ? e.message : String(e), 6000);
    }
    A.busy.delete(it.id);
    render();
    /* ações que mudam o estado: reanalisa para refletir o resultado */
    if (success && !['run_tool', 'relaunch_as_admin'].includes(a.call)) setTimeout(rerun, 700);
  }

  async function rerun() {
    if (A.st && A.st.running) return;
    try {
      const r = await call('advisor_rerun');
      if (r && r.ok === false && r.msg) toast('info', 'Análise', r.msg);
    } catch (e) {
      toast('danger', 'Erro', e && e.message ? e.message : String(e));
      return;
    }
    if (A.st) { A.st.running = true; A.st.progress = 0; A.st.phase = 'Iniciando…'; }
    if (isActive()) render();
    updateBadge();
    schedule(120);
  }

  function initPage() {
    const sec = $('#page-analysis');
    if (!sec) return;
    $('#adv-rerun', sec).addEventListener('click', rerun);
    $('#adv-cats', sec).addEventListener('click', (e) => {
      const b = e.target.closest('.adv-cat[data-cat]');
      if (!b || b.disabled) return;
      A.filter = A.filter === b.dataset.cat ? null : b.dataset.cat;
      render();
    });
    $('#adv-list', sec).addEventListener('click', (e) => {
      if (e.target.closest('#adv-clear-filter')) { A.filter = null; render(); return; }
      const b = e.target.closest('.adv-act');
      if (!b) return;
      const it = A.items[Number(b.dataset.i)];
      if (!it || !it.action) return;
      if (b.dataset.act === 'call') runAction(it);
      else openPage(it.action.page);
    });
    render();
  }

  /* =========================================================================
   * 10. Boot
   * ======================================================================= */
  function boot() {
    inject();
    initNav();
    initPage();
    initBackend();
    updateBadge();
    ready.then(() => poll());
    window.SysPulseAdvisor = { open: activate, rerun, status: () => A.st, get mock() { return isMock; } };
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();

/* ==========================================================================
   SysPulse – advanced.js
   Aba "Avançado": otimização avançada reversível; backups automáticos opcionais (CONTRACT.md,
   ADENDO 4). Carregado com defer logo depois de advisor.js (antes de app.js).
   Injeta o item de navegação (após "Otimizar") e a seção #page-advanced,
   observa a classe .active da seção (MutationObserver) e usa
   window.pywebview.api (adv_*) ou um mock quando aberto no navegador.
   Prefixo de classes/ids: ao-  ·  Sem bibliotecas.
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
  const cssq = (s) => (window.CSS && CSS.escape ? CSS.escape(s) : String(s).replace(/["\\]/g, '\\$&'));

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function fmtN(v, dec) {
    if (!isNum(v)) return '—';
    const d = dec == null ? 0 : dec;
    return v.toLocaleString('pt-BR', { minimumFractionDigits: d, maximumFractionDigits: d });
  }
  function fmtMs(v) {
    if (!isNum(v)) return '—';
    return v.toLocaleString('pt-BR', { minimumFractionDigits: 1, maximumFractionDigits: 3 });
  }
  function fmtRestore(s) {
    if (!s) return null;
    const str = String(s);
    if (/^\d{4}-\d{2}-\d{2}/.test(str)) {
      const d = new Date(str);
      if (!isNaN(d)) {
        return `${d.toLocaleDateString('pt-BR')} às ${d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })}`;
      }
    }
    return str;
  }
  function plural(n, one, many) { return n === 1 ? one : many; }
  function errMsg(e) { return e && e.message ? e.message : String(e || 'Erro desconhecido'); }
  function lsGet(k, def) { try { const v = localStorage.getItem(k); return v == null ? def : v; } catch (e) { return def; } }
  function lsSet(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* ignore */ } }
  function ssGet(k, def) { try { const v = sessionStorage.getItem(k); return v == null ? def : v; } catch (e) { return def; } }
  function ssSet(k, v) { try { sessionStorage.setItem(k, v); } catch (e) { /* ignore */ } }
  function setText(el, txt) { if (el && el.__t !== txt) { el.__t = txt; el.textContent = txt; } }
  function setCls(el, cls) { if (el && el.__c !== cls) { el.__c = cls; el.className = cls; } }

  function svgI(paths, cls) {
    return `<svg${cls ? ` class="${cls}"` : ''} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
  }
  const useI = (name, cls) => svgI(`<use href="#${name}"/>`, cls);

  const P = {
    nav: '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
    energia: '<path d="M13 2.5L4.5 13.5h6.5l-1 8 8.5-11h-6.5z"/>',
    gpu: '<rect x="2" y="6" width="20" height="12" rx="2"/><circle cx="9" cy="12" r="3"/><path d="M15 10h4M15 14h4M6 18v2M10 18v2M14 18v2"/>',
    latencia: '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5M9.5 2.5h5M12 2.5V5"/>',
    rede: '<path d="M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0M2 9a14 14 0 0 1 20 0"/><circle cx="12" cy="19.5" r="1"/>',
    privacidade: '<path d="M3 3l18 18"/><path d="M10.6 5.1A10.4 10.4 0 0 1 12 5c5 0 9 4.5 10 7-.4 1-1.2 2.3-2.4 3.6M6.4 6.4C4.3 7.8 2.7 9.9 2 12c1 2.5 5 7 10 7 1.9 0 3.6-.6 5-1.5"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',
    apps: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    armazenamento: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><circle cx="12" cy="11" r="4"/><circle cx="12" cy="11" r=".6"/><path d="M7 17.2h.01M17 17.2h-3"/>',
    memoria: '<rect x="2" y="7" width="20" height="10" rx="2"/><path d="M6 11h2v2H6zM11 11h2v2h-2zM16 11h2v2h-2zM6 17v2M10 17v2M14 17v2M18 17v2"/>',
    visual: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/><path d="M19 16l.7 1.8 1.8.7-1.8.7L19 21l-.7-1.8-1.8-.7 1.8-.7z"/>',
    star: '<path d="M12 3.2l2.7 5.5 6 .9-4.35 4.25 1 6L12 17l-5.35 2.85 1-6L3.3 9.6l6-.9z"/>',
    reboot: '<path d="M21 12a9 9 0 1 1-2.6-6.4"/><path d="M21 3v6h-6"/>',
    lock: '<rect x="4.5" y="11" width="15" height="10" rx="2"/><path d="M8 11V7.5a4 4 0 0 1 8 0V11"/>',
    undo: '<path d="M9 14L4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
    ext: '<path d="M14 4h6v6"/><path d="M20 4l-9 9"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
    chevron: '<path d="M6 9l6 6 6-6"/>',
    shield: '<path d="M12 3l7.5 3v5.6c0 4.6-3.2 8.4-7.5 9.4-4.3-1-7.5-4.8-7.5-9.4V6z"/><path d="M9 12.2l2.1 2.1 4-4.3"/>',
    pulse: '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    chip: '<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
    wrench: '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.2L3.5 17.3a1.8 1.8 0 0 0 2.5 2.5l5.8-5.8a4 4 0 0 0 5.2-5.4l-2.5 2.5-2.3-.4-.4-2.3z"/>',
    ban: '<circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/>',
    gauge: '<path d="M4 18a9 9 0 1 1 16 0"/><path d="M12 14l4-4"/><circle cx="12" cy="14" r="1"/>',
    wave: '<path d="M2 12h3l2-6 3 12 3-9 2 6 2-3h5"/>',
    rocket: '<path d="M5.2 14.8C3.6 16.4 3 20.9 3 20.9s4.5-.6 6.1-2.2"/><path d="M9.2 14.8l-1.9-1.9c1.6-4.8 5.5-9.4 13.4-9.4 0 7.9-4.6 11.8-9.4 13.4z"/><circle cx="15.1" cy="8.9" r="1.7"/>',
    chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    film: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4"/>',
    sliders: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
    timer: '<circle cx="12" cy="13" r="8"/><path d="M12 13l3.5-3.5M9.5 2.5h5"/>',
    box: '<path d="M21 8l-9-5-9 5v8l9 5 9-5z"/><path d="M3 8l9 5 9-5M12 13v8"/>',
  };

  const GROUP_ORDER = ['energia', 'gpu', 'latencia', 'rede', 'privacidade', 'apps', 'armazenamento', 'memoria', 'visual'];
  const GROUP_META = {
    energia: { name: 'Energia', icon: P.energia },
    gpu: { name: 'GPU', icon: P.gpu },
    latencia: { name: 'Latência', icon: P.latencia },
    rede: { name: 'Rede', icon: P.rede },
    privacidade: { name: 'Privacidade', icon: P.privacidade },
    apps: { name: 'Apps', icon: P.apps },
    armazenamento: { name: 'Armazenamento', icon: P.armazenamento },
    memoria: { name: 'Memória', icon: P.memoria },
    visual: { name: 'Visual', icon: P.visual },
  };
  const RISK = {
    low: { label: 'Risco baixo', cls: 'risk-low', long: 'Risco baixo' },
    medium: { label: 'Risco médio', cls: 'risk-medium', long: 'Risco médio' },
    high: { label: 'Risco alto', cls: 'risk-high', long: 'Risco alto' },
  };
  const MSI_CLS = { display: 'Vídeo', net: 'Rede', scsiadapter: 'Armazenamento', hdc: 'Armazenamento', usb: 'USB' };

  const TOOLS = [
    { id: 'latencymon', name: 'LatencyMon', by: 'Resplendence', icon: P.wave, desc: 'Mostra qual driver causa latência de DPC/ISR, estalos de áudio e travamentos.' },
    { id: 'procexp', name: 'Process Explorer', by: 'Microsoft Sysinternals', icon: P.chip, desc: 'Gerenciador de tarefas avançado: árvore de processos, DLLs, handles e GPU por processo.' },
    { id: 'autoruns', name: 'Autoruns', by: 'Microsoft Sysinternals', icon: P.rocket, desc: 'Tudo que inicia com o Windows: serviços, drivers, tarefas agendadas e extensões.' },
    { id: 'rammap', name: 'RAMMap', by: 'Microsoft Sysinternals', icon: P.memoria, desc: 'Como a RAM está sendo usada de verdade: standby, modificada, cache de arquivos.' },
    { id: 'wpt', name: 'Windows Performance Toolkit', by: 'Microsoft (WPR/WPA)', icon: P.chart, desc: 'Grava e analisa traces ETW para achar a causa real de engasgos (stutter) e lentidão.' },
    { id: 'capframex', name: 'CapFrameX', by: 'Código aberto', icon: P.film, desc: 'Captura e compara frametimes, 1% e 0,1% low entre configurações.' },
    { id: 'nvpi', name: 'NVIDIA Profile Inspector', by: 'Orbmu2k', icon: P.gpu, desc: 'Ajustes avançados dos perfis do driver NVIDIA, jogo por jogo.' },
    { id: 'msiutil', name: 'MSI Utility v3', by: 'Comunidade Guru3D', icon: P.sliders, desc: 'Lista e alterna o modo MSI e a prioridade de interrupção de cada dispositivo.' },
  ];

  const AVOID = [
    ['Desligar o Windows Defender', 'O ganho em jogos é mínimo e o PC fica exposto; se algo pesar, use exclusões de pasta.'],
    ['Desligar o arquivo de paginação', 'Não deixa o PC mais rápido; programas e jogos podem fechar sem aviso quando a memória confirmada acaba.'],
    ['Forçar desligar o HPET', 'Mexer em useplatformclock/HPET costuma piorar ou não mudar nada; o Windows já escolhe o melhor relógio.'],
    ['Desligar Hyper-Threading', 'Na maioria dos jogos atuais reduz o desempenho; só vale testar na BIOS, caso a caso e medindo.'],
    ['Prioridade tempo real para jogos', 'Compete com mouse, teclado e áudio e pode travar o sistema; "Alta" já é o máximo seguro.'],
    ['Limpar a memória standby o tempo todo', 'Standby é cache útil; esvaziar sem parar obriga o disco a reler tudo. Só ajuda em bugs raros.'],
    ['Centenas de ajustes no registro sem medir', 'A maioria é placebo de versões antigas do Windows e alguns quebram atualizações; sem medir, não dá para saber o que ajudou.'],
    ['ISOs modificadas', 'Removem componentes e atualizações de segurança, vêm de fontes que não dá para verificar e podem trazer malware.'],
    ['Desligar mitigações de vulnerabilidades da CPU', 'Ganho pequeno em CPUs recentes e abre brecha para ataques como Spectre a partir do navegador.'],
  ];

  const PAGE = 'advanced';
  const LS_PAGE = 'syspulse.aopage';
  const LS_FILTER = 'syspulse.ao.filter';
  const LS_AUTOSTART = 'syspulse.ao.timerauto';
  const SS_REBOOT = 'syspulse.ao.reboot';
  const SS_MEASURE = 'syspulse.ao.measure';
  const DIAG_MS = 2000;
  const SPARK_N = 60;

  /* =========================================================================
   * 2. Toasts e modal (#toasts / #modal compartilhados com app.js)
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
      if (!el.isConnected) return;
      el.classList.add('out');
      setTimeout(() => el.remove(), 260);
    }, ms || 4200);
  }
  function resultToast(r, okTitle, failTitle) {
    if (r && r.ok === false) { toast('danger', failTitle || 'Não foi possível', r.msg || 'A ação falhou.', 6500); return false; }
    toast('ok', okTitle || 'Pronto', (r && r.msg) || '', 4200);
    return true;
  }

  let modalCleanup = null;
  function ensureModal() {
    let ov = $('#modal');
    if (ov && $('#modal-title') && $('#modal-body') && $('#modal-actions')) {
      return { ov, title: $('#modal-title'), body: $('#modal-body'), actions: $('#modal-actions') };
    }
    ov = $('#ao-modal');
    if (!ov) {
      ov = document.createElement('div');
      ov.id = 'ao-modal';
      ov.className = 'modal-overlay hidden';
      ov.setAttribute('role', 'dialog');
      ov.setAttribute('aria-modal', 'true');
      ov.innerHTML = '<div class="modal"><h3 id="ao-modal-title"></h3><div id="ao-modal-body" class="modal-body"></div><div id="ao-modal-actions" class="modal-actions"></div></div>';
      document.body.appendChild(ov);
      ov.addEventListener('mousedown', (e) => { if (e.target === ov) closeModal(); });
    }
    return { ov, title: $('#ao-modal-title'), body: $('#ao-modal-body'), actions: $('#ao-modal-actions') };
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
  /* kind: 'primary' | 'danger' | 'warn' */
  function confirmModal(title, html, okLabel, kind, icon) {
    return new Promise((resolve) => {
      const m = ensureModal();
      if (modalCleanup) { const f = modalCleanup; modalCleanup = null; f(); }
      let done = false;
      const fin = (v) => { if (!done) { done = true; resolve(v); } };
      m.title.innerHTML = `${icon || useI('i-warn')}${esc(title)}`;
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
      const ok = mk(okLabel || 'Confirmar', kind || 'primary', true);
      const onKey = (e) => {
        if (m.ov.classList.contains('hidden')) return;
        /* Enter não é interceptado: só aciona o botão que está com o foco (regra do app.js) */
        if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); cancel.click(); }
      };
      window.addEventListener('keydown', onKey, true);
      modalCleanup = () => { window.removeEventListener('keydown', onKey, true); fin(false); };
      /* 'danger' e 'warn' (MSI) contam como perigo: foco inicial em Cancelar */
      const risky = kind === 'danger' || kind === 'warn';
      setModalDanger(m, kind === 'danger');
      m.ov.classList.remove('hidden');
      m.ov.removeAttribute('hidden');
      setTimeout(() => (risky ? cancel : ok).focus(), 40);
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
      if (wasMock) { /* a API real chegou depois do fallback: descarta o estado simulado */
        $$('.ao-demo').forEach((el) => el.classList.add('hidden'));
        C.cat = null; C.err = null; C.loaded = false;
        D.last = null; D.dpc = []; D.isr = []; D.msiKey = null;
        X.appx = null;
        if (isActive()) { loadCatalog(); startDiag(); }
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
        $$('.ao-demo').forEach((el) => el.classList.remove('hidden'));
      }
    }, 1500);
  }
  async function call(method, ...args) {
    await ready;
    const b = (!isMock && window.pywebview && window.pywebview.api) ? window.pywebview.api : backend;
    const fn = b && b[method];
    if (typeof fn !== 'function') throw new Error(`Método ${method} indisponível nesta versão do SysPulse. Atualize o SysPulse.`);
    return fn.apply(b, args);
  }

  /* =========================================================================
   * 4. MOCK (navegador sem pywebview)
   * ======================================================================= */
  function createMock() {
    const admin = !/[?&]aouser=1/.test(location.search);
    const later = (v, ms) => new Promise((r) => setTimeout(() => r(JSON.parse(JSON.stringify(v))), ms || 300));
    const T = (id, name, risk, o) => Object.assign({ id, name, risk, reboot: false, admin: false, available: true,
      state: 'off', recommended: false, note: null, _bk: null }, o);
    const groups = [
      { id: 'energia', name: 'Energia', icon: 'bolt', desc: 'Plano de energia e economia de energia dos dispositivos', items: [
        T('power_plan_max', 'Plano de energia Desempenho Máximo', 'low', { admin: true, recommended: true, _off: 'Equilibrado', _on: 'Desempenho Máximo',
          desc: 'Cria e ativa o plano Desempenho Máximo (Ultimate Performance).',
          why: 'Mantém a CPU pronta em frequência alta e pode reduzir o atraso de sair dos estados de economia. Em desktop o consumo extra é pequeno; em notebook na bateria não vale a pena.' }),
        T('core_parking', 'Desativar estacionamento de núcleos', 'low', { admin: true, recommended: true, _off: 'Mínimo de núcleos ativos: 10%', _on: 'Todos os núcleos ativos (100%)',
          desc: 'Mantém todos os núcleos da CPU disponíveis no plano atual.',
          why: 'Evita que o Windows "estacione" núcleos e tenha de acordá-los quando o jogo pede mais threads, o que pode causar picos de frametime.' }),
        T('usb_suspend', 'Desativar suspensão seletiva de USB', 'low', { recommended: true, state: 'on', _bk: { state: 'off', current: 'Ativada' }, _off: 'Ativada', _on: 'Desativada',
          desc: 'Impede que o Windows desligue portas USB ociosas.',
          why: 'Mouse, teclado, interfaces de áudio e headsets USB podem deixar de "acordar" com atraso ou desconectar do nada.' }),
        T('pcie_aspm', 'Desligar economia de energia do PCIe (ASPM)', 'low', { admin: true, recommended: true, _off: 'Economia moderada', _on: 'Desligado',
          desc: 'Desliga o Link State Power Management no plano de energia.',
          why: 'A placa de vídeo e o SSD NVMe deixam de entrar em estados de baixo consumo que podem adicionar microatrasos.' }),
        T('hibernate', 'Desativar hibernação', 'low', { admin: true, _off: 'Ativada · hiberfil.sys de 12,0 GB', _on: 'Desativada',
          desc: 'Remove o hiberfil.sys e desliga a Inicialização rápida.',
          why: 'Libera vários GB no SSD e faz o "Desligar" ser um desligamento completo. Não use se você hiberna o PC.' }),
        T('power_throttling', 'Desativar Power Throttling', 'medium', { admin: true, reboot: true, _off: 'Ativado (padrão)', _on: 'Desativado',
          desc: 'Impede que o Windows reduza a CPU de processos em segundo plano.',
          why: 'Só faz diferença para quem grava, transmite ou renderiza com a janela minimizada. Em notebook gasta mais bateria.' }),
      ] },
      { id: 'gpu', name: 'GPU', icon: 'gpu', desc: 'Agendamento da GPU, Modo de Jogo e gravação em segundo plano', items: [
        T('hags', 'Agendamento de GPU acelerado por hardware (HAGS)', 'low', { admin: true, reboot: true, recommended: true, state: 'on', _off: 'Desativado', _on: 'Ativado',
          desc: 'Deixa a própria GPU gerenciar a fila de quadros.',
          why: 'Em placas NVIDIA série 10 ou mais nova pode reduzir um pouco a latência e é exigido pelo DLSS Frame Generation.' }),
        T('game_mode', 'Modo de Jogo', 'low', { recommended: true, state: 'on', _off: 'Desativado', _on: 'Ativado',
          desc: 'Prioriza o jogo em primeiro plano e segura o Windows Update durante a partida.',
          why: 'É leve e seguro: pode evitar que instalações e notificações roubem CPU no meio do jogo.' }),
        T('game_dvr', 'Desativar gravação em segundo plano (Game DVR)', 'low', { recommended: true, _off: 'Captura em segundo plano ativa', _on: 'Desativada',
          desc: 'Desliga a gravação contínua da Xbox Game Bar.',
          why: 'A captura constante ocupa o encoder da GPU e um pouco de VRAM o tempo todo. Você ainda pode gravar com o app da NVIDIA.' }),
        T('windowed_opt', 'Otimizações para jogos em janela', 'low', { available: false, recommended: true, note: 'Disponível somente no Windows 11 22H2 ou mais novo.', _off: 'Indisponível no Windows 10', _on: 'Ativado',
          desc: 'Usa o modelo de apresentação flip em jogos DirectX 10/11 em janela.',
          why: 'Pode reduzir a latência de jogos em janela sem borda, quase igual à tela cheia exclusiva.' }),
        T('mpo', 'Desativar Multiplane Overlay (MPO)', 'medium', { admin: true, reboot: true, note: 'Só ajuda se a tela pisca ou trava com dois monitores.', _off: 'Ativado (padrão)', _on: 'Desativado',
          desc: 'Desliga as sobreposições multiplano do Desktop Window Manager.',
          why: 'Pode corrigir cintilação e travamentos em alguns drivers NVIDIA com vários monitores. Sem esses sintomas, deixe como está.' }),
      ] },
      { id: 'latencia', name: 'Latência', icon: 'timer', desc: 'Timer, agendador multimídia e prioridade do primeiro plano', items: [
        T('timer_res', 'Resolução do timer 0,5 ms', 'low', { recommended: true, _off: '15,625 ms (padrão)', _on: '0,5 ms (mantido pelo SysPulse)',
          desc: 'Pede ao Windows a menor resolução do timer enquanto o SysPulse estiver aberto.',
          why: 'No Windows 10 (2004 ou superior) e no 11, o pedido de 0,5 ms vale só para o próprio SysPulse; os jogos continuam com a resolução que eles mesmos pedem (a maioria pede 1 ms). No Windows 11, ative também “Resolução de timer global” para que valha para todos. Aumenta um pouco o consumo de energia.' }),
        T('timer_global', 'Resolução de timer global', 'medium', { admin: true, reboot: true, available: false, note: 'Só no Windows 11; no Windows 10 este ajuste não tem efeito.', _off: 'Por programa (padrão)', _on: 'Global',
          desc: 'Ativa GlobalTimerResolutionRequests no kernel.',
          why: 'No Windows 11, faz a resolução pedida por um programa (como o SysPulse) valer para os outros também, inclusive jogos minimizados ou em segundo plano.' }),
        T('sys_responsiveness', 'Reservar menos CPU para tarefas de fundo', 'low', { admin: true, recommended: true, _off: 'SystemResponsiveness 20% (padrão)', _on: 'SystemResponsiveness 10%',
          desc: 'Ajusta quanto da CPU o agendador multimídia (MMCSS) reserva para o resto do sistema.',
          why: 'Dá mais tempo de CPU a jogos e áudio registrados no MMCSS sem deixar o sistema sem resposta.' }),
        T('mmcss_games', 'Prioridade alta para a tarefa "Games" do MMCSS', 'low', { admin: true, recommended: true, _off: 'Prioridade 2 · Normal', _on: 'Prioridade 6 · Alta',
          desc: 'Aumenta a prioridade de CPU e GPU que o MMCSS dá aos jogos.',
          why: 'Jogos que se registram no MMCSS ganham prioridade sobre tarefas de fundo, o que pode reduzir variações de frametime.' }),
        T('net_throttling', 'Desativar limitação de rede para multimídia', 'low', { admin: true, recommended: true, _off: 'NetworkThrottlingIndex 10 (padrão)', _on: 'Desligado',
          desc: 'O Windows deixa de limitar o processamento de pacotes enquanto toca mídia.',
          why: 'Pode evitar queda de taxa em jogos online com música ou vídeo tocando ao mesmo tempo.' }),
        T('win32_priority', 'Separação de prioridade do primeiro plano', 'medium', { admin: true, _off: 'Win32PrioritySeparation 2 (padrão)', _on: '0x26 · quantum curto, foco no primeiro plano',
          desc: 'Altera o quantum do agendador a favor da janela em foco.',
          why: 'Pode deixar o jogo em foco mais responsivo, mas o efeito varia por CPU e jogo. Meça antes e depois.' }),
      ] },
      { id: 'rede', name: 'Rede', icon: 'wifi', desc: 'Placa de rede e comportamento do TCP', items: [
        T('nic_power', 'Desativar economia de energia da placa de rede', 'low', { admin: true, recommended: true, state: 'on', _bk: { state: 'off', current: 'Permitir desligar para economizar energia' }, _off: 'Permitir desligar para economizar energia', _on: 'Desativada',
          desc: 'Impede que o Windows desligue a placa de rede ociosa.',
          why: 'Pode evitar quedas de conexão e o atraso de "acordar" a placa depois de períodos parados.' }),
        T('delivery_opt', 'Desativar compartilhamento de atualizações (P2P)', 'low', { admin: true, recommended: true, _off: 'PCs da rede local e da Internet', _on: 'Somente servidores da Microsoft',
          desc: 'Impede que o Windows envie atualizações para outros PCs pela Internet.',
          why: 'Economiza upload e evita que a conexão fique ocupada durante jogos e chamadas.' }),
        T('nagle', 'Desativar algoritmo de Nagle (TcpNoDelay)', 'low', { admin: true, _off: 'Ativo (padrão)', _on: 'Desativado nas interfaces ativas',
          desc: 'Envia pacotes TCP pequenos imediatamente, sem agrupar.',
          why: 'Só ajuda jogos antigos que usam TCP. A maioria dos jogos atuais usa UDP e não muda nada.' }),
        T('tcp_rss', 'RSS e autoajuste TCP', 'low', { admin: true, recommended: true, state: 'unknown', current: 'Lendo…', note: 'Ainda lendo; atualize em alguns segundos.', _pend: 2, _off: 'RSS desativado · autoajuste desabilitado', _on: 'RSS ativado · autoajuste normal',
          desc: 'Distribui o processamento de rede entre os núcleos e deixa o Windows ajustar a janela TCP.',
          why: 'Pode melhorar a taxa em conexões rápidas. É o padrão do Windows; só muda algo se tiver sido desligado.' }),
        T('interrupt_mod', 'Desativar moderação de interrupções da placa de rede', 'medium', { admin: true, _off: 'Adaptativa (padrão)', _on: 'Desativada',
          desc: 'Faz a placa gerar uma interrupção por pacote.',
          why: 'Pode reduzir alguns microssegundos de latência, mas aumenta as interrupções e o uso de CPU. Raramente compensa.' }),
      ] },
      { id: 'privacidade', name: 'Privacidade', icon: 'eye', desc: 'Telemetria, anúncios e rastreamento de atividades', items: [
        T('telemetry', 'Telemetria no mínimo', 'low', { admin: true, recommended: true, state: 'partial', current: 'Dados opcionais desativados · DiagTrack em execução', _off: 'Dados opcionais ativados', _on: 'Somente dados obrigatórios · DiagTrack desativado',
          desc: 'Reduz os dados de diagnóstico ao obrigatório e desliga o serviço DiagTrack.',
          why: 'Menos envio de dados e um serviço a menos acordando disco e rede em segundo plano.' }),
        T('ad_id', 'Desativar ID de publicidade', 'low', { recommended: true, state: 'on', _bk: { state: 'off', current: 'Ativado' }, _off: 'Ativado', _on: 'Desativado',
          desc: 'Os apps deixam de usar um identificador para anúncios personalizados.',
          why: 'Privacidade; não muda o desempenho.' }),
        T('activity', 'Desativar Histórico de atividades', 'low', { admin: true, recommended: true, _off: 'Ativado', _on: 'Desativado',
          desc: 'Para de registrar os apps e arquivos que você abre.',
          why: 'Privacidade e um pouco menos de gravação no disco.' }),
        T('tailored', 'Desativar experiências personalizadas e dicas', 'low', { recommended: true, _off: 'Ativadas', _on: 'Desativadas',
          desc: 'Desliga sugestões e dicas baseadas nos dados de diagnóstico.',
          why: 'Menos notificações e apps sugeridos aparecendo no Iniciar.' }),
        T('web_search', 'Desativar busca na web no Menu Iniciar', 'low', { _off: 'Ativada (Bing)', _on: 'Somente resultados locais',
          desc: 'A pesquisa do Iniciar deixa de consultar o Bing.',
          why: 'A busca fica mais rápida e não envia o que você digita, mas você perde resultados da web no Iniciar.' }),
      ] },
      { id: 'apps', name: 'Apps', icon: 'apps', desc: 'Apps em segundo plano, sugestões e pré-carregamentos', items: [
        T('bg_apps', 'Impedir apps da Store em segundo plano', 'low', { recommended: true, _off: 'Permitido', _on: 'Bloqueado',
          desc: 'Apps da Microsoft Store não rodam quando estão fechados.',
          why: 'Menos processos acordando para sincronizar e notificar. Os apps continuam atualizando quando abertos.' }),
        T('startup_delay', 'Remover atraso dos programas de inicialização', 'low', { recommended: true, state: 'on', _bk: { state: 'off', current: 'Atraso padrão (~10 s)' }, _off: 'Atraso padrão (~10 s)', _on: 'Sem atraso',
          desc: 'Os programas de inicialização abrem assim que a área de trabalho aparece.',
          why: 'O desktop fica utilizável mais cedo em SSD. Em HDD pode deixar o boot mais pesado.' }),
        T('edge_preload', 'Desativar pré-carregamento do Microsoft Edge', 'low', { admin: true, recommended: true, _off: 'Edge pré-carrega na inicialização', _on: 'Desativado',
          desc: 'Impede o Edge de abrir processos escondidos no boot e depois de fechado.',
          why: 'Economiza memória e CPU se você usa outro navegador.' }),
        T('news', 'Desativar Notícias e Interesses', 'low', { admin: true, recommended: true, _off: 'Ativado na barra de tarefas', _on: 'Desativado',
          desc: 'Remove o widget de clima e notícias da barra de tarefas.',
          why: 'O widget mantém um processo do Edge WebView rodando o tempo todo.' }),
        T('consumer', 'Bloquear instalação de apps sugeridos', 'low', { admin: true, recommended: true, state: 'on', _off: 'Permitido', _on: 'Bloqueado',
          desc: 'Impede o Windows de instalar jogos e apps patrocinados.',
          why: 'Evita que jogos e apps de parceiros apareçam sozinhos no Iniciar.' }),
      ] },
      { id: 'armazenamento', name: 'Armazenamento', icon: 'disk', desc: 'SSD, NTFS e indexação', items: [
        T('trim', 'TRIM do SSD', 'low', { admin: true, recommended: true, state: 'on', _off: 'Desativado', _on: 'Ativo (DisableDeleteNotify = 0)',
          desc: 'Garante que o Windows avise o SSD sobre blocos apagados.',
          why: 'Mantém a velocidade de gravação do SSD ao longo do tempo. Deve estar sempre ativo.' }),
        T('last_access', 'Desativar registro de "último acesso" do NTFS', 'low', { admin: true, recommended: true, _off: 'Gerenciado pelo sistema (ativado)', _on: 'Desativado',
          desc: 'O NTFS para de gravar a data de último acesso a cada leitura.',
          why: 'Menos gravações pequenas no disco ao ler muitos arquivos, como em jogos e compilação.' }),
        T('short_names', 'Desativar nomes curtos 8.3', 'low', { admin: true, _off: 'Por volume (padrão)', _on: 'Desativado em todos os volumes',
          desc: 'Para de criar nomes no formato antigo PROGRA~1 em volumes novos.',
          why: 'Pode acelerar um pouco pastas com muitos arquivos. Programas muito antigos podem depender desses nomes.' }),
        T('search_index', 'Desativar Windows Search (indexação)', 'medium', { admin: true, _off: 'Automático (em execução)', _on: 'Desativado',
          desc: 'Para o serviço de indexação de arquivos.',
          why: 'Economiza disco e CPU em PCs fracos, mas a busca do Iniciar e do Explorer fica bem mais lenta.' }),
      ] },
      { id: 'memoria', name: 'Memória', icon: 'ram', desc: 'Compressão, SysMain e paginação do kernel', items: [
        T('mem_compression', 'Desativar compressão de memória', 'medium', { admin: true, reboot: true, _off: 'Ativada', _on: 'Desativada',
          desc: 'Para de comprimir páginas de memória pouco usadas.',
          why: 'Com bastante RAM (32 GB ou mais) pode economizar um pouco de CPU. Com pouca RAM piora: o Windows passa a usar mais o arquivo de paginação.' }),
        T('sysmain', 'SysMain (Superfetch) em modo manual', 'medium', { admin: true, _off: 'Automático (em execução)', _on: 'Manual (parado)',
          desc: 'Para o serviço que pré-carrega apps na memória.',
          why: 'Em SSD rápido o ganho do SysMain é pequeno e ele pode causar uso alto de disco logo após o boot. Em HDD, deixe ligado.' }),
        T('paging_exec', 'Manter o kernel na RAM (DisablePagingExecutive)', 'high', { admin: true, reboot: true, _off: 'Desativado (padrão)', _on: 'Ativado',
          desc: 'Drivers e kernel nunca vão para o arquivo de paginação.',
          why: 'Efeito mínimo com bastante RAM e pode deixar o sistema instável quando a memória acaba. Só para testes medidos.' }),
      ] },
      { id: 'visual', name: 'Visual', icon: 'sparkle', desc: 'Efeitos, animações e atrasos de menus', items: [
        T('menu_delay', 'Menus mais rápidos', 'low', { recommended: true, _off: 'MenuShowDelay 400 ms (padrão)', _on: 'MenuShowDelay 100 ms',
          desc: 'Reduz o atraso para abrir submenus.',
          why: 'Puramente de sensação: menus e submenus respondem mais rápido.' }),
        T('visual_fx', 'Efeitos visuais para desempenho (mantendo fontes suaves)', 'low', { _off: 'Deixar o Windows escolher', _on: 'Personalizado: só fontes suaves e miniaturas',
          desc: 'Desliga sombras, fades e animações de controles.',
          why: 'Faz diferença em GPU integrada e PCs fracos; com placa dedicada o ganho é só a sensação de rapidez.' }),
        T('transparency', 'Desativar transparência', 'low', { _off: 'Ativada', _on: 'Desativada',
          desc: 'Barra de tarefas e Iniciar ficam opacos.',
          why: 'Economiza um pouco de GPU integrada e bateria.' }),
        T('anim', 'Desativar animações ao minimizar e maximizar', 'low', { _off: 'Ativadas', _on: 'Desativadas',
          desc: 'Janelas abrem e fecham instantaneamente.',
          why: 'Sensação de rapidez; não altera o desempenho em jogos.' }),
      ] },
    ];
    const all = [];
    groups.forEach((g) => g.items.forEach((it) => {
      if (it.current == null) it.current = it.state === 'on' ? it._on : it._off;
      all.push(it);
    }));
    const find = (id) => all.find((x) => x.id === id);
    const pub = (it) => {
      const o = {};
      Object.keys(it).forEach((k) => { if (k[0] !== '_') o[k] = it[k]; });
      o.backup = false; /* como o app: backups automáticos desligados */
      return o;
    };
    const restore = { enabled: true, last: '2026-12-18T21:40:00' };
    /* o estado "ligado" destes já é o padrão do Windows (sem "desligar" sem backup) */
    const DEMO_NO_OFF = ['trim', 'tcp_rss', 'game_mode'];
    let timerHeld = false;
    let autostart = false;
    let keepOn = false;
    const setTimer = (on) => {
      timerHeld = on;
      const it = find('timer_res');
      it.state = on ? 'on' : 'off';
      it.current = on ? it._on : it._off;
    };

    /* diagnóstico: passeio aleatório com picos ocasionais */
    const W = { dpc: 0.35, isr: 0.06, spike: 0 };
    const msi = [
      { name: 'NVIDIA GeForce RTX 3070', cls: 'Display', instance: 'PCI\\VEN_10DE&DEV_2484&SUBSYS_146B10DE&REV_A1\\4&2B8B1A0&0&0019', msi: true, limit: null },
      { name: 'Realtek PCIe 2.5GbE Family Controller', cls: 'Net', instance: 'PCI\\VEN_10EC&DEV_8125&SUBSYS_86771043&REV_05\\01000000684CE00000', msi: false, limit: 1 },
      { name: 'Intel(R) Wi-Fi 6 AX200 160MHz', cls: 'Net', instance: 'PCI\\VEN_8086&DEV_2723&SUBSYS_00848086&REV_1A\\4&1F4E3D4&0&00E4', msi: true, limit: 16 },
      { name: 'Controladora NVM Express padrão', cls: 'SCSIAdapter', instance: 'PCI\\VEN_144D&DEV_A80A&SUBSYS_A801144D&REV_00\\4&3A7C1B2&0&0009', msi: true, limit: null, read_only: true, reason: 'Controladora do disco do sistema: alterar o MSI pode impedir o Windows de iniciar.' },
      { name: 'Controladora SATA AHCI padrão', cls: 'HDC', instance: 'PCI\\VEN_1022&DEV_7901&SUBSYS_87C01043&REV_51\\3&11583659&0&88', msi: null, limit: null },
      { name: 'AMD USB 3.10 eXtensible Host Controller - 1.10 (Microsoft)', cls: 'USB', instance: 'PCI\\VEN_1022&DEV_149C&SUBSYS_87C01043&REV_00\\4&1C3D25D3&0&0341', msi: true, limit: 8 },
    ];
    const appx = [
      { id: 'clipchamp', name: 'Clipchamp', package: 'Clipchamp.Clipchamp', installed: true, desc: 'Editor de vídeo da Microsoft.' },
      { id: 'bingnews', name: 'Microsoft Notícias', package: 'Microsoft.BingNews', installed: true, desc: 'Agregador de notícias do MSN.' },
      { id: 'bingweather', name: 'Clima', package: 'Microsoft.BingWeather', installed: true, desc: 'Previsão do tempo do MSN.' },
      { id: 'getstarted', name: 'Dicas', package: 'Microsoft.Getstarted', installed: true, desc: 'Tutoriais e dicas do Windows.' },
      { id: 'solitaire', name: 'Microsoft Solitaire Collection', package: 'Microsoft.MicrosoftSolitaireCollection', installed: true, desc: 'Jogos de cartas com anúncios.' },
      { id: 'feedback', name: 'Hub de Comentários', package: 'Microsoft.WindowsFeedbackHub', installed: true, desc: 'Envio de feedback para a Microsoft.' },
      { id: 'maps', name: 'Mapas', package: 'Microsoft.WindowsMaps', installed: false, desc: 'Mapas offline do Windows.' },
      { id: 'people', name: 'Pessoas', package: 'Microsoft.People', installed: true, desc: 'Contatos do Windows.' },
      { id: 'zunevideo', name: 'Filmes e TV', package: 'Microsoft.ZuneVideo', installed: true, desc: 'Player de vídeo e loja de filmes.' },
      { id: 'mixedreality', name: 'Portal de Realidade Misturada', package: 'Microsoft.MixedReality.Portal', installed: true, desc: 'Só é útil com óculos Windows Mixed Reality.' },
      { id: 'officehub', name: 'Office (Microsoft 365)', package: 'Microsoft.MicrosoftOfficeHub', installed: true, desc: 'Atalho para o Microsoft 365 na web.' },
      { id: 'skype', name: 'Skype', package: 'Microsoft.SkypeApp', installed: false, desc: 'Versão da Store do Skype.' },
    ];

    return {
      adv_catalog() {
        /* simula a leitura lenta (PowerShell) de alguns valores: "Lendo…" nas primeiras chamadas */
        all.forEach((it) => {
          if (it._pend == null) return;
          if (it._pend > 0) { it._pend--; return; }
          it._pend = null; it.state = 'on'; it.current = it._on; it.note = null;
        });
        const backupErr = /[?&]aobackuperr=1/.test(location.search)
          ? 'O arquivo de backup dos ajustes está ilegível (adv_backup.json e a cópia .bak). Nenhum ajuste será alterado até que isso seja resolvido.' : undefined;
        return later({ admin, restore, backup_error: backupErr, backups: false, no_off: DEMO_NO_OFF, groups: groups.map((g) => ({ id: g.id, name: g.name, icon: g.icon, desc: g.desc, items: g.items.map(pub) })) }, 700);
      },
      adv_apply(id, on) {
        const it = find(id);
        if (!it) return later({ ok: false, msg: 'Ajuste desconhecido.' });
        if (!it.available) return later({ ok: false, msg: 'Este ajuste não está disponível neste PC.' });
        if (it.admin && !admin) return later({ ok: false, msg: 'Requer administrador.' });
        if (id === 'timer_res') {
          setTimer(!!on);
          return later({ ok: true, msg: on ? 'Timer em 0,5 ms enquanto o SysPulse estiver aberto.' : 'Timer liberado: o Windows volta a usar a resolução padrão.', reboot: false, state: it.state, current: it.current }, 250);
        }
        if (!on && DEMO_NO_OFF.includes(id)) return later({ ok: false, msg: 'Sem backup, este ajuste não tem um padrão do Windows conhecido para voltar.', state: it.state, current: it.current });
        it.state = on ? 'on' : 'off';
        it.current = on ? it._on : it._off;
        return later({ ok: true, msg: on ? `“${it.name}” aplicado.` : `“${it.name}” voltou ao padrão do Windows.`,
          reboot: it.reboot, state: it.state, current: it.current }, 500 + Math.random() * 400);
      },
      adv_revert(id) {
        const it = find(id);
        if (!it) return later({ ok: false, msg: 'Ajuste desconhecido.' });
        if (DEMO_NO_OFF.includes(id)) return later({ ok: false, msg: 'Sem backup, este ajuste não tem um padrão do Windows conhecido para voltar.', state: it.state, current: it.current });
        it.state = 'off'; it.current = it._off;
        return later({ ok: true, msg: `“${it.name}” voltou ao padrão do Windows.`, state: it.state, current: it.current }, 500);
      },
      adv_revert_all() {
        let n = 0;
        all.forEach((it) => {
          if (it.id === 'timer_res' || DEMO_NO_OFF.includes(it.id) || (it.state !== 'on' && it.state !== 'partial')) return;
          it.state = 'off'; it.current = it._off; n++;
        });
        if (!n) return later({ ok: true, msg: 'Nada a restaurar: os ajustes já estão no padrão do Windows.', count: 0, errors: [] }, 600);
        return later({ ok: true, msg: `${n} ${plural(n, 'ajuste voltou', 'ajustes voltaram')} ao padrão do Windows.`, count: n, errors: [] }, 1200);
      },
      adv_create_restore_point() {
        restore.last = new Date().toISOString().slice(0, 19);
        return later({ ok: true, msg: 'Ponto “SysPulse - antes dos ajustes” criado.' }, 2200);
      },
      adv_diagnostics() {
        W.spike = Math.random() < 0.06 ? 4 + Math.random() * 4 : Math.max(0, W.spike - 1);
        W.dpc = clamp(W.dpc + (Math.random() - 0.5) * 0.12, 0.08, 0.9);
        W.isr = clamp(W.isr + (Math.random() - 0.5) * 0.03, 0.01, 0.25);
        const dpc = W.dpc + (W.spike ? 0.4 * W.spike : 0);
        const isr = W.isr + (W.spike ? 0.05 * W.spike : 0);
        return later({
          dpc_pct: dpc, isr_pct: isr,
          dpc_rate: Math.round(1400 + dpc * 2600 + Math.random() * 300),
          isr_rate: Math.round(5200 + Math.random() * 1400 + isr * 9000),
          hard_faults_s: Math.round(Math.random() < 0.8 ? Math.random() * 6 : 20 + Math.random() * 90),
          ctx_switch_s: Math.round(17000 + Math.random() * 6000),
          timer: { current_ms: timerHeld ? 0.5 : (Math.random() < 0.85 ? 1.0 : 15.625), min_ms: 0.5, max_ms: 15.625, held: timerHeld },
          power_plan: { name: find('power_plan_max').state === 'on' ? 'Desempenho Máximo' : 'Equilibrado', guid: '381b4222-f694-41f0-9685-ff5bb260df2e' },
          hags: find('hags').state === 'on', game_mode: find('game_mode').state === 'on',
          mem_compression: find('mem_compression').state !== 'on', trim: find('trim').state === 'on',
          pagefile: 'Gerenciado pelo sistema · C:\\pagefile.sys (4,9 GB)',
          msi,
        }, 60);
      },
      adv_msi_set(instance, on) {
        const d = msi.find((m) => m.instance === instance);
        if (!d) return later({ ok: false, msg: 'Dispositivo não encontrado.', reboot: false });
        if (!admin) return later({ ok: false, msg: 'Requer administrador.', reboot: false });
        if (d.read_only) return later({ ok: false, msg: d.reason || 'Somente leitura.', reboot: false });
        d.msi = !!on;
        return later({ ok: true, msg: `Modo MSI ${on ? 'ativado' : 'desativado'} em ${d.name}. Reinicie para aplicar.`, reboot: true }, 600);
      },
      adv_appx_list() { return later(appx, 1100); },
      adv_appx_remove(id) {
        const a = appx.find((x) => x.id === id);
        if (!a) return later({ ok: false, msg: 'App não encontrado.' });
        a.installed = false;
        return later({ ok: true, msg: `${a.name} removido para o seu usuário.` }, 1300);
      },
      adv_open_tool(id) {
        const t = TOOLS.find((x) => x.id === id);
        return later({ ok: !!t, msg: t ? `(demonstração) Abrindo a página oficial do ${t.name}…` : 'Ferramenta desconhecida.' });
      },
      adv_timer_measure() {
        const base = timerHeld ? 0.5 : 1.0;
        const avg = timerHeld ? 0.52 + Math.random() * 0.06 : (Math.random() < 0.5 ? 1.95 + Math.random() * 0.2 : 15.6 + Math.random() * 0.4);
        return later({ avg_ms: avg, p99_ms: avg + (timerHeld ? 0.2 + Math.random() * 0.2 : 0.6 + Math.random()), min_ms: avg * 0.9, max_ms: avg * 1.8, resolution_ms: timerHeld ? 0.5 : base }, 800);
      },
      adv_timer_autostart(on) { autostart = !!on; return later({ ok: true, autostart }); },
      profile_status() { return later({ result: null, file: null }); },
      profile_export() { return later({ ok: true, msg: 'Perfil salvo com 27 ajustes.' }); },
      profile_import() { return later({ ok: true, msg: 'Perfil aplicado: 27 ajustes, timer 0,5 ms e início com o Windows.' }); },
      autostart_status() { return later({ task: keepOn, keep: keepOn, count: keepOn ? 25 : 0, admin: true, last: '' }); },
      autostart_set(on) { keepOn = !!on; return later({ ok: true, msg: on ? 'O SysPulse vai abrir minimizado ao entrar no Windows e reaplicar 25 ajustes e o timer de 0,5 ms.' : 'O SysPulse não abre mais com o Windows. Os ajustes continuam aplicados.' }); },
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
      b.className = 'nav-item ao-nav';
      b.dataset.page = PAGE;
      b.title = 'Otimização avançada (ajustes reversíveis)';
      b.innerHTML = `${NAV_SVG(P.nav)}<span class="label">Avançado</span>`;
      const opt = $('.nav-item[data-page="optimize"]', nav);
      if (opt) opt.after(b); else nav.append(b);
    }
    const main = $('#main');
    if (main && !$('#page-advanced')) {
      const s = document.createElement('section');
      s.className = 'page';
      s.dataset.page = PAGE;
      s.id = 'page-advanced';
      s.innerHTML = skeleton();
      main.appendChild(s);
    }
  }

  function h2(icon, title, hint, extra) {
    return `<div class="ao-h2"><span class="ao-h2-ico">${svgI(icon)}</span><h2>${esc(title)}</h2>${hint ? `<span class="ao-h2-hint">${esc(hint)}</span>` : ''}${extra || ''}</div>`;
  }

  function skeleton() {
    const tile = (id, k, hint) => `<div class="ao-tile" id="${id}"><span class="ao-tile-k">${esc(k)}</span><b class="ao-tile-v">—</b><span class="ao-tile-h">${esc(hint)}</span></div>`;
    const stRow = (id, k) => `<div class="kv-row" id="${id}"><span>${esc(k)}</span><b>—</b></div>`;
    const meter = (id, k, hint) => `
      <div class="ao-meter" id="${id}">
        <div class="ao-meter-top"><span class="ao-meter-k">${esc(k)}<small>${esc(hint)}</small></span><b class="ao-meter-v">—</b></div>
        <div class="ao-meter-bar"><i></i><span class="ao-tick" style="left:20%"></span><span class="ao-tick" style="left:60%"></span></div>
        <div class="ao-meter-scale"><span>0</span><span style="left:20%">1%</span><span style="left:60%">3%</span><span class="r">5%+</span></div>
      </div>`;
    return `
      <header class="page-head ao-head">
        <div class="ao-head-main">
          <h1>Otimização avançada</h1>
          <p class="sub">Cada ajuste é individual e pode voltar ao padrão do Windows a qualquer momento; nada é aplicado sem você pedir.</p>
          <div class="ao-meta" id="ao-meta"></div>
        </div>
        <div class="head-actions">
          <span class="chip violet ao-demo hidden" title="Modo demonstração: dados simulados">Demonstração</span>
          <span class="ao-reboot hidden" id="ao-reboot" tabindex="0">${svgI(P.reboot)}<span>Reinicie para aplicar</span><b id="ao-reboot-n"></b></span>
          <button class="btn ghost" id="ao-restore">${svgI(P.shield)}<span>Criar ponto de restauração</span></button>
          <button class="btn danger" id="ao-revert-all" disabled>${svgI(P.undo)}<span>Reverter tudo</span><span class="ao-btn-n" id="ao-revert-n"></span></button>
        </div>
      </header>

      <div class="ao-banner err hidden" id="ao-backup-err" role="alert">
        <span class="ao-banner-ico">${useI('i-warn')}</span>
        <div class="ao-banner-txt"><b>Backup dos ajustes com problema</b><p id="ao-backup-err-msg"></p></div>
      </div>

      <div class="ao-banner hidden" id="ao-admin">
        <span class="ao-banner-ico">${svgI(P.lock)}</span>
        <div class="ao-banner-txt"><b>Execute como administrador para aplicar a maioria dos ajustes</b><p>Sem elevação, só os ajustes do seu usuário podem ser alterados; os demais aparecem bloqueados com “Requer administrador”.</p></div>
        <button class="btn warn" id="ao-elevate">${useI('i-shield')}<span>Reabrir como administrador</span></button>
      </div>

      <section class="card ao-keep" id="ao-keep">
        <div class="ao-keep-txt">
          <b>Iniciar com o Windows e manter tudo ativo</b>
          <p id="ao-keep-sub">Abre o SysPulse minimizado ao entrar no Windows, liga o timer de 0,5 ms e reaplica os ajustes ligados que o Windows desfizer.</p>
        </div>
        <div class="ao-keep-act">
          <button class="btn" id="ao-prof-exp" title="Salva seus ajustes num perfil.json junto do SysPulse.exe: num PC novo ele é aplicado sozinho">${svgI(P.undo)}<span>Exportar perfil</span></button>
          <button class="btn" id="ao-prof-imp" title="Abrir um perfil.json e aplicar neste PC">${svgI(P.shield)}<span>Importar perfil</span></button>
        </div>
        <label class="switch" title="Iniciar com o Windows e manter os ajustes"><input type="checkbox" id="ao-keep-toggle" aria-label="Iniciar com o Windows e manter os ajustes"><span></span></label>
      </section>

      <section class="card ao-diag" id="ao-diag">
        <div class="card-title">
          <span>${svgI(P.pulse)}Diagnóstico de latência</span>
          <span class="card-actions"><span class="chip live" id="ao-live"><i class="dot"></i>Ao vivo · 2 s</span></span>
        </div>
        <div class="ao-diag-err hidden" id="ao-diag-err"></div>
        <div class="ao-diag-grid">
          <div class="ao-diag-meters">
            <div class="ao-meters">
              ${meter('ao-m-dpc', 'DPC', 'chamadas adiadas de drivers')}
              ${meter('ao-m-isr', 'ISR', 'rotinas de interrupção')}
            </div>
            <div class="ao-spark-wrap">
              <div class="ao-spark-box"><canvas id="ao-spark" class="ao-spark" aria-label="Histórico de DPC e ISR"></canvas></div>
              <div class="ao-spark-legend"><span><i class="ao-sw c1"></i>DPC %</span><span><i class="ao-sw c2"></i>ISR %</span><span class="ao-spark-hint">últimos 2 min · limites 1% e 3%</span></div>
            </div>
          </div>
          <div class="ao-timer" id="ao-timer">
            <div class="ao-timer-top">
              <span class="ao-timer-k">${svgI(P.timer)}Resolução do timer</span>
              <span class="chip ao-timer-held hidden" id="ao-timer-held">${useI('i-check')}mantido pelo SysPulse</span>
            </div>
            <div class="ao-timer-big"><b id="ao-timer-cur">—</b><span>ms</span></div>
            <div class="ao-timer-range" id="ao-timer-range">mín — · máx —</div>
            <div class="ao-timer-ctrl">
              <label class="ao-timer-sw"><span class="switch"><input type="checkbox" id="ao-timer-toggle"><span></span></span><span><b>Timer 0,5 ms</b><small>pede a menor resolução ao Windows</small></span></label>
              <label class="ao-timer-auto"><span class="check"><input type="checkbox" id="ao-timer-auto"></span><span>Ativar ao abrir o SysPulse</span></label>
            </div>
            <div class="ao-timer-measure">
              <button class="btn xs ghost" id="ao-timer-measure">${svgI(P.gauge)}<span>Medir precisão</span></button>
              <div class="ao-measures" id="ao-measures"><span class="ao-measure-empty">Meça com o timer desligado e depois ligado para comparar o Sleep(1) real.</span></div>
            </div>
            <p class="ao-timer-note">Vale enquanto o SysPulse estiver aberto. No Windows 10 (2004 ou superior) e no 11, cada jogo continua com a resolução que ele mesmo pede.</p>
          </div>
          <div class="ao-diag-side">
            <div class="ao-tiles">
              ${tile('ao-t-dpcr', 'DPCs/s', 'chamadas adiadas')}
              ${tile('ao-t-isrr', 'Interrupções/s', 'todas as CPUs')}
              ${tile('ao-t-hf', 'Falhas de página graves/s', 'leituras do disco')}
              ${tile('ao-t-ctx', 'Trocas de contexto/s', 'agendador')}
            </div>
            <div class="kv compact ao-state">
              ${stRow('ao-s-plan', 'Plano de energia')}
              ${stRow('ao-s-hags', 'HAGS')}
              ${stRow('ao-s-gm', 'Modo de Jogo')}
              ${stRow('ao-s-mc', 'Compressão de memória')}
              ${stRow('ao-s-trim', 'TRIM')}
              ${stRow('ao-s-pf', 'Arquivo de paginação')}
            </div>
          </div>
        </div>
        <div class="ao-diag-hint">
          ${useI('i-info')}<span>Para ver qual driver causa latência, use o <b>LatencyMon</b>: ele aponta o arquivo .sys responsável pelos picos.</span>
          <button class="btn xs ghost" data-tool="latencymon">${svgI(P.ext)}<span>Abrir LatencyMon</span></button>
        </div>
      </section>

      ${h2(P.sliders, 'Ajustes', 'Ligado: ajuste aplicado · Desligado: padrão do Windows')}
      <div class="ao-toolbar">
        <div class="ao-tabs" id="ao-tabs" role="tablist" aria-label="Filtrar ajustes"></div>
        <div class="ao-toolbar-r">
          <button class="btn ghost icon-btn" id="ao-reload" title="Reler o estado atual do sistema">${useI('i-refresh')}</button>
          <button class="btn primary" id="ao-apply-rec" disabled>${svgI(P.star)}<span>Aplicar recomendados</span><span class="ao-btn-n" id="ao-rec-n"></span></button>
        </div>
      </div>
      <div class="ao-batch hidden" id="ao-batch">
        <div class="ao-batch-row"><span class="ao-batch-txt" id="ao-batch-txt">—</span><b id="ao-batch-pct">0%</b></div>
        <div class="bar"><i id="ao-batch-bar"></i></div>
      </div>
      <div class="ao-list" id="ao-list"></div>

      <section class="card ao-msi" id="ao-msi">
        <div class="card-title"><span>${svgI(P.chip)}Dispositivos e interrupções (MSI)</span><span class="card-hint">GPU, rede, armazenamento e USB</span></div>
        <p class="ao-card-sub">Com <b>MSI</b> (Message Signaled Interrupts) o dispositivo avisa a CPU por mensagem em vez de uma linha de interrupção compartilhada, o que pode reduzir latência e conflitos. A maioria dos drivers modernos já usa; mude só os que aparecem como “Não” e meça antes e depois.</p>
        <div class="ao-msi-wrap"><table class="tbl ao-msi-tbl">
          <thead><tr><th>Dispositivo</th><th>Classe</th><th>MSI</th><th class="num">Limite</th><th class="ao-msi-sw">Usar MSI</th></tr></thead>
          <tbody id="ao-msi-body"><tr class="ao-msi-empty"><td colspan="5">Carregando dispositivos…</td></tr></tbody>
        </table></div>
      </section>

      <details class="card ao-fold" id="ao-appx">
        <summary>
          <span class="ao-fold-ico">${svgI(P.box)}</span>
          <span class="ao-fold-title">Apps pré-instalados</span>
          <span class="chip" id="ao-appx-n">lista curada</span>
          <span class="ao-fold-hint">Remova os que vieram com o Windows e você não usa · podem ser reinstalados pela Microsoft Store</span>
          ${svgI(P.chevron, 'ao-chev')}
        </summary>
        <div class="ao-fold-body" id="ao-appx-body"></div>
      </details>

      ${h2(P.wrench, 'Ferramentas profissionais', 'Para investigar a fundo · abrem a página oficial de download')}
      <div class="ao-tools" id="ao-tools">${TOOLS.map((t) => `
        <div class="ao-tool">
          <div class="ao-tool-top"><span class="ao-tool-ico">${svgI(t.icon)}</span><div><b>${esc(t.name)}</b><small>${esc(t.by)}</small></div></div>
          <p>${esc(t.desc)}</p>
          <button class="btn xs ghost" data-tool="${esc(t.id)}">${svgI(P.ext)}<span>Abrir página oficial</span></button>
        </div>`).join('')}
      </div>

      <details class="card ao-fold ao-avoid" id="ao-avoid">
        <summary>
          <span class="ao-fold-ico ban">${svgI(P.ban)}</span>
          <span class="ao-fold-title">Evitamos de propósito</span>
          <span class="chip">${AVOID.length} ${plural(AVOID.length, 'item', 'itens')}</span>
          <span class="ao-fold-hint">ajustes populares que não oferecemos, e por quê</span>
          ${svgI(P.chevron, 'ao-chev')}
        </summary>
        <div class="ao-fold-body">
          <ul class="ao-avoid-list">${AVOID.map((a) => `<li>${svgI(P.ban)}<div><b>${esc(a[0])}</b><p>${esc(a[1])}</p></div></li>`).join('')}</ul>
          <div class="ao-avoid-foot">
            ${svgI(P.gauge)}<span><b>Meça antes e depois na aba Benchmark.</b> Ajuste bom é o que melhora um número que você consegue repetir.</span>
            <button class="btn xs" id="ao-open-bench">${svgI(P.gauge)}<span>Abrir Benchmark</span></button>
          </div>
        </div>
      </details>`;
  }

  /* =========================================================================
   * 6. Navegação própria
   * ======================================================================= */
  const isActive = () => { const s = $('#page-advanced'); return !!(s && s.classList.contains('active')); };

  function activate() {
    $$('.page').forEach((p) => p.classList.toggle('active', p.dataset.page === PAGE));
    $$('.nav-item[data-page]').forEach((b) => b.classList.toggle('active', b.dataset.page === PAGE));
    lsSet('syspulse.xpage', ''); /* extras.js não deve restaurar Temperaturas/Benchmark por cima */
    const main = $('#main');
    if (main) main.scrollTop = 0;
  }

  function openPage(page) {
    const b = $(`.nav-item[data-page="${page}"]`);
    if (b) { b.click(); const main = $('#main'); if (main) main.scrollTop = 0; }
  }

  function initNav() {
    const btn = $(`.nav-item[data-page="${PAGE}"]`);
    if (btn) btn.addEventListener('click', activate);
    const sec = $('#page-advanced');
    if (sec) {
      let on = false;
      new MutationObserver(() => {
        const now = sec.classList.contains('active');
        if (now === on) return;
        on = now;
        lsSet(LS_PAGE, now ? '1' : '');
        if (now) onEnter(); else onLeave();
      }).observe(sec, { attributes: true, attributeFilter: ['class'] });
    }
    const restore = () => { if (lsGet(LS_PAGE, '') === '1') setTimeout(activate, 0); };
    if (document.readyState === 'complete') restore();
    else window.addEventListener('load', restore);
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) stopDiag();
      else if (isActive()) startDiag();
    });
  }

  function onEnter() {
    if (!C.loaded && !C.loading) loadCatalog();
    startDiag();
    requestAnimationFrame(drawSpark);
  }
  function onLeave() { stopDiag(); }

  /* =========================================================================
   * 7. Estado
   * ======================================================================= */
  const C = {
    cat: null, err: null, loading: false, loaded: false,
    filter: lsGet(LS_FILTER, 'rec'), busy: new Set(), why: new Set(), batch: null,
    restoreBusy: false, revertBusy: false, retryN: 0, retryTimer: null,
    reboot: (() => { try { return JSON.parse(ssGet(SS_REBOOT, '[]')) || []; } catch (e) { return []; } })(),
  };
  const D = { last: null, err: null, timer: null, inflight: false, dpc: [], isr: [], msiKey: null, msiBusy: new Set(), sparkW: 0, sparkH: 0 };
  const X = { appx: null, err: null, loading: false, busy: new Set() };
  const TM = {
    busy: false, measuring: false,
    auto: lsGet(LS_AUTOSTART, '0') === '1',
    res: (() => { try { return JSON.parse(ssGet(SS_MEASURE, '{}')) || {}; } catch (e) { return {}; } })(),
  };

  function items() {
    const out = [];
    ((C.cat && C.cat.groups) || []).forEach((g) => (g.items || []).forEach((it) => out.push(it)));
    return out;
  }
  function findItem(id) { return items().find((x) => x.id === id) || null; }
  const isAdmin = () => !!(C.cat && C.cat.admin);
  const locked = (it) => !!(it.admin && C.cat && C.cat.admin === false);
  const canToggle = (it) => it.available !== false && !locked(it);
  const pendingRec = () => items().filter((it) => it.recommended && it.state !== 'on' && canToggle(it));
  /* backups automáticos (catálogo "backups"; ausente = backend antigo, com backup) */
  const backupsOn = () => !(C.cat && C.cat.backups === false);
  /* o que "Reverter tudo" alcança: com backup, os itens salvos; sem backup, os aplicados que têm padrão do Windows */
  function revertable() {
    if (backupsOn()) return items().filter((it) => it.backup);
    const noOff = new Set(Array.isArray(C.cat && C.cat.no_off) ? C.cat.no_off : []);
    return items().filter((it) => (it.state === 'on' || it.state === 'partial') && it.available !== false
      && it.id !== 'timer_res' && !noOff.has(it.id));
  }
  /* item cujo valor o sistema ainda está lendo (ex.: RSS/autoajuste TCP via PowerShell) */
  const isReading = (it) => it.pending === true || /^Lendo(…|\.\.\.)$/.test(String(it.current || '').trim());
  /* nomes exibidos em português (o catálogo pode trazer o nome técnico) */
  function displayName(it) { return it.id === 'timer_res' ? 'Resolução do timer 0,5 ms' : (it.name || it.id); }
  function displaySub(it) { return it.id === 'timer_res' ? 'Timer Resolution' : ''; }

  function addReboot(name) {
    if (!C.reboot.includes(name)) C.reboot.push(name);
    ssSet(SS_REBOOT, JSON.stringify(C.reboot));
    renderReboot();
  }

  /* =========================================================================
   * 8. Catálogo: carregar e renderizar
   * ======================================================================= */
  /* ---- iniciar com o Windows + manter os ajustes ---------------------------- */
  let keepBusy = false;
  function renderKeep(st) {
    const tg = $('#ao-keep-toggle'), sub = $('#ao-keep-sub');
    if (!tg || !st) return;
    const on = !!(st.task && st.keep);
    tg.checked = on;
    tg.disabled = keepBusy || st.admin === false;
    const base = 'Abre o SysPulse minimizado ao entrar no Windows, liga o timer de 0,5 ms e reaplica os ajustes ligados que o Windows desfizer.';
    let txt = base;
    if (st.admin === false) txt = 'Requer administrador para criar a tarefa de início do Windows. ' + base;
    else if (on) txt = `Ligado: ${plural(st.count || 0, 'ajuste mantido', 'ajustes mantidos')} + timer de 0,5 ms.` + (st.last ? ` Última verificação: ${st.last}` : '');
    setText(sub, txt);
  }
  async function loadKeep() {
    try { renderKeep(await call('autostart_status')); } catch (e) { /* versão antiga do SysPulse */ }
  }
  async function setKeep(on) {
    keepBusy = true;
    let r;
    try { r = await call('autostart_set', !!on); } catch (e) { r = { ok: false, msg: errMsg(e) }; }
    keepBusy = false;
    if (r && r.msg) toast(r.ok ? 'ok' : 'danger', r.ok ? 'Início com o Windows' : 'Não foi possível', r.msg);
    await loadKeep();
  }

  async function profileCall(method, title) {
    let r;
    try { r = await call(method); } catch (e) { r = { ok: false, msg: errMsg(e) }; }
    if (r && r.cancelled) return;
    if (r && r.msg) toast(r.ok ? 'ok' : 'danger', r.ok ? title : 'Não foi possível', r.msg, 9000);
    await loadKeep();
    if (method === 'profile_import') loadCatalog(true);
  }
  /* PC novo: o backend aplica o perfil sozinho ~6 s após abrir; avisa quando terminar */
  async function watchProfile() {
    for (let i = 0; i < 20; i++) {
      await new Promise((r) => setTimeout(r, 3000));
      let st;
      try { st = await call('profile_status'); } catch (e) { return; }
      const r = st && st.result;
      if (r) { toast(r.ok ? 'ok' : 'warn', 'Perfil do SysPulse', r.msg, 12000); loadKeep(); loadCatalog(true); return; }
    }
  }

  async function loadCatalog(quiet) {
    if (C.loading) return;
    C.loading = true;
    if (!quiet) { C.err = null; renderList(); }
    $('#ao-reload').classList.add('spinning');
    try {
      const r = await call('adv_catalog');
      if (!r || !Array.isArray(r.groups)) throw new Error('Resposta inválida do SysPulse.');
      C.cat = r;
      C.err = null;
      C.loaded = true;
      syncTimerFromCatalog();
    } catch (e) {
      C.err = errMsg(e);
      if (quiet && C.cat) toast('danger', 'Não foi possível reler os ajustes', C.err, 6000);
    }
    C.loading = false;
    $('#ao-reload').classList.remove('spinning');
    renderAll();
    if (!quiet) C.retryN = 0;
    scheduleCatalogRetry();
  }

  /* valores ainda em leitura ("Lendo…"): relê o catálogo a cada 4 s, no máximo 5 vezes */
  function scheduleCatalogRetry() {
    clearTimeout(C.retryTimer);
    C.retryTimer = null;
    if (!items().some(isReading)) { C.retryN = 0; return; }
    if (C.retryN >= 5) return;
    C.retryN++;
    C.retryTimer = setTimeout(() => {
      C.retryTimer = null;
      if (C.loading || C.batch) scheduleCatalogRetry(); else loadCatalog(true);
    }, 4000);
  }

  function renderAll() {
    renderHead();
    renderTabs();
    renderList();
    renderTimer();
    renderMsi(true);
  }

  function renderHead() {
    const cat = C.cat;
    const meta = $('#ao-meta');
    const parts = [];
    if (cat && cat.restore) {
      const last = fmtRestore(cat.restore.last);
      if (cat.restore.enabled === false) parts.push(`<span class="ao-meta-i warn">${svgI(P.shield)}Proteção do sistema desativada: não é possível criar pontos de restauração</span>`);
      else parts.push(`<span class="ao-meta-i">${svgI(P.shield)}Último ponto de restauração: <b>${esc(last || 'nenhum')}</b></span>`);
    }
    const nb = revertable().length;
    if (cat && backupsOn()) parts.push(`<span class="ao-meta-i">${svgI(P.undo)}<b>${nb}</b> ${plural(nb, 'ajuste com backup', 'ajustes com backup')}</span>`);
    else if (cat) parts.push(`<span class="ao-meta-i">${useI('i-info')}Backups automáticos desligados: “Voltar ao padrão” usa os valores padrão do Windows.</span>`);
    meta.innerHTML = parts.join('');
    $('#ao-revert-n').textContent = nb ? String(nb) : '';
    $('#ao-revert-all').disabled = !nb || C.revertBusy || !!C.batch;
    const rb = $('#ao-restore');
    rb.disabled = C.restoreBusy || !!C.batch;
    rb.classList.toggle('spinning', C.restoreBusy);
    $('#ao-admin').classList.toggle('hidden', !(cat && cat.admin === false));
    const bErr = cat && typeof cat.backup_error === 'string' && cat.backup_error.trim() ? cat.backup_error.trim() : '';
    $('#ao-backup-err').classList.toggle('hidden', !bErr);
    setText($('#ao-backup-err-msg'), bErr);
    const pend = pendingRec().length;
    $('#ao-rec-n').textContent = pend ? String(pend) : '';
    $('#ao-apply-rec').disabled = !pend || !!C.batch;
    renderReboot();
  }

  function renderReboot() {
    const el = $('#ao-reboot');
    const n = C.reboot.length;
    el.classList.toggle('hidden', !n);
    $('#ao-reboot-n').textContent = n > 1 ? String(n) : '';
    el.title = n ? `Ajustes que só valem depois de reiniciar:\n• ${C.reboot.join('\n• ')}` : '';
  }

  function renderTabs() {
    const host = $('#ao-tabs');
    const groups = (C.cat && C.cat.groups) || [];
    const all = items();
    const tab = (key, icon, label, count, title) => `<button class="ao-tab${C.filter === key ? ' on' : ''}" role="tab" aria-selected="${C.filter === key}" data-f="${esc(key)}" title="${esc(title || label)}">${svgI(icon)}<span>${esc(label)}</span>${count != null ? `<i>${esc(count)}</i>` : ''}</button>`;
    let html = '';
    if (groups.length) {
      const rec = all.filter((it) => it.recommended);
      const recOn = rec.filter((it) => it.state === 'on').length;
      html += tab('rec', P.star, 'Recomendados', `${recOn}/${rec.length}`, `Recomendados para este PC: ${recOn} de ${rec.length} aplicados`);
      html += tab('all', P.apps, 'Todos', `${all.filter((it) => it.state === 'on').length}/${all.length}`, 'Todos os ajustes');
      html += '<span class="ao-tab-sep"></span>';
      orderedGroups(groups).forEach((g) => {
        const m = GROUP_META[g.id] || { name: g.name, icon: P.sliders };
        const its = g.items || [];
        html += tab(g.id, m.icon, g.name || m.name, `${its.filter((it) => it.state === 'on').length}/${its.length}`, `${g.name || m.name}: ${g.desc || ''}`);
      });
    }
    if (host.__h !== html) { host.__h = html; host.innerHTML = html; }
  }

  function orderedGroups(groups) {
    return groups.slice().sort((a, b) => {
      const ia = GROUP_ORDER.indexOf(a.id), ib = GROUP_ORDER.indexOf(b.id);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
    });
  }

  function itemCard(it) {
    const risk = RISK[it.risk] || RISK.low;
    const busy = C.busy.has(it.id);
    const lock = locked(it);
    const unavailable = it.available === false;
    const on = it.state === 'on';
    const dis = busy || !!C.batch || lock || unavailable;
    const why = C.why.has(it.id);
    let stateChip = '';
    if (it.state === 'partial') stateChip = '<span class="chip warn" title="Só parte do ajuste está aplicada; ligue para aplicar por completo">Parcial</span>';
    else if (isReading(it)) stateChip = '<span class="chip" title="O valor atual ainda está sendo lido do sistema">Lendo…</span>';
    else if (it.state === 'unknown') stateChip = '<span class="chip" title="Não foi possível ler o estado atual">Estado desconhecido</span>';
    const swTitle = unavailable ? 'Indisponível neste PC' : lock ? 'Execute como administrador para alterar' : on ? 'Aplicado · clique para voltar ao padrão do Windows' : 'Clique para aplicar';
    return `<article class="ao-item${on ? ' on' : ''}${it.state === 'partial' ? ' partial' : ''}${unavailable ? ' unavail' : ''}${lock ? ' locked' : ''}${busy ? ' busy' : ''}" data-id="${esc(it.id)}">
      <div class="ao-item-head">
        <div class="ao-item-titles">
          <h3 class="ao-item-name">${it.recommended ? `<span class="ao-star" title="Recomendado para este PC">${svgI(P.star)}</span>` : ''}<span>${esc(displayName(it))}${displaySub(it) ? `<small class="ao-item-sub">(${esc(displaySub(it))})</small>` : ''}</span></h3>
          <div class="ao-chips">
            <span class="chip ${risk.cls}" title="${esc(risk.long)}">${esc(risk.label)}</span>
            ${it.reboot ? `<span class="chip info" title="Só vale depois de reiniciar o PC">${svgI(P.reboot)}Requer reinício</span>` : ''}
            ${lock ? `<span class="chip admin" title="Execute o SysPulse como administrador">${svgI(P.lock)}Requer administrador</span>` : ''}
            ${stateChip}
          </div>
        </div>
        ${busy ? '<span class="ao-spin" title="Aplicando…"></span>' : `<span class="ao-sw-wrap">${lock ? `<span class="ao-sw-lock" title="${esc(swTitle)}" aria-hidden="true">${svgI(P.lock)}</span>` : ''}<label class="switch${lock ? ' is-locked' : ''}" title="${esc(swTitle)}"><input type="checkbox" class="ao-toggle" ${on ? 'checked' : ''} ${dis ? 'disabled' : ''} aria-label="${esc(displayName(it))}${lock ? ' (bloqueado: requer administrador)' : ''}"><span></span></label></span>`}
      </div>
      <p class="ao-desc">${esc(it.desc || '')}</p>
      ${it.why ? `<div class="ao-why${why ? '' : ' hidden'}">${esc(it.why)}</div>` : ''}
      ${unavailable || it.note ? `<div class="ao-note${unavailable ? ' un' : ''}">${useI('i-info')}<span>${esc(it.note || 'Não disponível neste PC.')}</span></div>` : ''}
      <div class="ao-item-foot">
        <span class="ao-cur" title="Valor atual lido do sistema"><span class="ao-cur-k">Atual</span><span class="ao-cur-v selectable">${esc(it.current || '—')}</span></span>
        <span class="ao-foot-btns">
          ${it.why ? `<button class="ao-link ao-why-btn" aria-expanded="${why}">${why ? 'Ocultar' : 'Por que usar?'}${svgI(P.chevron, 'ao-chev-s')}</button>` : ''}
          ${it.backup ? `<button class="btn xs ghost ao-revert" ${busy || C.batch ? 'disabled' : ''} title="Volta exatamente ao valor salvo antes da primeira mudança">${svgI(P.undo)}<span>Reverter</span></button>` : ''}
        </span>
      </div>
    </article>`;
  }

  function renderList() {
    const host = $('#ao-list');
    if (C.err && !C.cat) {
      host.innerHTML = `<div class="card ao-empty err">${useI('i-x')}<div><b>Não foi possível carregar os ajustes</b><p>${esc(C.err)}</p></div><button class="btn" id="ao-retry">${useI('i-refresh')}<span>Tentar novamente</span></button></div>`;
      return;
    }
    if (!C.cat) {
      host.innerHTML = `<div class="ao-grid">${[0, 1, 2, 3].map(() => '<div class="ao-item ao-skel"><div class="skeleton w60"></div><div class="skeleton w40"></div><div class="skeleton w80"></div><div class="skeleton w70"></div></div>').join('')}</div>`;
      return;
    }
    const groups = orderedGroups(C.cat.groups || []);
    if (C.filter !== 'rec' && C.filter !== 'all' && !groups.some((g) => g.id === C.filter)) C.filter = 'rec';
    let html = '';
    const section = (g, list, withHead) => {
      if (!list.length) return '';
      const m = GROUP_META[g.id] || { name: g.name, icon: P.sliders };
      const onN = list.filter((it) => it.state === 'on').length;
      return `${withHead ? `<div class="ao-group-h"><span class="ao-group-ico">${svgI(m.icon)}</span><b>${esc(g.name || m.name)}</b><span class="ao-group-n">${onN}/${list.length}</span><span class="ao-group-d">${esc(g.desc || '')}</span></div>` : ''}<div class="ao-grid">${list.map(itemCard).join('')}</div>`;
    };
    if (C.filter === 'rec') {
      groups.forEach((g) => { html += section(g, (g.items || []).filter((it) => it.recommended), true); });
      if (!html) html = `<div class="card ao-empty">${svgI(P.star)}<div><b>Nenhum ajuste recomendado para este PC</b><p>Veja todos os ajustes e aplique só o que fizer sentido para você.</p></div><button class="btn" data-f="all">Ver todos</button></div>`;
      else if (!pendingRec().length) html = `<div class="ao-allset">${useI('i-check')}<span>Tudo o que recomendamos para este PC já está aplicado${items().some((it) => it.recommended && it.state !== 'on') ? ' (ou depende de administrador/indisponível)' : ''}.</span></div>${html}`;
    } else if (C.filter === 'all') {
      groups.forEach((g) => { html += section(g, g.items || [], true); });
    } else {
      const g = groups.find((x) => x.id === C.filter);
      if (g) html += `<p class="ao-group-desc">${esc(g.desc || '')}</p>${section(g, g.items || [], false)}`;
    }
    host.innerHTML = html;
  }

  function updateItem(id) {
    const it = findItem(id);
    const el = $(`#ao-list .ao-item[data-id="${cssq(id)}"]`);
    if (it && el) el.outerHTML = itemCard(it);
    renderTabs();
    renderHead();
  }

  /* =========================================================================
   * 9. Ações dos ajustes
   * ======================================================================= */
  function itemModalHtml(it, on) {
    const risk = RISK[it.risk] || RISK.low;
    return `<p>${esc(it.desc || '')}</p>
      <div class="ao-mchips"><span class="chip ${risk.cls}">${esc(risk.long)}</span>${it.reboot ? `<span class="chip info">${svgI(P.reboot)}Requer reinício</span>` : ''}</div>
      ${it.why ? `<p class="ao-mwhy">${esc(it.why)}</p>` : ''}
      <p class="ao-mnote">${!backupsOn()
        ? (on ? `Valor atual: <b>${esc(it.current || '—')}</b>. Para desfazer, desligue o ajuste: ele volta ao <b>padrão do Windows</b>.`
          : 'O ajuste volta ao <b>padrão do Windows</b>.')
        : on
          ? `Valor atual: <b>${esc(it.current || '—')}</b>. Ele é salvo como backup antes da mudança; use <b>Reverter</b> para voltar exatamente a ele.`
          : 'O ajuste volta ao <b>padrão do Windows</b>. Se houver backup, você também pode usar <b>Reverter</b> para voltar ao valor original.'}</p>`;
  }

  async function toggleItem(id, on) {
    const it = findItem(id);
    if (!it || C.busy.has(id) || C.batch || !canToggle(it)) return;
    if (it.risk === 'medium' || it.risk === 'high') {
      const ok = await confirmModal(on ? `Aplicar: ${displayName(it)}` : `Voltar ao padrão: ${displayName(it)}`, itemModalHtml(it, on),
        on ? 'Aplicar' : 'Voltar ao padrão', it.risk === 'high' && on ? 'danger' : 'primary');
      if (!ok) return;
    }
    C.busy.add(id);
    updateItem(id);
    let r;
    try { r = await call('adv_apply', id, !!on); } catch (e) { r = { ok: false, msg: errMsg(e) }; }
    C.busy.delete(id);
    if (r && r.ok !== false) {
      applyResult(it, r, on);
      toast('ok', on ? 'Ajuste aplicado' : 'Padrão do Windows restaurado', (r && r.msg) || it.name);
      if (r && r.reboot) addReboot(it.name);
    } else {
      toast('danger', on ? 'Não foi possível aplicar' : 'Não foi possível voltar ao padrão', (r && r.msg) || it.name, 6500);
    }
    updateItem(id);
    if (id === 'timer_res') renderTimer();
  }

  function applyResult(it, r, on) {
    it.state = (r && r.state) || (on ? 'on' : 'off');
    if (r && typeof r.current === 'string') it.current = r.current;
    if (it.id !== 'timer_res' && backupsOn()) it.backup = true;
  }

  async function revertItem(id) {
    const it = findItem(id);
    if (!it || C.busy.has(id) || C.batch) return;
    C.busy.add(id);
    updateItem(id);
    let r;
    try { r = await call('adv_revert', id); } catch (e) { r = { ok: false, msg: errMsg(e) }; }
    C.busy.delete(id);
    if (r && r.ok !== false) {
      if (r.state) it.state = r.state;
      if (typeof r.current === 'string') it.current = r.current;
      it.backup = false;
      toast('ok', 'Valor original restaurado', r.msg || it.name);
      if (it.reboot) addReboot(it.name);
    } else toast('danger', 'Não foi possível reverter', (r && r.msg) || it.name, 6500);
    updateItem(id);
  }

  async function applyRecommended() {
    if (C.batch) return;
    const list = pendingRec();
    if (!list.length) return;
    const blocked = items().filter((it) => it.recommended && it.state !== 'on' && !canToggle(it));
    const html = `<p>Serão aplicados, um por um, <b>${list.length} ${plural(list.length, 'ajuste recomendado', 'ajustes recomendados')}</b> que ainda estão desligados:</p>
      <ul class="ao-mlist">${list.map((it) => `<li><span>${esc(displayName(it))}</span><span class="chip ${(RISK[it.risk] || RISK.low).cls}">${esc((RISK[it.risk] || RISK.low).label)}</span>${it.reboot ? `<span class="chip info" title="Requer reinício">${svgI(P.reboot)}</span>` : ''}</li>`).join('')}</ul>
      ${blocked.length ? `<p class="ao-mnote">${blocked.length} ${plural(blocked.length, 'recomendado fica de fora', 'recomendados ficam de fora')} (indisponível ou requer administrador).</p>` : ''}
      <p class="ao-mnote">${backupsOn() ? 'Cada valor original é salvo como backup. Se quiser uma rede de segurança extra, crie antes um ponto de restauração.'
        : 'Para desfazer, desligue o ajuste (volta ao padrão do Windows). Se quiser uma rede de segurança extra, crie antes um ponto de restauração.'}</p>`;
    const ok = await confirmModal('Aplicar recomendados', html, `Aplicar ${list.length}`, 'primary', svgI(P.star));
    if (!ok) return;
    C.batch = { i: 0, n: list.length };
    renderBatch(null);
    renderList();
    renderHead();
    let okN = 0;
    const fails = [];
    let reboot = false;
    for (let i = 0; i < list.length; i++) {
      const it = list[i];
      C.batch.i = i;
      renderBatch(it.name);
      let r;
      try { r = await call('adv_apply', it.id, true); } catch (e) { r = { ok: false, msg: errMsg(e) }; }
      if (r && r.ok !== false) {
        okN++;
        applyResult(it, r, true);
        if (r.reboot) { reboot = true; addReboot(it.name); }
      } else fails.push(`${it.name}: ${(r && r.msg) || 'falhou'}`);
      updateItem(it.id);
    }
    C.batch.i = list.length;
    renderBatch(null);
    C.batch = null;
    setTimeout(() => $('#ao-batch').classList.add('hidden'), 900);
    if (fails.length) toast(okN ? 'warn' : 'danger', `${okN} de ${list.length} ${plural(list.length, 'ajuste aplicado', 'ajustes aplicados')}`, `${fails.length} ${plural(fails.length, 'falhou', 'falharam')}: ${fails.slice(0, 3).join(' · ')}${fails.length > 3 ? '…' : ''}`, 9000);
    else toast('ok', `${okN} ${plural(okN, 'ajuste aplicado', 'ajustes aplicados')}`, reboot ? 'Alguns só valem depois de reiniciar o PC.' : 'Tudo pronto; meça na aba Benchmark para comparar.', 6000);
    await loadCatalog(true);
  }

  function renderBatch(name) {
    const b = C.batch;
    const box = $('#ao-batch');
    if (!b) return;
    box.classList.remove('hidden');
    const pct = b.n ? Math.round((b.i / b.n) * 100) : 0;
    $('#ao-batch-txt').textContent = name ? `Aplicando ${b.i + 1} de ${b.n}: ${name}…` : (b.i >= b.n ? 'Concluído' : 'Preparando…');
    $('#ao-batch-pct').textContent = `${pct}%`;
    $('#ao-batch-bar').style.width = `${Math.max(3, pct)}%`;
  }

  async function createRestorePoint() {
    if (C.restoreBusy) return;
    const ok = await confirmModal('Criar ponto de restauração',
      '<p>O Windows vai criar o ponto <b>“SysPulse - antes dos ajustes”</b>. Pode levar até um minuto.</p><p class="ao-mnote">O Windows só permite um ponto a cada 24 horas por padrão; se já houver um recente, ele pode recusar.</p>',
      'Criar ponto', 'primary', svgI(P.shield));
    if (!ok) return;
    C.restoreBusy = true;
    renderHead();
    let r;
    try { r = await call('adv_create_restore_point'); } catch (e) { r = { ok: false, msg: errMsg(e) }; }
    C.restoreBusy = false;
    if (resultToast(r, 'Ponto de restauração criado', 'Não foi possível criar o ponto') && C.cat) {
      C.cat.restore = Object.assign({}, C.cat.restore, { last: new Date().toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' }).replace(',', ' às') });
    }
    renderHead();
  }

  async function revertAll() {
    const list = revertable();
    if (!list.length || C.revertBusy) return;
    const html = `<p>${backupsOn() ? `${list.length} ${plural(list.length, 'ajuste volta', 'ajustes voltam')} exatamente ao valor salvo antes da primeira mudança:`
      : `Volta todos os ajustes aplicados ao padrão do Windows (${list.length}):`}</p>
      <ul class="ao-mlist">${list.slice(0, 10).map((it) => `<li><span>${esc(displayName(it))}</span></li>`).join('')}${list.length > 10 ? `<li class="more">e mais ${list.length - 10}…</li>` : ''}</ul>
      <p class="ao-mnote">Alguns podem exigir reinicialização para voltar por completo.</p>`;
    const ok = await confirmModal('Reverter tudo', html, `Reverter ${list.length}`, 'danger', svgI(P.undo));
    if (!ok) return;
    C.revertBusy = true;
    renderHead();
    let r;
    try { r = await call('adv_revert_all'); } catch (e) { r = { ok: false, msg: errMsg(e) }; }
    C.revertBusy = false;
    const errs = r && Array.isArray(r.errors) ? r.errors : [];
    if (r && (r.ok !== false || (errs.length && isNum(r.count)))) {
      if (errs.length) toast('warn', `${isNum(r.count) ? r.count : 0} ${plural(isNum(r.count) ? r.count : 0, 'revertido', 'revertidos')}, ${errs.length} com erro`, errs.slice(0, 3).map(String).join(' · '), 9000);
      else { const n = isNum(r.count) ? r.count : list.length; toast('ok', 'Tudo revertido', r.msg || `${n} ${plural(n, 'ajuste voltou', 'ajustes voltaram')} ao ${backupsOn() ? 'valor original' : 'padrão do Windows'}.`, 5000); }
      if (list.some((it) => it.reboot)) addReboot('Reversão de ajustes');
    } else toast('danger', 'Não foi possível reverter', (r && r.msg) || '', 6500);
    await loadCatalog(true);
  }

  async function elevate() {
    try {
      const r = await call('relaunch_as_admin');
      if (r && r.msg) toast(r.ok ? 'ok' : 'warn', r.ok ? 'Reabrindo como administrador…' : 'Elevação', r.msg);
    } catch (e) { toast('danger', 'Erro', errMsg(e)); }
  }

  async function openTool(id) {
    try {
      const r = await call('adv_open_tool', id);
      if (r && r.ok === false) toast('danger', 'Não foi possível abrir', r.msg || id);
      else toast('info', 'Abrindo no navegador', (r && r.msg) || 'Página oficial de download.', 3000);
    } catch (e) { toast('danger', 'Não foi possível abrir', errMsg(e)); }
  }

  /* =========================================================================
   * 10. Resolução do timer 0,5 ms (Timer Resolution)
   * ======================================================================= */
  function timerHeld() {
    const t = D.last && D.last.timer;
    if (t && typeof t.held === 'boolean') return t.held;
    const it = findItem('timer_res');
    return !!(it && it.state === 'on');
  }
  function syncTimerFromCatalog() {
    /* se o backend informar o estado do autostart (no item ou no diagnóstico), ele prevalece */
    const it = findItem('timer_res');
    if (it && typeof it.autostart === 'boolean') { TM.auto = it.autostart; lsSet(LS_AUTOSTART, TM.auto ? '1' : '0'); }
  }

  function renderTimer() {
    const t = (D.last && D.last.timer) || {};
    const it = findItem('timer_res');
    const held = timerHeld();
    setText($('#ao-timer-cur'), isNum(t.current_ms) ? fmtMs(t.current_ms) : '—');
    setText($('#ao-timer-range'), `mín ${fmtMs(t.min_ms)} ms · máx ${fmtMs(t.max_ms)} ms`);
    const cur = isNum(t.current_ms) ? t.current_ms : null;
    setCls($('#ao-timer'), `ao-timer${held ? ' held' : ''}${cur != null && cur <= 0.55 ? ' fine' : ''}`);
    $('#ao-timer-held').classList.toggle('hidden', !held);
    if (D.last && typeof t.autostart === 'boolean' && t.autostart !== TM.auto) { TM.auto = t.autostart; lsSet(LS_AUTOSTART, TM.auto ? '1' : '0'); }
    const sw = $('#ao-timer-toggle');
    const unavailable = (it && it.available === false) || (C.cat && !it);
    sw.checked = held;
    sw.disabled = TM.busy || unavailable || (it ? C.busy.has(it.id) : false) || !!C.batch;
    sw.closest('label').title = unavailable ? ((it && it.note) || 'Indisponível nesta versão do SysPulse') : held ? 'Liberar o timer (volta ao padrão do Windows)' : 'Manter o timer em 0,5 ms enquanto o SysPulse estiver aberto';
    const auto = $('#ao-timer-auto');
    auto.checked = TM.auto;
    auto.disabled = TM.busy;
    const mb = $('#ao-timer-measure');
    mb.disabled = TM.measuring;
    mb.classList.toggle('spinning', TM.measuring);
    renderMeasures();
  }

  function renderMeasures() {
    const host = $('#ao-measures');
    const row = (key, label) => {
      const m = TM.res[key];
      if (!m) return '';
      return `<div class="ao-measure ${key}"><span class="ao-measure-k">${esc(label)}</span><span>Sleep(1) real: média <b>${fmtN(m.avg_ms, 2)} ms</b> · p99 <b>${fmtN(m.p99_ms, 2)} ms</b></span></div>`;
    };
    const html = (row('off', 'Padrão') + row('on', '0,5 ms')) ||
      '<span class="ao-measure-empty">Meça com o timer desligado e depois ligado para comparar o Sleep(1) real.</span>';
    if (host.__h !== html) { host.__h = html; host.innerHTML = html; }
  }

  async function setTimer(on) {
    const it = findItem('timer_res');
    if (TM.busy || C.batch || (it && C.busy.has('timer_res'))) { renderTimer(); return; }
    TM.busy = true;
    renderTimer();
    let r;
    try { r = await call('adv_apply', 'timer_res', !!on); } catch (e) { r = { ok: false, msg: errMsg(e) }; }
    TM.busy = false;
    if (r && r.ok !== false) {
      if (it) applyResult(it, r, on);
      if (D.last && D.last.timer) {
        D.last.timer.held = !!on;
        if (on) D.last.timer.current_ms = isNum(D.last.timer.min_ms) ? D.last.timer.min_ms : 0.5;
      }
      toast('ok', on ? 'Timer em 0,5 ms' : 'Timer liberado', (r && r.msg) || (on ? 'Vale enquanto o SysPulse estiver aberto.' : 'O Windows volta à resolução padrão.'));
    } else toast('danger', 'Não foi possível alterar o timer', (r && r.msg) || '', 6500);
    if (it) updateItem('timer_res');
    renderTimer();
    if (isActive()) { clearTimeout(D.timer); D.timer = setTimeout(pollDiag, 300); }
  }

  async function setAutostart(on) {
    TM.busy = true;
    renderTimer();
    let r;
    try { r = await call('adv_timer_autostart', !!on); } catch (e) { r = { ok: false, msg: errMsg(e) }; }
    TM.busy = false;
    if (r && r.ok !== false) {
      TM.auto = !!on;
      lsSet(LS_AUTOSTART, TM.auto ? '1' : '0');
      toast('ok', on ? 'Timer 0,5 ms ao abrir' : 'Ativação automática desligada', on ? 'O SysPulse vai pedir 0,5 ms sempre que abrir.' : 'O timer só muda quando você ligar o interruptor.');
    } else toast('danger', 'Não foi possível salvar', (r && r.msg) || '', 6000);
    renderTimer();
  }

  async function measureTimer() {
    if (TM.measuring) return;
    TM.measuring = true;
    renderTimer();
    const key = timerHeld() ? 'on' : 'off';
    try {
      const r = await call('adv_timer_measure');
      if (!r || !isNum(r.avg_ms)) throw new Error((r && r.msg) || 'Resposta inválida do SysPulse.');
      TM.res[key] = { avg_ms: r.avg_ms, p99_ms: r.p99_ms, min_ms: r.min_ms, max_ms: r.max_ms, resolution_ms: r.resolution_ms };
      ssSet(SS_MEASURE, JSON.stringify(TM.res));
    } catch (e) { toast('danger', 'Não foi possível medir', errMsg(e), 6000); }
    TM.measuring = false;
    renderTimer();
  }

  /* =========================================================================
   * 11. Diagnóstico (polling só com a página visível)
   * ======================================================================= */
  function startDiag() {
    if (!isActive() || document.hidden) return;
    if (D.timer || D.inflight) return;
    pollDiag();
  }
  function stopDiag() { clearTimeout(D.timer); D.timer = null; }

  async function pollDiag() {
    clearTimeout(D.timer);
    D.timer = null;
    if (!isActive() || document.hidden || D.inflight) return;
    D.inflight = true;
    let r = null;
    let err = null;
    try {
      r = await call('adv_diagnostics');
      if (!r || typeof r !== 'object') throw new Error('Resposta inválida do SysPulse.');
    } catch (e) { err = errMsg(e); }
    D.inflight = false;
    if (err) {
      D.err = err;
    } else {
      D.err = null;
      D.last = r;
      D.dpc.push(isNum(r.dpc_pct) ? r.dpc_pct : null);
      D.isr.push(isNum(r.isr_pct) ? r.isr_pct : null);
      if (D.dpc.length > SPARK_N) D.dpc.shift();
      if (D.isr.length > SPARK_N) D.isr.shift();
    }
    renderDiag();
    if (isActive() && !document.hidden) D.timer = setTimeout(pollDiag, err ? DIAG_MS * 3 : DIAG_MS);
  }

  const LVL = (v) => (!isNum(v) ? '' : v < 1 ? 'good' : v <= 3 ? 'warn' : 'bad');
  function boolTxt(v) { return v === true ? 'Ativado' : v === false ? 'Desativado' : 'Desconhecido'; }

  function renderDiag() {
    const d = D.last || {};
    const errBox = $('#ao-diag-err');
    errBox.classList.toggle('hidden', !D.err);
    if (D.err) setText(errBox, `Diagnóstico indisponível: ${D.err}`);
    const live = $('#ao-live');
    setCls(live, D.err ? 'chip danger' : 'chip live');
    const liveH = D.err ? `${useI('i-x')}Sem dados` : '<i class="dot"></i>Ao vivo · 2 s';
    if (live.__h !== liveH) { live.__h = liveH; live.innerHTML = liveH; }

    const meter = (id, v) => {
      const box = $(id);
      setCls(box, `ao-meter ${LVL(v)}`);
      setText($('.ao-meter-v', box), isNum(v) ? `${fmtN(v, 2)}%` : '—');
      const w = isNum(v) ? `${clamp(v / 5, 0, 1) * 100}%` : '0%';
      const bar = $('.ao-meter-bar i', box);
      if (bar.__w !== w) { bar.__w = w; bar.style.width = w; }
    };
    meter('#ao-m-dpc', d.dpc_pct);
    meter('#ao-m-isr', d.isr_pct);

    const tile = (id, v, lvl) => {
      const box = $(id);
      setText($('.ao-tile-v', box), fmtN(v, 0));
      setCls(box, `ao-tile${lvl ? ` ${lvl}` : ''}`);
    };
    tile('#ao-t-dpcr', d.dpc_rate);
    tile('#ao-t-isrr', d.isr_rate);
    tile('#ao-t-hf', d.hard_faults_s, isNum(d.hard_faults_s) && d.hard_faults_s > 50 ? 'warn' : '');
    tile('#ao-t-ctx', d.ctx_switch_s);

    const st = (id, txt, cls) => {
      const b = $(`${id} b`);
      setText(b, txt);
      setCls(b, cls || '');
      if (b.title !== txt) b.title = txt;
    };
    const plan = d.power_plan && d.power_plan.name;
    st('#ao-s-plan', plan || '—', plan && /economia|power saver/i.test(plan) ? 'text-warn' : '');
    st('#ao-s-hags', boolTxt(d.hags), d.hags === true ? 'text-accent' : '');
    st('#ao-s-gm', boolTxt(d.game_mode), d.game_mode === true ? 'text-accent' : '');
    st('#ao-s-mc', boolTxt(d.mem_compression));
    st('#ao-s-trim', d.trim === true ? 'Ativo' : d.trim === false ? 'Desativado' : 'Desconhecido', d.trim === true ? 'text-ok' : d.trim === false ? 'text-danger' : '');
    st('#ao-s-pf', d.pagefile || '—');

    /* mantém o card "Resolução do timer 0,5 ms" coerente com o estado real informado pelo diagnóstico */
    const tri = findItem('timer_res');
    if (tri && d.timer && typeof d.timer.held === 'boolean' && (tri.state === 'on') !== d.timer.held && !C.busy.has('timer_res') && !TM.busy) {
      tri.state = d.timer.held ? 'on' : 'off';
      updateItem('timer_res');
    }
    renderTimer();
    requestAnimationFrame(drawSpark);
    renderMsi(false);
  }

  /* sparkline DPC% / ISR% no estilo dos gráficos do painel */
  function hexA(hex, a) {
    const n = parseInt(hex.slice(1), 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
  }
  function drawSpark() {
    const cv = $('#ao-spark');
    if (!cv || !isActive()) return;
    const W = D.sparkW, H = D.sparkH;
    if (!W || !H) return;
    const dpr = window.devicePixelRatio || 1;
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
      cv.width = Math.round(W * dpr);
      cv.height = Math.round(H * dpr);
    }
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const L = 4, R = 6, T = 16, B = 4;
    const pw = W - L - R, ph = H - T - B;
    let mx = 0;
    D.dpc.concat(D.isr).forEach((v) => { if (isNum(v) && v > mx) mx = v; });
    const max = Math.max(1.2, mx * 1.2);
    const Y = (v) => T + ph - clamp(v / max, 0, 1) * ph;

    ctx.lineWidth = 1;
    ctx.strokeStyle = 'rgba(255,255,255,0.05)';
    for (let i = 1; i <= 3; i++) {
      const y = Math.round(T + (ph * i) / 4) + 0.5;
      ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(L + pw, y); ctx.stroke();
    }
    [[1, '#fbbf24'], [3, '#f87171']].forEach(([v, c]) => {
      if (v > max) return;
      const y = Math.round(Y(v)) + 0.5;
      ctx.strokeStyle = hexA(c, 0.45);
      ctx.setLineDash([4, 4]);
      ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(L + pw, y); ctx.stroke();
      ctx.setLineDash([]);
    });

    const series = [[D.dpc, '#22d3ee'], [D.isr, '#a78bfa']];
    const step = pw / (SPARK_N - 1);
    series.forEach(([data, color]) => {
      const n = data.length;
      if (n < 2) return;
      const x0 = L + pw - (n - 1) * step;
      const pts = [];
      for (let i = 0; i < n; i++) pts.push([x0 + i * step, Y(isNum(data[i]) ? data[i] : 0)]);
      const g = ctx.createLinearGradient(0, T, 0, T + ph);
      g.addColorStop(0, hexA(color, 0.3));
      g.addColorStop(1, hexA(color, 0));
      ctx.beginPath();
      ctx.moveTo(pts[0][0], T + ph);
      pts.forEach((p) => ctx.lineTo(p[0], p[1]));
      ctx.lineTo(pts[n - 1][0], T + ph);
      ctx.closePath();
      ctx.fillStyle = g;
      ctx.fill();
      ctx.beginPath();
      pts.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      ctx.stroke();
      const [lx, ly] = pts[n - 1];
      ctx.save();
      ctx.shadowColor = color;
      ctx.shadowBlur = 10;
      ctx.fillStyle = color;
      ctx.beginPath(); ctx.arc(lx, ly, 2.6, 0, Math.PI * 2); ctx.fill();
      ctx.restore();
    });
    ctx.fillStyle = '#8a97ad';
    ctx.font = '11px "Segoe UI Variable", "Segoe UI", system-ui, sans-serif';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'top';
    ctx.fillText(`${fmtN(max, max < 10 ? 1 : 0)}%`, L + pw, 1);
    if (D.dpc.length < 2) {
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillStyle = '#5f6b80';
      ctx.fillText(D.err ? 'Sem dados' : 'Coletando amostras…', L + pw / 2, T + ph / 2);
    }
  }

  /* =========================================================================
   * 12. MSI
   * ======================================================================= */
  function renderMsi(force) {
    const body = $('#ao-msi-body');
    const list = D.last && Array.isArray(D.last.msi) ? D.last.msi : null;
    const key = JSON.stringify([list, D.err && !D.last ? D.err : '', [...D.msiBusy], C.cat ? C.cat.admin : null]);
    if (!force && key === D.msiKey) return;
    D.msiKey = key;
    if (!list) {
      body.innerHTML = `<tr class="ao-msi-empty"><td colspan="5">${D.err && !D.last ? `Não foi possível ler os dispositivos: ${esc(D.err)}` : 'Carregando dispositivos…'}</td></tr>`;
      return;
    }
    if (!list.length) {
      body.innerHTML = '<tr class="ao-msi-empty"><td colspan="5">Nenhum dispositivo PCI de vídeo, rede, armazenamento ou USB encontrado.</td></tr>';
      return;
    }
    const noAdmin = C.cat && C.cat.admin === false;
    body.innerHTML = list.map((d) => {
      const cls = MSI_CLS[String(d.cls || '').toLowerCase()] || d.cls || '—';
      const chip = d.msi === true ? '<span class="chip ok">Sim</span>' : d.msi === false ? '<span class="chip warn">Não</span>' : '<span class="chip" title="Não foi possível ler (requer administrador ou o driver não informa)">Desconhecido</span>';
      const busy = D.msiBusy.has(d.instance);
      /* somente leitura (ex.: controladora do disco do sistema): mostra o motivo e trava o interruptor */
      const ro = !!(d.read_only || d.readonly);
      const roWhy = ro ? String(d.reason || d.readonly_reason || 'Somente leitura neste PC.') : '';
      const dis = busy || noAdmin || d.msi == null || ro;
      const tip = ro ? `Somente leitura: ${roWhy}` : noAdmin ? 'Execute como administrador para alterar' : d.msi == null ? 'Estado desconhecido' : d.msi ? 'Desativar MSI' : 'Ativar MSI';
      return `<tr data-inst="${esc(d.instance)}"${ro ? ' class="ro"' : ''}>
        <td class="ao-msi-name" title="${esc(`${d.name}\n${d.instance}`)}">${esc(d.name || '—')}${ro ? `<small class="ao-msi-ro">${svgI(P.lock)}<span>${esc(roWhy)}</span></small>` : ''}</td>
        <td class="ao-msi-cls">${esc(cls)}</td>
        <td>${chip}</td>
        <td class="num">${isNum(d.limit) ? fmtN(d.limit) : '<span class="text-muted">—</span>'}</td>
        <td class="ao-msi-sw">${busy ? '<span class="ao-spin"></span>' : `<label class="switch" title="${esc(tip)}"><input type="checkbox" class="ao-msi-toggle" ${d.msi ? 'checked' : ''} ${dis ? 'disabled' : ''} aria-label="MSI em ${esc(d.name)}"><span></span></label>`}</td>
      </tr>`;
    }).join('');
  }

  async function toggleMsi(instance, on) {
    const list = (D.last && D.last.msi) || [];
    const d = list.find((x) => x.instance === instance);
    if (!d || D.msiBusy.has(instance) || d.read_only || d.readonly) return;
    const html = `<p>${on ? 'Ativar' : 'Desativar'} o modo MSI em <b>${esc(d.name)}</b>?</p>
      <div class="ao-mchips"><span class="chip risk-medium">Risco médio</span><span class="chip info">${svgI(P.reboot)}Requer reinício</span></div>
      <p class="ao-mnote">Se o dispositivo parar de funcionar após reiniciar, desligue este interruptor${backupsOn() ? '' : ' (o valor é apagado e o dispositivo volta ao padrão do driver)'} ou use o <b>modo de segurança</b> do Windows para desfazer.</p>
      <span class="mono">${esc(d.instance)}</span>`;
    const ok = await confirmModal(on ? 'Ativar modo MSI' : 'Desativar modo MSI', html, on ? 'Ativar MSI' : 'Desativar MSI', 'warn', svgI(P.chip));
    if (!ok) return;
    D.msiBusy.add(instance);
    renderMsi(true);
    let r;
    try { r = await call('adv_msi_set', instance, !!on); } catch (e) { r = { ok: false, msg: errMsg(e) }; }
    D.msiBusy.delete(instance);
    if (r && r.ok !== false) {
      d.msi = !!on;
      toast('ok', `MSI ${on ? 'ativado' : 'desativado'}`, r.msg || d.name);
      addReboot(`MSI: ${d.name}`);
    } else toast('danger', 'Não foi possível alterar o MSI', (r && r.msg) || d.name, 6500);
    renderMsi(true);
  }

  /* =========================================================================
   * 13. Apps pré-instalados (carregados ao abrir)
   * ======================================================================= */
  async function loadAppx() {
    if (X.loading) return;
    X.loading = true;
    X.err = null;
    renderAppx();
    try {
      const r = await call('adv_appx_list');
      if (!Array.isArray(r)) throw new Error((r && r.msg) || 'Resposta inválida do SysPulse.');
      X.appx = r;
    } catch (e) { X.err = errMsg(e); }
    X.loading = false;
    renderAppx();
  }

  function renderAppx() {
    const host = $('#ao-appx-body');
    const n = $('#ao-appx-n');
    if (X.loading && !X.appx) {
      host.innerHTML = `<div class="ao-appx-grid">${[0, 1, 2, 3].map(() => '<div class="ao-app ao-skel"><div class="skeleton w60"></div><div class="skeleton w80"></div></div>').join('')}</div>`;
      return;
    }
    if (X.err) {
      host.innerHTML = `<div class="ao-empty inline err">${useI('i-x')}<div><b>Não foi possível listar os apps</b><p>${esc(X.err)}</p></div><button class="btn xs" id="ao-appx-retry">${useI('i-refresh')}<span>Tentar novamente</span></button></div>`;
      return;
    }
    if (!X.appx) { host.innerHTML = ''; return; }
    const inst = X.appx.filter((a) => a.installed);
    n.textContent = `${inst.length} ${plural(inst.length, 'instalado', 'instalados')}`;
    n.className = inst.length ? 'chip info' : 'chip ok';
    if (!X.appx.length) { host.innerHTML = '<p class="ao-card-sub">Nenhum app da lista encontrado.</p>'; return; }
    const sorted = X.appx.slice().sort((a, b) => (b.installed - a.installed) || String(a.name).localeCompare(String(b.name), 'pt-BR'));
    host.innerHTML = `<p class="ao-card-sub">Lista curada de apps dispensáveis. Store, Calculadora, Fotos, Terminal, drivers e componentes do sistema nunca aparecem aqui. A remoção vale só para o seu usuário.</p>
      <div class="ao-appx-grid">${sorted.map((a) => {
        const busy = X.busy.has(a.id);
        return `<div class="ao-app${a.installed ? '' : ' gone'}" data-id="${esc(a.id)}">
          <div class="ao-app-main"><b>${esc(a.name)}</b><p>${esc(a.desc || '')}</p><span class="mono" title="${esc(a.package || '')}">${esc(a.package || '')}</span></div>
          ${a.installed
            ? `<button class="btn xs danger ao-app-rm" ${busy ? 'disabled' : ''}>${busy ? '<span class="ao-spin"></span>' : useI('i-trash')}<span>${busy ? 'Removendo…' : 'Remover'}</span></button>`
            : '<span class="chip">Não instalado</span>'}
        </div>`;
      }).join('')}</div>`;
  }

  async function removeAppx(id) {
    const a = (X.appx || []).find((x) => x.id === id);
    if (!a || X.busy.has(id)) return;
    const ok = await confirmModal(`Remover ${a.name}`,
      `<p>Remover <b>${esc(a.name)}</b> da sua conta de usuário?</p><p class="ao-mnote">Pode ser reinstalado pela <b>Microsoft Store</b> a qualquer momento.</p><span class="mono">${esc(a.package || '')}</span>`,
      'Remover', 'danger', useI('i-trash'));
    if (!ok) return;
    X.busy.add(id);
    renderAppx();
    let r;
    try { r = await call('adv_appx_remove', id); } catch (e) { r = { ok: false, msg: errMsg(e) }; }
    X.busy.delete(id);
    if (resultToast(r, 'App removido', 'Não foi possível remover')) a.installed = false;
    renderAppx();
  }

  /* =========================================================================
   * 14. Eventos
   * ======================================================================= */
  function initPage() {
    const sec = $('#page-advanced');
    if (!sec) return;
    $('#ao-restore', sec).addEventListener('click', createRestorePoint);
    $('#ao-revert-all', sec).addEventListener('click', revertAll);
    $('#ao-elevate', sec).addEventListener('click', elevate);
    $('#ao-keep-toggle', sec).addEventListener('change', (e) => setKeep(e.target.checked));
    $('#ao-prof-exp', sec).addEventListener('click', () => profileCall('profile_export', 'Perfil exportado'));
    $('#ao-prof-imp', sec).addEventListener('click', () => profileCall('profile_import', 'Perfil importado'));
    loadKeep();
    watchProfile();
    $('#ao-apply-rec', sec).addEventListener('click', applyRecommended);
    $('#ao-reload', sec).addEventListener('click', () => loadCatalog(!!C.cat));
    $('#ao-open-bench', sec).addEventListener('click', () => openPage('bench'));
    $('#ao-timer-toggle', sec).addEventListener('change', (e) => { const on = e.target.checked; e.target.checked = !on; setTimer(on); });
    $('#ao-timer-auto', sec).addEventListener('change', (e) => { const on = e.target.checked; e.target.checked = !on; setAutostart(on); });
    $('#ao-timer-measure', sec).addEventListener('click', measureTimer);

    sec.addEventListener('click', (e) => {
      const tool = e.target.closest('[data-tool]');
      if (tool) { openTool(tool.dataset.tool); return; }
      const f = e.target.closest('[data-f]');
      if (f) {
        C.filter = f.dataset.f;
        lsSet(LS_FILTER, C.filter);
        renderTabs();
        renderList();
        return;
      }
      if (e.target.closest('#ao-retry')) { loadCatalog(); return; }
      if (e.target.closest('#ao-appx-retry')) { loadAppx(); return; }
      const card = e.target.closest('.ao-item[data-id]');
      if (card) {
        const id = card.dataset.id;
        if (e.target.closest('.ao-why-btn')) {
          if (C.why.has(id)) C.why.delete(id); else C.why.add(id);
          updateItem(id);
          return;
        }
        if (e.target.closest('.ao-revert')) { revertItem(id); return; }
      }
      const rm = e.target.closest('.ao-app-rm');
      if (rm) { const app = rm.closest('.ao-app[data-id]'); if (app) removeAppx(app.dataset.id); }
    });

    sec.addEventListener('change', (e) => {
      const t = e.target;
      if (t.classList.contains('ao-toggle')) {
        const card = t.closest('.ao-item[data-id]');
        const on = t.checked;
        t.checked = !on; /* só muda de verdade depois do resultado */
        if (card) toggleItem(card.dataset.id, on);
      } else if (t.classList.contains('ao-msi-toggle')) {
        const tr = t.closest('tr[data-inst]');
        const on = t.checked;
        t.checked = !on;
        if (tr) toggleMsi(tr.dataset.inst, on);
      }
    });

    const appx = $('#ao-appx', sec);
    appx.addEventListener('toggle', () => { if (appx.open && !X.appx && !X.loading) loadAppx(); });

    const cv = $('#ao-spark', sec);
    if (window.ResizeObserver) {
      new ResizeObserver((ents) => {
        const r = ents[0].contentRect;
        D.sparkW = r.width; D.sparkH = r.height;
        drawSpark();
      }).observe(cv);
    }

    window.addEventListener('keydown', (e) => {
      if (e.key === 'F5' && isActive()) { loadCatalog(!!C.cat); if (X.appx) loadAppx(); }
    });

    renderAll();
    renderDiag();
  }

  /* =========================================================================
   * 15. Boot
   * ======================================================================= */
  function boot() {
    inject();
    initNav();
    initPage();
    initBackend();
    ready.then(() => { if (isActive()) { if (!C.loaded && !C.loading) loadCatalog(); startDiag(); } });
    window.SysPulseAdvanced = { open: activate, reload: () => loadCatalog(!!C.cat), get mock() { return isMock; } };
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();

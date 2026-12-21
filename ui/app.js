/* SysPulse – lógica do front-end (pywebview / WebView2)
 * ES2020, sem módulos, sem bibliotecas. Segue CONTRACT.md.
 */
(function () {
  'use strict';

  /* =========================================================================
   * 1. Helpers básicos
   * ======================================================================= */
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const pad2 = (n) => String(n).padStart(2, '0');

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function setText(sel, text) {
    const el = typeof sel === 'string' ? $(sel) : sel;
    if (el && el.textContent !== String(text)) el.textContent = text;
  }

  function hashHue(str) {
    let h = 0;
    const s = String(str || '');
    for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
    return Math.abs(h) % 360;
  }

  function picoStyle(name) {
    return `--c:hsl(${hashHue(name)} 70% 55%)`;
  }

  function pico(name) {
    const ch = (String(name || '?').trim()[0] || '?').toUpperCase();
    return `<span class="pico" style="${picoStyle(name)}">${esc(ch)}</span>`;
  }

  function rgba(hex, a) {
    const h = hex.replace('#', '');
    const n = parseInt(h.length === 3 ? h.split('').map((c) => c + c).join('') : h, 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
  }

  function show(el) {
    if (!el) return;
    el.classList.remove('hidden');
    el.removeAttribute('hidden');
  }

  function hide(el) {
    if (!el) return;
    el.classList.add('hidden');
    el.setAttribute('hidden', '');
  }

  function isTyping() {
    const a = document.activeElement;
    if (!a) return false;
    const t = a.tagName;
    return t === 'INPUT' || t === 'TEXTAREA' || t === 'SELECT' || a.isContentEditable;
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (e) { /* fallback abaixo */ }
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
      return true;
    } catch (e) {
      return false;
    }
  }

  /* =========================================================================
   * 2. Formatadores (pt-BR)
   * ======================================================================= */
  const UNITS = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];

  /* Intl.NumberFormat em cache: toLocaleString(…, opções) cria um formatador novo a cada chamada
     (~20–40 µs); com centenas de células por atualização isso pesava. Saída idêntica. */
  const NUM_FMT = {};
  const numFmt = (d) => NUM_FMT[d] || (NUM_FMT[d] = new Intl.NumberFormat('pt-BR', { minimumFractionDigits: d, maximumFractionDigits: d }));
  const INT_FMT = new Intl.NumberFormat('pt-BR');
  /* Intl.Collator em cache: equivale a localeCompare(b, 'pt-BR', opções), sem recriar o colador */
  const COLL_BASE = new Intl.Collator('pt-BR', { sensitivity: 'base' });
  const COLL = new Intl.Collator('pt-BR');

  function fmtNum(n, dec) {
    const d = dec == null ? 1 : dec;
    return numFmt(d).format(Number(n) || 0);
  }

  function fmtBytes(b, dec) {
    let v = Math.abs(Number(b) || 0);
    let i = 0;
    while (v >= 1024 && i < UNITS.length - 1) { v /= 1024; i++; }
    const d = i === 0 ? 0 : (dec == null ? 1 : dec);
    return (b < 0 ? '-' : '') + fmtNum(v, d) + ' ' + UNITS[i];
  }

  const fmtRate = (b) => fmtBytes(b) + '/s';
  const fmtInt = (n) => INT_FMT.format(Math.round(Number(n) || 0));
  const fmtPct = (p, dec) => fmtNum(p, dec == null ? 0 : dec) + '%';
  /* "1 arquivo" / "2 arquivos" (número já formatado em pt-BR) */
  const plural = (n, sing, plur) => `${fmtInt(n)} ${Math.round(Math.abs(Number(n) || 0)) === 1 ? sing : plur}`;
  /* temperatura: "57 °C"; sem leitura → "—" (nunca "0°C") */
  const fmtTemp = (t) => (t == null || t === '' || isNaN(Number(t)) ? '—' : `${Math.round(Number(t))} °C`);

  function fmtUptime(s) {
    s = Math.max(0, Math.floor(Number(s) || 0));
    const d = Math.floor(s / 86400);
    const h = Math.floor((s % 86400) / 3600);
    const m = Math.floor((s % 3600) / 60);
    return (d > 0 ? `${d}d ` : '') + `${pad2(h)}h ${pad2(m)}m`;
  }

  function fmtGHz(mhz) {
    if (mhz == null || isNaN(mhz)) return '—';
    return fmtNum(mhz / 1000, 1) + ' GHz';
  }

  function fmtMB(mb) {
    return fmtBytes((Number(mb) || 0) * 1024 * 1024);
  }

  function fmtSecs(s) {
    s = Number(s) || 0;
    if (s < 60) return fmtNum(s, 1) + ' s';
    if (s < 3600) return `${Math.floor(s / 60)}m ${pad2(Math.floor(s % 60))}s`;
    return `${Math.floor(s / 3600)}h ${pad2(Math.floor((s % 3600) / 60))}m`;
  }

  /* =========================================================================
   * 3. Estado global
   * ======================================================================= */
  const HIST_N = 90;
  const state = {
    page: 'dashboard',
    mock: false,
    isAdmin: false,
    username: '',
    ov: null,
    sys: null,
    prevOv: null,
    ctxRate: 0,
    hist: { cpu: [], mem: [], gpu: [], rx: [], tx: [], dr: [], dw: [] },
    procs: [],
    procsAt: 0,
    procSort: { key: 'cpu', dir: 'desc' },
    procSearch: '',
    procFilter: 'all',
    procPaused: false,
    selectedPid: null,
    details: null,
    conns: [],
    netSearch: '',
    ifaces: [],
    ifacePrev: {},
    services: [],
    svcSearch: '',
    svcFilter: 'all',
    startup: [],
    clean: { items: [], isAdmin: false, scanned: false, running: false },
    boot: null,
    ctxPid: null,
  };

  /* =========================================================================
   * 4. Toasts e modal
   * ======================================================================= */
  const TOAST_ICON = { ok: 'i-check', warn: 'i-warn', danger: 'i-x', info: 'i-info' };
  const TOAST_TITLE = { ok: 'Concluído', warn: 'Atenção', danger: 'Erro', info: 'Informação' };

  /* ícone do sprite SVG definido no index.html (<symbol id="i-…">) */
  function icon(name, cls) {
    return `<svg${cls ? ` class="${cls}"` : ''} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><use href="#${name}"/></svg>`;
  }

  /* Todo toast some sozinho (ms; ao passar o mouse pausa e some 1,2 s depois de sair).
   * action opcional: { label, onClick } → botão no toast (ex.: "Cancelar" o desligamento). */
  function toast(msg, type, ms, title, action) {
    type = TOAST_ICON[type] ? type : 'info';
    ms = ms == null ? 3200 : ms;
    const host = $('#toasts');
    if (!host) return null;
    while (host.children.length >= 5) removeToast(host.firstElementChild, true);
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.setAttribute('role', type === 'danger' ? 'alert' : 'status');
    el.innerHTML = `${icon(TOAST_ICON[type])}<div class="msg"><b>${esc(title || TOAST_TITLE[type])}</b>${esc(msg)}${action ? `<div class="toast-actions"><button type="button" class="btn xs toast-act">${esc(action.label)}</button></div>` : ''}</div><button class="close" title="Fechar" aria-label="Fechar">${icon('i-x')}</button>`;
    $('.close', el).addEventListener('click', () => removeToast(el));
    if (action) {
      $('.toast-act', el).addEventListener('click', () => {
        removeToast(el);
        try { action.onClick(); } catch (e) { /* ignore */ }
      });
    }
    el.addEventListener('mouseenter', () => clearTimeout(el._timer));
    el.addEventListener('mouseleave', () => { el._timer = setTimeout(() => removeToast(el), 1200); });
    host.appendChild(el);
    el._timer = setTimeout(() => removeToast(el), ms);
    return el;
  }

  function removeToast(el, now) {
    if (!el || el._removing) return;
    el._removing = true;
    clearTimeout(el._timer);
    if (now) { el.remove(); return; }
    el.classList.add('out');
    setTimeout(() => el.remove(), 250);
  }

  let modalResolve = null;

  /* opts.danger → botão vermelho e foco inicial em Cancelar (Enter só confirma com o foco no botão OK);
   * opts.strong → diálogo de perigo reforçado (borda vermelha + ícone de alerta), para ações que
   * podem travar ou reiniciar o Windows. */
  function confirm(title, bodyHtml, opts) {
    opts = opts || {};
    const overlay = $('#modal');
    if (!overlay) return Promise.resolve(window.confirm(title));
    closeModal(false);
    const danger = !!(opts.danger || opts.strong);
    const modal = $('.modal', overlay);
    if (modal) {
      modal.classList.toggle('danger', danger);
      modal.classList.toggle('strong', !!opts.strong);
    }
    const h = $('#modal-title');
    if (h) h.innerHTML = (opts.strong ? icon('i-warn') : '') + esc(title);
    const body = $('#modal-body');
    if (body) body.innerHTML = bodyHtml || '';
    const actions = $('#modal-actions');
    if (actions) {
      actions.innerHTML = '';
      const cancel = document.createElement('button');
      cancel.type = 'button';
      cancel.className = 'btn ghost';
      cancel.dataset.modal = 'cancel';
      cancel.textContent = opts.cancelLabel || 'Cancelar';
      cancel.addEventListener('click', () => closeModal(false));
      const ok = document.createElement('button');
      ok.type = 'button';
      ok.className = 'btn ' + (danger ? 'danger' : 'primary');
      ok.dataset.modal = 'ok';
      ok.textContent = opts.okLabel || 'Confirmar';
      ok.addEventListener('click', () => closeModal(true));
      actions.append(cancel, ok);
      setTimeout(() => (danger ? cancel : ok).focus(), 30);
    }
    show(overlay);
    return new Promise((resolve) => { modalResolve = resolve; });
  }

  function closeModal(result) {
    const overlay = $('#modal');
    if (overlay) {
      hide(overlay);
      /* o #modal é compartilhado com extras/advisor/advanced: não deixa o estilo de perigo para eles */
      const modal = $('.modal', overlay);
      if (modal) modal.classList.remove('danger', 'strong');
    }
    if (modalResolve) {
      const r = modalResolve;
      modalResolve = null;
      r(!!result);
    }
  }

  function isModalOpen() {
    const overlay = $('#modal');
    return !!overlay && !overlay.classList.contains('hidden') && !overlay.hasAttribute('hidden');
  }

  /* =========================================================================
   * 5. Camada de API (pywebview ou mock)
   * ======================================================================= */
  const METHODS = [
    'overview', 'system_info', 'processes', 'process_details', 'kill_process', 'kill_tree',
    'suspend_process', 'resume_process', 'set_priority', 'open_location', 'search_online',
    'restart_explorer', 'connections', 'net_interfaces', 'flush_dns', 'services', 'service_action',
    'service_set_start', 'startup_items', 'startup_toggle', 'startup_remove', 'cleanup_scan',
    'cleanup_run', 'free_memory', 'clear_clipboard', 'run_tool', 'relaunch_as_admin', 'power_action',
    'boot_tweaks', 'boot_tweak_set', 'boot_tweaks_apply_safe', 'close_browsers', 'clear_print_queue',
    'process_icons', 'process_origin_summary', 'recycle_bin_info',
    'win_minimize', 'win_toggle_max', 'win_close',
  ];

  let backend = null;
  let resolveReady;
  const backendReady = new Promise((r) => { resolveReady = r; });
  const errShown = {};

  function useRealBackend() {
    if (window.pywebview && window.pywebview.api) {
      backend = window.pywebview.api;
      if (state.mock) {
        state.mock = false;
        document.body.classList.remove('mock');
      }
      resolveReady();
    }
  }

  function initBackend() {
    if (window.pywebview && window.pywebview.api) {
      useRealBackend();
      return;
    }
    window.addEventListener('pywebviewready', useRealBackend);
    setTimeout(() => {
      if (!backend) {
        backend = createMock();
        state.mock = true;
        document.body.classList.add('mock');
        resolveReady();
        toast('Modo demonstração: dados simulados.', 'warn', 5000);
      }
    }, 1500);
  }

  async function call(method, args) {
    await backendReady;
    try {
      const fn = backend[method];
      if (typeof fn !== 'function') throw new Error(`Método ${method} indisponível`);
      return await fn.apply(backend, args);
    } catch (e) {
      const now = Date.now();
      if (!errShown[method] || now - errShown[method] > 10000) {
        errShown[method] = now;
        toast(`Falha em ${method}: ${e && e.message ? e.message : e}`, 'danger', 4000);
      }
      throw e;
    }
  }

  const api = {};
  METHODS.forEach((m) => { api[m] = (...args) => call(m, args); });

  /* ---- mock -------------------------------------------------------------- */
  function createMock() {
    const rnd = (a, b) => a + Math.random() * (b - a);
    const walk = (v, step, lo, hi) => clamp(v + rnd(-step, step), lo, hi);
    const delay = (v, ms) => new Promise((r) => setTimeout(() => r(v), ms == null ? rnd(20, 80) : ms));
    const NC = 12;
    const TOTAL = 32 * 1024 ** 3;
    const bootT = Date.now() / 1000 - 2 * 86400 - 3 * 3600 - 14 * 60;
    const USER = 'usuario';
    const m = {
      cpu: 22, cores: Array.from({ length: NC }, () => rnd(5, 50)), mem: 46, gpu: 18, gtemp: 52,
      rx: 300e3, tx: 60e3, dr: 2.5e6, dw: 1.2e6, ctx: 2.1e9, intr: 9.8e8,
      rxT: 42e9, txT: 7e9, drT: 300e9, dwT: 120e9,
    };
    const SYS = ['System', 'Registry', 'csrss.exe', 'lsass.exe', 'wininit.exe', 'winlogon.exe', 'services.exe',
      'svchost.exe', 'MsMpEng.exe', 'fontdrvhost.exe', 'audiodg.exe', 'WmiPrvSE.exe', 'nvcontainer.exe', 'SecurityHealthService.exe', 'dwm.exe'];
    const NAMES = ['svchost.exe', 'chrome.exe', 'explorer.exe', 'Code.exe', 'Discord.exe', 'steam.exe', 'Spotify.exe',
      'dwm.exe', 'System', 'Registry', 'csrss.exe', 'lsass.exe', 'RuntimeBroker.exe', 'SearchHost.exe', 'msedge.exe',
      'OneDrive.exe', 'python.exe', 'Teams.exe', 'nvcontainer.exe', 'audiodg.exe', 'WmiPrvSE.exe', 'conhost.exe',
      'powershell.exe', 'taskhostw.exe', 'ctfmon.exe', 'SecurityHealthService.exe', 'MsMpEng.exe', 'winlogon.exe',
      'services.exe', 'wininit.exe', 'fontdrvhost.exe', 'sihost.exe', 'ShellExperienceHost.exe',
      'StartMenuExperienceHost.exe', 'TextInputHost.exe', 'obs64.exe', 'Notion.exe', 'Slack.exe', 'WindowsTerminal.exe', 'SysPulse.exe',
      'Memory Compression', 'FPSUnlocker.exe', 'GameBoost.exe', 'AutoClicker.exe'];
    SYS.push('Memory Compression');
    /* metadados de arquivo (ADENDO 3): [pasta, descrição, empresa, origem, assinante] */
    const W32 = 'C:\\Windows\\System32';
    const PF = 'C:\\Program Files';
    const PF86 = 'C:\\Program Files (x86)';
    const LAD = `C:\\Users\\${USER}\\AppData\\Local`;
    const RAD = `C:\\Users\\${USER}\\AppData\\Roaming`;
    const MSW = 'Microsoft Windows';
    const MSC = 'Microsoft Corporation';
    const META = {
      'System': ['', 'NT Kernel & System', MSC, 'kernel', ''],
      'Registry': ['', '', '', 'kernel', ''],
      'Memory Compression': ['', '', '', 'kernel', ''],
      'svchost.exe': [W32, 'Processo de Host para Serviços do Windows', MSC, 'windows', MSW],
      'explorer.exe': ['C:\\Windows', 'Windows Explorer', MSC, 'windows', MSW],
      'dwm.exe': [W32, 'Gerenciador de Janelas da Área de Trabalho', MSC, 'windows', MSW],
      'csrss.exe': ['', '', '', 'unknown', ''],
      'lsass.exe': [W32, 'Local Security Authority Process', MSC, 'windows', MSW],
      'wininit.exe': ['', '', '', 'unknown', ''],
      'winlogon.exe': [W32, 'Aplicativo de Logon do Windows', MSC, 'windows', MSW],
      'services.exe': [W32, 'Aplicativo de Serviços e Controlador', MSC, 'windows', MSW],
      'RuntimeBroker.exe': [W32, 'Runtime Broker', MSC, 'windows', MSW],
      'SearchHost.exe': ['C:\\Windows\\SystemApps\\MicrosoftWindows.Client.CBS_cw5n1h2txyewy', 'Search', MSC, 'windows', MSW],
      'audiodg.exe': [W32, 'Isolamento de Gráfico de Dispositivo de Áudio do Windows', MSC, 'windows', MSW],
      'WmiPrvSE.exe': [W32 + '\\wbem', 'WMI Provider Host', MSC, 'windows', MSW],
      'conhost.exe': [W32, 'Console Window Host', MSC, 'windows', MSW],
      'powershell.exe': [W32 + '\\WindowsPowerShell\\v1.0', 'Windows PowerShell', MSC, 'windows', MSW],
      'taskhostw.exe': [W32, 'Processo de Host para Tarefas do Windows', MSC, 'windows', MSW],
      'ctfmon.exe': [W32, 'CTF Loader', MSC, 'windows', MSW],
      'SecurityHealthService.exe': [W32, 'Windows Security Health Service', MSC, 'windows', MSW],
      'MsMpEng.exe': ['C:\\ProgramData\\Microsoft\\Windows Defender\\Platform\\4.18.24090.11-0', 'Antimalware Service Executable', MSC, 'windows', MSW],
      'fontdrvhost.exe': [W32, 'Usermode Font Driver Host', MSC, 'windows', MSW],
      'sihost.exe': [W32, 'Shell Infrastructure Host', MSC, 'windows', MSW],
      'ShellExperienceHost.exe': ['C:\\Windows\\SystemApps\\ShellExperienceHost_cw5n1h2txyewy', 'Windows Shell Experience Host', MSC, 'windows', MSW],
      'StartMenuExperienceHost.exe': ['C:\\Windows\\SystemApps\\Microsoft.Windows.StartMenuExperienceHost_cw5n1h2txyewy', 'StartMenuExperienceHost', MSC, 'windows', MSW],
      'TextInputHost.exe': ['C:\\Windows\\SystemApps\\MicrosoftWindows.Client.CBS_cw5n1h2txyewy\\InputApp', 'TextInputHost', MSC, 'windows', MSW],
      'msedge.exe': [PF86 + '\\Microsoft\\Edge\\Application', 'Microsoft Edge', MSC, 'microsoft', MSC],
      'Code.exe': [LAD + '\\Programs\\Microsoft VS Code', 'Visual Studio Code', MSC, 'microsoft', MSC],
      'OneDrive.exe': [PF + '\\Microsoft OneDrive', 'Microsoft OneDrive', MSC, 'microsoft', MSC],
      'Teams.exe': [LAD + '\\Microsoft\\Teams\\current', 'Microsoft Teams', MSC, 'microsoft', MSC],
      'WindowsTerminal.exe': [PF + '\\WindowsApps\\Microsoft.WindowsTerminal_1.21.2361.0_x64__8wekyb3d8bbwe', 'Windows Terminal', MSC, 'microsoft', MSC],
      'chrome.exe': [PF + '\\Google\\Chrome\\Application', 'Google Chrome', 'Google LLC', 'signed', 'Google LLC'],
      'Discord.exe': [LAD + '\\Discord\\app-1.0.9163', 'Discord', 'Discord Inc.', 'signed', 'Discord Inc.'],
      'steam.exe': [PF86 + '\\Steam', 'Steam', 'Valve Corporation', 'signed', 'Valve Corp.'],
      'Spotify.exe': [RAD + '\\Spotify', 'Spotify', 'Spotify AB', 'signed', 'Spotify AB'],
      'python.exe': [LAD + '\\Programs\\Python\\Python312', 'Python', 'Python Software Foundation', 'signed', 'Python Software Foundation'],
      'nvcontainer.exe': [PF + '\\NVIDIA Corporation\\NvContainer', 'NVIDIA Container', 'NVIDIA Corporation', 'signed', 'NVIDIA Corporation'],
      'obs64.exe': [PF + '\\obs-studio\\bin\\64bit', 'OBS Studio', 'OBS Project', 'signed', 'OBS Project'],
      'Notion.exe': [LAD + '\\Programs\\Notion', 'Notion', 'Notion Labs, Inc', 'signed', 'Notion Labs, Inc'],
      'Slack.exe': [LAD + '\\slack\\app-4.41.97', 'Slack', 'Slack Technologies, LLC', 'signed', 'Slack Technologies, LLC'],
      'SysPulse.exe': [`C:\\Users\\${USER}\\Documents\\SysPulse\\dist\\SysPulse`, 'SysPulse', '', 'unsigned', ''],
      'FPSUnlocker.exe': ['D:\\Jogos\\Ferramentas\\FPS Unlocker v4.4', 'FPS Unlocker', '', 'unsigned', ''],
      'GameBoost.exe': [`C:\\Users\\${USER}\\Downloads\\GameBoost Pro`, 'GameBoost Pro', 'GB Software', 'invalid', 'GB Software Ltd'],
      'AutoClicker.exe': [`C:\\Users\\${USER}\\Desktop\\Ferramentas`, 'Auto Clicker', '', 'pending', ''],
    };
    const metaFor = (n) => {
      const [dir, desc, company, origin, publisher] = META[n] || ['', '', '', 'unknown', ''];
      const path = dir ? `${dir}\\${n}` : '';
      return { path, dir, desc, company, icon: path.toLowerCase(), origin, publisher };
    };
    const SIG = { windows: 'Valid', microsoft: 'Valid', signed: 'Valid', unsigned: 'NotSigned', invalid: 'HashMismatch', kernel: '', unknown: '', pending: '' };
    const mockT0 = Date.now();
    const procs = [];
    let pid = 4;
    NAMES.forEach((n) => {
      const copies = n === 'svchost.exe' ? 16 : n === 'chrome.exe' ? 9 : n === 'msedge.exe' ? 5 : n === 'Code.exe' ? 4 : 1;
      for (let i = 0; i < copies; i++) {
        pid += Math.floor(rnd(4, 60));
        const sys = SYS.includes(n);
        const user = sys ? ['SYSTEM', 'LOCAL SERVICE', 'NETWORK SERVICE'][Math.floor(rnd(0, 3))] : USER;
        const mem = rnd(6e6, n === 'chrome.exe' || n === 'Code.exe' || n === 'Discord.exe' ? 900e6 : 160e6);
        procs.push({
          pid, ppid: n === 'System' ? 0 : (sys ? 4 : 1240), name: n, cpu: rnd(0, n === 'chrome.exe' || n === 'Code.exe' ? 9 : 2),
          mem, priv: mem * 0.8, status: 'running', user, threads: Math.floor(rnd(2, 70)), io_r: rnd(0, 5e9), io_w: rnd(0, 2e9),
          started: bootT + rnd(0, 7200), nice: 32,
          ...metaFor(n),
        });
      }
    });
    const SVC = [['wuauserv', 'Windows Update'], ['Spooler', 'Spooler de impressão'], ['WinDefend', 'Serviço Antivírus do Microsoft Defender'],
      ['Dnscache', 'Cliente DNS'], ['Dhcp', 'Cliente DHCP'], ['BITS', 'Serviço de Transferência Inteligente em Segundo Plano'],
      ['Themes', 'Temas'], ['Audiosrv', 'Áudio do Windows'], ['WSearch', 'Windows Search'], ['SysMain', 'SysMain'],
      ['LanmanServer', 'Servidor'], ['LanmanWorkstation', 'Estação de trabalho'], ['EventLog', 'Log de Eventos do Windows'],
      ['Schedule', 'Agendador de Tarefas'], ['W32Time', 'Horário do Windows'], ['WlanSvc', 'Serviço de Configuração Automática de WLAN'],
      ['Steam Client Service', 'Steam Client Service'], ['NVDisplay.ContainerLocalSystem', 'NVIDIA Display Container LS'],
      ['sshd', 'OpenSSH SSH Server'], ['Fax', 'Fax'], ['RemoteRegistry', 'Registro Remoto'], ['TermService', 'Serviços de Área de Trabalho Remota'],
      ['DiagTrack', 'Experiências do Usuário Conectado e Telemetria'], ['MapsBroker', 'Gerenciador de Mapas Baixados'],
      ['XblAuthManager', 'Gerenciador de Autenticação do Xbox Live'], ['PcaSvc', 'Serviço de Assistente de Compatibilidade de Programas'],
      ['WerSvc', 'Serviço de Relatório de Erros do Windows'], ['TabletInputService', 'Serviço de Teclado Virtual e Painel de Escrita'],
      ['stisvc', 'Aquisição de Imagens do Windows (WIA)'], ['Bluetooth', 'Serviço de Suporte a Bluetooth']];
    const services = SVC.map(([name, display], i) => {
      const start = ['automatic', 'manual', 'disabled'][i % 7 === 6 ? 2 : (i % 3 === 0 ? 0 : 1)];
      const status = start === 'disabled' ? 'stopped' : (i % 5 === 4 ? 'stopped' : 'running');
      return { name, display, status, start, pid: status === 'running' ? 800 + i * 12 : 0, desc: `Descrição simulada do serviço ${display}.` };
    });
    const startup = [
      { id: 'HKCU|Discord', name: 'Discord', cmd: 'C:\\Users\\usuario\\AppData\\Local\\Discord\\Update.exe --processStart Discord.exe', source: 'HKCU', kind: 'registry', enabled: true },
      { id: 'HKCU|Spotify', name: 'Spotify', cmd: 'C:\\Users\\usuario\\AppData\\Roaming\\Spotify\\Spotify.exe --autostart', source: 'HKCU', kind: 'registry', enabled: false },
      { id: 'HKCU|OneDrive', name: 'OneDrive', cmd: '"C:\\Program Files\\Microsoft OneDrive\\OneDrive.exe" /background', source: 'HKCU', kind: 'registry', enabled: true },
      { id: 'HKLM|SecurityHealth', name: 'SecurityHealth', cmd: '%windir%\\system32\\SecurityHealthSystray.exe', source: 'HKLM', kind: 'registry', enabled: true },
      { id: 'HKLM|RtkAudUService', name: 'RtkAudUService', cmd: '"C:\\Windows\\System32\\RtkAudUService64.exe" -background', source: 'HKLM', kind: 'registry', enabled: true },
      { id: 'HKLM32|Steam', name: 'Steam', cmd: '"C:\\Program Files (x86)\\Steam\\steam.exe" -silent', source: 'HKLM32', kind: 'registry', enabled: true },
      { id: 'HKCUF|Notion.lnk', name: 'Notion.lnk', cmd: 'C:\\Users\\usuario\\AppData\\Roaming\\Microsoft\\Windows\\Start Menu\\Programs\\Startup\\Notion.lnk', source: 'HKCU (pasta)', kind: 'folder', enabled: true },
    ];
    const cleanItems = [
      ['user_temp', 'Temporários do usuário (%TEMP%)', 'Arquivos temporários de aplicativos do usuário atual.', false, 'temp', 1.8e9, 3410],
      ['win_temp', 'Temporários do Windows (C:\\Windows\\Temp)', 'Temporários do sistema. Requer administrador.', true, 'temp', 420e6, 812],
      ['prefetch', 'Prefetch', 'Cache de pré-carregamento de programas. O Windows reconstrói automaticamente.', true, 'bolt', 96e6, 1203],
      ['recent', 'Itens recentes (Recent)', 'Histórico de arquivos recentes e jump lists.', false, 'clock', 14e6, 388],
      ['thumbs', 'Cache de miniaturas e ícones', 'thumbcache_*.db e iconcache. Arquivos em uso pelo Explorer são pulados.', false, 'image', 310e6, 14],
      ['inetcache', 'Cache da Internet (INetCache)', 'Cache do Internet Explorer / WebView legado.', false, 'globe', 120e6, 2210],
      ['wu_cache', 'Cache do Windows Update', 'SoftwareDistribution\\Download. Requer administrador.', true, 'update', 2.3e9, 142],
      ['do_cache', 'Otimização de Entrega', 'Cache de Delivery Optimization. Requer administrador.', true, 'update', 650e6, 23],
      ['wer', 'Relatórios de erro (WER)', 'Relatórios de erros do Windows enviados/arquivados.', false, 'bug', 48e6, 97],
      ['dumps', 'Despejos de memória (dumps)', 'CrashDumps, Minidump e MEMORY.DMP.', false, 'bug', 0, 0],
      ['logs', 'Logs do Windows', 'C:\\Windows\\Logs (CBS, DISM, etc). Requer administrador.', true, 'doc', 210e6, 530],
      ['sys_logs', 'Logs de sistema (*.log)', 'Arquivos .log espalhados em C:\\Windows. Requer administrador.', true, 'doc', 35e6, 410],
      ['user_logs', 'Logs do usuário', 'Arquivos .log em AppData.', false, 'doc', 22e6, 190],
      ['sw_cache', 'Cache de software', 'Caches de instaladores e atualizadores.', false, 'update', 540e6, 77],
      ['ff_startup', 'Cache de inicialização do Firefox', 'startupCache do Firefox.', false, 'globe', 18e6, 12],
      ['spool', 'Fila de impressão', 'Arquivos presos em spool\\PRINTERS. Requer administrador.', true, 'doc', 3e6, 4],
      ['browsers', 'Cache de navegadores', 'Chrome, Edge, Brave, Vivaldi, Firefox e Opera. Feche os navegadores para limpar tudo.', false, 'globe', 3.9e9, 28400],
      ['dx_cache', 'Cache de shaders DirectX / NVIDIA', 'D3DSCache e NVIDIA DXCache/GLCache. São recriados pelos jogos.', false, 'gpu', 1.1e9, 2210],
      ['recycle', 'Lixeira', 'Esvazia a Lixeira de todas as unidades.', false, 'trash', 760e6, 61],
    ].map(([id, label, desc, admin, icon, size, files]) => ({ id, label, desc, admin, icon, size, files, paths: ['C:\\…\\' + id] }));
    const sizes = {};
    cleanItems.forEach((c) => { sizes[c.id] = c.size; });
    const isAdmin = false;
    const tweaks = [
      ['hpet', 'Não forçar HPET (useplatformclock)', 'low', 'Remove o forçamento do timer HPET, deixando o Windows escolher o melhor timer.', true, '(não definido)'],
      ['dynamictick', 'Desativar dynamic tick', 'low', 'Desliga o tick dinâmico do kernel. Timer mais constante em desktops.', false, '(não definido)'],
      ['platformtick', 'Desativar timers sintéticos (useplatformtick)', 'low', 'Força o uso do tick da plataforma em vez de timers sintéticos.', false, '(não definido)'],
      ['timeout', 'Timeout do menu de boot = 0', 'low', 'Inicia o Windows imediatamente sem esperar no menu de boot.', false, '30'],
      ['bootux', 'Desativar animação da tela de boot', 'low', 'Remove a animação de carregamento durante o boot.', false, '(não definido)'],
      ['bootmenupolicy', 'Menu de boot padrão (bootmenupolicy standard)', 'low', 'Usa o menu de boot moderno (padrão do Windows 10).', true, 'standard'],
      ['quietboot', 'Ocultar logo do Windows no boot (quietboot)', 'low', 'Remove o logo do Windows durante o carregamento.', false, '(não definido)'],
      ['tpmentropy', 'Desativar entropia do TPM no boot', 'medium', 'tpmbootentropy ForceDisable. Pode afetar BitLocker. Reversível.', false, '(não definido)'],
      ['nx', 'DEP em modo OptOut (nx optout)', 'high', 'Reduz a proteção de execução de dados (DEP). Diminui a segurança do sistema.', false, 'optin'],
      ['hypervisor', 'Desligar hypervisor (Hyper-V / VBS)', 'high', 'Quebra WSL2, Docker Desktop, Hyper-V e a Segurança Baseada em Virtualização.', false, 'auto'],
    ].map(([id, label, risk, desc, applied, current]) => ({ id, label, risk, desc, applied, current }));

    function tickMetrics() {
      m.cpu = walk(m.cpu, 6, 2, 98);
      m.cores = m.cores.map((c) => walk(c, 12, 0, 100));
      m.mem = walk(m.mem, 0.4, 30, 92);
      m.gpu = walk(m.gpu, 8, 0, 100);
      m.gtemp = walk(m.gtemp, 1, 40, 84);
      m.rx = Math.max(0, walk(m.rx, 250e3, 2e3, 12e6));
      m.tx = Math.max(0, walk(m.tx, 60e3, 1e3, 3e6));
      m.dr = Math.max(0, walk(m.dr, 2e6, 0, 60e6));
      m.dw = Math.max(0, walk(m.dw, 1e6, 0, 40e6));
      m.rxT += m.rx * 1.5; m.txT += m.tx * 1.5; m.drT += m.dr * 1.5; m.dwT += m.dw * 1.5;
      m.ctx += rnd(40e3, 90e3); m.intr += rnd(20e3, 40e3);
      procs.forEach((p) => {
        p.cpu = Math.max(0, +walk(p.cpu, 1.2, 0, 35).toFixed(1));
        p.mem = Math.max(4e6, walk(p.mem, 4e6, 4e6, 2.5e9));
        p.io_r += rnd(0, 2e5); p.io_w += rnd(0, 1e5);
      });
    }

    const mockDisks = () => [
      { device: 'C:\\', mount: 'C:\\', fs: 'NTFS', total: 500e9, used: 380e9, free: 120e9, percent: 76 },
      { device: 'D:\\', mount: 'D:\\', fs: 'NTFS', total: 2e12, used: 900e9, free: 1.1e12, percent: 45 },
    ];

    function gpuSample() {
      return [{ name: 'NVIDIA GeForce RTX 3060', util: m.gpu, mem_used: 2400 + m.gpu * 40, mem_total: 12288, temp: m.gtemp,
        power: 40 + m.gpu * 1.3, power_limit: 170, fan: 30 + m.gpu * 0.4, clock_sm: 800 + m.gpu * 12, clock_mem: 7500 }];
    }

    const sysInfo = () => ({
      hostname: 'DESKTOP-SYSPULSE', user: USER, os: 'Windows 10 Pro 22H2 (build 19045)', arch: 'AMD64',
      cpu: 'AMD Ryzen 5 5600X 6-Core Processor', cores_physical: 6, cores_logical: NC, cpu_freq_max: 4650,
      ram_total: TOTAL,
      gpus: gpuSample(),
      disks: mockDisks(),
      nics: [
        { name: 'Ethernet', ipv4: ['192.168.0.42'], mac: '3C-7C-3F-11-22-33', up: true, speed: 1000 },
        { name: 'Wi-Fi', ipv4: [], mac: 'A4-B1-C1-44-55-66', up: false, speed: 0 },
        { name: 'Loopback Pseudo-Interface 1', ipv4: ['127.0.0.1'], mac: '', up: true, speed: 1095 },
      ],
      boot_time: new Date(bootT * 1000).toLocaleString('pt-BR'), uptime: Math.floor(Date.now() / 1000 - bootT),
      python: '3.12.4', is_admin: isAdmin,
    });

    const ok = (msg) => delay({ ok: true, msg }, 250);
    const find = (id) => procs.find((x) => x.pid === Number(id));

    return {
      overview() {
        tickMetrics();
        const used = TOTAL * m.mem / 100;
        return delay({
          t: Date.now() / 1000,
          cpu: { total: m.cpu, per_core: m.cores.slice(), freq: 3200 + m.cpu * 14, ctx: m.ctx, intr: m.intr },
          mem: { total: TOTAL, used, available: TOTAL - used, percent: m.mem, swap_total: 8 * 1024 ** 3, swap_used: 1.3 * 1024 ** 3, swap_percent: 16 },
          disk_io: { read: m.dr, write: m.dw, read_total: m.drT, write_total: m.dwT },
          net_io: { rx: m.rx, tx: m.tx, rx_total: m.rxT, tx_total: m.txT },
          gpu: gpuSample(),
          disks: mockDisks().map(({ mount, total, used: u, free, percent }) => ({ mount, total, used: u, free, percent })),
          counts: { procs: procs.length, threads: procs.reduce((a, p) => a + p.threads, 0), handles: procs.length * 310 },
          battery: null, uptime: Math.floor(Date.now() / 1000 - bootT), is_admin: isAdmin,
        });
      },
      system_info() { return delay(sysInfo(), 120); },
      processes() {
        /* simula a verificação de assinatura terminando alguns segundos depois */
        if (Date.now() - mockT0 > 7000) procs.forEach((p) => { if (p.origin === 'pending') p.origin = 'unsigned'; });
        return delay(procs.map((p) => Object.assign({}, p)), 90);
      },
      process_icons(keys) {
        const BRAND = {
          'chrome.exe': ['#4285f4', '#34a853'], 'msedge.exe': ['#0c59a4', '#2bc4a5'], 'code.exe': ['#0065a9', '#1f9cf0'],
          'discord.exe': ['#5865f2', '#7983f5'], 'steam.exe': ['#171a21', '#2a475e'], 'spotify.exe': ['#1db954', '#1ed760'],
          'onedrive.exe': ['#0364b8', '#28a8ea'], 'teams.exe': ['#4b53bc', '#7b83eb'], 'python.exe': ['#306998', '#ffd43b'],
          'nvcontainer.exe': ['#76b900', '#4e7a00'], 'obs64.exe': ['#302e31', '#5a575c'], 'notion.exe': ['#f5f5f5', '#d4d4d4'],
          'slack.exe': ['#4a154b', '#e01e5a'], 'windowsterminal.exe': ['#2d2d2d', '#4d4d4d'], 'gameboost.exe': ['#f97316', '#dc2626'],
          'syspulse.exe': ['#22d3ee', '#a78bfa'], 'autoclicker.exe': ['#64748b', '#94a3b8'], 'msmpeng.exe': ['#0078d4', '#005a9e'],
        };
        const out = {};
        (keys || []).forEach((k) => {
          const file = String(k).split('\\').pop();
          if (!file || file === 'fpsunlocker.exe') return; /* sem ícone → fallback com letra */
          const sysDir = /^c:\\windows\\/.test(k);
          let svg;
          if (sysDir && !BRAND[file]) {
            /* ícone genérico de "janela" no estilo dos binários do Windows */
            svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#4cc2ff"/><stop offset="1" stop-color="#0067c0"/></linearGradient></defs>' +
              '<rect x="3" y="5" width="26" height="22" rx="3" fill="url(#g)"/><rect x="5" y="10" width="22" height="15" rx="1.5" fill="#e8f4ff"/>' +
              '<circle cx="7" cy="7.6" r="1" fill="#fff"/><circle cx="10" cy="7.6" r="1" fill="#fff" opacity=".7"/><rect x="7.5" y="13" width="9" height="2" rx="1" fill="#0067c0" opacity=".55"/><rect x="7.5" y="17" width="14" height="2" rx="1" fill="#0067c0" opacity=".3"/></svg>';
          } else {
            const [c1, c2] = BRAND[file] || [`hsl(${hashHue(file)} 70% 52%)`, `hsl(${(hashHue(file) + 40) % 360} 70% 42%)`];
            const light = file === 'notion.exe';
            const ch = (file.replace(/\.exe$/, '')[0] || '?').toUpperCase();
            svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${c1}"/><stop offset="1" stop-color="${c2}"/></linearGradient></defs>` +
              `<rect x="2" y="2" width="28" height="28" rx="7" fill="url(#g)"/><rect x="2.5" y="2.5" width="27" height="27" rx="6.5" fill="none" stroke="#fff" stroke-opacity=".18"/>` +
              `<text x="16" y="21.5" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="15" font-weight="700" fill="${light ? '#111' : '#fff'}">${ch}</text></svg>`;
          }
          out[k] = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
        });
        return delay(out, 140);
      },
      process_origin_summary() {
        const s = { kernel: 0, windows: 0, microsoft: 0, signed: 0, unsigned: 0, invalid: 0, unknown: 0, pending: 0 };
        procs.forEach((p) => { if (s[p.origin] != null) s[p.origin]++; });
        return delay(s, 40);
      },
      process_details(id) {
        const p = find(id);
        if (!p) return delay({ error: 'process no longer exists (pid=' + id + ')' });
        const dir = p.dir || (SYS.includes(p.name) ? 'C:\\Windows\\System32' : `C:\\Users\\${USER}\\AppData\\Local\\Programs\\${p.name.replace('.exe', '')}`);
        const VER = { windows: '10.0.19041.4355', microsoft: '131.0.2903.86', signed: '131.0.6778.140', unsigned: '4.4.0.0', invalid: '2.1.7.0' };
        return delay({
          desc: p.desc, company: p.company, product: p.origin === 'windows' ? 'Sistema Operacional Microsoft® Windows®' : (p.desc || ''),
          version: VER[p.origin] || '', publisher: p.publisher, origin: p.origin, sig_status: SIG[p.origin] || '',
          pid: p.pid, name: p.name, status: p.status, exe: p.path || (p.origin === 'kernel' || p.origin === 'unknown' ? '' : `${dir}\\${p.name}`),
          cmdline: `"${dir}\\${p.name}" --type=renderer --lang=pt-BR --enable-features=Demo`, cwd: dir,
          username: p.user, created: new Date(p.started * 1000).toLocaleString('pt-BR'),
          parent: p.ppid ? `${(find(p.ppid) || { name: 'explorer.exe' }).name} (${p.ppid})` : '-',
          threads: p.threads, handles: p.threads * 23,
          mem: { rss: p.mem, vms: p.mem * 1.7, private: p.priv, pagefile: p.priv },
          io: { read_bytes: p.io_r, write_bytes: p.io_w, read_count: Math.floor(p.io_r / 4096), write_count: Math.floor(p.io_w / 4096) },
          nice: p.nice, affinity: Array.from({ length: NC }, (_, i) => i), cpu_times: { user: rnd(1, 900), system: rnd(1, 300) },
          connections: /chrome|Discord/.test(p.name) ? [
            { type: 'TCP', laddr: '192.168.0.42:51234', raddr: '142.250.79.14:443', status: 'ESTABLISHED' },
            { type: 'TCP', laddr: '192.168.0.42:51240', raddr: '162.159.135.232:443', status: 'ESTABLISHED' },
            { type: 'UDP', laddr: '0.0.0.0:5353', raddr: '', status: 'NONE' }] : [],
          open_files: p.name === 'Code.exe' ? [`C:\\Users\\${USER}\\projeto\\app.js`, `C:\\Users\\${USER}\\projeto\\styles.css`] : [],
          children: procs.filter((c) => c.ppid === p.pid).slice(0, 10).map((c) => ({ pid: c.pid, name: c.name })),
        }, 120);
      },
      kill_process(id) {
        const i = procs.findIndex((x) => x.pid === Number(id));
        if (i < 0) return delay({ ok: false, msg: 'Processo não encontrado.' });
        if (procs[i].user !== USER) return delay({ ok: false, msg: 'Acesso negado. Execute como administrador.' }, 300);
        const n = procs[i].name; procs.splice(i, 1);
        return ok(`${n} (${id}) finalizado.`);
      },
      kill_tree(id) {
        const p = find(id);
        if (!p) return delay({ ok: false, msg: 'Processo não encontrado.' });
        const kids = procs.filter((c) => c.ppid === p.pid);
        kids.concat([p]).forEach((k) => { const i = procs.indexOf(k); if (i >= 0) procs.splice(i, 1); });
        return ok(`Árvore de ${p.name} finalizada (${kids.length + 1} processos).`);
      },
      suspend_process(id) { const p = find(id); if (p) p.status = 'stopped'; return ok(`${p ? p.name : id} suspenso.`); },
      resume_process(id) { const p = find(id); if (p) p.status = 'running'; return ok(`${p ? p.name : id} retomado.`); },
      set_priority(id, level) {
        const map = { idle: 64, below: 16384, normal: 32, above: 32768, high: 128, realtime: 256 };
        const p = find(id); if (p) p.nice = map[level] || 32;
        return ok(`Prioridade de ${p ? p.name : id} alterada.`);
      },
      open_location(id) {
        const p = find(id);
        if (!p) return delay({ ok: false, msg: 'Processo não encontrado' });
        if (!p.path) return delay({ ok: false, msg: 'Caminho do executável indisponível (processo protegido ou do kernel).' });
        return ok(p.path);
      },
      search_online() { return delay({ ok: true }); },
      restart_explorer() { return ok('Explorer reiniciado.'); },
      connections() {
        const out = [];
        const st = ['ESTABLISHED', 'ESTABLISHED', 'LISTEN', 'TIME_WAIT', 'CLOSE_WAIT', 'ESTABLISHED', 'SYN_SENT'];
        procs.filter((p) => /chrome|msedge|Discord|steam|Spotify|svchost|Code|Slack|Teams/.test(p.name)).slice(0, 45).forEach((p, i) => {
          const udp = i % 6 === 5;
          out.push({ pid: p.pid, proc: p.name, type: udp ? 'UDP' : 'TCP',
            laddr: `192.168.0.42:${49152 + i * 7}`, raddr: udp ? '' : `${[142, 104, 52, 162][i % 4]}.${20 + i}.${100 + i}.${i + 1}:${[443, 443, 80, 8443][i % 4]}`,
            status: udp ? '' : st[i % st.length] });
        });
        out.push({ pid: 0, proc: 'Sistema', type: 'TCP', laddr: '0.0.0.0:445', raddr: '', status: 'LISTEN' });
        return delay(out, 100);
      },
      net_interfaces() {
        return delay([
          { name: 'Ethernet', rx: m.rxT, tx: m.txT, up: true, speed: 1000, ip: '192.168.0.42' },
          { name: 'Wi-Fi', rx: 1.2e9, tx: 3.4e8, up: false, speed: 0, ip: '' },
          { name: 'Loopback Pseudo-Interface 1', rx: 9.1e7, tx: 9.1e7, up: true, speed: 1095, ip: '127.0.0.1' },
        ], 60);
      },
      flush_dns() { return ok('Cache DNS limpo.'); },
      services() { return delay(services.map((s) => Object.assign({}, s)), 400); },
      service_action(name, action) {
        const s = services.find((x) => x.name === name);
        if (!s) return delay({ ok: false, msg: 'Serviço não encontrado' });
        if (!isAdmin && Math.random() < 0.25) return delay({ ok: false, msg: 'Acesso negado. Execute como administrador.' }, 300);
        s.status = action === 'stop' ? 'stopped' : 'running';
        s.pid = s.status === 'running' ? 800 + Math.floor(rnd(0, 9000)) : 0;
        return ok(`Serviço ${name}: ${action} executado.`);
      },
      service_set_start(name, mode) {
        const s = services.find((x) => x.name === name);
        if (s) s.start = { auto: 'automatic', manual: 'manual', disabled: 'disabled' }[mode] || s.start;
        return ok('Tipo de inicialização alterado.');
      },
      startup_items() { return delay(startup.map((s) => Object.assign({}, s)), 150); },
      startup_toggle(id, enable) {
        const s = startup.find((x) => x.id === id);
        if (!s) return delay({ ok: false, msg: 'Item não encontrado' });
        if (s.source.startsWith('HKLM') && !isAdmin) return delay({ ok: false, msg: 'Acesso negado. Execute como administrador para itens HKLM.' }, 300);
        s.enabled = !!enable;
        return ok(`${s.name} ${enable ? 'ativado' : 'desativado'} na inicialização.`);
      },
      startup_remove(id) {
        const i = startup.findIndex((x) => x.id === id);
        if (i < 0) return delay({ ok: false, msg: 'Item não encontrado' });
        if (startup[i].kind !== 'registry') return delay({ ok: false, msg: 'Só é possível remover entradas de registro.' });
        const n = startup[i].name; startup.splice(i, 1);
        return ok(`${n} removido da inicialização.`);
      },
      cleanup_scan() {
        return delay({ items: cleanItems.map((c) => Object.assign({}, c, { size: sizes[c.id], files: sizes[c.id] ? c.files : 0, blocked: c.id === 'browsers' ? 'Navegador aberto: feche o navegador para limpar.' : null })), is_admin: isAdmin }, 900);
      },
      cleanup_run(ids) {
        let total = 0;
        const results = (ids || []).map((id) => {
          const c = cleanItems.find((x) => x.id === id);
          if (!c) return null;
          const freed = sizes[id] * rnd(0.85, 1);
          const errors = Math.floor(c.files * (1 - freed / (sizes[id] || 1)));
          total += freed;
          sizes[id] = sizes[id] - freed;
          return { id, label: c.label, freed, deleted: Math.max(0, c.files - errors), errors };
        }).filter(Boolean);
        return delay({ results, total }, 1400);
      },
      free_memory(purge) {
        const before = TOTAL * (1 - m.mem / 100);
        m.mem = clamp(m.mem - rnd(3, 9), 20, 100);
        const after = TOTAL * (1 - m.mem / 100);
        return delay({ ok: true, before, after, freed: Math.max(after - before, 0), trimmed: procs.length - 12, failed: 12,
          standby_ok: !!purge && isAdmin, standby_msg: purge ? (isAdmin ? 'Memória em espera limpa.' : 'Privilégio indisponível (execute como administrador).') : 'não solicitado' }, 900);
      },
      clear_clipboard() { return ok('Área de transferência limpa.'); },
      run_tool(name) { return ok(`Abrindo ${name} (simulado)`); },
      relaunch_as_admin() { return delay({ ok: false, msg: 'Elevação indisponível no modo demonstração.' }); },
      power_action(a) { return ok(`Comando ${a} enviado (simulado).`); },
      boot_tweaks() {
        /* como o backend: sem administrador o bcdedit não é lido (estado desconhecido) */
        return delay({ readable: isAdmin, is_admin: isAdmin,
          items: tweaks.map((t) => Object.assign({}, t, isAdmin ? {} : { applied: null, current: '' })) }, 300);
      },
      boot_tweak_set(id, enable) {
        const t = tweaks.find((x) => x.id === id);
        if (!t) return delay({ ok: false, msg: 'Ajuste desconhecido.' });
        t.applied = !!enable;
        t.current = enable ? 'yes' : '(não definido)';
        return ok(`${t.label}: ${enable ? 'aplicado' : 'revertido'}. Reinicie o PC para aplicar.`);
      },
      boot_tweaks_apply_safe() {
        let n = 0;
        tweaks.forEach((t) => { if (t.risk === 'low' && !t.applied) { t.applied = true; t.current = 'yes'; n++; } });
        return delay({ ok: true, msg: `${n} ajustes de baixo risco aplicados. Reinicie o PC para aplicar.`, applied: n }, 700);
      },
      close_browsers() {
        let closed = 0;
        for (let i = procs.length - 1; i >= 0; i--) {
          if (/^(chrome|msedge|firefox|brave|vivaldi|opera)\.exe$/i.test(procs[i].name)) { procs.splice(i, 1); closed++; }
        }
        return delay({ ok: true, msg: `Navegadores fechados (${closed} processos).`, closed }, 600);
      },
      recycle_bin_info() { return delay([sizes.recycle || 0, sizes.recycle ? 61 : 0], 120); },
      clear_print_queue() { return delay({ ok: true, msg: 'Fila de impressão limpa (0 arquivos). Spooler reiniciado.' }, 800); },
      win_minimize() { return delay(null, 0); },
      win_toggle_max() { return delay(null, 0); },
      win_close() { toast('Fechar janela (simulado).', 'info'); return delay(null, 0); },
    };
  }

  /* =========================================================================
   * 6. Gráficos (canvas 2D)
   * ======================================================================= */
  function easeInOut(t) { return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2; }

  /* curva monotônica (Fritsch–Carlson): suave, sem "barriga" acima/abaixo dos valores reais.
     Supõe ctx já em pts[0]. */
  function smoothPath(ctx, pts) {
    const n = pts.length;
    if (n < 3) { for (let i = 1; i < n; i++) ctx.lineTo(pts[i][0], pts[i][1]); return; }
    const dx = new Array(n - 1), m = new Array(n - 1), t = new Array(n);
    for (let i = 0; i < n - 1; i++) {
      dx[i] = (pts[i + 1][0] - pts[i][0]) || 1e-6;
      m[i] = (pts[i + 1][1] - pts[i][1]) / dx[i];
    }
    t[0] = m[0]; t[n - 1] = m[n - 2];
    for (let i = 1; i < n - 1; i++) {
      if (m[i - 1] * m[i] <= 0) t[i] = 0;
      else {
        const w1 = 2 * dx[i] + dx[i - 1], w2 = dx[i] + 2 * dx[i - 1];
        t[i] = (w1 + w2) / (w1 / m[i - 1] + w2 / m[i]);
      }
    }
    for (let i = 0; i < n - 1; i++) {
      const h3 = dx[i] / 3;
      ctx.bezierCurveTo(pts[i][0] + h3, pts[i][1] + t[i] * h3,
        pts[i + 1][0] - h3, pts[i + 1][1] - t[i + 1] * h3, pts[i + 1][0], pts[i + 1][1]);
    }
  }

  class Spark {
    constructor(canvas, opts) {
      this.c = canvas;
      this.ctx = canvas.getContext('2d');
      this.series = opts.series.map((s) => ({ color: s.color, data: s.data || [] }));
      this.max = opts.max == null ? 100 : opts.max;
      this.minMax = opts.minMax || 1024;
      this.unit = opts.unit || ((v) => fmtPct(v));
      this.N = opts.points || HIST_N;
      this.ts = [];                 /* instante (performance.now) de cada amostra */
      this.interval = 1500;         /* intervalo médio entre amostras (ms), estimado */
      this.shownMax = this.max === 'auto' ? this.minMax : this.max;
      this.h = parseInt(canvas.getAttribute('height'), 10) || 140;
      this.w = 0;
      this.dpr = 1;
      /* página que contém o gráfico: só desenha quando ela está ativa (perf) */
      this.pageEl = canvas.closest('.page');
      /* com ResizeObserver o primeiro dimensionamento acontece no callback dele (após o layout
         natural do quadro); medir aqui forçava um layout síncrono da página inteira na abertura */
      if (!window.ResizeObserver) this.resize();
      if (window.ResizeObserver) {
        this.ro = new ResizeObserver(() => { if (this.isVisible()) { this.resize(); this.draw(); } });
        this.ro.observe(canvas.parentElement || canvas);
      }
    }

    isVisible() {
      return !this.pageEl || this.pageEl.classList.contains('active');
    }

    resize() {
      const c = this.c;
      /* DPR limitado a 2: telas 4K com escala 250–300% não precisam de canvas 3x (custo de raster) */
      this.dpr = Math.min(window.devicePixelRatio || 1, 2);
      const hpx = this.h + 'px';
      if (c.style.height !== hpx) c.style.height = hpx;
      if (!this.isVisible()) { this.w = 0; return; }
      const rect = c.getBoundingClientRect();
      const w = Math.floor(rect.width);
      if (w <= 0) { this.w = 0; return; }
      this.w = w;
      const pw = Math.round(w * this.dpr);
      const ph = Math.round(this.h * this.dpr);
      if (c.width !== pw) c.width = pw;
      if (c.height !== ph) c.height = ph;
    }

    push(values) {
      values.forEach((v, i) => {
        const sr = this.series[i];
        if (!sr) return;
        sr.data.push(Number(v) || 0);
        while (sr.data.length > this.N) sr.data.shift();
      });
      this.tick();
    }

    /* nova amostra chegou (os dados já foram adicionados em series[].data): registra o instante
       e mantém a rolagem contínua rodando. Nunca "salta": o desenho é sempre interpolado no tempo. */
    tick() {
      const now = performance.now();
      if (this._lastTick) {
        const dt = now - this._lastTick;
        if (dt > 250 && dt < 6000) this.interval = this.interval ? this.interval * 0.7 + dt * 0.3 : dt;
      }
      this._lastTick = now;
      const n = this.series[0] ? this.series[0].data.length : 0;
      this.ts.push(now);
      while (this.ts.length > n) this.ts.shift();     /* acompanha o corte de series[].data */
      Spark.kick();
    }

    currentMax() {
      if (this.max !== 'auto') return this.max;
      let m = 0;
      for (const s of this.series) for (const v of s.data) if (v > m) m = v;
      return Math.max(m * 1.15, this.minMax);
    }

    /* laço único e contínuo: enquanto a página do gráfico estiver visível e a janela não estiver
       escondida, redesenha todos os gráficos visíveis a cada quadro. A linha desliza sempre, em
       velocidade constante — não há "anima e para". Para quando nada está visível (economia). */
    static kick() {
      if (Spark._raf || document.hidden) return;
      const loop = (now) => {
        Spark._raf = 0;
        if (document.hidden) return;
        let any = false;
        for (const c of charts) { if (c.isVisible()) { any = true; c.draw(now); } }
        if (any) Spark._raf = requestAnimationFrame(loop);
      };
      Spark._raf = requestAnimationFrame(loop);
    }

    draw(now) {
      if (!this.isVisible()) return;
      if (!this.w) { this.resize(); if (!this.w) return; }
      if (now == null) now = performance.now();
      const ctx = this.ctx;
      const w = this.w, h = this.h;
      ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      const L = 6, R = 8, T = 18, B = 6;
      const pw = w - L - R, ph = h - T - B, right = L + pw;

      /* escala desliza suavemente para o alvo (independente da taxa de quadros) */
      const target = this.currentMax();
      const dt = this._lastDraw ? now - this._lastDraw : 16;
      this._lastDraw = now;
      const kk = 1 - Math.pow(0.0025, Math.min(dt, 200) / 1000);   /* ~meio segundo p/ se ajustar */
      const max = (this.shownMax || target) + (target - (this.shownMax || target)) * kk;
      this.shownMax = max;

      ctx.strokeStyle = 'rgba(255,255,255,0.05)';
      ctx.lineWidth = 1;
      for (let i = 1; i <= 3; i++) {
        const y = Math.round(T + (ph * i) / 4) + 0.5;
        ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(L + pw, y); ctx.stroke();
      }

      const ts = this.ts;
      const n = Math.min(ts.length, this.series[0] ? this.series[0].data.length : 0);
      if (n >= 2) {
        const interval = clamp(this.interval || 1500, 400, 4000);
        const windowMs = Math.min((this.N - 1) * interval, 60000);  /* janela visível ~60 s (fluxo vivo) */
        /* desenha o presente com ~1 intervalo de atraso: sempre há uma amostra à frente para
           interpolar a ponta, então a linha chega à borda deslizando, sem pulo. */
        let renderTime = now - interval * 1.05;
        if (renderTime > ts[n - 1]) renderTime = ts[n - 1];     /* atraso na coleta: não extrapola */
        if (renderTime < ts[0]) renderTime = ts[0];
        const xOf = (t) => right - (renderTime - t) / windowMs * pw;
        const yOf = (v) => T + ph - clamp(v / max, 0, 1) * ph;

        ctx.save();
        ctx.beginPath(); ctx.rect(L - 4, 0, pw + 8, h); ctx.clip();
        for (const s of this.series) {
          const d = s.data;
          const pts = [];
          for (let i = 0; i < n; i++) {
            const x = xOf(ts[i]);
            if (x < L - 24) continue;        /* já saiu pela esquerda */
            if (x > right) break;            /* amostra ainda "no futuro": fica fora da borda */
            pts.push([x, yOf(d[i])]);
          }
          /* ponta: valor interpolado exatamente no instante renderTime, na borda direita */
          let lead = d[n - 1];
          for (let i = 1; i < n; i++) {
            if (ts[i] >= renderTime) {
              const span = ts[i] - ts[i - 1] || 1;
              lead = d[i - 1] + (d[i] - d[i - 1]) * ((renderTime - ts[i - 1]) / span);
              break;
            }
          }
          if (!pts.length || right - pts[pts.length - 1][0] > 0.5) pts.push([right, yOf(lead)]);
          else pts[pts.length - 1] = [right, yOf(lead)];
          if (pts.length < 2) continue;

          const g = ctx.createLinearGradient(0, T, 0, T + ph);
          g.addColorStop(0, rgba(s.color, 0.32));
          g.addColorStop(1, rgba(s.color, 0));
          ctx.beginPath();
          ctx.moveTo(pts[0][0], T + ph);
          ctx.lineTo(pts[0][0], pts[0][1]);
          smoothPath(ctx, pts);
          ctx.lineTo(pts[pts.length - 1][0], T + ph);
          ctx.closePath();
          ctx.fillStyle = g;
          ctx.fill();

          ctx.beginPath();
          ctx.moveTo(pts[0][0], pts[0][1]);
          smoothPath(ctx, pts);
          ctx.strokeStyle = s.color;
          ctx.lineWidth = 2;
          ctx.lineJoin = 'round';
          ctx.lineCap = 'round';
          ctx.stroke();

          const [lx, ly] = pts[pts.length - 1];
          ctx.fillStyle = rgba(s.color, 0.25);
          ctx.beginPath(); ctx.arc(lx, ly, 6, 0, Math.PI * 2); ctx.fill();
          ctx.fillStyle = s.color;
          ctx.beginPath(); ctx.arc(lx, ly, 3, 0, Math.PI * 2); ctx.fill();
        }
        ctx.restore();
      }

      ctx.fillStyle = '#8a97ad';
      ctx.font = '11px "Segoe UI Variable", "Segoe UI", system-ui, sans-serif';
      ctx.textAlign = 'right';
      ctx.textBaseline = 'top';
      ctx.fillText(this.unit(target), L + pw, 2);
    }
  }

  const charts = [];
  const C_CPU = '#22d3ee', C_MEM = '#a78bfa', C_GPU = '#34d399', C_RX = '#22d3ee', C_TX = '#a78bfa', C_DR = '#22d3ee', C_DW = '#a78bfa';

  function mkChart(id, series, max, unit) {
    const el = document.getElementById(id);
    if (!el) return null;
    const ch = new Spark(el, { series, max, unit });
    charts.push(ch);
    return ch;
  }

  function initCharts() {
    const H = state.hist;
    const pctUnit = (v) => fmtPct(v);
    ['ch-cpu', 'pf-cpu'].forEach((id) => mkChart(id, [{ color: C_CPU, data: H.cpu }], 100, pctUnit));
    ['ch-mem', 'pf-mem'].forEach((id) => mkChart(id, [{ color: C_MEM, data: H.mem }], 100, pctUnit));
    ['ch-gpu', 'pf-gpu'].forEach((id) => mkChart(id, [{ color: C_GPU, data: H.gpu }], 100, pctUnit));
    ['ch-net', 'pf-net'].forEach((id) => mkChart(id, [{ color: C_RX, data: H.rx }, { color: C_TX, data: H.tx }], 'auto', fmtRate));
    ['ch-disk', 'pf-disk'].forEach((id) => mkChart(id, [{ color: C_DR, data: H.dr }, { color: C_DW, data: H.dw }], 'auto', fmtRate));
    let rzRaf = 0;
    window.addEventListener('resize', () => {
      if (rzRaf) return;
      rzRaf = requestAnimationFrame(() => { rzRaf = 0; redrawCharts(); });
    });
  }

  function redrawCharts() {
    Spark.kick();
    /* só os gráficos da página visível: os ocultos são redesenhados ao entrar na página */
    charts.forEach((c) => { if (c.isVisible()) { c.resize(); c.draw(); } });
  }

  function pushHist(key, v) {
    const a = state.hist[key];
    a.push(Number(v) || 0);
    while (a.length > HIST_N) a.shift();
  }

  /* =========================================================================
   * 7. Gauges, núcleos, barras
   * ======================================================================= */
  const CIRC = 2 * Math.PI * 52;

  function heatClass(el, p) {
    if (!el) return;
    el.classList.toggle('hot', p > 85);
    el.classList.toggle('warm', p > 60 && p <= 85);
  }

  const barHeat = (p) => (p > 90 ? ' hot' : p > 75 ? ' warm' : '');

  /* Barras animadas sem layout por quadro (perf): o tamanho final é aplicado de uma vez
   * (width/height em %) e a transição visual é feita com transform (FLIP via Web Animations),
   * que roda no compositor. Em repouso o elemento fica idêntico ao original (sem transform). */
  const BAR_EASE = 'cubic-bezier(.2, .7, .2, 1)';
  const REDUCED_MOTION = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : { matches: false };
  function animSize(el, prop, pct, ms) {
    if (!el) return;
    const v = Math.round(clamp(Number(pct) || 0, 0, 100) * 10) / 10;
    const prev = el._pct;
    if (prev === v) return;
    if (prev == null) {
      el.style.transition = 'background .3s';
      el.style.transformOrigin = prop === 'height' ? 'center bottom' : 'left center';
    }
    el._pct = v;
    el.style[prop] = v + '%';
    if (prev == null || prev < 0.5 || v < 0.5 || document.hidden || !el.animate || REDUCED_MOTION.matches) return;
    if (el._anim) el._anim.cancel();
    const r = prev / v;
    el._anim = el.animate([{ transform: prop === 'height' ? `scaleY(${r})` : `scaleX(${r})` }, { transform: 'none' }], { duration: ms, easing: BAR_EASE });
  }

  function setGauge(root, pct, detail) {
    if (!root) return;
    const p = clamp(Number(pct) || 0, 0, 100);
    const val = $('.val', root);
    if (val) {
      val.style.strokeDasharray = String(CIRC);
      val.style.strokeDashoffset = String(CIRC * (1 - p / 100));
    }
    setText($('.pct', root), fmtPct(p));
    if (detail != null) setText($('.gauge-info .d', root), detail);
    const card = root.classList.contains('gauge-card') ? root : (root.closest('.gauge-card') || root);
    card.classList.toggle('hot', p > 85);
    card.classList.toggle('warm', p > 60 && p <= 85);
    if (card !== root) {
      root.classList.toggle('hot', p > 85);
      root.classList.toggle('warm', p > 60 && p <= 85);
    }
  }

  function setMini(id, pct) {
    const el = document.getElementById(id);
    if (!el) return;
    const p = clamp(Number(pct) || 0, 0, 100);
    setText($('.v', el), fmtPct(p));
    const bar = $('.bar', el);
    if (bar) {
      animSize($('i', bar), 'width', p, 500);
      heatClass(bar, p);
    }
  }

  function renderCores(container, perCore) {
    if (!container) return;
    const n = perCore.length;
    if (container.children.length !== n) {
      container.innerHTML = perCore.map(() => '<div class="core"><div class="core-bar"><i></i></div><span>0</span></div>').join('');
    }
    /* núcleos de uma página oculta não precisam ser atualizados (refeitos ao entrar nela) */
    const pg = container.closest('.page');
    if (pg && !pg.classList.contains('active')) return;
    for (let i = 0; i < n; i++) {
      const core = container.children[i];
      const v = clamp(Number(perCore[i]) || 0, 0, 100);
      animSize($('.core-bar i', core), 'height', v, 400);
      setText($('span', core), Math.round(v));
      heatClass(core, v);
    }
  }

  /* só reescreve o innerHTML quando o conteúdo muda (evita recriar nós a cada 1,5 s) */
  function setHTML(el, html) {
    if (el && el._html !== html) { el._html = html; el.innerHTML = html; }
  }

  function kvRow(k, v, mono) {
    return `<div class="kv-row"><span>${esc(k)}</span><b${mono ? ' class="mono selectable"' : ''}>${v}</b></div>`;
  }

  /* =========================================================================
   * 8. Navegação, titlebar, relógio
   * ======================================================================= */
  const PAGES = ['dashboard', 'processes', 'performance', 'network', 'services', 'startup', 'cleanup', 'optimize', 'system'];
  const SEARCH_BY_PAGE = { processes: '#proc-search', network: '#net-search', services: '#svc-search' };

  function setPage(name, opts) {
    if (!PAGES.includes(name)) return;
    const prev = state.page;
    state.page = name;
    $$('.page').forEach((p) => p.classList.toggle('active', p.dataset.page === name));
    $$('.nav-item[data-page]').forEach((b) => b.classList.toggle('active', b.dataset.page === name));
    try { localStorage.setItem('syspulse.page', name); } catch (e) { /* ignore */ }
    closeCtx();
    requestAnimationFrame(redrawCharts);
    /* núcleos só são atualizados na página visível: sincroniza ao entrar */
    if (state.ov && (name === 'dashboard' || name === 'performance')) {
      const pc = state.ov.cpu && Array.isArray(state.ov.cpu.per_core) ? state.ov.cpu.per_core : [];
      renderCores($(name === 'dashboard' ? '#cores' : '#pf-cores'), pc);
    }
    if (prev !== name || (opts && opts.force)) onPageEnter(name);
  }

  let startupPhase = true;

  function onPageEnter(name) {
    switch (name) {
      case 'processes': run('procs', refreshProcesses); if (state.selectedPid) run('details', refreshDetails); break;
      case 'network':
        run('conns', refreshConnections); run('ifaces', refreshIfaces);
        /* ícones dos processos (mesmo cache da página Processos): precisa da lista de processos */
        if (Date.now() - state.procsAt > 15000) run('procs', refreshProcesses); else loadProcIcons();
        break;
      case 'services': refreshServices(); break;
      case 'startup': refreshStartup(); break;
      case 'system': refreshSystem(); break;
      case 'optimize': refreshBootTweaks(); break;
      case 'dashboard':
        /* na abertura, deixa o overview e a primeira pintura saírem antes da lista de processos (chamada pesada) */
        if (!state.procs.length) {
          if (startupPhase) { timers.procs = Date.now() - 5000 + 900; } else run('procs', refreshProcesses);
        }
        break;
      default: break;
    }
  }

  function refreshCurrentPage() {
    switch (state.page) {
      case 'dashboard': run('overview', refreshOverview); run('procs', refreshProcesses); break;
      case 'processes': run('procs', refreshProcesses); if (state.selectedPid) run('details', refreshDetails); break;
      case 'performance': run('overview', refreshOverview); break;
      case 'optimize': run('overview', refreshOverview); refreshBootTweaks(); break;
      case 'network': run('conns', refreshConnections); run('ifaces', refreshIfaces); break;
      case 'services': refreshServices(); break;
      case 'startup': refreshStartup(); break;
      case 'cleanup': cleanScan(); break;
      case 'system': refreshSystem(); break;
      default: break;
    }
    toast('Atualizado.', 'info', 1200);
  }

  function initNav() {
    $$('.nav-item[data-page]').forEach((b) => b.addEventListener('click', () => setPage(b.dataset.page)));
    let saved = 'dashboard';
    try { saved = localStorage.getItem('syspulse.page') || 'dashboard'; } catch (e) { /* ignore */ }
    if (!PAGES.includes(saved)) saved = 'dashboard';
    state.page = null;
    setPage(saved);
  }

  function initTitlebar() {
    const on = (id, fn) => { const el = document.getElementById(id); if (el) el.addEventListener('click', fn); };
    on('btn-min', () => api.win_minimize().catch(() => {}));
    on('btn-max', () => api.win_toggle_max().catch(() => {}));
    on('btn-close', () => api.win_close().catch(() => {}));
    const tb = $('#titlebar');
    if (tb) {
      tb.addEventListener('dblclick', (e) => {
        if (e.target.closest('button, #admin-badge, .tb-btn')) return;
        api.win_toggle_max().catch(() => {});
      });
    }
    const badge = $('#admin-badge');
    if (badge) badge.addEventListener('click', () => relaunchAsAdmin());
    const clockFmt = new Intl.DateTimeFormat('pt-BR', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
    const tick = () => { if (!document.hidden) setText('#clock', clockFmt.format(new Date())); };
    tick();
    setInterval(tick, 1000);
    document.addEventListener('visibilitychange', tick);
  }

  async function relaunchAsAdmin(btn) {
    if (state.isAdmin) { toast('Já em execução como administrador.', 'info'); return; }
    if (btn) btn.disabled = true;
    try {
      const r = await api.relaunch_as_admin();
      if (r) toast(r.msg || (r.ok ? 'Reiniciando…' : 'Falha ao elevar.'), r.ok ? 'ok' : 'warn');
    } catch (e) { /* toast já exibido */ } finally { if (btn) btn.disabled = false; }
  }

  function setAdmin(isAdmin) {
    state.isAdmin = !!isAdmin;
    const badge = $('#admin-badge');
    if (!badge) return;
    setText(badge, state.isAdmin ? 'Administrador' : 'Usuário padrão · clique para elevar');
    badge.classList.toggle('admin', state.isAdmin);
    badge.classList.toggle('user', !state.isAdmin);
    badge.title = state.isAdmin ? 'Executando com privilégios elevados' : 'Clique para reiniciar como administrador';
  }

  /* =========================================================================
   * 9. Agendador de polling
   * ======================================================================= */
  const timers = {};
  const inflight = {};

  async function guarded(key, fn) {
    if (inflight[key]) return;
    inflight[key] = true;
    try { await fn(); } catch (e) { /* já reportado */ } finally { inflight[key] = false; }
  }

  function poll(key, ms, fn) {
    const now = Date.now();
    if (inflight[key]) return;
    if (timers[key] && now - timers[key] < ms) return;
    timers[key] = now;
    guarded(key, fn);
  }

  function run(key, fn) {
    timers[key] = Date.now();
    return guarded(key, fn);
  }

  function startScheduler() {
    /* janela minimizada/oculta: nada é consultado; ao voltar, atualiza na hora */
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) return;
      run('overview', refreshOverview);
      timers.procs = 0;
      timers.conns = 0;
      timers.ifaces = 0;
      timers.details = 0;
    });
    setInterval(() => {
      if (document.hidden) return;
      poll('overview', 1500, refreshOverview);
      const pg = state.page;
      if (pg === 'processes') {
        if (!state.procPaused) poll('procs', 2500, refreshProcesses);
        if (state.selectedPid) poll('details', 3000, refreshDetails);
      } else if (pg === 'dashboard') {
        poll('procs', 5000, refreshProcesses);
      }
      if (pg === 'network') {
        poll('conns', 4000, refreshConnections);
        poll('ifaces', 4000, refreshIfaces);
        poll('procs', 15000, refreshProcesses); /* só para os ícones de processos novos */
      }
    }, 250);
  }

  /* =========================================================================
   * 10. Visão geral → dashboard, desempenho, sidebar, otimizar
   * ======================================================================= */
  async function refreshOverview() {
    const o = await api.overview();
    if (o) applyOverview(o);
  }

  function applyOverview(o) {
    state.prevOv = state.ov;
    state.ov = o;
    setAdmin(o.is_admin);

    const cpu = o.cpu || {}, mem = o.mem || {}, net = o.net_io || {}, dio = o.disk_io || {};
    const gpu = Array.isArray(o.gpu) && o.gpu.length ? o.gpu[0] : null;
    const cpuPct = Number(cpu.total) || 0;
    const memPct = Number(mem.percent) || 0;
    const gpuPct = gpu ? (Number(gpu.util) || 0) : 0;

    pushHist('cpu', cpuPct);
    pushHist('mem', memPct);
    pushHist('gpu', gpuPct);
    pushHist('rx', net.rx || 0);
    pushHist('tx', net.tx || 0);
    pushHist('dr', dio.read || 0);
    pushHist('dw', dio.write || 0);
    charts.forEach((c) => c.tick());

    if (state.prevOv && state.prevOv.cpu) {
      const dt = Math.max(0.2, (o.t || Date.now() / 1000) - (state.prevOv.t || 0));
      const dctx = (cpu.ctx || 0) - (state.prevOv.cpu.ctx || 0);
      if (dctx >= 0) state.ctxRate = dctx / dt;
    }

    /* gauges do dashboard */
    const counts = o.counts || {};
    setGauge($('#gauge-cpu'), cpuPct, `${fmtGHz(cpu.freq)} · ${fmtInt(counts.procs || 0)} proc.`);
    setGauge($('#gauge-mem'), memPct, `${fmtBytes(mem.used)} de ${fmtBytes(mem.total)}`);
    if (gpu) {
      const parts = [gpu.name || 'GPU'];
      /* a temperatura fica no selo abaixo (dashtemps.js), não repetida aqui */
      if (gpu.mem_total) parts.push(`${fmtMB(gpu.mem_used)} / ${fmtMB(gpu.mem_total)}`);
      setGauge($('#gauge-gpu'), gpuPct, parts.join(' · '));
    } else {
      setGauge($('#gauge-gpu'), 0, 'Nenhuma placa de vídeo detectada');
    }
    const disks = Array.isArray(o.disks) ? o.disks : [];
    const busiest = disks.reduce((a, d) => (!a || d.percent > a.percent ? d : a), null);
    setGauge($('#gauge-disk'), busiest ? busiest.percent : 0,
      busiest ? `${busiest.mount} ${fmtPct(busiest.percent)} · ${fmtBytes(busiest.free)} livres` : 'Sem discos');

    /* valores dos cards de gráfico */
    const netTxt = `↓ ${fmtRate(net.rx || 0)} · ↑ ${fmtRate(net.tx || 0)}`;
    const diskTxt = `L ${fmtRate(dio.read || 0)} · E ${fmtRate(dio.write || 0)}`;
    setText('#cv-cpu', fmtPct(cpuPct));
    setText('#cv-mem', fmtPct(memPct));
    setText('#cv-gpu', gpu ? fmtPct(gpuPct) : '—');
    setText('#cv-net', netTxt);
    setText('#cv-disk', diskTxt);
    setText('#pfv-cpu', `${fmtPct(cpuPct)} · ${fmtGHz(cpu.freq)}`);
    setText('#pfv-mem', `${fmtPct(memPct)} · ${fmtBytes(mem.used)}`);
    setText('#pfv-gpu', gpu ? (gpu.temp != null ? `${fmtPct(gpuPct)} · ${fmtTemp(gpu.temp)}` : fmtPct(gpuPct)) : 'Não detectada');
    setText('#pfv-net', netTxt);
    setText('#pfv-disk', diskTxt);

    /* núcleos */
    const perCore = Array.isArray(cpu.per_core) ? cpu.per_core : [];
    renderCores($('#cores'), perCore);
    renderCores($('#pf-cores'), perCore);

    /* sidebar */
    setMini('side-cpu', cpuPct);
    setMini('side-mem', memPct);
    setMini('side-gpu', gpuPct);

    /* card Sistema (stats) */
    setText('#st-procs', fmtInt(counts.procs || 0));
    setText('#st-threads', fmtInt(counts.threads || 0));
    setText('#st-handles', fmtInt(counts.handles || 0));
    setText('#st-uptime', fmtUptime(o.uptime));
    setText('#st-freq', fmtGHz(cpu.freq));
    setText('#st-swap', mem.swap_total ? `${fmtBytes(mem.swap_used)} / ${fmtBytes(mem.swap_total)}` : '—');
    setText('#st-ctx', `${fmtInt(state.ctxRate)}/s`);
    const stDisks = $('#st-disks');
    if (stDisks) {
      setHTML(stDisks, disks.map((d) => `<div class="disk-row"><span class="m">${esc(d.mount)}</span><div class="bar${barHeat(d.percent)}"><i style="width:${clamp(d.percent, 0, 100)}%"></i></div><span class="s">${fmtBytes(d.free)} livres</span></div>`).join(''));
    }

    /* detalhes da página desempenho */
    const gd = $('#pf-gpu-details');
    if (gd) {
      setHTML(gd, gpu ? [
        kvRow('Modelo', esc(gpu.name || '—')),
        kvRow('Temperatura', fmtTemp(gpu.temp)),
        kvRow('VRAM', gpu.mem_total ? `${fmtMB(gpu.mem_used)} / ${fmtMB(gpu.mem_total)}` : '—'),
        kvRow('Potência', gpu.power != null ? `${fmtNum(gpu.power, 0)} W${gpu.power_limit ? ` / ${fmtNum(gpu.power_limit, 0)} W` : ''}` : '—'),
        kvRow('Ventoinha', gpu.fan != null ? fmtPct(gpu.fan) : '—'),
        kvRow('Frequência da GPU', gpu.clock_sm != null ? `${fmtInt(gpu.clock_sm)} MHz` : '—'),
        kvRow('Frequência da memória', gpu.clock_mem != null ? `${fmtInt(gpu.clock_mem)} MHz` : '—'),
      ].join('') : '<div class="empty">Nenhuma placa de vídeo detectada</div>');
    }
    const md = $('#pf-mem-details');
    if (md) {
      setHTML(md, [
        kvRow('Em uso', `${fmtBytes(mem.used)} (${fmtPct(memPct)})`),
        kvRow('Disponível', fmtBytes(mem.available)),
        kvRow('Total', fmtBytes(mem.total)),
        kvRow('Arquivo de paginação', mem.swap_total ? `${fmtBytes(mem.swap_used)} / ${fmtBytes(mem.swap_total)} (${fmtPct(mem.swap_percent)})` : '—'),
      ].join(''));
    }

    /* página otimizar */
    setGauge($('#opt-mem-gauge'), memPct);
    setText('#opt-mem-text', `${fmtBytes(mem.used)} em uso · ${fmtBytes(mem.available)} disponíveis`);
  }

  /* =========================================================================
   * 11. Processos
   * ======================================================================= */
  const SYSTEM_USERS = ['', 'SYSTEM', 'SISTEMA', 'LOCAL SERVICE', 'NETWORK SERVICE', 'SERVIÇO LOCAL', 'SERVIÇO DE REDE', 'DWM-1', 'UMFD-0', 'UMFD-1'];
  const NICE_LABEL = { 64: 'Baixa', 16384: 'Abaixo do normal', 32: 'Normal', 32768: 'Acima do normal', 128: 'Alta', 256: 'Tempo real' };
  const NICE_LEVEL = { 64: 'idle', 16384: 'below', 32: 'normal', 32768: 'above', 128: 'high', 256: 'realtime' };
  const PRIO_OPTIONS = [['realtime', 'Tempo real'], ['high', 'Alta'], ['above', 'Acima do normal'], ['normal', 'Normal'], ['below', 'Abaixo do normal'], ['idle', 'Baixa']];

  function isSystemUser(u) {
    return SYSTEM_USERS.includes(String(u || '').trim().toUpperCase());
  }

  const isSystemProc = (p) => !p || isSystemUser(p.user);
  const procById = (pid) => state.procs.find((p) => p.pid === Number(pid));

  function statusClass(s) {
    s = String(s || '').toLowerCase();
    if (s === 'running') return 'running';
    if (s === 'stopped' || s === 'disk-sleep') return 'stopped';
    if (s === 'zombie' || s === 'dead') return 'zombie';
    return 'sleeping';
  }

  function statusLabel(s) {
    const m = { running: 'Em execução', sleeping: 'Inativo', stopped: 'Suspenso', zombie: 'Zumbi', dead: 'Encerrado', idle: 'Ocioso', 'disk-sleep': 'E/S' };
    return m[String(s || '').toLowerCase()] || (s || '—');
  }

  /* ---- Processos: ícones, origem, local (ADENDO 3) ----------------------- */
  const ORIGINS = {
    kernel: { l: 'Kernel', i: 'chip', t: 'Processo do kernel do Windows' },
    windows: { l: 'Windows', i: 'shield', t: 'Componente do sistema operacional' },
    microsoft: { l: 'Microsoft', i: 'shield', t: 'Assinado pela Microsoft' },
    signed: { l: 'Assinado', i: 'shield', t: 'Assinatura digital válida' },
    unknown: { l: 'Sem acesso', i: 'lock', t: 'Sem acesso ao arquivo (processo protegido; tente como administrador)' },
    pending: { l: 'Verificando…', i: 'dot', t: 'Verificação da assinatura em andamento' },
    unsigned: { l: 'Sem assinatura', i: 'warn', t: 'Executável sem assinatura digital' },
    invalid: { l: 'Inválida', i: 'warn', t: 'Assinatura inválida, adulterada ou não confiável' },
  };
  const ORIGIN_ORDER = ['kernel', 'windows', 'microsoft', 'signed', 'unknown', 'pending', 'unsigned', 'invalid'];
  const ORIGIN_FILTER = { kernel: 'windows', windows: 'windows', microsoft: 'microsoft', signed: 'thirdparty', unsigned: 'unsigned', invalid: 'unsigned' };
  const ORIGIN_SVG = {
    shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M9 12l2 2 4-4"/>',
    warn: '<path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>',
    chip: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M10 10h4v4h-4zM9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
    lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  };
  const SIG_LABEL = {
    valid: 'Válida', notsigned: 'Não assinado', hashmismatch: 'Hash não confere', nottrusted: 'Não confiável',
    unknownerror: 'Erro ao verificar', notsupportedfileformat: 'Formato não suportado', incompatible: 'Incompatível',
  };

  /* cache de ícones: chave → dataURI, ou null = "sem ícone" (não pedir de novo) */
  const iconCache = new Map();
  let iconBusy = false;

  const originOf = (p) => (p && ORIGINS[p.origin] ? p.origin : '');
  const originRank = (p) => { const i = ORIGIN_ORDER.indexOf(originOf(p)); return i < 0 ? 99 : i; };
  const iconSrc = (key) => (key ? iconCache.get(key) || null : null);

  function originIcon(kind) {
    if (kind === 'dot') return '<i class="odot"></i>';
    return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ORIGIN_SVG[kind] || ''}</svg>`;
  }

  function sigInfo(status) {
    const s = String(status || '').trim();
    if (!s) return null;
    const k = s.toLowerCase();
    return { label: SIG_LABEL[k] || s, cls: k === 'valid' ? 'ok' : k === 'notsigned' ? 'warn' : 'danger' };
  }

  function originChip(origin, publisher, sigStatus) {
    const o = ORIGINS[origin];
    if (!o) return '<span class="muted">—</span>';
    const sig = sigInfo(sigStatus);
    const tip = [publisher, sig ? `Assinatura: ${sig.label}` : o.t].filter(Boolean).join(' · ');
    return `<span class="origin o-${origin}" title="${esc(tip)}">${originIcon(o.i)}<span>${esc(o.l)}</span></span>`;
  }

  /* encurta no meio: mantém a unidade e o máximo de segmentos finais que couberem */
  function shortPath(p, max) {
    p = String(p || '');
    max = max || 38;
    if (p.length <= max) return p;
    const unc = p.startsWith('\\\\');
    const parts = p.split('\\').filter(Boolean);
    const head = unc ? `\\\\${parts.shift()}` : parts.shift();
    let tail = parts.pop() || '';
    if (head.length + tail.length + 3 > max) {
      return `${head}\\…${tail.slice(-(Math.max(8, max - head.length - 3)))}`;
    }
    while (parts.length) {
      const next = parts[parts.length - 1] + '\\' + tail;
      if (head.length + next.length + 3 > max) break;
      tail = next;
      parts.pop();
    }
    return `${head}\\…\\${tail}`;
  }

  const normName = (s) => String(s || '').trim().toLowerCase().replace(/\.exe$/, '');
  const descDiffers = (p) => !!(p && p.desc && normName(p.desc) !== normName(p.name));

  function procIconHTML(p, lg) {
    const src = iconSrc(p && p.icon);
    if (src) return `<img class="picon${lg ? ' lg' : ''}" src="${esc(src)}" alt="" draggable="false">`;
    return pico(p ? p.name : '?');
  }

  function nameCellHTML(p) {
    const desc = descDiffers(p) ? `<span class="pdesc">${esc(p.desc)}</span>` : '';
    const tip = [p.name, descDiffers(p) ? p.desc : '', p.company].filter(Boolean).join('\n');
    /* estado fora do normal (suspenso/zumbi) vira uma etiqueta ao lado do nome quando a coluna Estado
       está oculta (telas médias). "sleeping" é o estado comum no Windows (aparece até em processos
       ocupados), então não ganha etiqueta. O nome fica num span próprio que encolhe com reticências,
       para a etiqueta nunca ser cortada. */
    const raw = String(p.status || '').toLowerCase();
    const flag = (raw === 'stopped' || raw === 'zombie' || raw === 'dead')
      ? `<span class="pflag status ${statusClass(p.status)}">${esc(statusLabel(p.status))}</span>` : '';
    return `<span class="pcell" title="${esc(tip)}">${procIconHTML(p)}<span class="ptxt"><span class="pn"><span class="pnm">${esc(p.name)}</span>${flag}</span>${desc}</span></span>`;
  }

  const compactMQ = window.matchMedia ? window.matchMedia('(max-width: 1560px)') : null;
  if (compactMQ && compactMQ.addEventListener) compactMQ.addEventListener('change', () => { if (state.page === 'processes') renderProcTable(); });

  function dirCellHTML(p) {
    if (!p.dir) return '<span class="pdir empty-dir">—</span>';
    const max = compactMQ && compactMQ.matches ? 24 : 38;
    return `<span class="pdir mono" title="${esc(p.path || p.dir)}\n(Ctrl+clique para abrir o local)">${esc(shortPath(p.dir, max))}</span>` +
      `<button class="pdir-open" data-open="1" title="Abrir local do arquivo" tabindex="-1">${icon('i-folder')}</button>`;
  }

  /* pede, em lotes de até 60, os ícones que ainda não estão no cache */
  async function loadProcIcons() {
    if (iconBusy) return;
    const fn = backend && backend.process_icons;
    const missing = [];
    const seen = new Set();
    for (const p of state.procs) {
      const k = p && p.icon;
      if (k && !iconCache.has(k) && !seen.has(k)) { seen.add(k); missing.push(k); }
    }
    if (!missing.length) return;
    if (typeof fn !== 'function') { missing.forEach((k) => iconCache.set(k, null)); return; }
    iconBusy = true;
    try {
      for (let i = 0; i < missing.length; i += 60) {
        const batch = missing.slice(i, i + 60);
        let res = null;
        try { res = await api.process_icons(batch); } catch (e) { res = null; }
        batch.forEach((k) => {
          const v = res && typeof res[k] === 'string' && res[k].startsWith('data:') ? res[k] : null;
          iconCache.set(k, v);
        });
        patchProcIcons();
      }
    } finally {
      iconBusy = false;
      trimIconCache();
    }
  }

  /* limite do cache (data URIs ocupam memória): acima de ICON_CACHE_MAX descarta as entradas mais
     antigas (ordem de inserção do Map) que não pertencem a nenhum processo vivo */
  const ICON_CACHE_MAX = 400;
  function trimIconCache() {
    if (iconCache.size <= ICON_CACHE_MAX) return;
    const live = new Set();
    for (const p of state.procs) if (p && p.icon) live.add(p.icon);
    for (const k of iconCache.keys()) {
      if (iconCache.size <= ICON_CACHE_MAX) break;
      if (!live.has(k)) iconCache.delete(k);
    }
  }

  /* troca o avatar de letra pelo ícone real nas células existentes, sem reconstruir a tabela */
  function patchProcIcons() {
    /* reescreve só a célula de nome das linhas cujo ícone acabou de chegar */
    if (state.page === 'processes') {
      for (const p of state.procs) {
        const r = procRows.get(p.pid);
        if (!r || !p.icon || !r.tr.isConnected || !iconSrc(p.icon)) continue;
        const h = nameCellHTML(p);
        if (r.html[0] !== h) { r.html[0] = h; r.tds[0].innerHTML = h; }
      }
    }
    /* Rede: a célula de processo usa o mesmo cache; keyedRows só reescreve as células que mudaram */
    if (state.page === 'network' && state.conns.length) renderConnections();
    const head = $('#proc-details-body .detail-head .dh-ico');
    if (head && state.details && !$('img', head)) {
      const p = procById(state.details.pid);
      const src = iconSrc(p && p.icon);
      if (src) head.innerHTML = `<img class="picon lg" src="${esc(src)}" alt="" draggable="false">`;
    }
  }

  function ensureOriginBar() {
    let bar = $('#proc-origin');
    if (bar) return bar;
    const wrap = $('#proc-body') && $('#proc-body').closest('.table-wrap');
    if (!wrap) return null;
    bar = document.createElement('div');
    bar.id = 'proc-origin';
    bar.className = 'origin-bar hidden';
    wrap.parentNode.insertBefore(bar, wrap);
    bar.addEventListener('click', (e) => {
      const chip = e.target.closest('[data-ofilter]');
      if (!chip) return;
      const f = chip.dataset.ofilter;
      const sel = $('#proc-filter');
      state.procFilter = state.procFilter === f ? 'all' : f;
      if (sel) sel.value = state.procFilter;
      renderProcTable();
    });
    return bar;
  }

  function renderOriginBar() {
    const bar = ensureOriginBar();
    if (!bar) return;
    const counts = {};
    let total = 0;
    state.procs.forEach((p) => { const o = originOf(p); if (o) { counts[o] = (counts[o] || 0) + 1; total++; } });
    if (!total) { bar.classList.add('hidden'); return; }
    bar.classList.remove('hidden');
    const present = ORIGIN_ORDER.filter((o) => counts[o]);
    const segs = present.map((o) => `<i class="o-${o}" style="flex:${counts[o]}" title="${esc(ORIGINS[o].l)}: ${fmtInt(counts[o])}"></i>`).join('');
    const chips = present.map((o) => {
      const f = ORIGIN_FILTER[o];
      const on = f && state.procFilter === f ? ' on' : '';
      return `<${f ? `button type="button" data-ofilter="${f}"` : 'span'} class="ob-chip o-${o}${on}" title="${esc(ORIGINS[o].t)}${f ? ' · clique para filtrar' : ''}"><i></i>${esc(ORIGINS[o].l)}<b>${fmtInt(counts[o])}</b></${f ? 'button' : 'span'}>`;
    }).join('');
    const html = `<div class="ob-head"><span class="ob-title">Origem</span><div class="ob-track">${segs}</div></div><div class="ob-legend">${chips}</div>`;
    if (bar._html !== html) { bar._html = html; bar.innerHTML = html; }
  }

  async function refreshProcesses() {
    const list = await api.processes();
    if (!Array.isArray(list)) return;
    state.procs = list;
    state.procsAt = Date.now();
    if (state.page === 'processes') { renderProcTable(); loadProcIcons(); }
    if (state.page === 'network') { if (state.conns.length) renderConnections(); loadProcIcons(); }
    if (state.page === 'dashboard') renderTop();
    if (state.selectedPid != null && !procById(state.selectedPid)) {
      state.selectedPid = null;
      state.details = null;
      renderDetailsEmpty('Processo finalizado', 'O processo selecionado não está mais em execução.');
    }
  }

  function filteredProcs() {
    const q = state.procSearch.trim().toLowerCase();
    const f = state.procFilter;
    const me = (state.username || '').toLowerCase();
    let list = state.procs;
    if (f === 'user') list = list.filter((p) => (me ? String(p.user || '').toLowerCase() === me : !isSystemUser(p.user)));
    else if (f === 'system') list = list.filter((p) => isSystemUser(p.user));
    else if (f === 'windows') list = list.filter((p) => p.origin === 'windows' || p.origin === 'kernel');
    else if (f === 'microsoft') list = list.filter((p) => p.origin === 'microsoft');
    else if (f === 'thirdparty') list = list.filter((p) => p.origin === 'signed');
    else if (f === 'unsigned') list = list.filter((p) => p.origin === 'unsigned' || p.origin === 'invalid');
    if (q) {
      const hay = (p) => [p.name, p.pid, p.user, p.desc, p.company, p.publisher, p.dir].some((v) => String(v == null ? '' : v).toLowerCase().includes(q));
      list = list.filter(hay);
    }
    const { key, dir } = state.procSort;
    const mul = dir === 'asc' ? 1 : -1;
    const textKeys = ['name', 'user', 'status'];
    list = list.slice().sort((a, b) => {
      let r;
      if (key === 'origin') r = originRank(a) - originRank(b);
      else if (key === 'dir') {
        /* pastas vazias sempre no fim, independente da direção */
        if (!a.dir !== !b.dir) return a.dir ? -1 : 1;
        r = COLL_BASE.compare(String(a.dir || ''), String(b.dir || ''));
      } else if (textKeys.includes(key)) r = COLL_BASE.compare(String(a[key] || ''), String(b[key] || ''));
      else r = (Number(a[key]) || 0) - (Number(b[key]) || 0);
      if (r === 0 && (key === 'origin' || key === 'dir')) r = COLL_BASE.compare(String(a.name || ''), String(b.name || ''));
      if (r === 0) r = a.pid - b.pid;
      return r * mul;
    });
    return list;
  }

  /* ---- tabelas com linhas reaproveitadas (perf) -------------------------
   * Em vez de recriar centenas de <tr> a cada atualização, mantém um cache
   * chave → { tr, tds, html[] } e só reescreve as células cujo HTML mudou.
   * A ordem é ajustada movendo os nós existentes (insertBefore). */
  function keyedRows(body, cache, list, keyOf, tdClasses, cellsOf, decorate) {
    const desired = new Array(list.length);
    for (let i = 0; i < list.length; i++) {
      const item = list[i];
      const key = keyOf(item);
      let r = cache.get(key);
      if (!r) {
        const tr = document.createElement('tr');
        const tds = tdClasses.map((cls) => {
          const td = document.createElement('td');
          if (cls) td.className = cls;
          tr.appendChild(td);
          return td;
        });
        r = { tr, tds, html: new Array(tds.length).fill(null) };
        cache.set(key, r);
      }
      r.seen = true;
      const cells = cellsOf(item);
      for (let c = 0; c < cells.length; c++) {
        if (r.html[c] !== cells[c]) { r.html[c] = cells[c]; r.tds[c].innerHTML = cells[c]; }
      }
      if (decorate) decorate(r, item);
      desired[i] = r.tr;
    }
    reorderChildren(body, desired);
  }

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

  /* descarta do cache as linhas que não existem mais (processo/serviço/conexão sumiu) */
  function pruneRows(cache, alive) {
    if (cache.size <= alive.size + 32) return;
    for (const k of cache.keys()) if (!alive.has(k)) cache.delete(k);
  }

  function setAttr(el, name, value) {
    if (value == null || value === '') { if (el.hasAttribute(name)) el.removeAttribute(name); return; }
    if (el.getAttribute(name) !== value) el.setAttribute(name, value);
  }

  const PROC_TD = ['name', 'origin-cell', 'num', 'num cpu', 'num', 'num col-thr', 'user-cell', 'dir', 'st-cell'];
  const procRows = new Map();

  function procCells(p) {
    const cpu = Math.max(0, Number(p.cpu) || 0);
    const st = statusLabel(p.status);
    return [
      nameCellHTML(p),
      originChip(p.origin, p.publisher),
      String(p.pid),
      `<span class="heat" style="--p:${Math.round(clamp(cpu, 0, 100))}">${fmtNum(cpu, 1)}%</span>`,
      fmtBytes(p.mem),
      fmtInt(p.threads),
      esc(p.user || '—'),
      dirCellHTML(p),
      `<span class="status ${statusClass(p.status)}" title="${esc(st)}"><span class="st-l">${esc(st)}</span></span>`,
    ];
  }

  function decorateProcRow(r, p) {
    const tr = r.tr;
    if (r.pid !== p.pid) { r.pid = p.pid; tr.dataset.pid = p.pid; }
    const sel = p.pid === state.selectedPid;
    if (tr.classList.contains('selected') !== sel) tr.classList.toggle('selected', sel);
    if (r.ikey !== (p.icon || '')) { r.ikey = p.icon || ''; setAttr(r.tds[0], 'data-ikey', r.ikey); }
    if (r.user !== (p.user || '')) { r.user = p.user || ''; r.tds[6].title = r.user; }
  }

  function renderProcTable() {
    const body = $('#proc-body');
    if (!body) return;
    const list = filteredProcs();
    if (!list.length && state.procs.length) {
      body.innerHTML = `<tr class="no-rows"><td colspan="${$$('#proc-table thead th').length || 9}"><div class="empty sm"><p>Nenhum processo corresponde à busca/filtro.</p></div></td></tr>`;
    } else {
      keyedRows(body, procRows, list, (p) => p.pid, PROC_TD, procCells, decorateProcRow);
    }
    pruneRows(procRows, new Set(state.procs.map((p) => p.pid)));
    renderOriginBar();

    const threads = list.reduce((a, p) => a + (Number(p.threads) || 0), 0);
    const total = state.procs.length;
    const countTxt = list.length === total
      ? `${plural(total, 'processo', 'processos')} · ${plural(threads, 'thread', 'threads')}`
      : `${fmtInt(list.length)} de ${plural(total, 'processo', 'processos')} · ${plural(threads, 'thread', 'threads')}`;
    setText('#proc-count', countTxt);

    $$('#proc-table th[data-sort]').forEach((th) => {
      th.classList.toggle('asc', th.dataset.sort === state.procSort.key && state.procSort.dir === 'asc');
      th.classList.toggle('desc', th.dataset.sort === state.procSort.key && state.procSort.dir === 'desc');
    });
  }

  function renderTop() {
    const byCpu = state.procs.slice().sort((a, b) => (b.cpu || 0) - (a.cpu || 0)).slice(0, 5);
    const byMem = state.procs.slice().sort((a, b) => (b.mem || 0) - (a.mem || 0)).slice(0, 5);
    const row = (p, val, w) => `<div class="top-row" data-pid="${p.pid}" title="PID ${p.pid}"><span class="name">${esc(p.name)}</span><span class="val">${val}</span><div class="bar"><i style="width:${clamp(w, 0, 100)}%"></i></div></div>`;
    const topCpu = $('#top-cpu');
    if (topCpu) {
      const mx = Math.max(1, byCpu[0] ? byCpu[0].cpu : 1);
      topCpu.innerHTML = byCpu.map((p) => row(p, fmtPct(p.cpu, 1), (p.cpu / mx) * 100)).join('') || '<div class="empty">Sem dados</div>';
    }
    const topMem = $('#top-mem');
    if (topMem) {
      const mx = Math.max(1, byMem[0] ? byMem[0].mem : 1);
      topMem.innerHTML = byMem.map((p) => row(p, fmtBytes(p.mem), Math.max(4, (p.mem / mx) * 100))).join('') || '<div class="empty">Sem dados</div>';
    }
  }

  /* abaixo de 1250 px o painel de detalhes fica embaixo da tabela (uma coluna) */
  const singleColMQ = window.matchMedia ? window.matchMedia('(max-width: 1250px)') : null;

  function selectProc(pid, reveal) {
    pid = pid == null ? null : Number(pid);
    state.selectedPid = pid;
    $$('#proc-body tr').forEach((tr) => tr.classList.toggle('selected', Number(tr.dataset.pid) === pid));
    if (pid == null) { renderDetailsEmpty(); return; }
    const body = detailsBody();
    if (body && !(state.details && state.details.pid === pid)) body.innerHTML = '<div class="empty sm"><p>Carregando detalhes…</p></div>';
    run('details', refreshDetails);
    /* em uma coluna o painel cai abaixo da tabela, fora da tela: traz para a vista ao selecionar */
    if (reveal && singleColMQ && singleColMQ.matches) {
      const panel = $('#proc-details');
      if (panel) requestAnimationFrame(() => panel.scrollIntoView({ block: 'nearest', behavior: 'smooth' }));
    }
  }

  let detailsEmptyHTML = '';

  function detailsBody() {
    let body = $('#proc-details-body');
    const host = $('#proc-details');
    if (!body && host) {
      body = document.createElement('div');
      body.id = 'proc-details-body';
      host.appendChild(body);
    }
    return body;
  }

  function renderDetailsEmpty(text, hint) {
    const body = detailsBody();
    if (!body) return;
    if (!detailsEmptyHTML) {
      const existing = $('.empty', body);
      detailsEmptyHTML = existing ? existing.outerHTML
        : '<div class="empty"><p>Selecione um processo</p><small>Os detalhes, conexões e arquivos abertos aparecem aqui.</small></div>';
    }
    body.innerHTML = detailsEmptyHTML;
    const p = $('.empty p', body);
    if (p && text) p.textContent = text;
    const small = $('.empty small', body);
    if (small && hint != null) small.textContent = hint;
  }

  async function refreshDetails() {
    const pid = state.selectedPid;
    if (pid == null) return;
    const d = await api.process_details(pid);
    if (state.selectedPid !== pid) return;
    state.details = d;
    renderDetails(d);
  }

  function renderDetails(d) {
    const body = detailsBody();
    if (!body || !d) return;
    if (d.error) {
      body.innerHTML = `<div class="empty">Não foi possível ler o processo.<br><span class="mono">${esc(d.error)}</span></div>`;
      return;
    }
    const p = procById(d.pid);
    const suspended = String(d.status).toLowerCase() === 'stopped';
    const level = NICE_LEVEL[d.nice] || '';
    const mem = d.mem || {}, io = d.io || {}, ct = d.cpu_times || {};
    const conns = Array.isArray(d.connections) ? d.connections : [];
    const files = Array.isArray(d.open_files) ? d.open_files : [];
    const kids = Array.isArray(d.children) ? d.children : [];
    const user = d.username || (p && p.user) || '';
    /* metadados do arquivo: detalhes do backend, com fallback para a linha da tabela */
    const pick = (k) => (d[k] != null && d[k] !== '' ? d[k] : (p && p[k]) || '');
    const fDesc = pick('desc'), fCompany = pick('company'), fPublisher = pick('publisher'), fOrigin = pick('origin');
    const fDir = (p && p.dir) || (d.exe ? String(d.exe).replace(/\\[^\\]*$/, '') : '');
    const sig = sigInfo(d.sig_status);
    const headIcon = procIconHTML(p || { name: d.name, icon: '' }, true);
    const headDesc = descDiffers({ name: d.name, desc: fDesc }) ? `<div class="dh-desc" title="${esc(fDesc)}">${esc(fDesc)}</div>` : '';
    const fileSection = `
      <div class="detail-section file-section"><h4>Arquivo</h4>
        <div class="kv">
          ${kvRow('Descrição', esc(fDesc || '—'))}
          ${kvRow('Empresa', esc(fCompany || '—'))}
          ${kvRow('Produto', esc(d.product || '—'))}
          ${kvRow('Versão', d.version ? `<span class="mono selectable">${esc(d.version)}</span>` : '—')}
          <div class="kv-row sig-row"><span>Assinatura</span><b>${fPublisher ? `<span class="sig-pub selectable" title="${esc(fPublisher)}">${esc(fPublisher)}</span>` : ''}${(sig || fOrigin) ? `<span class="sig-line">${sig ? `<span class="sig-st ${sig.cls}" title="${esc(d.sig_status)}">${esc(sig.label)}</span>` : ''}${fOrigin ? originChip(fOrigin, fPublisher, d.sig_status) : ''}</span>` : ''}${!fPublisher && !sig && !fOrigin ? '—' : ''}</b></div>
          <div class="kv-row"><span>Pasta</span>${fDir ? `<button class="btn ghost xs" data-act="open">${icon('i-folder')}<span>Abrir local</span></button>` : ''}</div>
          <div class="mono selectable file-dir">${esc(fDir || '—')}</div>
        </div>
      </div>`;

    body.innerHTML = `
      <div class="detail-head">
        <div class="row dh-row"><span class="dh-ico">${headIcon}</span><div class="dh-title"><h2 class="name selectable" title="${esc(d.name)}">${esc(d.name)}</h2>${headDesc}</div></div>
        <div class="meta"><span class="chip">PID ${d.pid}</span><span class="status ${statusClass(d.status)}">${esc(statusLabel(d.status))}</span>${p && p.cpu != null ? `<span class="chip">${fmtPct(p.cpu, 1)} CPU</span>` : ''}${p && p.mem != null ? `<span class="chip">${fmtBytes(p.mem)}</span>` : ''}</div>
      </div>
      <div class="detail-actions">
        <button class="btn danger xs" data-act="kill">${icon('i-x')}<span>Finalizar</span></button>
        <button class="btn xs" data-act="killtree">${icon('i-trash')}<span>Finalizar árvore</span></button>
        <button class="btn xs" data-act="${suspended ? 'resume' : 'suspend'}">${icon(suspended ? 'i-play' : 'i-pause')}<span>${suspended ? 'Retomar' : 'Suspender'}</span></button>
        <button class="btn ghost xs" data-act="open">${icon('i-folder')}<span>Abrir local</span></button>
        <select class="select xs" data-act="priority" title="Prioridade">
          ${PRIO_OPTIONS.map(([v, l]) => `<option value="${v}"${v === level ? ' selected' : ''}>${l}</option>`).join('')}
        </select>
      </div>
      ${fileSection}
      <div class="detail-section"><h4>Geral</h4>
        <div class="kv">
          ${kvRow('Usuário', esc(user || '—'))}
          ${kvRow('Iniciado em', esc(d.created || '—'))}
          ${kvRow('Pai', esc(d.parent || '—'))}
          ${kvRow('Prioridade', esc(NICE_LABEL[d.nice] || (d.nice != null ? String(d.nice) : '—')))}
          ${kvRow('Afinidade', Array.isArray(d.affinity) && d.affinity.length ? plural(d.affinity.length, 'núcleo', 'núcleos') : '—')}
          ${kvRow('Tempo de CPU', (ct.user != null || ct.system != null) ? fmtSecs((ct.user || 0) + (ct.system || 0)) : '—')}
        </div>
        <div class="kv">
          <div class="kv-row"><span>Executável</span></div>
          <div class="mono selectable">${esc(d.exe || '—')}</div>
          <div class="kv-row"><span>Linha de comando</span></div>
          <div class="mono selectable">${esc(d.cmdline || '—')}</div>
          <div class="kv-row"><span>Pasta de trabalho</span></div>
          <div class="mono selectable">${esc(d.cwd || '—')}</div>
        </div>
      </div>
      <div class="detail-section"><h4>Memória</h4>
        <div class="kv">
          ${kvRow('Conjunto de trabalho (RSS)', fmtBytes(mem.rss || 0))}
          ${kvRow('Privada', fmtBytes(mem.private || 0))}
          ${kvRow('Virtual (VMS)', fmtBytes(mem.vms || 0))}
          ${kvRow('Arquivo de paginação', fmtBytes(mem.pagefile || 0))}
        </div>
      </div>
      <div class="detail-section"><h4>E/S</h4>
        <div class="kv">
          ${kvRow('Leitura', `${fmtBytes(io.read_bytes || 0)} · ${plural(io.read_count || 0, 'operação', 'operações')}`)}
          ${kvRow('Escrita', `${fmtBytes(io.write_bytes || 0)} · ${plural(io.write_count || 0, 'operação', 'operações')}`)}
        </div>
      </div>
      <div class="detail-section"><h4>Threads / Identificadores</h4>
        <div class="kv">
          ${kvRow('Threads', fmtInt(d.threads || 0))}
          ${kvRow('Identificadores', fmtInt(d.handles || 0))}
        </div>
      </div>
      <div class="detail-section"><h4>Conexões (${conns.length})</h4>
        ${conns.length ? `<div class="mono scroll selectable">${conns.map((c) => `<div class="row"><span class="chip">${esc(c.type)}</span> ${esc(c.laddr || '*')} → ${esc(c.raddr || '*')} <span class="status ${netStatusClass(c.status)}">${esc(connState(c.status))}</span></div>`).join('')}</div>` : '<div class="empty">Nenhuma conexão</div>'}
      </div>
      <div class="detail-section"><h4>Arquivos abertos (${files.length})</h4>
        ${files.length ? `<div class="mono scroll selectable">${files.map((f) => `<div class="row">${esc(f)}</div>`).join('')}</div>` : '<div class="empty">Nenhum arquivo listado</div>'}
      </div>
      <div class="detail-section"><h4>Processos filhos (${kids.length})</h4>
        ${kids.length ? `<div class="mono scroll">${kids.map((k) => `<div class="row child" data-pid="${k.pid}">${esc(k.name)} <span class="muted">(${k.pid})</span></div>`).join('')}</div>` : '<div class="empty">Nenhum processo filho</div>'}
      </div>`;
  }

  /* kill_process/kill_tree/suspend_process/set_priority aceitam `started` (epoch) como último
     argumento opcional: o backend recusa a ação se o PID já pertencer a outro processo */
  const PROC_STARTED_ARG = true;

  /* processos cujo fim (ou suspensão) derruba a sessão ou o Windows */
  const CRITICAL_PROCS = new Set(['system', 'registry', 'smss.exe', 'csrss.exe', 'wininit.exe', 'winlogon.exe', 'services.exe',
    'lsass.exe', 'lsaiso.exe', 'svchost.exe', 'dwm.exe', 'fontdrvhost.exe', 'memory compression', 'secure system', 'msmpeng.exe']);
  const isCriticalProc = (p, name) => CRITICAL_PROCS.has(String((p && p.name) || name || '').trim().toLowerCase()) ||
    !!(p && (p.origin === 'kernel' || (p.origin === 'windows' && isSystemProc(p))));

  async function procAction(action, pid) {
    pid = Number(pid);
    const p = procById(pid);
    const name = p ? p.name : (state.details && state.details.pid === pid ? state.details.name : `PID ${pid}`);
    /* hora de início da linha: o backend pode usá-la para não agir sobre um PID reaproveitado */
    const started = p && Number(p.started) > 0 ? Number(p.started) : null;
    const withStarted = (args) => (started != null && PROC_STARTED_ARG ? args.concat([started]) : args);
    const critical = isCriticalProc(p, name);
    const who = `<b>${esc(name)}</b> (PID ${pid})`;
    const strongNote = '<p class="danger-note">Finalizar este processo pode travar ou reiniciar o Windows.</p>';
    let res = null;
    try {
      if (action === 'kill') {
        const ok = critical
          ? await confirm('Finalizar processo do sistema', `<p>${who} é um processo essencial do Windows.</p>${strongNote}`,
            { okLabel: 'Finalizar mesmo assim', strong: true })
          : await confirm('Finalizar processo', `<p>Finalizar ${who}?</p><p class="muted">Dados não salvos neste programa serão perdidos.</p>`,
            { okLabel: 'Finalizar', danger: true });
        if (!ok) return;
        res = await api.kill_process(...withStarted([pid, true]));
      } else if (action === 'killtree') {
        const ok = await confirm('Finalizar árvore de processos',
          `<p>Finalizar ${who} e <b>todos os seus processos filhos</b>?</p>${critical ? strongNote : '<p class="muted">Dados não salvos serão perdidos.</p>'}`,
          { okLabel: 'Finalizar árvore', danger: true, strong: critical });
        if (!ok) return;
        res = await api.kill_tree(...withStarted([pid]));
      } else if (action === 'suspend') {
        const ok = critical
          ? await confirm('Suspender processo do sistema', `<p>${who} é um processo essencial do Windows.</p><p class="danger-note">Suspender este processo pode travar o Windows (mouse, teclado e tela podem parar de responder).</p>`,
            { okLabel: 'Suspender mesmo assim', strong: true })
          : await confirm('Suspender processo', `<p>Suspender ${who}?</p><p class="muted">O programa fica congelado até ser retomado (menu de contexto → Retomar).</p>`,
            { okLabel: 'Suspender', danger: true });
        if (!ok) return;
        res = await api.suspend_process(...withStarted([pid]));
      } else if (action === 'resume') {
        res = await api.resume_process(pid);
      } else if (action === 'open') {
        res = await api.open_location(pid);
        if (res && res.ok) res = { ok: true, msg: `Abrindo local: ${res.msg}` };
      } else if (action === 'search') {
        res = await api.search_online(name);
        if (res && res.ok && !res.msg) res = { ok: true, msg: `Pesquisando "${name}" no navegador.` };
      } else if (action === 'copy') {
        const ok = await copyText(name);
        toast(ok ? `"${name}" copiado.` : 'Não foi possível copiar.', ok ? 'ok' : 'danger');
        return;
      } else if (action.startsWith('prio:')) {
        const level = action.slice(5);
        if (level === 'realtime') {
          const ok = await confirm('Prioridade Tempo real',
            `<p>Definir ${who} como <b>Tempo real</b>?</p><p class="danger-note">A prioridade Tempo real pode congelar o mouse e o teclado.</p>`,
            { okLabel: 'Definir Tempo real', strong: true });
          if (!ok) { if (state.selectedPid === pid && state.details) renderDetails(state.details); return; }
        }
        res = await api.set_priority(...withStarted([pid, level]));
      } else {
        return;
      }
    } catch (e) {
      return;
    }
    reportResult(res);
    run('procs', refreshProcesses);
    if (state.selectedPid != null) run('details', refreshDetails);
  }

  function reportResult(res, okMsg) {
    if (!res) return;
    toast(res.msg || (res.ok ? (okMsg || 'Concluído.') : 'Falha na operação.'), res.ok ? 'ok' : 'danger');
  }

  function initProcesses() {
    const body = $('#proc-body');
    if (body) {
      body.addEventListener('click', (e) => {
        const tr = e.target.closest('tr[data-pid]');
        if (!tr) return;
        const openBtn = e.target.closest('.pdir-open');
        if (openBtn || (e.ctrlKey && e.target.closest('td.dir .pdir.mono'))) {
          e.preventDefault();
          procAction('open', tr.dataset.pid);
          if (Number(tr.dataset.pid) !== state.selectedPid) selectProc(tr.dataset.pid);
          return;
        }
        selectProc(tr.dataset.pid, true);
      });
      body.addEventListener('contextmenu', (e) => {
        const tr = e.target.closest('tr[data-pid]');
        if (!tr) return;
        e.preventDefault();
        selectProc(tr.dataset.pid);
        openCtx(e.clientX, e.clientY, Number(tr.dataset.pid));
      });
    }
    $$('#proc-table th[data-sort]').forEach((th) => {
      th.classList.add('sortable');
      th.addEventListener('click', () => {
        const key = th.dataset.sort;
        if (state.procSort.key === key) {
          state.procSort.dir = state.procSort.dir === 'asc' ? 'desc' : 'asc';
        } else {
          state.procSort = { key, dir: ['name', 'user', 'status', 'origin', 'dir'].includes(key) ? 'asc' : 'desc' };
        }
        renderProcTable();
      });
    });
    const search = $('#proc-search');
    if (search) search.addEventListener('input', () => { state.procSearch = search.value; renderProcTable(); });
    const filter = $('#proc-filter');
    if (filter) filter.addEventListener('change', () => { state.procFilter = filter.value; renderProcTable(); });
    const refresh = $('#proc-refresh');
    if (refresh) refresh.addEventListener('click', () => { run('procs', refreshProcesses); if (state.selectedPid != null) run('details', refreshDetails); });
    const pause = $('#proc-pause');
    if (pause) {
      pause.addEventListener('click', () => {
        state.procPaused = !state.procPaused;
        pause.classList.toggle('active', state.procPaused);
        const lbl = $('span', pause) || pause;
        lbl.textContent = state.procPaused ? 'Retomar atualização' : 'Pausar atualização';
        toast(state.procPaused ? 'Atualização pausada.' : 'Atualização retomada.', 'info', 1500);
        if (!state.procPaused) run('procs', refreshProcesses);
      });
    }
    const details = $('#proc-details');
    if (details) {
      details.addEventListener('click', (e) => {
        const btn = e.target.closest('button[data-act]');
        if (btn && state.selectedPid != null) { procAction(btn.dataset.act, state.selectedPid); return; }
        const child = e.target.closest('.child[data-pid]');
        if (child) selectProc(child.dataset.pid, true);
      });
      details.addEventListener('change', (e) => {
        const sel = e.target.closest('select[data-act="priority"]');
        if (sel && state.selectedPid != null) procAction('prio:' + sel.value, state.selectedPid);
      });
    }
    const top = $('#card-top');
    if (top) {
      top.addEventListener('click', (e) => {
        const row = e.target.closest('.top-row[data-pid]');
        if (!row) return;
        setPage('processes');
        selectProc(row.dataset.pid, true);
      });
    }
    renderDetailsEmpty();
  }

  /* ---- menu de contexto -------------------------------------------------- */
  const CTX_ITEMS = [
    { a: 'kill', l: 'Finalizar processo', i: 'i-x', danger: true, kbd: 'Del' },
    { a: 'killtree', l: 'Finalizar árvore', i: 'i-trash', danger: true },
    'sep',
    { a: 'suspend', l: 'Suspender', i: 'i-pause' },
    { a: 'resume', l: 'Retomar', i: 'i-play' },
    'sep',
    { sub: 'Prioridade' },
    ...PRIO_OPTIONS.map(([v, l]) => ({ a: 'prio:' + v, l })),
    'sep',
    { a: 'open', l: 'Abrir local do arquivo', i: 'i-folder' },
    { a: 'search', l: 'Pesquisar online', i: 'i-search' },
    { a: 'copy', l: 'Copiar nome', i: 'i-copy' },
  ];

  function openCtx(x, y, pid) {
    const menu = $('#ctx-menu');
    if (!menu) return;
    state.ctxPid = pid;
    const p = procById(pid);
    const level = p ? NICE_LEVEL[p.nice] : '';
    menu.innerHTML = CTX_ITEMS.map((it) => {
      if (it === 'sep') return '<div class="ctx-sep"></div>';
      if (it.sub) return `<div class="ctx-sub">${esc(it.sub)}</div>`;
      const cur = it.a === 'prio:' + level ? ' checked' : '';
      return `<button class="ctx-item${it.danger ? ' danger' : ''}${cur}" data-action="${it.a}" role="menuitem">${it.i ? icon(it.i) : ''}${esc(it.l)}${it.kbd ? `<kbd>${it.kbd}</kbd>` : ''}</button>`;
    }).join('');
    show(menu);
    menu.style.left = '0px';
    menu.style.top = '0px';
    const r = menu.getBoundingClientRect();
    const left = clamp(x, 4, window.innerWidth - r.width - 4);
    const top = clamp(y, 4, window.innerHeight - r.height - 4);
    menu.style.left = left + 'px';
    menu.style.top = top + 'px';
  }

  function closeCtx() {
    const menu = $('#ctx-menu');
    if (menu) hide(menu);
    state.ctxPid = null;
  }

  function initCtx() {
    const menu = $('#ctx-menu');
    if (!menu) return;
    hide(menu);
    menu.addEventListener('click', (e) => {
      const btn = e.target.closest('.ctx-item[data-action]');
      if (!btn) return;
      const pid = state.ctxPid;
      closeCtx();
      if (pid != null) procAction(btn.dataset.action, pid);
    });
    document.addEventListener('mousedown', (e) => { if (!e.target.closest('#ctx-menu')) closeCtx(); });
    window.addEventListener('blur', closeCtx);
    window.addEventListener('resize', closeCtx);
    document.addEventListener('scroll', closeCtx, true);
  }

  /* =========================================================================
   * 12. Rede
   * ======================================================================= */
  const CONN_STATE = { ESTABLISHED: 'Estabelecida', LISTEN: 'Escutando', TIME_WAIT: 'Aguardando', CLOSE_WAIT: 'Fechando', SYN_SENT: 'Conectando' };
  function connState(s) {
    const k = String(s || '').toUpperCase();
    if (!k || k === 'NONE') return '—';
    return CONN_STATE[k] || s;
  }

  /* IPv6 longo ("2804:14c:…:abcd:443"): mantém o começo, o fim e a porta; o endereço completo vai no title */
  function shortAddr(a, max) {
    a = String(a || '');
    max = max || 30;
    if (a.length <= max || (a.match(/:/g) || []).length < 2) return esc(a || '*');
    const i = a.lastIndexOf(':');
    const ip = i > 0 ? a.slice(0, i) : a;
    const port = i > 0 ? a.slice(i) : '';
    const keep = Math.max(6, max - port.length - 1);
    const head = Math.ceil(keep * 0.6), tail = keep - head;
    return `<span title="${esc(a)}">${esc(ip.slice(0, head))}…${esc(ip.slice(-tail))}${esc(port)}</span>`;
  }

  function netStatusClass(s) {
    s = String(s || '').toUpperCase();
    if (s === 'ESTABLISHED') return 'running';
    if (s === 'LISTEN') return 'sleeping';
    if (s === 'TIME_WAIT' || s === 'CLOSE_WAIT' || s === 'CLOSED' || s === 'CLOSING') return 'stopped';
    return 'sleeping';
  }

  function connProcCell(c, byPid) {
    const p = byPid.get(Number(c.pid));
    const name = c.proc || (p && p.name) || '?';
    return `<span class="ncell">${procIconHTML({ name, icon: p ? p.icon : '' })}<span class="nn">${esc(name)}</span></span>`;
  }

  async function refreshConnections() {
    const list = await api.connections();
    if (!Array.isArray(list)) return;
    state.conns = list;
    renderConnections();
  }

  const CONN_TD = ['name', 'num', '', 'mono selectable', 'mono selectable', ''];
  const connRows = new Map();

  function renderConnections() {
    const body = $('#net-body');
    if (!body) return;
    const q = state.netSearch.trim().toLowerCase();
    let list = state.conns;
    if (q) {
      list = list.filter((c) => [c.proc, c.laddr, c.raddr, c.status, connState(c.status), c.pid, c.type].some((v) => String(v == null ? '' : v).toLowerCase().includes(q)));
    }
    const order = { ESTABLISHED: 0, SYN_SENT: 1, SYN_RECV: 1, LISTEN: 2, '': 3, TIME_WAIT: 4, CLOSE_WAIT: 4 };
    const ord = (s) => (order[s] == null ? 3 : order[s]);
    list = list.slice().sort((a, b) => (ord(a.status) - ord(b.status)) || COLL.compare(String(a.proc), String(b.proc)));
    const alive = new Set();
    const keyOf = (c) => {
      /* chave estável por conexão; duplicatas (raras) recebem sufixo para não colidir */
      let k = `${c.type}|${c.laddr}|${c.raddr}|${c.pid}|${c.status}`;
      while (alive.has(k)) k += '+';
      alive.add(k);
      return k;
    };
    const byPid = new Map();
    for (const p of state.procs) byPid.set(p.pid, p);
    keyedRows(body, connRows, list, keyOf, CONN_TD, (c) => [
      connProcCell(c, byPid),
      String(c.pid || '—'),
      `<span class="chip">${esc(c.type)}</span>`,
      shortAddr(c.laddr),
      shortAddr(c.raddr),
      `<span class="status ${netStatusClass(c.status)}" title="${esc(c.status || '')}">${esc(connState(c.status))}</span>`,
    ], (r, c) => { const v = String(c.pid); if (r.tr.dataset.pid !== v) r.tr.dataset.pid = v; });
    pruneRows(connRows, alive);
    const foot = $('#net-count');
    if (foot) {
      const est = state.conns.filter((c) => c.status === 'ESTABLISHED').length;
      const lis = state.conns.filter((c) => c.status === 'LISTEN').length;
      const left = list.length === state.conns.length
        ? plural(state.conns.length, 'conexão', 'conexões')
        : `${fmtInt(list.length)} de ${plural(state.conns.length, 'conexão', 'conexões')}`;
      foot.innerHTML = `<span>${left}</span><span>${plural(est, 'estabelecida', 'estabelecidas')} · ${fmtInt(lis)} escutando</span>`;
    }
  }

  async function refreshIfaces() {
    const list = await api.net_interfaces();
    if (!Array.isArray(list)) return;
    const now = Date.now() / 1000;
    const rates = {};
    for (const it of list) {
      const prev = state.ifacePrev[it.name];
      if (prev) {
        const dt = Math.max(0.5, now - prev.t);
        rates[it.name] = { rx: Math.max(0, (it.rx - prev.rx) / dt), tx: Math.max(0, (it.tx - prev.tx) / dt) };
      } else {
        rates[it.name] = { rx: 0, tx: 0 };
      }
      state.ifacePrev[it.name] = { rx: it.rx, tx: it.tx, t: now };
    }
    state.ifaces = list.map((it) => Object.assign({}, it, { rxRate: rates[it.name].rx, txRate: rates[it.name].tx }));
    renderIfaces();
  }

  function renderIfaces() {
    const host = $('#net-ifaces');
    if (!host) return;
    const list = state.ifaces.slice().sort((a, b) => (b.up - a.up) || (b.rx - a.rx));
    host.innerHTML = list.map((it) => `
      <div class="card iface${it.up ? ' up' : ' down'}">
        <div class="name"><span title="${esc(it.name)}">${esc(it.name)}</span><span class="chip${it.up ? ' ok' : ''}">${it.up ? 'Ativa' : 'Inativa'}</span></div>
        <div class="ip">${esc(it.ip || 'sem IPv4')}${it.speed ? ` <span class="speed">· link ${fmtInt(it.speed)} Mbps</span>` : ''}</div>
        <div class="stats">
          <div class="stat rx"><span class="k">↓ Download</span><span class="v">${fmtRate(it.rxRate || 0)}</span><span class="tot">${fmtBytes(it.rx)} no total</span></div>
          <div class="stat tx"><span class="k">↑ Upload</span><span class="v">${fmtRate(it.txRate || 0)}</span><span class="tot">${fmtBytes(it.tx)} no total</span></div>
        </div>
      </div>`).join('') || '<div class="empty"><p>Nenhuma interface de rede</p></div>';
  }

  function initNetwork() {
    const search = $('#net-search');
    if (search) search.addEventListener('input', () => { state.netSearch = search.value; renderConnections(); });
    const flush = $('#net-flush');
    if (flush) {
      flush.addEventListener('click', async () => {
        flush.disabled = true;
        try { reportResult(await api.flush_dns(), 'Cache DNS limpo.'); } catch (e) { /* já reportado */ } finally { flush.disabled = false; }
      });
    }
    const refresh = $('#net-refresh');
    if (refresh) refresh.addEventListener('click', () => { run('conns', refreshConnections); run('ifaces', refreshIfaces); });
    const body = $('#net-body');
    if (body) {
      body.addEventListener('dblclick', (e) => {
        const tr = e.target.closest('tr[data-pid]');
        if (!tr || !Number(tr.dataset.pid)) return;
        setPage('processes');
        selectProc(tr.dataset.pid, true);
      });
    }
  }

  /* =========================================================================
   * 13. Serviços
   * ======================================================================= */
  const SVC_STATUS = { running: ['running', 'Em execução'], stopped: ['stopped', 'Parado'], paused: ['paused', 'Pausado'],
    start_pending: ['start_pending', 'Iniciando…'], stop_pending: ['stop_pending', 'Parando…'], pause_pending: ['paused', 'Pausando…'], continue_pending: ['start_pending', 'Retomando…'] };
  const SVC_START = { automatic: 'Automático', manual: 'Manual', disabled: 'Desativado', boot: 'Boot', system: 'Sistema' };
  const SVC_START_MODE = { automatic: 'auto', manual: 'manual', disabled: 'disabled' };
  const SVC_MODE_START = { auto: 'automatic', manual: 'manual', disabled: 'disabled' };
  const SVC_MODE_LABEL = { auto: 'Automático', manual: 'Manual', disabled: 'Desativado' };

  async function refreshServices() {
    await guarded('services', async () => {
      const list = await api.services();
      if (!Array.isArray(list)) return;
      state.services = list;
      renderServices();
    });
  }

  const SVC_TD = ['name', 'mono selectable', '', '', 'num', 'actions'];
  const svcRows = new Map();

  function svcCells(s) {
    const [cls, lbl] = SVC_STATUS[s.status] || ['sleeping', s.status || '—'];
    const running = s.status === 'running';
    const stopped = s.status === 'stopped';
    return [
      esc(s.display || s.name),
      esc(s.name),
      `<span class="status ${cls}">${esc(lbl)}</span>`,
      esc(SVC_START[s.start] || s.start || '—'),
      String(s.pid ? s.pid : '—'),
      /* sempre 2 posições de botão + seletor: linhas paradas/pendentes recebem um botão invisível no
         lugar de "Reiniciar", para os seletores ficarem alinhados em todas as linhas */
      '<div class="svc-acts">' +
        (stopped ? `<button class="btn xs" data-svc-action="start" data-svc="${esc(s.name)}"${s.start === 'disabled' ? ' disabled title="Serviço desativado"' : ''}>${icon('i-play')}<span>Iniciar</span></button>` : '') +
        (running ? `<button class="btn xs" data-svc-action="stop" data-svc="${esc(s.name)}">${icon('i-stop')}<span>Parar</span></button>` : '') +
        (!running && !stopped ? '<span class="btn xs svc-ph svc-wait" aria-hidden="true"><span>…</span></span>' : '') +
        (running ? `<button class="btn xs ghost" data-svc-action="restart" title="Reiniciar" data-svc="${esc(s.name)}">${icon('i-refresh')}<span>Reiniciar</span></button>`
          : `<span class="btn xs ghost svc-ph" aria-hidden="true">${icon('i-refresh')}<span>Reiniciar</span></span>`) +
        `<select class="select xs" data-svc="${esc(s.name)}" title="Tipo de inicialização">` +
          ['auto', 'manual', 'disabled'].map((m) => `<option value="${m}"${SVC_START_MODE[s.start] === m ? ' selected' : ''}>${SVC_MODE_LABEL[m]}</option>`).join('') +
        '</select>' +
      '</div>',
    ];
  }

  function renderServices() {
    const body = $('#svc-body');
    if (!body) return;
    const q = state.svcSearch.trim().toLowerCase();
    const f = state.svcFilter;
    let list = state.services;
    if (f === 'running' || f === 'stopped') list = list.filter((s) => s.status === f);
    else if (f === 'automatic' || f === 'manual' || f === 'disabled') list = list.filter((s) => s.start === f);
    if (q) list = list.filter((s) => [s.name, s.display, s.desc].some((v) => String(v || '').toLowerCase().includes(q)));
    list = list.slice().sort((a, b) => COLL_BASE.compare(String(a.display || a.name), String(b.display || b.name)));
    keyedRows(body, svcRows, list, (s) => s.name, SVC_TD, svcCells, (r, s) => {
      if (r.tr.dataset.svc !== s.name) r.tr.dataset.svc = s.name;
      const t = s.desc || '';
      if (r.tds[0].title !== t) r.tds[0].title = t;
    });
    pruneRows(svcRows, new Set(state.services.map((s) => s.name)));
    const foot = $('#svc-count');
    if (foot) {
      const running = state.services.filter((s) => s.status === 'running').length;
      const stoppedN = state.services.filter((s) => s.status === 'stopped').length;
      const left = list.length === state.services.length
        ? plural(state.services.length, 'serviço', 'serviços')
        : `${fmtInt(list.length)} de ${plural(state.services.length, 'serviço', 'serviços')}`;
      foot.innerHTML = `<span>${left}</span><span>${fmtInt(running)} em execução · ${plural(stoppedN, 'parado', 'parados')}</span>`;
    }
  }

  async function svcAction(name, action) {
    const svc = state.services.find((s) => s.name === name);
    const label = svc ? (svc.display || svc.name) : name;
    if (action === 'stop' || action === 'restart') {
      const critical = /^(RpcSs|DcomLaunch|LSM|Winmgmt|EventLog|PlugPlay|Power|ProfSvc|UserManager|CoreMessagingRegistrar|BrokerInfrastructure|SystemEventsBroker|Schedule|Dnscache|nsi|Dhcp|WinDefend|SecurityHealthService|wscsvc)$/i.test(name);
      if (critical) {
        const ok = await confirm(action === 'stop' ? 'Parar serviço crítico' : 'Reiniciar serviço crítico',
          `<p><b>${esc(label)}</b> é um serviço essencial do Windows. ${action === 'stop' ? 'Pará-lo' : 'Reiniciá-lo'} pode afetar a estabilidade do sistema.</p><p>Continuar?</p>`,
          { okLabel: action === 'stop' ? 'Parar' : 'Reiniciar', danger: true });
        if (!ok) return;
      }
    }
    $$('#svc-body [data-svc]').forEach((b) => { if (b.dataset.svc === name) b.disabled = true; });
    svcRows.delete(name); /* a linha será recriada (botões reabilitados) na próxima renderização */
    try {
      const r = await api.service_action(name, action);
      reportResult(r);
    } catch (e) { /* já reportado */ }
    setTimeout(() => refreshServices(), 600);
  }

  function initServices() {
    const search = $('#svc-search');
    if (search) search.addEventListener('input', () => { state.svcSearch = search.value; renderServices(); });
    const filter = $('#svc-filter');
    if (filter) filter.addEventListener('change', () => { state.svcFilter = filter.value; renderServices(); });
    const refresh = $('#svc-refresh');
    if (refresh) refresh.addEventListener('click', () => refreshServices());
    const body = $('#svc-body');
    if (!body) return;
    body.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-svc-action]');
      if (!btn || btn.disabled) return;
      svcAction(btn.dataset.svc, btn.dataset.svcAction);
    });
    body.addEventListener('change', async (e) => {
      const sel = e.target.closest('select[data-svc]');
      if (!sel) return;
      const name = sel.dataset.svc;
      const mode = sel.value;
      const svc = state.services.find((s) => s.name === name);
      const prevMode = svc ? SVC_START_MODE[svc.start] : null;
      if (mode === 'disabled') {
        const ok = await confirm('Desativar serviço',
          `<p>Desativar <b>${esc(svc ? svc.display || name : name)}</b>? O serviço não poderá ser iniciado até que o tipo de inicialização seja alterado novamente.</p>`,
          { okLabel: 'Desativar', danger: true });
        if (!ok) { if (prevMode) sel.value = prevMode; return; }
      }
      sel.disabled = true;
      try {
        const r = await api.service_set_start(name, mode);
        reportResult(r);
        if (r && r.ok && svc) svc.start = SVC_MODE_START[mode];
        else if (prevMode) sel.value = prevMode;
      } catch (err) { if (prevMode) sel.value = prevMode; } finally { sel.disabled = false; }
      renderServices();
    });
  }

  /* =========================================================================
   * 14. Inicialização
   * ======================================================================= */
  async function refreshStartup() {
    await guarded('startup', async () => {
      const list = await api.startup_items();
      if (!Array.isArray(list)) return;
      state.startup = list;
      renderStartup();
    });
  }

  function renderStartup() {
    const host = $('#startup-list');
    if (!host) return;
    const list = state.startup.slice().sort((a, b) => (b.enabled - a.enabled) || COLL_BASE.compare(String(a.name), String(b.name)));
    host.innerHTML = list.map((it) => `
      <div class="card startup-item${it.enabled ? '' : ' disabled'}" data-id="${esc(it.id)}">
        <label class="switch sw" title="${it.enabled ? 'Ativado' : 'Desativado'}"><input type="checkbox" data-startup-toggle="${esc(it.id)}"${it.enabled ? ' checked' : ''}><span></span></label>
        <div class="info">
          <div class="name"><b>${esc(it.name)}</b> <span class="chip">${esc(it.source)}</span>${it.kind === 'folder' ? ' <span class="chip">pasta</span>' : ''}</div>
          <div class="mono selectable" title="${esc(it.cmd)}">${esc(it.cmd)}</div>
        </div>
        <button class="btn xs danger" data-startup-remove="${esc(it.id)}"${it.kind !== 'registry' ? ' disabled title="Só entradas de registro podem ser removidas"' : ''}>${icon('i-trash')}<span>Remover</span></button>
      </div>`).join('') || '<div class="empty">Nenhum item de inicialização encontrado</div>';
    const enabled = state.startup.filter((s) => s.enabled).length;
    setText('#startup-summary', `${plural(state.startup.length, 'item', 'itens')} · ${plural(enabled, 'ativado', 'ativados')}`);
  }

  function initStartup() {
    const refresh = $('#startup-refresh');
    if (refresh) refresh.addEventListener('click', () => refreshStartup());
    const host = $('#startup-list');
    if (!host) return;
    host.addEventListener('change', async (e) => {
      const cb = e.target.closest('input[data-startup-toggle]');
      if (!cb) return;
      const id = cb.dataset.startupToggle;
      const enable = cb.checked;
      const item = state.startup.find((s) => s.id === id);
      cb.disabled = true;
      try {
        const r = await api.startup_toggle(id, enable);
        reportResult(r);
        if (r && r.ok) { if (item) item.enabled = enable; } else { cb.checked = !enable; }
      } catch (err) {
        cb.checked = !enable;
      } finally {
        cb.disabled = false;
      }
      renderStartup();
    });
    host.addEventListener('click', async (e) => {
      const btn = e.target.closest('button[data-startup-remove]');
      if (!btn || btn.disabled) return;
      const id = btn.dataset.startupRemove;
      const item = state.startup.find((s) => s.id === id);
      const ok = await confirm('Remover da inicialização',
        `<p>Remover <b>${esc(item ? item.name : id)}</b> da inicialização do Windows?</p><p class="muted">A entrada de registro será excluída. O programa em si não será desinstalado; para voltar a iniciar com o Windows, ative a opção no próprio programa.</p>`,
        { okLabel: 'Remover', danger: true });
      if (!ok) return;
      btn.disabled = true;
      try { reportResult(await api.startup_remove(id)); } catch (err) { /* já reportado */ }
      refreshStartup();
    });
  }

  /* =========================================================================
   * 15. Limpeza
   * ======================================================================= */
  const CLEAN_ICONS = ['temp', 'bolt', 'clock', 'image', 'update', 'bug', 'doc', 'globe', 'gpu', 'trash'];
  const cleanIcon = (name) => (CLEAN_ICONS.includes(name) ? name : 'temp');

  function setProgress(on) {
    const p = $('#clean-progress');
    if (!p) return;
    if (on) show(p); else hide(p);
  }

  async function cleanScan() {
    if (state.clean.running) return;
    const btn = $('#clean-scan');
    if (btn) btn.disabled = true;
    setProgress(true);
    try {
      const r = await api.cleanup_scan();
      if (!r || !Array.isArray(r.items)) return;
      state.clean.items = r.items;
      state.clean.isAdmin = !!r.is_admin;
      state.clean.scanned = true;
      renderCleanItems();
      const total = r.items.reduce((a, it) => a + (Number(it.size) || 0), 0);
      const files = r.items.reduce((a, it) => a + (Number(it.files) || 0), 0);
      const withData = r.items.filter((i) => i.size > 0).length;
      setText('#clean-items', `${fmtInt(withData)} de ${fmtInt(r.items.length)}`);
      setText('#clean-files', fmtInt(files));
      toast(`${fmtBytes(total)} encontrados em ${plural(withData, 'categoria', 'categorias')}.`, 'info', 3200, 'Análise concluída');
    } catch (e) { /* já reportado */ } finally {
      setProgress(false);
      if (btn) btn.disabled = false;
    }
  }

  function renderCleanItems() {
    const host = $('#clean-list');
    if (!host) return;
    const isAdmin = state.clean.isAdmin;
    const prevChecked = {};
    $$('#clean-list .clean-item').forEach((el) => { const cb = $('input[type=checkbox]', el); if (cb && !cb.disabled) prevChecked[el.dataset.id] = cb.checked; });
    host.innerHTML = state.clean.items.map((it) => {
      const locked = it.admin && !isAdmin;
      const blocked = !locked && !!it.blocked;   /* navegador aberto: a limpeza pularia tudo */
      const size = Number(it.size) || 0;
      const checked = !locked && !blocked && size > 0 && (prevChecked[it.id] == null ? true : prevChecked[it.id]);
      const paths = Array.isArray(it.paths) ? it.paths.join('\n') : '';
      return `
      <div class="card clean-item${locked ? ' locked' : ''}${blocked ? ' blocked' : ''}${size === 0 ? ' zero' : ''}" data-id="${esc(it.id)}" title="${esc(paths)}">
        <label class="check"><input type="checkbox"${checked ? ' checked' : ''}${locked || blocked ? ' disabled' : ''}><span></span></label>
        <div class="ic ic-${cleanIcon(it.icon)}">${icon('i-' + cleanIcon(it.icon))}</div>
        <div class="body">
          <div class="label"><span class="lt">${esc(it.label)}</span>${locked ? '<span class="chip admin" title="Requer administrador">Admin</span>' : ''}</div>
          <div class="desc">${esc(it.desc || '')}</div>
          ${blocked ? `<div class="block-note">${esc(it.blocked)} Depois, clique em Analisar.</div>` : ''}
          <div class="meta"><span class="size">${fmtBytes(size)}</span><span class="files">${plural(it.files || 0, 'arquivo', 'arquivos')}</span></div>
        </div>
      </div>`;
    }).join('');
    updateCleanTotal();
  }

  function selectedCleanIds() {
    return $$('#clean-list .clean-item').filter((el) => { const cb = $('input[type=checkbox]', el); return cb && cb.checked && !cb.disabled; }).map((el) => el.dataset.id);
  }

  function updateCleanTotal() {
    const ids = selectedCleanIds();
    const total = state.clean.items.filter((it) => ids.includes(it.id)).reduce((a, it) => a + (Number(it.size) || 0), 0);
    setText('#clean-total', fmtBytes(total));
    const runBtn = $('#clean-run');
    if (runBtn) runBtn.disabled = !state.clean.scanned || ids.length === 0 || state.clean.running;
    const selAll = $('#clean-select-all');
    if (selAll) {
      const unlocked = $$('#clean-list .clean-item input[type=checkbox]:not(:disabled)');
      const all = unlocked.length > 0 && unlocked.every((cb) => cb.checked);
      const lbl = $('span', selAll) || selAll;
      lbl.textContent = all ? 'Desmarcar tudo' : 'Selecionar tudo';
      selAll.disabled = !state.clean.scanned;
    }
  }

  async function cleanRun() {
    if (state.clean.running) return;
    const ids = selectedCleanIds();
    if (!ids.length) { toast('Selecione ao menos uma categoria.', 'warn'); return; }
    const items = state.clean.items.filter((it) => ids.includes(it.id));
    const total = items.reduce((a, it) => a + (Number(it.size) || 0), 0);
    const ok = await confirm(`Limpar ${fmtBytes(total)} em ${plural(ids.length, 'categoria', 'categorias')}?`,
      `<p>Os arquivos das categorias abaixo serão excluídos permanentemente (arquivos em uso são pulados):</p><ul>${items.map((it) => `<li><b>${esc(it.label)}</b> · ${fmtBytes(it.size)}</li>`).join('')}</ul>`,
      { okLabel: 'Limpar agora', danger: true });
    if (!ok) return;
    state.clean.running = true;
    const runBtn = $('#clean-run');
    if (runBtn) runBtn.disabled = true;
    const result = $('#clean-result');
    if (result) result.innerHTML = '';
    setProgress(true);
    try {
      const r = await api.cleanup_run(ids);
      if (!r) return;
      const rows = Array.isArray(r.results) ? r.results : [];
      if (result) {
        result.innerHTML = rows.map((x) => (x.skipped ? `
          <div class="result-row skipped">
            <span class="label">${esc(x.label)}</span>
            <span class="skip-note">Pulado: ${esc(x.note || 'não foi possível limpar agora')}</span>
          </div>` : `
          <div class="result-row">
            <span class="label">${esc(x.label)}</span>
            <small class="deleted">${plural(x.deleted, 'arquivo', 'arquivos')}</small>
            ${x.errors ? `<span class="errors">${plural(x.errors, 'pulado', 'pulados')} (em uso)</span>` : ''}
            <span class="freed">${fmtBytes(x.freed)}</span>
          </div>`)).join('') +
          `<div class="result-row total"><span class="label">Total liberado</span><small class="deleted">${plural(rows.reduce((a, x) => a + (Number(x.deleted) || 0), 0), 'arquivo', 'arquivos')}</small><span class="freed">${fmtBytes(r.total)}</span></div>`;
      }
      const skipped = rows.filter((x) => x.skipped);
      const done = rows.length - skipped.length;
      toast(`${fmtBytes(r.total)} liberados em ${plural(done, 'categoria', 'categorias')}.${skipped.length ? ` Pulado: ${skipped.map((x) => x.label).join(', ')}.` : ''}`,
        skipped.length ? 'warn' : 'ok', skipped.length ? 7000 : 4500, 'Limpeza concluída');
    } catch (e) { /* já reportado */ } finally {
      state.clean.running = false;
      setProgress(false);
    }
    await cleanScan();
    updateCleanTotal();
  }

  async function closeBrowsers() {
    const ok = await confirm('Fechar navegadores',
      '<p>Todos os processos de <b>Chrome, Edge, Firefox, Brave, Vivaldi e Opera</b> serão fechados para liberar os arquivos de cache.</p><p>Abas não salvas podem ser perdidas. Continuar?</p>',
      { okLabel: 'Fechar navegadores', danger: true });
    if (!ok) return;
    const btn = $('#clean-close-browsers');
    if (btn) btn.disabled = true;
    try {
      const r = await api.close_browsers();
      if (r) toast(r.msg || `Navegadores fechados (${plural(r.closed || 0, 'processo', 'processos')}).`, r.ok ? 'ok' : 'danger');
    } catch (e) { /* já reportado */ } finally { if (btn) btn.disabled = false; }
    await cleanScan();
  }

  function initCleanup() {
    const scan = $('#clean-scan');
    if (scan) scan.addEventListener('click', cleanScan);
    const runBtn = $('#clean-run');
    if (runBtn) { runBtn.disabled = true; runBtn.addEventListener('click', cleanRun); }
    const closeBtn = $('#clean-close-browsers');
    if (closeBtn) closeBtn.addEventListener('click', closeBrowsers);
    const selAll = $('#clean-select-all');
    if (selAll) {
      selAll.disabled = true;
      selAll.addEventListener('click', () => {
        const unlocked = $$('#clean-list .clean-item input[type=checkbox]:not(:disabled)');
        const all = unlocked.length > 0 && unlocked.every((cb) => cb.checked);
        unlocked.forEach((cb) => { cb.checked = !all; });
        updateCleanTotal();
      });
    }
    const list = $('#clean-list');
    if (list) {
      list.addEventListener('change', (e) => { if (e.target.matches('input[type=checkbox]')) updateCleanTotal(); });
      list.addEventListener('click', (e) => {
        if (e.target.closest('label, input')) return;
        const card = e.target.closest('.clean-item');
        if (!card || card.classList.contains('locked')) return;
        const cb = $('input[type=checkbox]', card);
        if (cb && !cb.disabled) { cb.checked = !cb.checked; updateCleanTotal(); }
      });
    }
    setProgress(false);
  }

  /* =========================================================================
   * 16. Otimizar + ações rápidas
   * ======================================================================= */
  async function doFreeMemory(purgeStandby) {
    const btn = $('#opt-free');
    if (btn) btn.disabled = true;
    const quick = $('[data-quick="free-mem"]');
    if (quick) quick.disabled = true;
    setText('#opt-mem-result', 'Liberando memória…');
    try {
      const r = await api.free_memory(!!purgeStandby);
      if (!r) return;
      const txt = `Liberados ${fmtBytes(r.freed)} · memória de ${plural(r.trimmed, 'processo', 'processos')} reduzida · memória em espera: ${r.standby_msg || (r.standby_ok ? 'limpa' : 'não solicitado')}`;
      setText('#opt-mem-result', txt);
      toast(`Memória liberada: ${fmtBytes(r.freed)} (${plural(r.trimmed, 'processo', 'processos')})`, r.ok === false ? 'warn' : 'ok', 4500);
      run('overview', refreshOverview);
    } catch (e) {
      setText('#opt-mem-result', 'Falha ao liberar memória.');
    } finally {
      if (btn) btn.disabled = false;
      if (quick) quick.disabled = false;
    }
  }

  async function doRestartExplorer() {
    const ok = await confirm('Reiniciar Windows Explorer',
      '<p>A barra de tarefas e as janelas do Explorador de Arquivos serão fechadas e reabertas. Nenhum dado será perdido.</p>',
      { okLabel: 'Reiniciar Explorer' });
    if (!ok) return;
    try { reportResult(await api.restart_explorer(), 'Explorer reiniciado.'); } catch (e) { /* já reportado */ }
  }

  /* tamanho/quantidade da Lixeira antes de esvaziar: recycle_bin_info() → [bytes, itens];
     sem o método, usa a última análise da Limpeza (se houver) */
  async function recycleInfo() {
    if (backend && typeof backend.recycle_bin_info === 'function') {
      try {
        const r = await api.recycle_bin_info();
        if (Array.isArray(r)) return { size: Number(r[0]) || 0, count: Number(r[1]) || 0 };
        if (r && typeof r === 'object') return { size: Number(r.size != null ? r.size : r.bytes) || 0, count: Number(r.items != null ? r.items : (r.count != null ? r.count : r.files)) || 0 };
      } catch (e) { /* cai no fallback */ }
    }
    const it = state.clean.scanned && state.clean.items.find((x) => x.id === 'recycle');
    return it ? { size: Number(it.size) || 0, count: Number(it.files) || 0 } : null;
  }

  async function doRecycle() {
    await backendReady;
    const info = await recycleInfo();
    if (info && info.count === 0 && info.size === 0) { toast('A Lixeira já está vazia.', 'info'); return; }
    const what = info
      ? `<b>${plural(info.count, 'item', 'itens')} (${fmtBytes(info.size)})</b> de todas as unidades ${info.count === 1 ? 'será excluído' : 'serão excluídos'} permanentemente.`
      : 'Todos os itens da Lixeira de todas as unidades serão excluídos permanentemente.';
    const ok = await confirm('Esvaziar Lixeira', `<p>${what} Não pode ser desfeito.</p>`, { okLabel: 'Esvaziar Lixeira', danger: true });
    if (!ok) return;
    try {
      const r = await api.cleanup_run(['recycle']);
      if (!r) return;
      const res = (r.results || [])[0];
      if (res && res.errors && !res.freed) toast('Não foi possível esvaziar a Lixeira.', 'danger');
      else toast(`Lixeira esvaziada: ${fmtBytes(r.total)} · ${plural(res ? res.deleted : 0, 'item', 'itens')}.`, 'ok');
      if (state.clean.scanned) cleanScan();
    } catch (e) { /* já reportado */ }
  }

  async function doFlushDns() {
    try { reportResult(await api.flush_dns(), 'Cache DNS limpo.'); } catch (e) { /* já reportado */ }
  }

  async function doClearPrintQueue() {
    const ok = await confirm('Limpar fila de impressão',
      '<p>O serviço Spooler será parado, os trabalhos presos em <span class="mono">spool\\PRINTERS</span> serão apagados e o serviço será reiniciado.</p>',
      { okLabel: 'Limpar fila' });
    if (!ok) return;
    try { reportResult(await api.clear_print_queue(), 'Fila de impressão limpa.'); } catch (e) { /* já reportado */ }
  }

  async function doPower(action) {
    const labels = { lock: 'Bloquear', sleep: 'Suspender', restart: 'Reiniciar', shutdown: 'Desligar' };
    if (action === 'restart' || action === 'shutdown') {
      const ok = await confirm(`${labels[action]} o computador`,
        `<p>O Windows será ${action === 'restart' ? 'reiniciado' : 'desligado'} em 5 segundos. Salve seu trabalho antes de continuar.</p>`,
        { okLabel: labels[action], danger: true });
      if (!ok) return;
    }
    let res = null;
    try { res = await api.power_action(action); } catch (e) { return; /* já reportado */ }
    const cancelFn = (action === 'restart' || action === 'shutdown') && res && res.ok ? powerCancelMethod() : null;
    if (!cancelFn) { reportResult(res, 'Comando enviado.'); return; }
    /* reiniciar/desligar em 10 s: toast com "Cancelar" (shutdown /a no backend) até o prazo acabar */
    toast(`O computador será ${action === 'restart' ? 'reiniciado' : 'desligado'} em 10 segundos.`, 'warn', 10000, labels[action], {
      label: 'Cancelar',
      onClick: async () => {
        try {
          const r = await backend[cancelFn]();
          reportResult(r && typeof r === 'object' ? r : { ok: true }, `${action === 'restart' ? 'Reinício' : 'Desligamento'} cancelado.`);
        } catch (e) { toast('Não foi possível cancelar.', 'danger'); }
      },
    });
  }

  /* método do backend que aborta um reinício/desligamento agendado, se existir */
  function powerCancelMethod() {
    if (!backend) return null;
    return ['power_cancel', 'cancel_power', 'power_abort', 'cancel_shutdown', 'abort_shutdown']
      .find((m) => typeof backend[m] === 'function') || null;
  }

  /* ---- ajustes de boot (bcdedit) ---------------------------------------- */
  const RISK_LABEL = { low: 'Risco baixo', medium: 'Risco médio', high: 'Risco alto' };
  /* ajustes de timer: o efeito varia muito de PC para PC */
  const TIMER_TWEAKS = ['hpet', 'dynamictick', 'platformtick'];

  async function refreshBootTweaks() {
    if (!$('#boot-list')) return;
    await guarded('boot', async () => {
      const r = await api.boot_tweaks();
      if (!r || !Array.isArray(r.items)) return;
      state.boot = r;
      renderBootTweaks();
    });
  }

  function renderBootTweaks() {
    const host = $('#boot-list');
    const r = state.boot;
    if (!host || !r) return;
    const unknown = !r.readable;
    const needAdmin = unknown && r.is_admin === false;
    const warn = $('#boot-warn');
    if (warn) { if (unknown) show(warn); else hide(warn); }
    /* sem administrador o bcdedit não pode ser lido: um aviso só (com botão para elevar)
       em vez de "atual: desconhecido" em cada linha */
    const note = unknown
      ? `<div class="boot-note"><span class="bn-ico">${icon('i-shield')}</span><div class="bn-text"><b>${needAdmin ? 'Requer administrador para ler os ajustes de boot' : 'Não foi possível ler os ajustes de boot'}</b><small>${needAdmin ? 'Reabra o SysPulse como administrador para ver o valor atual de cada ajuste e alterá-los.' : 'O bcdedit não respondeu. Tente atualizar.'}</small></div>${needAdmin ? `<button type="button" class="btn primary xs" data-boot-elevate="1">${icon('i-shield')}<span>Reabrir como administrador</span></button>` : ''}</div>`
      : '';
    host.innerHTML = note + r.items.map((t) => {
      const applied = t.applied;
      const dis = applied === null || applied === undefined;
      const risk = t.risk || 'low';
      const timerNote = TIMER_TWEAKS.includes(t.id) ? '<div class="tw-note">Meça antes e depois na aba Benchmark – em muitos PCs não muda nada.</div>' : '';
      const current = !dis && t.current ? `<div class="tw-current mono">${esc(t.current)}</div>` : '';
      return `
      <div class="tweak-row risk-${esc(risk)}${applied ? ' applied' : ''}${dis ? ' disabled' : ''}" data-id="${esc(t.id)}">
        <div class="tw-main">
          <div class="tw-label">${esc(t.label)} <span class="chip risk-${esc(risk)}">${RISK_LABEL[risk] || esc(risk)}</span></div>
          <div class="tw-desc">${esc(t.desc || '')}</div>
          ${timerNote}${current}
        </div>
        <label class="switch" title="${dis ? (needAdmin ? 'Requer administrador' : 'Estado desconhecido') : (applied ? 'Aplicado · clique para reverter' : 'Não aplicado · clique para aplicar')}"><input type="checkbox" data-tweak="${esc(t.id)}"${applied ? ' checked' : ''}${dis ? ' disabled' : ''}><span></span></label>
      </div>`;
    }).join('');
    const apply = $('#boot-apply-safe');
    if (apply) apply.disabled = unknown;
  }

  async function bootTweakSet(id, enable, cb) {
    const t = state.boot && state.boot.items.find((x) => x.id === id);
    const label = t ? t.label : id;
    const risk = t ? t.risk : 'low';
    if (risk === 'medium' || risk === 'high') {
      const ok = await confirm(enable ? 'Aplicar ajuste de boot' : 'Reverter ajuste de boot',
        `<p><b>${esc(label)}</b> <span class="chip risk-${esc(risk)}">${RISK_LABEL[risk]}</span></p><p>${esc(t ? t.desc : '')}</p><p class="muted">A alteração é feita via bcdedit e tem efeito após reiniciar. Reverter volta ao padrão do Windows.</p>`,
        { okLabel: enable ? 'Aplicar' : 'Reverter', danger: risk === 'high' });
      if (!ok) { if (cb) cb.checked = !enable; return; }
    }
    if (cb) cb.disabled = true;
    try {
      const r = await api.boot_tweak_set(id, !!enable);
      reportResult(r);
      if (!(r && r.ok) && cb) cb.checked = !enable;
    } catch (e) {
      if (cb) cb.checked = !enable;
    } finally {
      if (cb) cb.disabled = false;
    }
    refreshBootTweaks();
  }

  async function bootApplySafe() {
    const items = state.boot ? state.boot.items.filter((t) => t.risk === 'low' && t.applied !== true) : [];
    const ok = await confirm('Aplicar ajustes seguros de boot',
      `<p>Serão aplicados todos os ajustes de <b>baixo risco</b> ainda não ativos${items.length ? ':' : '.'}</p>${items.length ? `<ul>${items.map((t) => `<li>${esc(t.label)}</li>`).join('')}</ul>` : ''}<p class="muted">Todos são reversíveis e têm efeito após reiniciar o Windows.</p>`,
      { okLabel: 'Aplicar ajustes' });
    if (!ok) return;
    const btn = $('#boot-apply-safe');
    if (btn) btn.disabled = true;
    try {
      const r = await api.boot_tweaks_apply_safe();
      reportResult(r, 'Ajustes seguros aplicados. Reinicie o PC para aplicar.');
    } catch (e) { /* já reportado */ } finally { if (btn) btn.disabled = false; }
    refreshBootTweaks();
  }

  function initBootTweaks() {
    const host = $('#boot-list');
    if (host) {
      host.addEventListener('change', (e) => {
        const cb = e.target.closest('input[data-tweak]');
        if (!cb) return;
        bootTweakSet(cb.dataset.tweak, cb.checked, cb);
      });
      host.addEventListener('click', (e) => {
        const b = e.target.closest('[data-boot-elevate]');
        if (b && !b.disabled) relaunchAsAdmin(b);
      });
    }
    const refresh = $('#boot-refresh');
    if (refresh) refresh.addEventListener('click', () => refreshBootTweaks());
    const apply = $('#boot-apply-safe');
    if (apply) apply.addEventListener('click', bootApplySafe);
  }

  function initOptimize() {
    const free = $('#opt-free');
    if (free) free.addEventListener('click', () => { const cb = $('#opt-standby'); doFreeMemory(cb ? cb.checked : false); });
    $$('[data-opt]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const a = btn.dataset.opt;
        btn.disabled = true;
        try {
          if (a === 'flushdns') await doFlushDns();
          else if (a === 'recycle') await doRecycle();
          else if (a === 'clipboard') reportResult(await api.clear_clipboard(), 'Área de transferência limpa.');
          else if (a === 'explorer') await doRestartExplorer();
          else if (a === 'standby') await doFreeMemory(true);
          else if (a === 'printqueue' || a === 'spool') await doClearPrintQueue();
          else if (a === 'browsers') await closeBrowsers();
        } catch (e) { /* já reportado */ } finally { btn.disabled = false; }
      });
    });
    $$('.tool[data-tool]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try { reportResult(await api.run_tool(btn.dataset.tool), 'Ferramenta aberta.'); } catch (e) { /* já reportado */ }
      });
    });
    $$('[data-power]').forEach((btn) => btn.addEventListener('click', () => doPower(btn.dataset.power)));
    $$('[data-quick]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const a = btn.dataset.quick;
        if (a === 'free-mem') { const cb = $('#opt-standby'); doFreeMemory(cb ? cb.checked : state.isAdmin); }
        else if (a === 'cleanup') { setPage('cleanup'); cleanScan(); }
        else if (a === 'flushdns') doFlushDns();
        else if (a === 'recycle') doRecycle();
        else if (a === 'explorer') doRestartExplorer();
        else if (a === 'taskmgr') { try { reportResult(await api.run_tool('taskmgr'), 'Gerenciador de Tarefas aberto.'); } catch (e) { /* já reportado */ } }
      });
    });
    initBootTweaks();
  }

  /* =========================================================================
   * 17. Sistema
   * ======================================================================= */
  async function refreshSystem() {
    await guarded('system', async () => {
      const info = await api.system_info();
      if (!info) return;
      state.sys = info;
      if (info.user) state.username = info.user;
      if (typeof info.is_admin === 'boolean') setAdmin(info.is_admin);
      renderSystem(info);
    });
  }

  function renderSystem(s) {
    const host = $('#sys-info');
    if (!host) return;
    const ov = state.ov;
    const card = (title, inner) => `<div class="card sys-card"><h3>${esc(title)}</h3>${inner}</div>`;
    const gpus = Array.isArray(s.gpus) ? s.gpus : [];
    const disks = Array.isArray(s.disks) ? s.disks : [];
    /* a interface de loopback (127.0.0.1) não é uma placa de rede real */
    const nics = (Array.isArray(s.nics) ? s.nics : []).filter((n) => !/loopback/i.test(String(n.name || '')));
    host.innerHTML = [
      card('Sistema operacional', `<div class="kv">${kvRow('Edição', esc(s.os || '—'))}${kvRow('Arquitetura', esc(s.arch || '—'))}${kvRow('Computador', esc(s.hostname || '—'))}${kvRow('Python', esc(s.python || '—'))}</div>`),
      card('Processador', `<div class="kv">${kvRow('Modelo', esc(s.cpu || '—'))}${kvRow('Núcleos / threads', `${fmtInt(s.cores_physical || 0)} / ${fmtInt(s.cores_logical || 0)}`)}${kvRow('Frequência máx.', fmtGHz(s.cpu_freq_max))}${kvRow('Frequência atual', ov && ov.cpu ? fmtGHz(ov.cpu.freq) : '—')}</div>`),
      card('Memória', `<div class="kv">${kvRow('Total instalada', fmtBytes(s.ram_total))}${ov && ov.mem ? kvRow('Em uso', `${fmtBytes(ov.mem.used)} (${fmtPct(ov.mem.percent)})`) + kvRow('Disponível', fmtBytes(ov.mem.available)) + kvRow('Arquivo de paginação', ov.mem.swap_total ? `${fmtBytes(ov.mem.swap_used)} / ${fmtBytes(ov.mem.swap_total)}` : '—') : ''}</div>`),
      card(gpus.length > 1 ? 'Placas de vídeo' : 'Placa de vídeo', gpus.length ? gpus.map((g) => `<div class="kv">${kvRow('Modelo', esc(g.name || '—'))}${kvRow('VRAM', g.mem_total ? `${fmtMB(g.mem_used)} / ${fmtMB(g.mem_total)}` : '—')}${kvRow('Temperatura', fmtTemp(g.temp))}${kvRow('Potência', g.power != null ? `${fmtNum(g.power, 0)} W${g.power_limit ? ` / ${fmtNum(g.power_limit, 0)} W` : ''}` : '—')}${kvRow('Frequências (GPU / memória)', g.clock_sm != null ? `${fmtInt(g.clock_sm)} / ${fmtInt(g.clock_mem || 0)} MHz` : '—')}</div>`).join('') : '<div class="empty">Nenhuma placa de vídeo detectada</div>'),
      card('Discos', disks.length ? disks.map((d) => `<div class="disk-row${d.percent > 90 ? ' hot' : ''}"><span class="m" title="${esc(d.device || '')}">${esc(d.mount)}</span><div class="bar"><i style="width:${clamp(d.percent, 0, 100)}%"></i></div><span class="s">${fmtBytes(d.free)} livres de ${fmtBytes(d.total)} · ${esc(d.fs || '—')} · ${fmtPct(d.percent)}</span></div>`).join('') : '<div class="empty">Nenhum disco</div>'),
      card('Rede', nics.length ? nics.map((n) => `<div class="kv nic${n.up ? ' up' : ''}"><div class="kv-row"><span><b>${esc(n.name)}</b></span><b><span class="chip${n.up ? ' ok' : ''}">${n.up ? 'Ativa' : 'Inativa'}</span></b></div>${kvRow('IPv4', esc((n.ipv4 || []).join(', ') || '—'), true)}${kvRow('MAC', esc(n.mac || '—'), true)}${kvRow('Velocidade', n.speed ? `${fmtInt(n.speed)} Mbps` : '—')}</div>`).join('') : '<div class="empty">Nenhuma interface</div>'),
      card('Sessão', `<div class="kv">${kvRow('Usuário', esc(s.user || '—'))}${kvRow('Host', esc(s.hostname || '—'))}${kvRow('Boot', esc(s.boot_time || '—'))}${kvRow('Tempo ligado', fmtUptime(ov ? ov.uptime : s.uptime))}${kvRow('Administrador', s.is_admin ? '<span class="chip ok">Sim</span>' : '<span class="chip">Não</span>')}${kvRow('Python', esc(s.python || '—'))}</div>`),
    ].join('');
  }

  /* =========================================================================
   * 18. Atalhos de teclado
   * ======================================================================= */
  function initKeys() {
    document.addEventListener('keydown', (e) => {
      const key = e.key;
      if (key === 'Escape') {
        if (isModalOpen()) { e.preventDefault(); closeModal(false); return; }
        if (state.ctxPid != null) { e.preventDefault(); closeCtx(); return; }
        if (isTyping() && document.activeElement.tagName === 'INPUT') document.activeElement.blur();
        return;
      }
      if (isModalOpen()) {
        /* Enter só aciona o botão que está com o foco: em diálogos de perigo o foco começa em
           Cancelar, então Enter nunca confirma sem o usuário ir até o botão de confirmar */
        if (key === 'Enter') {
          e.preventDefault();
          const a = document.activeElement;
          if (a && a.tagName === 'BUTTON' && a.closest('#modal')) a.click();
        }
        return;
      }
      if (key === 'F5') { e.preventDefault(); refreshCurrentPage(); return; }
      if ((e.ctrlKey || e.metaKey) && (key === 'f' || key === 'F')) {
        const sel = SEARCH_BY_PAGE[state.page];
        const input = sel ? $(sel) : null;
        if (input) { e.preventDefault(); input.focus(); input.select(); }
        return;
      }
      if (isTyping()) return;
      if (key >= '1' && key <= '9' && !e.ctrlKey && !e.altKey && !e.metaKey) {
        const pg = PAGES[Number(key) - 1];
        if (pg) { e.preventDefault(); setPage(pg); }
        return;
      }
      if (key === 'Delete' && state.page === 'processes' && state.selectedPid != null) {
        e.preventDefault();
        procAction('kill', state.selectedPid); /* procAction já pede confirmação */
      }
    });
  }

  /* =========================================================================
   * 19. Inicialização
   * ======================================================================= */
  function init() {
    initBackend();
    const sysRefresh = $('#sys-refresh');
    if (sysRefresh) sysRefresh.addEventListener('click', () => refreshSystem());
    initTitlebar();
    initCharts();
    initCtx();
    initProcesses();
    initNetwork();
    initServices();
    initStartup();
    initCleanup();
    initOptimize();
    initKeys();
    setAdmin(false);
    const overlay = $('#modal');
    if (overlay) {
      hide(overlay);
      overlay.addEventListener('mousedown', (e) => { if (e.target === overlay) closeModal(false); });
    }
    initNav();
    startupPhase = false;
    startScheduler();
    run('overview', refreshOverview);
    /* system_info só alimenta a página Sistema e o filtro "meus processos": pode esperar a primeira pintura */
    if (state.page === 'system') refreshSystem(); else setTimeout(() => refreshSystem(), 1200);
    window.SysPulse = { api, state };
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();

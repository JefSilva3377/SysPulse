# SysPulse – contrato UI (compartilhado entre index.html/styles.css e app.js)

App desktop Windows via **pywebview** (WebView2/Chromium, frameless). UI em **pt-BR**, tema escuro premium.
Arquivos em `ui/`: `index.html`, `styles.css`, `app.js`. Sem bibliotecas externas, sem CDN (offline). Fontes: `"Segoe UI Variable", "Segoe UI", system-ui`.

## Backend (window.pywebview.api.*) – todos retornam Promise
| método | retorno |
|---|---|
| `overview()` | `{t, cpu:{total, per_core:[], freq, ctx, intr}, mem:{total, used, available, percent, swap_total, swap_used, swap_percent}, disk_io:{read, write (bytes/s), read_total, write_total}, net_io:{rx, tx (bytes/s), rx_total, tx_total}, gpu: null \| [{name, util, mem_used(MB), mem_total(MB), temp, power, power_limit, fan, clock_sm, clock_mem}], disks:[{mount,total,used,free,percent}], counts:{procs,threads,handles}, battery: null\|{percent,plugged,secsleft}, uptime(s), is_admin}` |
| `system_info()` | `{hostname,user,os,arch,cpu,cores_physical,cores_logical,cpu_freq_max,ram_total,gpus:[...],disks:[{device,mount,fs,total,used,free,percent}],nics:[{name,ipv4:[],mac,up,speed}],boot_time,uptime,python,is_admin}` |
| `processes()` | `[{pid,ppid,name,cpu(% já normalizado 0-100),mem(bytes RSS),priv,status,user,threads,io_r,io_w,started(epoch),nice}]` |
| `process_details(pid)` | `{pid,name,status,exe,cmdline,cwd,username,created,parent,threads,handles,mem:{rss,vms,private,pagefile},io:{read_bytes,write_bytes,read_count,write_count},nice,affinity:[],cpu_times:{user,system},connections:[{type,laddr,raddr,status}],open_files:[],children:[{pid,name}]}` ou `{error}` |
| `kill_process(pid, force)`, `kill_tree(pid)`, `suspend_process(pid)`, `resume_process(pid)`, `set_priority(pid, level)` level ∈ idle/below/normal/above/high/realtime, `open_location(pid)`, `search_online(name)`, `restart_explorer()` | `{ok, msg}` |
| `connections()` | `[{pid,proc,type,laddr,raddr,status}]` |
| `net_interfaces()` | `[{name,rx,tx,up,speed,ip}]` (rx/tx totais em bytes) |
| `flush_dns()` | `{ok,msg}` |
| `services()` | `[{name,display,status,start,pid,desc}]` status: running/stopped/paused/start_pending/stop_pending; start: automatic/manual/disabled |
| `service_action(name, action)` action ∈ start/stop/restart; `service_set_start(name, mode)` mode ∈ auto/manual/disabled | `{ok,msg}` |
| `startup_items()` | `[{id,name,cmd,source,kind,enabled}]` |
| `startup_toggle(id, enable)`, `startup_remove(id)` | `{ok,msg}` |
| `cleanup_scan()` | `{items:[{id,label,desc,admin,icon,size,files,paths:[]}], is_admin}` icon ∈ temp/bolt/clock/image/update/bug/doc/globe/gpu/trash |
| `cleanup_run(ids[])` | `{results:[{id,label,freed,deleted,errors}], total}` |
| `free_memory(purge_standby)` | `{ok,before,after,freed,trimmed,failed,standby_ok,standby_msg}` |
| `clear_clipboard()`, `run_tool(name)` name ∈ taskmgr/resmon/msconfig/cleanmgr/services/devmgmt/diskmgmt/dfrgui/powercfg/appwiz/eventvwr/perfmon/sysdm/ncpa/regedit/winver, `relaunch_as_admin()`, `power_action(a)` a ∈ sleep/restart/shutdown/lock | `{ok,msg}` |
| `win_minimize()`, `win_toggle_max()`, `win_close()` | – |

A API só existe após o evento `window.addEventListener('pywebviewready', ...)`. Se `window.pywebview` não existir (abrindo no navegador), app.js deve usar dados simulados (mock) para a UI não quebrar.

## Design tokens (CSS variables em :root)
```
--bg:#0a0e17; --bg-2:#0f1522; --card:#121a2a; --card-2:#172033; --border:rgba(255,255,255,.07); --border-2:rgba(255,255,255,.12);
--text:#e6edf7; --muted:#8a97ad; --muted-2:#5f6b80;
--accent:#22d3ee; --accent-2:#a78bfa; --grad: linear-gradient(135deg,#22d3ee,#a78bfa);
--ok:#34d399; --warn:#fbbf24; --danger:#f87171; --info:#60a5fa;
--radius:16px; --radius-sm:10px; --shadow:0 10px 40px rgba(0,0,0,.45);
--sidebar-w:240px; --titlebar-h:44px;
```
Visual: fundo com gradientes radiais sutis (cyan/violeta) + leve ruído; cards “glass” (borda 1px var(--border), fundo var(--card), hover eleva borda para var(--border-2)); scrollbars finas customizadas; transições 150–250ms; `user-select:none` global exceto `.selectable`.

## Estrutura do index.html (ids/classes OBRIGATÓRIOS)
```
body
  #titlebar.pywebview-drag-region        (altura var(--titlebar-h); logo + "SysPulse"; à direita: #admin-badge (span, texto preenchido por JS: "Administrador" ou "Usuário padrão · clique para elevar"), #clock, botões #btn-min #btn-max #btn-close (class .tb-btn; close hover vermelho). Botões e badge NÃO podem ter a classe drag-region e devem ter `-webkit-app-region:no-drag`.)
  #app (grid: sidebar | main)
    #sidebar
      .brand (ícone pulso SVG + nome)
      nav#nav  → botões: <button class="nav-item" data-page="dashboard">… para cada página: dashboard, processes, performance, network, services, startup, cleanup, optimize, system. Cada um com ícone SVG inline (24px) + <span class="label">. Classe .active na atual. Rótulos: Visão geral, Processos, Desempenho, Rede, Serviços, Inicialização, Limpeza, Otimizar, Sistema.
      .sidebar-foot: mini resumo #side-cpu, #side-mem, #side-gpu (cada um `.mini-stat` com <span class="k">CPU</span><span class="v">0%</span><div class="bar"><i></i></div>; JS seta .v textContent e .bar i style.width)
    #main
      <section class="page" data-page="dashboard" id="page-dashboard"> … </section>   (uma por página, mesma convenção; só a ativa tem .active → display:block)
  #toasts (container fixo canto inferior direito; toasts `.toast.ok|.warn|.danger|.info` criados por JS, com animação de entrada/saída)
  #ctx-menu (div.ctx-menu, hidden por padrão; JS preenche com <button class="ctx-item" data-action="..."> e <div class="ctx-sep">; .danger para vermelho; .ctx-sub para rótulo de grupo)
  #modal (overlay .modal-overlay hidden; dentro .modal com #modal-title, #modal-body, #modal-actions; JS preenche)
```
Cabeçalho de cada página: `<header class="page-head"><div><h1>Título</h1><p class="sub">subtítulo</p></div><div class="head-actions">…</div></header>`.

### Página dashboard (`#page-dashboard`)
- `.grid.gauges` com 4 cards `.card.gauge-card` ids `#gauge-cpu #gauge-mem #gauge-gpu #gauge-disk`. Cada um contém:
  ```
  <div class="gauge"><svg viewBox="0 0 120 120"><circle class="track" cx="60" cy="60" r="52"/><circle class="val" cx="60" cy="60" r="52"/></svg><div class="gauge-center"><span class="pct">0%</span><span class="lbl">CPU</span></div></div>
  <div class="gauge-info"><div class="t">Processador</div><div class="d">—</div></div>
  ```
  JS seta `.val` style.strokeDashoffset (circunferência 2π·52 ≈ 326.7; stroke-dasharray 326.7) e classe `.hot` (>85%) / `.warm` (>60%) no card. CSS: `.val{stroke:url(#grad) ou var(--accent); stroke-linecap:round; transform:rotate(-90deg); transform-origin:center; transition:stroke-dashoffset .6s}`; `.hot .val{stroke:var(--danger)}` `.warm .val{stroke:var(--warn)}`.
- `.grid.charts` com cards `.card.chart-card` contendo `<div class="card-title"><span>CPU</span><span class="card-value" id="cv-cpu">0%</span></div><canvas id="ch-cpu" height="140"></canvas>` para ids: `ch-cpu`, `ch-mem`, `ch-gpu`, `ch-net` (rx/tx duas séries), `ch-disk` (read/write). Valores: `#cv-cpu #cv-mem #cv-gpu #cv-net #cv-disk`.
- `.card#card-cores` com `<div class="card-title"><span>Núcleos</span></div><div id="cores" class="cores"></div>` (JS cria `<div class="core"><div class="core-bar"><i></i></div><span>0</span></div>` por núcleo).
- `.card#card-top` “Maiores consumidores”: `<div id="top-cpu" class="top-list"></div>` e `<div id="top-mem" class="top-list"></div>` (JS cria `<div class="top-row"><span class="name">x.exe</span><span class="val">12%</span><div class="bar"><i></i></div></div>`).
- `.card#card-quick` “Ações rápidas”: botões `.btn.quick` com `data-quick="free-mem|cleanup|flushdns|recycle|explorer|taskmgr"` com ícones SVG.
- `.card#card-stats` “Sistema”: lista `.kv` → `<div class="kv-row"><span>Processos</span><b id="st-procs">0</b></div>` para ids `st-procs st-threads st-handles st-uptime st-freq st-swap st-ctx st-disks` (st-disks: `<div id="st-disks"></div>` com barras por unidade: `<div class="disk-row"><span class="m">C:</span><div class="bar"><i></i></div><span class="s">120 GB livres</span></div>`).

### Página processes (`#page-processes`)
- head-actions: `<input id="proc-search" class="input" placeholder="Buscar processo, PID ou usuário…">`, `<select id="proc-filter" class="select"><option value="all">Todos</option><option value="user">Meus processos</option><option value="system">Sistema</option></select>`, botão `#proc-refresh.btn.ghost` (ícone refresh), toggle `#proc-pause.btn.ghost` ("Pausar atualização").
- `.proc-layout` (grid 1fr 360px): esquerda `.card.table-card` com `<div class="table-wrap"><table id="proc-table" class="tbl"><thead><tr> th com data-sort="name|pid|cpu|mem|threads|user|status" (th.sortable; .asc/.desc com seta) </tr></thead><tbody id="proc-body"></tbody></table></div>` + rodapé `#proc-count.table-foot`.
  Linhas (JS): `<tr data-pid="123" class="selected?"><td class="name"><span class="pico" style="--c:hsl(..)">S</span>svchost.exe</td><td class="num">123</td><td class="num cpu"><span class="heat" style="--p:12">12%</span></td><td class="num">120 MB</td><td class="num">8</td><td>user</td><td><span class="status running|sleeping|stopped|zombie">…</span></td></tr>`. `.heat` usa `--p` (0-100) para cor de fundo via `color-mix` ou gradiente (`background: rgba(248,113,113, calc(var(--p)/120))`).
  Clique seleciona (abre detalhes); botão direito abre #ctx-menu com: Finalizar processo, Finalizar árvore, Suspender, Retomar, Prioridade (Tempo real/Alta/Acima do normal/Normal/Abaixo do normal/Baixa), Abrir local do arquivo, Pesquisar online, Copiar nome.
- direita `#proc-details.card.details` (placeholder `.empty` "Selecione um processo"); JS preenche `#proc-details-body` com `.detail-head` (nome grande, PID, status badge), botões `.btn.danger` Finalizar / `.btn` Suspender…, e seções `.detail-section` com `<h4>` + `.kv` listas; listas de conexões/arquivos em `.mono.scroll` (max-height 160px, overflow auto).

### Página performance (`#page-performance`)
- Cards grandes `.card.chart-card.lg` com canvas: `#pf-cpu`, `#pf-mem`, `#pf-gpu`, `#pf-disk`, `#pf-net` (height 220). Cada com `.card-title` e `.card-value` ids `#pfv-cpu #pfv-mem #pfv-gpu #pfv-disk #pfv-net`.
- `#pf-cores.cores` (igual ao dashboard, versão maior) e `#pf-gpu-details.kv` (temp, VRAM, potência, fan, clocks).
- `#pf-mem-details.kv`: Em uso, Disponível, Swap/Pagefile.

### Página network (`#page-network`)
- `#net-ifaces.grid.ifaces` (JS: `.card.iface` com nome, IP, status, velocidade link, rx/tx).
- head-actions: `#net-search.input`, botão `#net-flush.btn` “Limpar DNS”, `#net-refresh.btn.ghost`.
- tabela `#net-table.tbl` thead: Processo, PID, Proto, Local, Remoto, Estado; tbody `#net-body`. Estado em `.status` (ESTABLISHED→running, LISTEN→sleeping, TIME_WAIT/CLOSE_WAIT→stopped).

### Página services (`#page-services`)
- head-actions: `#svc-search.input`, `<select id="svc-filter" class="select">` (all/running/stopped/automatic/manual/disabled), `#svc-refresh.btn.ghost`.
- tabela `#svc-table.tbl` colunas: Nome de exibição, Nome, Estado, Inicialização, PID, Ações. tbody `#svc-body`. Ações: botões pequenos `.btn.xs` (Iniciar/Parar/Reiniciar) + `<select class="select xs" data-svc="name">` para auto/manual/disabled.

### Página startup (`#page-startup`)
- `#startup-list` (JS cria `.card.startup-item` com `.sw` toggle switch (`<label class="switch"><input type="checkbox"><span></span></label>`), nome, comando `.mono`, origem `.chip`, botão `.btn.xs.danger` Remover).
- `#startup-summary.sub` ("12 itens · 8 habilitados").

### Página cleanup (`#page-cleanup`)
- head-actions: `#clean-scan.btn.primary` “Analisar”, `#clean-run.btn.danger` “Limpar selecionados” (disabled até scan), `#clean-select-all.btn.ghost`.
- `#clean-total.hero-number` grande: “0 B” + `.sub` “selecionados para limpeza”.
- `#clean-list.grid.clean-grid` (JS: `.card.clean-item[data-id]` com `<label class="check"><input type="checkbox"></label>`, ícone (classe `.ic.ic-temp` etc.), `.label`, `.desc`, `.size` (ex.: 1,2 GB), `.files` (ex.: 3.410 arquivos), `.chip.admin` “admin” quando admin && !is_admin (item desabilitado visualmente com `.locked`)).
- `#clean-progress.progress` (barra indeterminada enquanto roda) e `#clean-result` (lista de resultados `.result-row` com liberado/erros).

### Página optimize (`#page-optimize`)
- `.grid.opt-grid` com cards `.card.opt-card`:
  - `#opt-mem`: título “Liberar memória RAM”, `#opt-mem-gauge` (gauge igual dashboard), texto `#opt-mem-text`, checkbox `#opt-standby` “Limpar standby list (admin)”, botão `#opt-free.btn.primary` “Liberar agora”, resultado `#opt-mem-result`.
  - `#opt-actions`: lista de botões `.btn.wide` com `data-opt="flushdns|recycle|clipboard|explorer|standby"`.
  - `#opt-tools`: grade de botões `.tool` com `data-tool="taskmgr|resmon|msconfig|cleanmgr|services|devmgmt|diskmgmt|dfrgui|powercfg|appwiz|eventvwr|perfmon|sysdm|ncpa|regedit|winver"` (ícone + rótulo).
  - `#opt-power`: botões `.btn` `data-power="lock|sleep|restart|shutdown"` (restart/shutdown pedem confirmação via #modal).

### Página system (`#page-system`)
- `#sys-info.grid.sys-grid` (JS: cards `.card.sys-card` com `<h3>` e `.kv` para SO, CPU, Memória, GPU(s), Discos (barras), Rede (nics), Sessão (usuário, host, boot, uptime, admin)).

## Classes utilitárias (CSS deve definir)
`.btn` (base), `.btn.primary` (gradiente), `.btn.ghost`, `.btn.danger`, `.btn.xs`, `.btn.wide`, `.btn:disabled`; `.input`, `.select` (dark, borda, focus ring accent); `.chip` (pílula pequena), `.chip.admin` (amarelo), `.chip.ok`; `.badge`; `.card`, `.card-title`, `.card-value`; `.grid` (gap 16px) e variantes `.gauges` (4 col), `.charts` (auto-fit minmax(320px,1fr)), `.ifaces`, `.clean-grid` (auto-fill minmax(300px,1fr)), `.opt-grid`, `.sys-grid`; `.tbl` (thead sticky, linhas hover, `.selected` destaque accent, zebra sutil), `.table-wrap` (overflow auto, max-height calc(100vh - 230px)); `.kv`, `.kv-row` (flex space-between, borda inferior sutil, `b` à direita); `.mono` (fonte Consolas/Cascadia 12px); `.bar` (altura 6px, fundo rgba(255,255,255,.06), `i` com gradiente, border-radius, transição width); `.status.running` verde, `.sleeping` azul/muted, `.stopped` cinza, `.zombie` vermelho; `.switch` (toggle animado); `.check` (checkbox custom); `.hero-number` (48px, gradiente de texto); `.progress` (barra indeterminada animada) com `.hidden`; `.empty` (placeholder centralizado muted); `.hidden{display:none!important}`; `.skeleton` (shimmer).
Animações: `.page.active{animation:fadeUp .25s ease}`; toasts slide-in; números com transição suave; pulso no logo.

## Comportamento (app.js)
- Polling: `overview()` a cada 1500ms (sempre, para sidebar/dashboard/performance); `processes()` a cada 2500ms só quando a página processes está ativa e não pausada; `connections()` a cada 4000ms na página network; `services()`, `startup_items()`, `system_info()` sob demanda ao abrir a página (+ botão refresh).
- Histórico de 90 pontos por métrica para gráficos (canvas 2D desenhado manualmente: área com gradiente, linha 2px, grade sutil, label de máximo; devicePixelRatio aware; `resize` redesenha). Net/disk: duas séries (rx cyan, tx violeta) com escala automática e formatação KB/s–MB/s.
- Formatadores: `fmtBytes(b)` (B, KB, MB, GB, TB com 1 decimal, vírgula decimal pt-BR), `fmtRate(b)` (+"/s"), `fmtUptime(s)` ("2d 03h 14m"), `fmtInt` (pt-BR separador de milhar).
- Ordenação de processos: default por CPU desc; clique no th alterna. Busca filtra por nome/pid/usuário. Mantém seleção (`selectedPid`) entre atualizações. Painel de detalhes atualiza a cada 3s enquanto selecionado.
- Toasts para toda ação (`{ok,msg}`): ok → `.ok`, erro → `.danger`.
- Confirmação via #modal para: finalizar árvore, processos de sistema (user vazio ou SYSTEM), desligar/reiniciar, limpar com mais de 1 GB? (não; limpeza só confirma uma vez com total).
- Atalhos: `Ctrl+F` foca busca da página atual; `Del` finaliza processo selecionado (com confirmação); `F5` força refresh da página; `Esc` fecha menu/modal; `1–9` troca de página.
- `#admin-badge`: se não admin, mostra “Usuário padrão · elevar” e clique chama `relaunch_as_admin()`.
- Relógio `#clock` HH:MM:SS atualizado a cada segundo.
- Mock quando sem pywebview: gerar dados aleatórios plausíveis para todas as chamadas (para o HTML abrir no navegador).

## ADENDO – Ajustes de boot e extras (API nova no backend)
| método | retorno |
|---|---|
| `boot_tweaks()` | `{readable, is_admin, items:[{id,label,desc,risk:'low'|'medium'|'high',applied:true|false|null,current}]}` (readable=false quando não admin → mostrar estado "desconhecido") |
| `boot_tweak_set(id, enable)` | `{ok,msg}` |
| `boot_tweaks_apply_safe()` | `{ok,msg}` aplica todos os de risco low |
| `close_browsers()` | `{ok,msg,closed}` |
| `clear_print_queue()` | `{ok,msg,deleted}` |

### Página optimize – novo card `#opt-boot.card.opt-card` (largura total, `grid-column:1/-1`)
- título “Ajustes de boot (bcdedit)” + `.sub` “Derivados dos seus scripts de otimização. Exigem administrador e reinicialização.”
- head: botão `#boot-refresh.btn.ghost`, botão `#boot-apply-safe.btn.primary` “Aplicar todos os seguros”.
- `#boot-list` → JS cria `.tweak-row[data-id]` com: `<label class="switch">…</label>`, `.tw-main` (`.tw-label`, `.tw-desc`), `.chip.risk-low|risk-medium|risk-high` (texto: Seguro / Atenção / Risco alto), `.tw-current.mono` (valor atual). Toggle chama `boot_tweak_set`; para risk high/medium pede confirmação via #modal com o texto de desc. Quando `applied===null` o switch fica desabilitado e um aviso `#boot-warn.chip.admin` “Execute como administrador para ler/alterar” aparece.
- CSS: `.tweak-row` (grid auto 1fr auto auto, gap 14px, padding 12px, border-bottom var(--border)); `.chip.risk-low` verde, `.risk-medium` amarelo, `.risk-high` vermelho.
### Página cleanup – extras
- head-actions ganha botão `#clean-close-browsers.btn.ghost` “Fechar navegadores” (confirma via modal, chama `close_browsers()`, depois re-scan).
- Novos ids de item vindos do scan (mesmo formato): inetcache, sys_logs, user_logs, sw_cache, ff_startup, spool. Ícones já existentes (globe/doc).

## ADENDO 2 – Temperaturas/sensores e Benchmark
Módulos novos: `sensors.py` (classe `SensorHub`) e `bench.py` (classe `BenchRunner`). `backend.Api` expõe os métodos abaixo como wrappers finos.
Persistência em `%APPDATA%\SysPulse\` (`settings.json`, `bench_history.json`).

### Sensores
| método | retorno |
|---|---|
| `sensors()` | `{interval:2, cpu_temp_available:bool, sources:[{id:'nvidia-smi'\|'storage'\|'lhm'\|'lhm-wmi'\|'acpi'\|'pdh', ok:bool, msg}], sensors:[{id, hw:'cpu'\|'gpu'\|'disk'\|'board'\|'memory', hw_name, kind:'temp'\|'fan'\|'power'\|'load'\|'clock'\|'voltage'\|'data', name, value(number\|null), unit:'°C'\|'RPM'\|'W'\|'%'\|'MHz'\|'V'\|'MB', min, max, avg, warn(number\|null), crit(number\|null), level:'ok'\|'warn'\|'crit'}], alerts:[{id, name, value, level, since(epoch)}]}` |
| `sensor_history(ids, seconds)` | `{t:[epoch,...], series:{id:[number\|null,...]}}` amostragem 2 s, buffer de 1 h |
| `sensor_set_thresholds(id, warn, crit)` | `{ok,msg}` (persistido) |
| `sensor_reset_minmax()` | `{ok,msg}` |
| `lhm_status()` | `{available:bool, dll:str\|null, msg:str}` explica como ativar temperatura da CPU |
Ids estáveis, ex.: `gpu0.temp`, `gpu0.fan`, `gpu0.power`, `gpu0.load`, `gpu0.clock_core`, `disk.<serial-ou-indice>.temp`, `cpu.package.temp`, `cpu.core3.temp`.
Limites padrão: CPU 80/95 °C, GPU 80/90 °C, disco SSD 60/70 °C, HDD 50/60 °C.

### Benchmark
| método | retorno |
|---|---|
| `bench_list()` | `[{id, name, desc, kind:'cpu'\|'ram'\|'disk'\|'gpu'\|'suite', est_s, needs:[]}]` ids: `cpu_single, cpu_multi, ram_bw, disk_seq, disk_rand, gpu_webgl, suite` (`gpu_webgl` roda no front-end) |
| `bench_start(id, opts)` | `{ok,msg}` opts: `{drive:'C:\\', size_mb:1024}` para disco; `suite` roda cpu_single→cpu_multi→ram_bw→disk_seq→disk_rand |
| `bench_status()` | `{running:bool, id, step, phase(str pt-BR), progress(0..1), eta_s, live:{label:value...}, result:null\|RESULT, error:null\|str}` |
| `bench_cancel()` | `{ok,msg}` |
| `bench_history(id)` | `[RESULT]` mais recentes primeiro (id null = todos) |
| `bench_save_result(result)` | `{ok}` (usado pelo gpu_webgl do front-end) |
| `bench_clear_history()` | `{ok}` |
| `disk_drives()` | `[{mount, label, fs, free, total, media:'SSD'\|'HDD'\|'?'}]` |
| `stress_start(opts)` | `{ok,msg}` opts `{cpu:true, ram:false, threads:0(=todos), minutes:10}` (máx 60) |
| `stress_status()` | `{running, elapsed_s, remaining_s, threads, targets:[...], stopped_reason:null\|str}` para sozinho se algum sensor chegar em `crit` |
| `stress_stop()` | `{ok,msg}` |
RESULT = `{id, name, score:int, ts:epoch, duration_s, metrics:{chave:{value, unit, label}}, machine:{cpu, ram_gb, gpu}}`.
Métricas: cpu_single/multi → `sha256_mbs, zlib_mbs, int_mops` (+`scaling` no multi); ram_bw → `read_gbs, write_gbs, copy_gbs`; disk_seq → `read_mbs, write_mbs`; disk_rand → `read_iops, write_iops, read_mbs, write_mbs`; gpu_webgl → `fps, gflops_est, renderer`.

### Front-end das novas abas
Arquivos próprios: `ui/extras.js` e `ui/extras.css` (carregados em index.html ANTES de app.js). extras.js injeta, ao executar:
- dois `button.nav-item[data-page="temps"|"bench"]` em `nav#nav` (rótulos "Temperaturas" e "Benchmark", ícones SVG), logo após "Desempenho";
- duas `<section class="page" data-page="temps" id="page-temps">` e `"bench"`/`#page-bench` em `#main`;
- um `.mini-stat#side-temp` em `.sidebar-foot` (maior temperatura atual, cor por nível).
extras.js controla seus próprios cliques/polling (observa a classe `.active` da seção via MutationObserver) e usa `window.pywebview.api` com mock próprio quando ausente.

## ADENDO 3 – Processos: ícone, pasta e origem
Módulo novo `procmeta.py` (classe `ProcMeta`, singleton). `Api.processes()` passa a anexar a cada linha:
| campo | descrição |
|---|---|
| `path` | caminho completo do executável (`""` se inacessível/kernel) |
| `dir` | pasta do executável (`""` se não houver) |
| `desc` | FileDescription do arquivo (ex.: "Google Chrome"); `""` se não houver |
| `company` | CompanyName (ex.: "Google LLC") |
| `icon` | chave do ícone (= caminho em minúsculas) ou `""` |
| `origin` | `'kernel'` (Idle, System, Registry, Memory Compression, Secure System, Interrupts) · `'windows'` (binário do sistema operacional: assinatura Microsoft Windows/IsOSBinary) · `'microsoft'` (assinado pela Microsoft Corporation, não-SO: Edge, Office, Teams, VS Code…) · `'signed'` (assinatura válida de outro fabricante) · `'unsigned'` (sem assinatura) · `'invalid'` (assinatura inválida/adulterada/não confiável) · `'unknown'` (sem acesso ao arquivo) · `'pending'` (verificação ainda em andamento) |
| `publisher` | nome do assinante (CN do certificado, ex.: "NVIDIA Corporation"), `""` se nenhum |
Métodos novos:
| método | retorno |
|---|---|
| `process_icons(keys)` | `{key: "data:image/png;base64,..."}` ícones 32×32 com alfa; chave ausente = sem ícone |
| `process_origin_summary()` | `{kernel:n, windows:n, microsoft:n, signed:n, unsigned:n, invalid:n, unknown:n, pending:n}` dos processos atuais |
`process_details(pid)` ganha: `desc, company, product, version, publisher, origin, sig_status` (texto do Get-AuthenticodeSignature: Valid/NotSigned/HashMismatch/...).

UI (app.js/styles.css/index.html): coluna nome mostra `<img class="picon" src=dataURI>` (cache por chave, pedido em lote de ícones novos a cada atualização) com fallback para o `.pico` atual; nova coluna **Origem** (`th[data-sort="origin"]`, chip colorido `.origin.o-windows|o-microsoft|o-signed|o-unsigned|o-invalid|o-kernel|o-unknown|o-pending`, rótulos: Windows, Microsoft, Assinado, Sem assinatura, Inválida, Kernel, Protegido, Verificando…; tooltip com publisher) e coluna **Local** (`th[data-sort="dir"]`, pasta em fonte mono truncada no meio com title = caminho completo; vazio = "—"); linha secundária muted sob o nome com `desc` quando diferente do nome. `#proc-filter` ganha opções: windows, microsoft, thirdparty (signed), unsigned (unsigned+invalid). Detalhes mostram Descrição, Empresa, Produto, Versão, Assinatura (publisher + status colorido) e botão "Abrir local".

---

## ADENDO 4 – Aba "Avançado" (otimização avançada com backup e reversão)

Princípios: cada ajuste é **individual**, mostra o **estado atual real** lido do sistema, tem **nível de risco**, guarda o **valor original** antes de mudar e pode ser **revertido**. Nada é aplicado automaticamente. Ajustes que não valem a pena ou são perigosos (desligar Defender, desligar arquivo de paginação, desligar Hyper-Threading, tempo real, mitigações de CPU, ISOs modificadas, BIOS) **não entram**; a interface tem uma seção "Evitamos de propósito" explicando o porquê.

Backend: `advanced.py` com `class AdvancedTweaks` (o `Api` cria `self._adv = AdvancedTweaks()`; atributos do Api que não são métodos começam com `_`).
Backup: `%APPDATA%\SysPulse\adv_backup.json` → `{id: {"saved": iso, "values": [...original...]}}`.
Backups automáticos vêm **desligados** (`"backups": true` em settings.json os religa): sem eles nada é gravado, `adv_catalog` traz `"backups": false` e `"no_off": [ids]`, e `adv_revert`/`adv_revert_all` voltam ao padrão do Windows.

### Métodos do Api
- `adv_catalog()` →
  ```
  {"admin": bool, "restore": {"enabled": bool|null, "last": str|null},
   "groups": [{"id","name","icon","desc","items":[ITEM]}]}
  ITEM = {"id","name","desc","why","risk":"low|medium|high","reboot":bool,"admin":bool,
          "available":bool,"state":"on|off|partial|unknown","current":str,
          "recommended":bool,"backup":bool,"note":str|null}
  ```
  `state:"on"` = o ajuste otimizado está aplicado. `recommended` = vale a pena para este PC (desktop, SSD, NVIDIA, jogos).
  Grupos (ids): `energia`, `gpu`, `latencia`, `rede`, `privacidade`, `apps`, `armazenamento`, `memoria`, `visual`.
- `adv_apply(id, on)` → `{"ok","msg","reboot","state","current"}` (on=false desfaz para o padrão do Windows; requer admin quando `admin:true`; guarda backup na primeira mudança).
- `adv_revert(id)` → `{"ok","msg","state","current"}` (volta exatamente ao valor do backup e apaga o backup do item).
- `adv_revert_all()` → `{"ok","msg","count","errors":[...]}`
- `adv_create_restore_point()` → `{"ok","msg"}` (Checkpoint-Computer, "SysPulse - antes dos ajustes").
- `adv_diagnostics()` → leve (cache 2 s; parte pesada cache 60 s):
  ```
  {"dpc_pct","isr_pct","dpc_rate","isr_rate","hard_faults_s","ctx_switch_s",
   "timer": {"current_ms","min_ms","max_ms"},
   "power_plan": {"name","guid"}, "hags": bool|null, "game_mode": bool|null,
   "mem_compression": bool|null, "trim": bool|null, "pagefile": str,
   "msi": [{"name","cls","instance","msi":bool|null,"limit":int|null}]}
  ```
- `adv_msi_set(instance, on)` → `{"ok","msg","reboot":true}` (só dispositivos PCI de GPU, rede, armazenamento e USB; risco médio).
- `adv_appx_list()` → `[{"id","name","package","installed":bool,"desc"}]` (lista curada de apps pré-instalados dispensáveis; nunca Store, Calculadora, Fotos, Terminal, drivers, componentes de sistema).
- `adv_appx_remove(id)` → `{"ok","msg"}` (só usuário atual; reinstalável pela Microsoft Store).
- `adv_open_tool(id)` → `{"ok","msg"}` (abre a página oficial de download de ferramentas profissionais de uma lista fixa: latencymon, procexp, autoruns, rammap, wpt, capframex, nvpi, msiutil – nunca URL livre).
- Timer Resolution (pedido do usuário): itens `timer_res` (0,5 ms enquanto o SysPulse estiver aberto, sem backup) e `timer_global` (só Windows 11, GlobalTimerResolutionRequests); métodos `adv_timer_measure()` e `adv_timer_autostart(on)`; `adv_diagnostics().timer.held`.

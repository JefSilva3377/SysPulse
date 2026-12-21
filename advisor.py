# -*- coding: utf-8 -*-
"""
SysPulse – Análise (advisor).

Ao abrir o app, roda em segundo plano uma análise completa do PC e devolve
sugestões priorizadas para a aba "Análise". Reaproveita os métodos de
`backend.Api` (overview, cleanup_scan, sensors, processes…) e só LÊ o sistema:
nenhuma alteração é aplicada aqui. As ações sugeridas são executadas pela UI,
sempre depois de uma confirmação do usuário.

Uso (backend.Api):
    self.advisor = Advisor(self); self.advisor.start()
    advisor_status() -> self.advisor.status()
    advisor_rerun()  -> self.advisor.rerun()
"""
import copy
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime

try:
    import winreg
except Exception:  # pragma: no cover
    winreg = None

CREATE_NO_WINDOW = 0x08000000

SEVERITIES = ("critical", "warning", "info", "ok")
SEV_ORDER = {s: i for i, s in enumerate(SEVERITIES)}

CATEGORIES = [
    ("desempenho", "Desempenho"),
    ("memoria", "Memória"),
    ("armazenamento", "Armazenamento"),
    ("limpeza", "Limpeza"),
    ("inicializacao", "Inicialização"),
    ("temperatura", "Temperatura"),
    ("seguranca", "Segurança"),
    ("sistema", "Sistema"),
]
CAT_IDS = [c for c, _ in CATEGORIES]

# Penalidades na nota geral e na nota de cada categoria
PENALTY_TOTAL = {"critical": 20.0, "warning": 8.0, "info": 1.5, "ok": 0.0}
INFO_PENALTY_CAP = 9.0
PENALTY_CAT = {"critical": 45.0, "warning": 20.0, "info": 5.0, "ok": 0.0}

GB = 1024 ** 3
MB = 1024 ** 2

# Categorias da Limpeza que a análise pode oferecer limpar (com confirmação na UI).
# Fora daqui: itens recentes (histórico), lixeira (exclusão definitiva), dumps (diagnóstico),
# logs e service workers (podem ter utilidade / efeitos colaterais).
SAFE_CLEAN_IDS = ("user_temp", "win_temp", "dx_cache", "browsers", "thumbs", "wer", "inetcache",
                  "wu_cache", "do_cache")

# Programas de inicialização que costumam pesar no boot (substring em nome ou comando, minúsculas)
HEAVY_STARTUP = [
    ("steam", "Steam"), ("discord", "Discord"), ("spotify", "Spotify"), ("epicgameslauncher", "Epic Games"),
    ("eadesktop", "EA app"), ("origin.exe", "Origin"), ("battle.net", "Battle.net"), ("ubisoft", "Ubisoft Connect"),
    ("upc.exe", "Ubisoft Connect"), ("galaxyclient", "GOG Galaxy"), ("riotclient", "Riot Client"),
    ("teams", "Microsoft Teams"), ("skype", "Skype"), ("zoom", "Zoom"), ("slack", "Slack"),
    ("whatsapp", "WhatsApp"), ("telegram", "Telegram"), ("ccxprocess", "Adobe Creative Cloud"),
    ("creative cloud", "Adobe Creative Cloud"), ("adobegcinvoker", "Adobe"), ("acrotray", "Adobe Acrobat"),
    ("utorrent", "uTorrent"), ("bittorrent", "BitTorrent"), ("qbittorrent", "qBittorrent"),
    ("dropbox", "Dropbox"), ("googledrive", "Google Drive"), ("google drive", "Google Drive"),
    ("icloud", "iCloud"), ("onedrive", "OneDrive"), ("razer", "Razer Synapse"), ("lghub", "Logitech G HUB"),
    ("icue", "Corsair iCUE"), ("edgeautolaunch", "Microsoft Edge"), ("chromeautolaunch", "Google Chrome"),
    ("opera", "Opera"), ("ccleaner", "CCleaner"), ("avast", "Avast"), ("wallpaper64", "Wallpaper Engine"),
    ("wallpaper32", "Wallpaper Engine"), ("overwolf", "Overwolf"), ("msi afterburner", "MSI Afterburner"),
]

HW_LABEL = {"cpu": "CPU", "gpu": "GPU", "disk": "Disco", "board": "Placa-mãe", "memory": "Memória"}

POWER_PLANS = {
    "381b4222-f694-41f0-9685-ff5bb260df2e": ("balanced", "Equilibrado"),
    "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c": ("high", "Alto desempenho"),
    "e9a42b02-d5df-448d-aa00-03f14749eb61": ("ultimate", "Desempenho Máximo"),
    "a1841308-3541-4fab-bc81-f71556f20b4a": ("saver", "Economia de energia"),
}

# Fim do suporte (edições Home/Pro). Enterprise/Education: +12 meses.
WIN10_EOS = datetime(2025, 10, 14)
WIN10_ESU_END = datetime(2026, 10, 13)
WIN11_EOS = {
    22000: ("21H2", datetime(2023, 10, 10)),
    22621: ("22H2", datetime(2024, 10, 8)),
    22631: ("23H2", datetime(2025, 11, 11)),
    26100: ("24H2", datetime(2026, 10, 13)),
}


# ----------------------------------------------------------------------------
# formatação (pt-BR)
# ----------------------------------------------------------------------------
def fmt_num(v, dec=0):
    try:
        s = f"{float(v):,.{dec}f}"
    except Exception:
        return "—"
    return s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def fmt_bytes(b):
    try:
        b = float(b)
    except Exception:
        return "—"
    if b >= 1024 ** 4:
        return f"{fmt_num(b / 1024 ** 4, 2)} TB"
    if b >= GB:
        return f"{fmt_num(b / GB, 1)} GB"
    if b >= MB:
        return f"{fmt_num(b / MB, 0)} MB"
    if b >= 1024:
        return f"{fmt_num(b / 1024, 0)} KB"
    return f"{fmt_num(b, 0)} B"


def fmt_pct(v, dec=0):
    return f"{fmt_num(v, dec)}%"


def fmt_dur(s):
    s = int(max(0, s or 0))
    d, r = divmod(s, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    if d:
        dd = f"{d} dia" if d == 1 else f"{d} dias"
        return f"{dd} e {h} h" if h else dd
    if h:
        return f"{h} h e {m} min" if m else f"{h} h"
    return f"{m} min"


def plural(n, one, many):
    return one if n == 1 else many


def join_names(names, limit=4):
    names = [n for n in names if n]
    if not names:
        return ""
    extra = len(names) - limit
    shown = names[:limit]
    if extra > 0:
        return ", ".join(shown) + f" e mais {extra}"
    if len(shown) == 1:
        return shown[0]
    return ", ".join(shown[:-1]) + " e " + shown[-1]


def _num(v):
    try:
        if v is None or isinstance(v, bool):
            return None
        f = float(v)
        return f if f == f else None
    except Exception:
        return None


# ----------------------------------------------------------------------------
# sondas somente-leitura (substituíveis nos testes)
# ----------------------------------------------------------------------------
def _run(cmd, timeout=6.0):
    """Executa sem janela (CREATE_NO_WINDOW + SW_HIDE). Devolve (texto, código) ou ("", -1)."""
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        out = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW,
                             startupinfo=si, stdin=subprocess.DEVNULL)
        raw = (out.stdout or b"") + (out.stderr or b"")
        for enc in ("utf-8", "cp850", "cp1252"):
            try:
                return raw.decode(enc), out.returncode
            except Exception:
                continue
        return raw.decode("utf-8", "replace"), out.returncode
    except Exception:
        return "", -1


def probe_power_plan():
    """{'guid','name','kind'} do plano de energia ativo, ou None."""
    out, rc = _run(["powercfg", "/getactivescheme"], timeout=5)
    if rc != 0 or not out:
        return None
    m = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\s*\((.*?)\)\s*$",
                  out.strip(), re.S)
    if not m:
        return None
    guid = m.group(1).lower()
    kind, std = POWER_PLANS.get(guid, ("custom", None))
    return {"guid": guid, "name": m.group(2).strip() or std or "Personalizado", "kind": kind}


_DEFENDER_PS = (
    "$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.Encoding]::UTF8;$o=@{};"
    "try{$m=Get-MpComputerStatus;$o.mp=@{rt=[bool]$m.RealTimeProtectionEnabled;av=[bool]$m.AntivirusEnabled;"
    "svc=[bool]$m.AMServiceEnabled;age=[int]$m.AntivirusSignatureAge}}catch{$o.mperr=[string]$_.Exception.Message};"
    "try{$o.av=@(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntivirusProduct|"
    "ForEach-Object{@{name=[string]$_.displayName;state=[int]$_.productState}})}catch{$o.av=@()};"
    "$o|ConvertTo-Json -Compress -Depth 4"
)


def probe_defender():
    """Estado do antivírus via PowerShell oculto (timeout 10 s). None se não deu para ler."""
    out, rc = _run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-Command", _DEFENDER_PS], timeout=10)
    i, j = out.find("{"), out.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        d = json.loads(out[i:j + 1])
    except Exception:
        return None
    if not isinstance(d, dict):
        return None
    av = d.get("av") or []
    if isinstance(av, dict):
        av = [av]
    d["av"] = [a for a in av if isinstance(a, dict)]
    return d


def av_state_on(state):
    """productState do SecurityCenter2 (0xTTSSDD): nibble alto de SS = 1 → proteção ligada."""
    try:
        return ((int(state) >> 12) & 0xF) == 1
    except Exception:
        return False


def probe_pending_reboot():
    """Motivos de reinicialização pendente (registro, sem admin)."""
    if winreg is None:
        return []
    reasons = []
    keys = [
        (r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired", "Windows Update"),
        (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
         "instalação de componentes do Windows"),
    ]
    for path, label in keys:
        try:
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path)
            winreg.CloseKey(k)
            reasons.append(label)
        except OSError:
            continue
    return reasons


class _PERF_INFO(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("CommitTotal", ctypes.c_size_t), ("CommitLimit", ctypes.c_size_t),
                ("CommitPeak", ctypes.c_size_t), ("PhysicalTotal", ctypes.c_size_t),
                ("PhysicalAvailable", ctypes.c_size_t), ("SystemCache", ctypes.c_size_t),
                ("KernelTotal", ctypes.c_size_t), ("KernelPaged", ctypes.c_size_t),
                ("KernelNonpaged", ctypes.c_size_t), ("PageSize", ctypes.c_size_t), ("HandleCount", wt.DWORD),
                ("ProcessCount", wt.DWORD), ("ThreadCount", wt.DWORD)]


def probe_commit():
    """Carga confirmada (commit) em bytes via GetPerformanceInfo. None se falhar."""
    try:
        pi = _PERF_INFO()
        pi.cb = ctypes.sizeof(_PERF_INFO)
        if ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb):
            ps = int(pi.PageSize)
            return {"commit": int(pi.CommitTotal) * ps, "limit": int(pi.CommitLimit) * ps,
                    "peak": int(pi.CommitPeak) * ps}
    except Exception:
        pass
    return None


def probe_windows():
    """{'product','display','build','ubr','edition'} do registro, ou None."""
    if winreg is None:
        return None
    try:
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion")

        def q(name, default=None):
            try:
                return winreg.QueryValueEx(k, name)[0]
            except OSError:
                return default
        build = int(str(q("CurrentBuildNumber") or q("CurrentBuild") or "0"))
        prod = str(q("ProductName", "Windows"))
        if build >= 22000:  # o registro do Windows 11 ainda diz "Windows 10"
            prod = prod.replace("Windows 10", "Windows 11")
        return {"product": prod, "display": str(q("DisplayVersion") or q("ReleaseId") or ""),
                "build": build, "ubr": q("UBR"), "edition": str(q("EditionID", ""))}
    except Exception:
        return None


DEFAULT_PROBES = {
    "power": probe_power_plan,
    "defender": probe_defender,
    "reboot": probe_pending_reboot,
    "commit": probe_commit,
    "windows": probe_windows,
}


# ----------------------------------------------------------------------------
# contexto de uma análise: cache das chamadas à Api (cada método no máximo 1×)
# ----------------------------------------------------------------------------
class _Ctx:
    def __init__(self, api):
        self.api = api
        self._cache = {}
        self.errors = {}

    def call(self, name, *args):
        if name in self._cache:
            return self._cache[name]
        val = self.refresh(name, *args)
        return val

    def refresh(self, name, *args):
        fn = getattr(self.api, name, None)
        val = None
        if callable(fn):
            try:
                val = fn(*args)
            except Exception as e:
                self.errors[name] = str(e)[:200]
                val = None
        self._cache[name] = val
        return val


def _item(iid, category, severity, title, detail, action=None):
    return {"id": iid, "category": category, "severity": severity, "title": title,
            "detail": detail, "action": action}


def _act(label, page, call=None, args=None, confirm=None):
    a = {"label": label, "page": page}
    if call:
        a["call"] = call
        a["args"] = list(args or [])
        if confirm:
            a["confirm"] = confirm
    return a


def _drive_letter(mount):
    m = str(mount or "").rstrip("\\/")
    return m if m else str(mount or "?")


def _aggregate(procs, key):
    """Soma `key` por nome de processo → [(nome, total, n)] decrescente."""
    agg = {}
    for p in procs or []:
        try:
            if p.get("pid") in (0, 4):
                continue
            name = str(p.get("name") or "?")
            if name.lower() in ("idle", "system idle process", "system", "registry", "memory compression",
                                "secure system", "interrupts"):
                continue
            v = _num(p.get(key)) or 0.0
            a = agg.setdefault(name, [0.0, 0])
            a[0] += v
            a[1] += 1
        except Exception:
            continue
    return sorted(((n, v[0], v[1]) for n, v in agg.items()), key=lambda x: -x[1])


# ----------------------------------------------------------------------------
# Advisor
# ----------------------------------------------------------------------------
class Advisor:
    # 6 s: deixa passar a abertura (1º overview/processos, LHM, assinaturas) antes de rodar
    # cleanup_scan, PowerShell (antivírus), powercfg e bcdedit, para não somar tudo de uma vez
    def __init__(self, api, delay=6.0, probes=None, sig_wait=4.0, sensor_wait=3.0):
        self.api = api
        self.delay = float(delay)
        self.sig_wait = float(sig_wait)
        self.sensor_wait = float(sensor_wait)
        self.probes = dict(DEFAULT_PROBES)
        if probes:
            self.probes.update(probes)
        self._lock = threading.Lock()
        self._thread = None
        self._state = {
            "running": False, "progress": 0, "phase": "Aguardando…", "started": None, "finished": None,
            "duration_s": None, "score": None, "grade": None, "summary": "", "categories": [], "items": [],
            "counts": {s: 0 for s in SEVERITIES}, "checks": 0, "error": None, "runs": 0,
        }

    # ---- API pública ---------------------------------------------------------
    def start(self, delay=None):
        """Inicia a análise numa thread daemon. False se já houver uma em andamento."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            d = self.delay if delay is None else float(delay)
            self._state.update({"running": True, "progress": 0, "error": None, "started": time.time(),
                                "phase": "Preparando a análise…" if d > 0 else "Iniciando…"})
            self._thread = threading.Thread(target=self._worker, args=(d,), name="SysPulseAdvisor", daemon=True)
            self._thread.start()
            return True

    def rerun(self):
        if self.start(delay=0):
            return {"ok": True, "msg": "Análise iniciada."}
        return {"ok": False, "msg": "Uma análise já está em andamento."}

    def status(self):
        with self._lock:
            return copy.deepcopy(self._state)

    def join(self, timeout=None):
        t = self._thread
        if t is not None:
            t.join(timeout)

    # ---- execução ------------------------------------------------------------
    def _set(self, **kw):
        with self._lock:
            self._state.update(kw)

    def _worker(self, delay):
        if delay > 0:
            time.sleep(delay)  # deixa sensores e amostras de CPU aquecerem
        t0 = time.time()
        with self._lock:
            self._state["started"] = t0
        try:
            rep = self.analyze(progress=lambda p, ph: self._set(progress=int(p), phase=ph))
            with self._lock:
                self._state.update(rep)
                self._state.update({"running": False, "progress": 100, "phase": "Concluída",
                                    "started": t0, "finished": time.time(),
                                    "duration_s": round(time.time() - t0, 2), "error": None,
                                    "runs": self._state.get("runs", 0) + 1})
        except Exception as e:  # nunca deve acontecer: cada verificação já é isolada
            with self._lock:
                self._state.update({"running": False, "progress": 100, "phase": "Falhou",
                                    "finished": time.time(), "error": str(e)[:300]})

    def analyze(self, progress=None):
        """Roda todas as verificações (síncrono) e devolve o relatório."""
        ctx = _Ctx(self.api)
        items = []
        ctx.items = items
        ctx.t0 = time.time()

        # Antivírus via PowerShell (~0,5–1 s): começa já, em paralelo
        ctx.defender = {"done": threading.Event(), "val": None}
        probe = self.probes.get("defender")

        def _def():
            try:
                ctx.defender["val"] = probe() if probe else None
            except Exception:
                ctx.defender["val"] = None
            finally:
                ctx.defender["done"].set()
        threading.Thread(target=_def, daemon=True, name="SysPulseAdvisorAV").start()

        steps = [
            ("Medindo CPU e memória…", [self._chk_cpu, self._chk_ram, self._chk_commit]),
            ("Verificando espaço em disco…", [self._chk_disks]),
            ("Calculando o que pode ser limpo…", [self._chk_cleanup]),
            ("Analisando a inicialização…", [self._chk_startup, self._chk_boot]),
            ("Lendo temperaturas e saúde dos discos…", [self._chk_temps, self._chk_ssd]),
            ("Conferindo assinaturas dos processos…", [self._chk_signatures]),
            ("Verificando energia e antivírus…", [self._chk_power, self._chk_advanced, self._chk_defender]),
            ("Verificando o Windows…", [self._chk_uptime, self._chk_reboot, self._chk_windows, self._chk_admin]),
        ]
        n_checks = sum(len(f) for _, f in steps)
        done = 0
        for phase, fns in steps:
            if progress:
                progress(round(100 * done / n_checks), phase)
            for fn in fns:
                try:
                    fn(ctx)
                except Exception as e:
                    ctx.errors[fn.__name__] = str(e)[:200]
                done += 1
        if progress:
            progress(99, "Montando o relatório…")
        rep = self._report(items)
        rep["checks"] = n_checks
        rep["errors"] = dict(ctx.errors)
        return rep

    # ---- pontuação -----------------------------------------------------------
    @staticmethod
    def _report(items):
        # ids únicos, ordem: severidade, depois ordem das verificações
        seen = set()
        uniq = []
        for it in items:
            if it["id"] in seen:
                continue
            seen.add(it["id"])
            uniq.append(it)
        order = {id(it): i for i, it in enumerate(uniq)}
        uniq.sort(key=lambda it: (SEV_ORDER.get(it["severity"], 9), order[id(it)]))
        counts = {s: 0 for s in SEVERITIES}
        for it in uniq:
            counts[it["severity"]] = counts.get(it["severity"], 0) + 1

        info_pen = min(INFO_PENALTY_CAP, counts["info"] * PENALTY_TOTAL["info"])
        score = 100.0 - counts["critical"] * PENALTY_TOTAL["critical"] - counts["warning"] * PENALTY_TOTAL["warning"] - info_pen
        if counts["critical"]:
            score = min(score, 64.0)
        score = int(round(max(0.0, min(100.0, score))))
        if score >= 85:
            grade = "Ótimo"
        elif score >= 70:
            grade = "Bom"
        elif score >= 50:
            grade = "Atenção"
        else:
            grade = "Crítico"

        cats = []
        for cid, cname in CATEGORIES:
            ci = [it for it in uniq if it["category"] == cid]
            cc = {s: sum(1 for it in ci if it["severity"] == s) for s in SEVERITIES}
            if ci:
                pen = sum(PENALTY_CAT[it["severity"]] for it in ci)
                cs = int(round(max(0.0, 100.0 - pen)))
                if cc["critical"]:
                    cs = min(cs, 40)
            else:
                cs = None
            worst = next((s for s in SEVERITIES if cc[s]), None)
            cats.append({"id": cid, "name": cname, "score": cs, "counts": cc, "worst": worst})

        issues = counts["critical"] + counts["warning"]
        top = next((it for it in uniq if it["severity"] in ("critical", "warning")), None)
        if issues:
            parts = []
            if counts["critical"]:
                parts.append(f"{counts['critical']} {plural(counts['critical'], 'ponto crítico', 'pontos críticos')}")
            if counts["warning"]:
                parts.append(f"{counts['warning']} {plural(counts['warning'], 'aviso', 'avisos')}")
            summary = f"Encontramos {' e '.join(parts)}; comece por “{top['title']}”."
        elif counts["info"]:
            summary = (f"Nenhum problema sério: há {counts['info']} "
                       f"{plural(counts['info'], 'sugestão opcional', 'sugestões opcionais')} para deixar o PC ainda melhor.")
        elif uniq:
            summary = "Tudo certo: nenhum problema encontrado no seu PC."
        else:
            summary = "Não foi possível coletar dados suficientes para a análise."
        return {"score": score, "grade": grade, "summary": summary, "categories": cats, "items": uniq,
                "counts": counts}

    # =========================================================================
    # verificações (cada uma isolada por try/except em analyze)
    # =========================================================================
    def _chk_cpu(self, ctx):
        ov = ctx.call("overview")
        cpu = _num(((ov or {}).get("cpu") or {}).get("total"))
        if cpu is None:
            return
        procs = ctx.call("processes") or []
        top = [(n, v, k) for n, v, k in _aggregate(procs, "cpu")[:3] if v >= 1.0]
        top_txt = join_names([f"{n} ({fmt_pct(v)})" for n, v, _k in top], 3)
        act = _act("Ver processos", "processes")
        if cpu >= 90:
            ctx.items.append(_item("cpu-load", "desempenho", "warning", "CPU sobrecarregada",
                                   f"Uso da CPU em {fmt_pct(cpu)} no momento da análise."
                                   + (f" Quem mais consome: {top_txt}." if top_txt else "")
                                   + " Feche o que não estiver usando ou reduza a prioridade do processo.", act))
        elif cpu >= 70:
            ctx.items.append(_item("cpu-load", "desempenho", "info", "CPU bastante ocupada",
                                   f"Uso da CPU em {fmt_pct(cpu)} no momento da análise."
                                   + (f" Quem mais consome: {top_txt}." if top_txt else ""), act))
        else:
            ctx.items.append(_item("cpu-load", "desempenho", "ok", "Uso da CPU normal",
                                   f"{fmt_pct(cpu)} de uso no momento da análise."
                                   + (f" Maiores consumidores: {top_txt}." if top_txt else ""), None))

    def _chk_ram(self, ctx):
        ov = ctx.call("overview") or {}
        mem = ov.get("mem") or {}
        pct = _num(mem.get("percent"))
        total = _num(mem.get("total"))
        if pct is None or not total:
            return
        used = _num(mem.get("used")) or total * pct / 100.0
        avail = _num(mem.get("available"))
        procs = ctx.call("processes") or []
        top = _aggregate(procs, "mem")[:3]
        top_txt = join_names([f"{n} ({fmt_bytes(v)}" + (f", {k} processos)" if k > 1 else ")")
                              for n, v, k in top if v >= 50 * MB], 3)
        base = (f"{fmt_bytes(used)} de {fmt_bytes(total)} em uso ({fmt_pct(pct)})"
                + (f", {fmt_bytes(avail)} disponíveis" if avail is not None else "") + ".")
        if top_txt:
            base += f" Maiores consumidores: {top_txt}."
        act = _act("Liberar memória", "optimize", call="free_memory", args=[False],
                   confirm="Esvazia o conjunto de trabalho dos processos para devolver RAM ao sistema. "
                           "Os programas recarregam o que precisarem, o que pode causar uma breve lentidão.")
        if pct >= 92:
            ctx.items.append(_item("ram", "memoria", "critical", "Memória RAM quase esgotada",
                                   base + " Com a RAM cheia o Windows passa a usar o disco e tudo fica lento.", act))
        elif pct >= 80:
            ctx.items.append(_item("ram", "memoria", "warning", "Uso de RAM alto",
                                   base + " Feche abas e programas que não estiver usando.", act))
        else:
            ctx.items.append(_item("ram", "memoria", "ok", "Memória RAM com folga", base, None))
        if total < 7.5 * GB:
            ctx.items.append(_item("ram-size", "memoria", "info", "Pouca memória RAM instalada",
                                   f"O PC tem {fmt_bytes(total)} de RAM. Para o Windows atual com navegador e "
                                   "apps abertos, 8 GB ou mais deixam o sistema bem mais fluido.",
                                   _act("Ver sistema", "system")))

    def _chk_commit(self, ctx):
        ov = ctx.call("overview") or {}
        mem = ov.get("mem") or {}
        sw_total = _num(mem.get("swap_total"))
        sw_used = _num(mem.get("swap_used"))
        probe = self.probes.get("commit")
        c = probe() if probe else None
        act = _act("Ver desempenho", "performance")
        if c and c.get("limit"):
            pct = 100.0 * c["commit"] / c["limit"]
            txt = (f"Carga confirmada de {fmt_bytes(c['commit'])} de um limite de {fmt_bytes(c['limit'])} "
                   f"({fmt_pct(pct)}).")
            if pct >= 95:
                ctx.items.append(_item("commit", "memoria", "critical", "Memória virtual quase esgotada",
                                       txt + " Ao chegar a 100%, programas travam ou fecham sozinhos. Feche programas "
                                       "ou aumente o arquivo de paginação.", act))
            elif pct >= 85:
                ctx.items.append(_item("commit", "memoria", "warning", "Memória virtual alta",
                                       txt + " Perto do limite, o Windows começa a negar memória a programas. "
                                       "Considere aumentar o arquivo de paginação.", act))
            else:
                extra = ""
                if sw_total:
                    extra = f" Arquivo de paginação: {fmt_bytes(sw_used or 0)} de {fmt_bytes(sw_total)} em uso."
                ctx.items.append(_item("commit", "memoria", "ok", "Memória virtual com folga", txt + extra, None))
        if sw_total is not None and sw_total == 0:
            ctx.items.append(_item("pagefile", "memoria", "info", "Arquivo de paginação desativado",
                                   "Sem arquivo de paginação, alguns jogos e programas que reservam muita memória "
                                   "podem fechar com erro de “memória insuficiente” mesmo com RAM livre. "
                                   "Deixar o Windows gerenciar o tamanho é o mais seguro.",
                                   _act("Abrir Propriedades do Sistema", "performance", call="run_tool",
                                        args=["sysdm"], confirm="Abre a janela Propriedades do Sistema do Windows "
                                        "(Avançado › Desempenho › Memória virtual). Nada é alterado automaticamente.")))

    def _cleanup_total(self, ctx):
        sc = ctx.call("cleanup_scan") or {}
        return sum(int(_num(i.get("size")) or 0) for i in (sc.get("items") or []) if i.get("id") != "recent" and not i.get("blocked"))

    def _chk_disks(self, ctx):
        drives = ctx.call("disk_drives")
        if not drives:
            ov = ctx.call("overview") or {}
            drives = [{"mount": d.get("mount"), "free": d.get("free"), "total": d.get("total"), "media": "?",
                       "label": ""} for d in (ov.get("disks") or [])]
        sysdrive = (os.environ.get("SystemDrive") or "C:").upper()
        oks = []
        for d in drives or []:
            total = _num(d.get("total"))
            free = _num(d.get("free"))
            if not total or free is None or total < 1 * GB:
                continue
            letter = _drive_letter(d.get("mount"))
            pct = 100.0 * free / total
            is_sys = letter.upper() == sysdrive
            media = d.get("media") if d.get("media") in ("SSD", "HDD") else ""
            label = f" ({d.get('label')})" if d.get("label") else ""
            desc = f"{fmt_bytes(free)} livres de {fmt_bytes(total)} ({fmt_pct(pct)} livre){' · ' + media if media else ''}."
            if pct < 10 or (is_sys and free < 5 * GB):
                sev, title = "critical", f"Disco {letter} quase cheio"
            elif pct < 20:
                sev, title = "warning", f"Pouco espaço livre em {letter}"
            else:
                oks.append(f"{letter} {fmt_bytes(free)} livres ({fmt_pct(pct)})")
                continue
            detail = f"{letter}{label}: {desc}"
            if is_sys:
                detail += " Com o disco do sistema cheio, o Windows fica lento e as atualizações falham."
                ct = self._cleanup_total(ctx)
                if ct >= 200 * MB:
                    detail += f" A Limpeza pode liberar cerca de {fmt_bytes(ct)}."
            else:
                detail += " Mova ou apague arquivos grandes que não usa mais."
            ctx.items.append(_item(f"disk-{letter.rstrip(':')}", "armazenamento", sev, title, detail,
                                   _act("Abrir Limpeza", "cleanup")))
        if oks:
            ctx.items.append(_item("disk-ok", "armazenamento", "ok", "Espaço em disco adequado",
                                   " · ".join(oks) + ".", None))

    def _chk_cleanup(self, ctx):
        sc = ctx.call("cleanup_scan")
        if not sc or not sc.get("items"):
            return
        is_admin = bool(sc.get("is_admin"))
        # "blocked": navegador aberto, a limpeza pularia a categoria → não promete esse espaço
        items = [i for i in sc["items"] if i.get("id") != "recent" and not i.get("blocked")]
        for i in items:
            i["_size"] = int(_num(i.get("size")) or 0)
        total = sum(i["_size"] for i in items)
        biggest = sorted((i for i in items if i["_size"] >= 50 * MB), key=lambda i: -i["_size"])[:3]
        big_txt = join_names([f"{i.get('label')} ({fmt_bytes(i['_size'])})" for i in biggest], 3)
        by_id = {i.get("id"): i for i in items}
        dx = by_id.get("dx_cache", {}).get("_size", 0)
        locked = sum(i["_size"] for i in items if i.get("admin") and not is_admin)

        if total >= 20 * GB:
            sev = "warning"
        elif total >= 2 * GB:
            sev = "info"
        else:
            sev = "ok"
        if sev == "ok":
            ctx.items.append(_item("cleanup", "limpeza", "ok", "Pouca coisa para limpar",
                                   f"Arquivos temporários e caches somam só {fmt_bytes(total)}.", None))
            return
        detail = f"Arquivos temporários e caches somam {fmt_bytes(total)}."
        if big_txt:
            detail += f" Maiores: {big_txt}."
        if dx >= 1 * GB:
            detail += (" O cache de shaders é recriado pelos jogos e volta a crescer; depois de limpá-lo, as "
                       "primeiras partidas podem ter pequenos travamentos enquanto ele é refeito.")
            if dx >= 10 * GB:
                detail += (" Para conter o crescimento, limite o “Tamanho do cache de sombreador” no painel do "
                           "driver de vídeo (NVIDIA/AMD).")
        if locked >= 500 * MB:
            detail += f" Outros {fmt_bytes(locked)} só podem ser limpos executando como administrador."
        ids = [i["id"] for i in items if i.get("id") in SAFE_CLEAN_IDS and i["_size"] > 0
               and (not i.get("admin") or is_admin)]
        if ids:
            sel = [by_id[x] for x in ids]
            sel_total = sum(i["_size"] for i in sel)
            confirm = (f"Serão apagados cerca de {fmt_bytes(sel_total)} de: "
                       f"{join_names([i.get('label') for i in sel], 12)}. Arquivos em uso são pulados. "
                       "Lixeira, itens recentes e despejos de memória não são tocados.")
            act = _act("Limpar agora", "cleanup", call="cleanup_run", args=[ids], confirm=confirm)
        else:
            act = _act("Abrir Limpeza", "cleanup")
        ctx.items.append(_item("cleanup", "limpeza", sev, f"{fmt_bytes(total)} podem ser liberados", detail, act))

    @staticmethod
    def _startup_name(it):
        n = str(it.get("name") or "?")
        low = n.lower()
        if low.startswith("microsoftedgeautolaunch"):
            return "Microsoft Edge"
        if low.startswith("googlechromeautolaunch"):
            return "Google Chrome"
        if "squirrel.teams" in low:
            return "Microsoft Teams"
        if low.endswith(".lnk"):
            n = n[:-4]
        return n

    def _chk_startup(self, ctx):
        items = ctx.call("startup_items")
        if items is None:
            return
        enabled = [i for i in items if i.get("enabled")]
        win = (os.environ.get("SystemRoot") or r"C:\Windows").lower()
        heavy = []
        for i in enabled:
            hay = (str(i.get("name") or "") + " " + str(i.get("cmd") or "")).lower()
            for pat, label in HEAVY_STARTUP:
                if pat in hay:
                    if label not in heavy:
                        heavy.append(label)
                    break
        third = [i for i in enabled if win not in str(i.get("cmd") or "").lower()
                 and "securityhealth" not in str(i.get("cmd") or "").lower()]
        n = len(enabled)
        act = _act("Gerenciar inicialização", "startup")
        if n >= 12 or len(heavy) >= 4:
            sev = "warning"
        elif n >= 6 or heavy:
            sev = "info"
        else:
            sev = "ok"
        if sev == "ok":
            ctx.items.append(_item("startup", "inicializacao", "ok", "Inicialização enxuta",
                                   f"{n} de {len(items)} {plural(len(items), 'item habilitado', 'itens habilitados')}"
                                   " na inicialização." if n else "Nenhum programa extra inicia com o Windows.", None))
            return
        detail = (f"{n} de {len(items)} itens estão habilitados ({len(third)} de terceiros).")
        if heavy:
            detail += f" Os que mais costumam pesar: {join_names(heavy, 5)}."
        else:
            names = [self._startup_name(i) for i in third]
            if names:
                detail += f" Entre eles: {join_names(names, 5)}."
        detail += " Desative o que não precisa abrir sozinho: o boot tende a ficar mais rápido e sobra mais memória livre."
        ctx.items.append(_item("startup", "inicializacao", sev,
                               f"{n} {plural(n, 'programa inicia', 'programas iniciam')} com o Windows", detail, act))

    def _chk_boot(self, ctx):
        bt = ctx.call("boot_tweaks")
        if not bt or not bt.get("readable"):
            return
        low = [t for t in (bt.get("items") or []) if t.get("risk") == "low"]
        pending = [t for t in low if t.get("applied") is False]
        if pending:
            n = len(pending)
            ctx.items.append(_item(
                "boot", "inicializacao", "info",
                f"{n} {plural(n, 'ajuste de boot seguro não aplicado', 'ajustes de boot seguros não aplicados')}",
                f"Ajustes de baixo risco do gerenciador de boot (bcdedit): {join_names([t.get('label') for t in pending], 4)}. "
                "Exigem reinicialização. Ajustes de risco médio ou alto não são recomendados pela análise.",
                _act("Aplicar ajustes seguros", "optimize", call="boot_tweaks_apply_safe", args=[],
                     confirm=(f"Aplica os {n} ajustes de baixo risco que faltam" if n > 1
                              else "Aplica o ajuste de baixo risco que falta")
                             + " via bcdedit (reversíveis na aba Otimizar). Reinicie o PC para terem efeito.")))
        elif low:
            ctx.items.append(_item("boot", "inicializacao", "ok", "Ajustes de boot seguros aplicados",
                                   f"Os {len(low)} ajustes de baixo risco já estão ativos." if len(low) > 1
                                   else "O ajuste de baixo risco já está ativo.", None))

    def _sensors(self, ctx):
        s = ctx.call("sensors")
        if not s:
            return s
        # provedores lentos (discos) podem não ter feito a 1ª leitura: espera um pouco
        end = time.time() + self.sensor_wait
        while time.time() < end:
            srcs = s.get("sources") or []
            if not any(str(x.get("msg", "")).startswith("Aguardando") for x in srcs):
                break
            time.sleep(0.4)
            s = ctx.refresh("sensors") or s
        return s

    def _chk_temps(self, ctx):
        s = self._sensors(ctx)
        if not s:
            return
        act = _act("Ver temperaturas", "temps")
        temps = [x for x in (s.get("sensors") or []) if x.get("kind") == "temp" and _num(x.get("value")) is not None]
        oks = []
        for x in temps:
            v = _num(x["value"])
            hw = HW_LABEL.get(x.get("hw"), str(x.get("hw") or "Sensor"))
            name = x.get("hw_name") or hw
            lvl = x.get("level")
            mx = _num(x.get("max"))
            if lvl in ("crit", "warn"):
                lim = _num(x.get("crit") if lvl == "crit" else x.get("warn"))
                detail = (f"{name} – {x.get('name') or 'Temperatura'}: {fmt_num(v, 0)} °C"
                          + (f" (limite {'crítico' if lvl == 'crit' else 'de atenção'}: {fmt_num(lim, 0)} °C)" if lim else "")
                          + (f", máxima na sessão {fmt_num(mx, 0)} °C" if mx else "") + ".")
                if x.get("hw") == "disk":
                    detail += " Discos quentes perdem desempenho e vida útil; melhore a ventilação do gabinete."
                else:
                    detail += " Verifique ventoinhas, poeira e fluxo de ar; sob calor o hardware reduz o clock."
                ctx.items.append(_item(f"temp-{x.get('id')}", "temperatura",
                                       "critical" if lvl == "crit" else "warning",
                                       f"{hw} {'muito quente' if lvl == 'crit' else 'quente'}: {fmt_num(v, 0)} °C",
                                       detail, act))
            else:
                label = hw if x.get("hw") != "disk" else f"Disco {name}"
                if str(x.get("id", "")).endswith(".mem_temp"):
                    label = f"{hw} (memória)"
                oks.append(f"{label} {fmt_num(v, 0)} °C")
        if oks:
            ctx.items.append(_item("temps-ok", "temperatura", "ok", "Temperaturas normais",
                                   join_names(oks, 6) + ".", None))
        if not s.get("cpu_temp_available"):
            ctx.items.append(_item("cpu-temp", "temperatura", "info", "Temperatura da CPU indisponível",
                                   "O Windows não informa a temperatura do processador sem um driver de sensores "
                                   "(LibreHardwareMonitor + driver PawnIO, como administrador). Veja na aba Temperaturas como "
                                   "ativar e acompanhe a CPU em jogos e cargas pesadas.", act))

    def _chk_ssd(self, ctx):
        s = ctx.call("sensors") or {}
        disks = {}
        for x in s.get("sensors") or []:
            if x.get("hw") != "disk":
                continue
            info = x.get("info") or {}
            key = info.get("serial") or info.get("device_id") or x.get("hw_name")
            d = disks.setdefault(key, {"name": x.get("hw_name") or "Disco", "media": info.get("media"),
                                       "wear": None, "hours": None})
            w = _num(info.get("wear"))
            if w is not None:
                d["wear"] = w
            h = _num(info.get("power_on_hours"))
            if h is not None:
                d["hours"] = h
        oks = []
        for key, d in disks.items():
            if d["wear"] is None and d["hours"] is None:
                continue
            hours = f"{fmt_num(d['hours'], 0)} h ligado" if d["hours"] is not None else ""
            wear = d["wear"]
            if wear is not None and wear >= 70:
                crit = wear >= 90
                ctx.items.append(_item(
                    f"ssd-{key}", "armazenamento", "critical" if crit else "warning",
                    "SSD perto do fim da vida útil" if crit else "Desgaste elevado no SSD",
                    f"{d['name']}: {fmt_pct(wear)} da vida útil estimada já consumida"
                    + (f" ({hours})" if hours else "") + ". Mantenha backup dos seus arquivos"
                    + (" e planeje a troca do disco." if crit else "."),
                    _act("Ver temperaturas", "temps")))
            else:
                parts = [p for p in ((f"desgaste {fmt_pct(wear)}" if wear is not None else ""), hours) if p]
                oks.append(f"{d['name']}: {', '.join(parts)}")
        if oks:
            ctx.items.append(_item("ssd-ok", "armazenamento", "ok", "Saúde dos discos", "; ".join(oks) + ".", None))

    def _chk_signatures(self, ctx):
        procs = ctx.call("processes") or []
        summ = ctx.call("process_origin_summary") or {}
        if not procs and not summ:
            return
        pending = int(_num(summ.get("pending")) or 0)
        if pending:
            end = time.time() + self.sig_wait
            while pending and time.time() < end:
                time.sleep(0.4)
                summ = ctx.refresh("process_origin_summary") or summ
                pending = int(_num(summ.get("pending")) or 0)
            ann = getattr(self.api, "_annotate", None)
            if callable(ann) and procs:
                try:
                    ann(procs)  # reaproveita a lista: só relê as origens do cache (~1 ms)
                except Exception:
                    pass
        invalid, unsigned = {}, {}
        for p in procs:
            o = p.get("origin")
            if o not in ("invalid", "unsigned"):
                continue
            name = str(p.get("name") or "?")
            key = (p.get("path") or name).lower()
            (invalid if o == "invalid" else unsigned).setdefault(key, (name, p.get("dir") or ""))
        if not procs:  # só o resumo disponível
            for o, bucket in (("invalid", invalid), ("unsigned", unsigned)):
                for i in range(int(_num(summ.get(o)) or 0)):
                    bucket[f"{o}{i}"] = ("", "")
        act = _act("Ver processos", "processes")
        pend_txt = f" ({pending} ainda em verificação)" if pending else ""
        if invalid:
            n = len(invalid)
            names = [f"{nm} ({dr})" if dr else nm for nm, dr in invalid.values() if nm]
            ctx.items.append(_item(
                "sig-invalid", "seguranca", "warning",
                f"{n} {plural(n, 'programa com assinatura inválida', 'programas com assinatura inválida')}",
                ("Assinatura digital inválida, adulterada ou não confiável" + (f": {join_names(names, 4)}." if names else ".")
                 + " Pode ser um arquivo corrompido, modificado ou malware: confira a origem e faça uma varredura "
                   "com o antivírus."), act))
        if unsigned:
            n = len(unsigned)
            names = [nm for nm, _dr in unsigned.values() if nm]
            ctx.items.append(_item(
                "sig-unsigned", "seguranca", "info",
                f"{n} {plural(n, 'programa sem assinatura digital', 'programas sem assinatura digital')} em execução",
                ("Sem assinatura" + (f": {join_names(names, 5)}." if names else ".")
                 + " É comum em ferramentas pequenas, mods e jogos independentes, mas confira se reconhece todos."
                 + pend_txt), act))
        if not invalid and not unsigned:
            verified = sum(int(_num(summ.get(k)) or 0) for k in ("windows", "microsoft", "signed"))
            ctx.items.append(_item("sig-ok", "seguranca", "ok", "Processos com assinatura válida",
                                   (f"{verified} processos verificados" if verified else "Processos verificados")
                                   + "; nenhum sem assinatura ou com assinatura inválida" + pend_txt + ".", None))

    def _chk_power(self, ctx):
        probe = self.probes.get("power")
        p = probe() if probe else None
        if not p:
            return
        ov = ctx.call("overview") or {}
        laptop = bool(ov.get("battery"))
        kind, name = p.get("kind"), p.get("name") or "Personalizado"
        if callable(getattr(self.api, "adv_catalog", None)):
            # a aba Avançado mostra o plano atual e troca com backup/reversão
            act = _act("Ver ajustes de energia", "advanced")
        else:
            act = _act("Abrir Opções de Energia", "optimize", call="run_tool", args=["powercfg"],
                       confirm="Abre as Opções de Energia do Windows para você escolher o plano. Nada é alterado "
                               "automaticamente.")
        if kind in ("high", "ultimate"):
            ctx.items.append(_item("power", "desempenho", "ok", f"Plano de energia: {name}",
                                   "A CPU fica pronta para responder rápido, sem economia agressiva.", None))
        elif laptop:
            ctx.items.append(_item("power", "desempenho", "ok", f"Plano de energia: {name}",
                                   "Adequado para notebook: equilibra desempenho e bateria.", None))
        elif kind in ("balanced", "saver"):
            ctx.items.append(_item(
                "power", "desempenho", "info", f"Plano de energia “{name}”",
                ("Em desktops, o plano Alto desempenho (ou Desempenho Máximo) mantém a CPU em clocks altos e "
                 "reduz a latência, ao custo de um pouco mais de consumo. Opcional.")
                if kind == "balanced" else
                ("O plano Economia de energia limita o processador. Em um desktop, Equilibrado ou Alto "
                 "desempenho respondem mais rápido."), act))
        else:
            ctx.items.append(_item("power", "desempenho", "ok", f"Plano de energia: {name}",
                                   "Plano personalizado em uso.", None))

    # Tempo máximo esperando adv_catalog() (lê muitos estados do sistema). Se passar, pula a verificação.
    ADV_WAIT = 12.0

    def _chk_advanced(self, ctx):
        """Ajustes da aba Avançado: lista os recomendados que estão desligados (só leitura, 1 chamada)."""
        if not callable(getattr(self.api, "adv_catalog", None)):
            return
        box = {}

        def _get():
            try:
                box["cat"] = ctx.call("adv_catalog")
            except Exception:
                box["cat"] = None
        th = threading.Thread(target=_get, daemon=True, name="SysPulseAdvisorAdv")
        th.start()
        th.join(self.ADV_WAIT)
        cat = box.get("cat")
        if not isinstance(cat, dict):
            return
        admin = cat.get("admin")
        # dois grupos de sugestão: privacidade (categoria Sistema) e o resto (Desempenho)
        buckets = {"perf": {"total": 0, "off": []}, "priv": {"total": 0, "off": []}}
        for g in cat.get("groups") or []:
            if not isinstance(g, dict):
                continue
            gname = str(g.get("name") or g.get("id") or "Outros")
            b = buckets["priv" if g.get("id") == "privacidade" else "perf"]
            for it in g.get("items") or []:
                if not isinstance(it, dict) or not it.get("recommended") or it.get("available") is False:
                    continue
                st = it.get("state")
                if st not in ("on", "off", "partial"):
                    continue  # estado desconhecido: não opina
                b["total"] += 1
                if st != "on":
                    b["off"].append((gname, str(it.get("name") or it.get("id") or "?"), st == "partial",
                                     bool(it.get("admin")), bool(it.get("reboot"))))
        act = _act("Ver ajustes avançados", "advanced")
        spec = {
            "perf": ("adv-tweaks", "desempenho", "ajuste avançado recomendado", "ajustes avançados recomendados",
                     "Ajustes avançados recomendados aplicados"),
            "priv": ("adv-privacy", "sistema", "ajuste de privacidade recomendado",
                     "ajustes de privacidade recomendados", "Ajustes de privacidade recomendados aplicados"),
        }
        for key in ("perf", "priv"):
            b = buckets[key]
            iid, catg, one, many, ok_title = spec[key]
            if not b["total"]:
                continue
            off = b["off"]
            if not off:
                ctx.items.append(_item(iid, catg, "ok", ok_title,
                                       f"Os {b['total']} {many} para este PC já estão aplicados."
                                       if b["total"] > 1 else f"O {one} para este PC já está aplicado.", None))
                continue
            n = len(off)
            # até 6 nomes, agrupados por grupo da aba Avançado
            groups, shown = [], 0
            for gname, name, partial, _adm, _rb in off:
                if shown >= 6:
                    break
                label = name + (" (parcial)" if partial else "")
                if groups and groups[-1][0] == gname:
                    groups[-1][1].append(label)
                else:
                    groups.append((gname, [label]))
                shown += 1
            txt = "; ".join(f"{gn}: {join_names(ns, 6)}" for gn, ns in groups)
            if n > shown:
                txt += f"; e mais {n - shown}"
            detail = (f"{n} de {b['total']} {many} para este PC {plural(n, 'está desligado', 'estão desligados')}: "
                      f"{txt}.")
            if admin is False and any(adm for *_x, adm, _rb in off):
                detail += " Alguns exigem executar o SysPulse como administrador."
            if any(rb for *_x, rb in off):
                detail += " Alguns só valem depois de reiniciar."
            detail += (" Cada ajuste mostra o estado atual e o nível de risco, guarda o valor original e pode ser "
                       "revertido; nada é aplicado automaticamente.")
            ctx.items.append(_item(iid, catg, "info",
                                   f"{n} {plural(n, one + ' desligado', many + ' desligados')}", detail, act))

    def _chk_defender(self, ctx):
        ev = getattr(ctx, "defender", None)
        if ev is None:
            return
        ev["done"].wait(10.5)
        d = ev["val"]
        svcs = ctx.call("services") or []
        wd = next((s for s in svcs if str(s.get("name", "")).lower() == "windefend"), None)
        if d is None and wd is None:
            return
        d = d or {}
        mp = d.get("mp") if isinstance(d.get("mp"), dict) else None
        av = d.get("av") or []
        third = [a for a in av if av_state_on(a.get("state")) and "defender" not in str(a.get("name", "")).lower()]
        act = _act("Ver serviços", "services")
        if third:
            ctx.items.append(_item("av", "seguranca", "ok", "Antivírus ativo",
                                   f"Proteção fornecida por {join_names([a.get('name') for a in third], 3)}.", None))
            return
        if mp is not None:
            if mp.get("rt") and mp.get("av"):
                age = _num(mp.get("age"))
                if age is not None and age >= 7:
                    ctx.items.append(_item("av", "seguranca", "warning", "Definições do antivírus desatualizadas",
                                           f"O Microsoft Defender está ativo, mas as definições têm {int(age)} dias. "
                                           "Execute o Windows Update para atualizá-las.", _act("Ver sistema", "system")))
                else:
                    ctx.items.append(_item("av", "seguranca", "ok", "Proteção em tempo real ativa",
                                           "Microsoft Defender ativo"
                                           + (f", definições de {int(age)} {plural(int(age), 'dia', 'dias')} atrás"
                                              if age else ", definições atualizadas") + ".", None))
            else:
                ctx.items.append(_item("av", "seguranca", "warning", "Proteção em tempo real desativada",
                                       "A proteção em tempo real do Microsoft Defender está desligada e nenhum outro "
                                       "antivírus ativo foi encontrado. Reative-a em Segurança do Windows.", act))
            return
        if wd is not None and wd.get("status") != "running":
            st = {"stopped": "parado", "paused": "pausado"}.get(wd.get("status"), str(wd.get("status")))
            start = {"disabled": "desativado", "manual": "manual", "automatic": "automático"}.get(
                wd.get("start"), str(wd.get("start")))
            ctx.items.append(_item("av", "seguranca", "warning", "Microsoft Defender desativado",
                                   f"O serviço do Microsoft Defender (WinDefend) está {st} "
                                   f"(inicialização: {start}) e nenhum outro antivírus ativo foi encontrado. "
                                   "Se foi intencional, use um antivírus alternativo ou ao menos verifique os "
                                   "arquivos baixados.", act))

    def _chk_uptime(self, ctx):
        ov = ctx.call("overview") or {}
        up = _num(ov.get("uptime"))
        if up is None:
            return
        days = up / 86400.0
        act = _act("Abrir Otimizar", "optimize")
        tip = (" Reiniciar libera memória presa, conclui atualizações e reinicia drivers. Obs.: “Desligar” com "
               "a Inicialização Rápida não zera esse tempo; use “Reiniciar”.")
        if days >= 14:
            ctx.items.append(_item("uptime", "sistema", "warning", f"Sem reiniciar há {fmt_dur(up)}",
                                   f"O PC está ligado há {fmt_dur(up)} sem reiniciar." + tip, act))
        elif days >= 7:
            ctx.items.append(_item("uptime", "sistema", "info", f"Sem reiniciar há {fmt_dur(up)}",
                                   f"O PC está ligado há {fmt_dur(up)}." + tip, act))
        else:
            ctx.items.append(_item("uptime", "sistema", "ok", "Reiniciado recentemente",
                                   f"Ligado há {fmt_dur(up)}.", None))

    def _chk_reboot(self, ctx):
        probe = self.probes.get("reboot")
        reasons = probe() if probe else None
        if reasons is None:
            return
        if reasons:
            ctx.items.append(_item("reboot-pending", "sistema", "warning", "Reinicialização pendente",
                                   f"O Windows aguarda um reinício para concluir: {join_names(reasons)}. "
                                   "Até lá, algumas correções podem não ter efeito.", _act("Abrir Otimizar", "optimize")))
        else:
            ctx.items.append(_item("reboot-pending", "sistema", "ok", "Nenhuma reinicialização pendente",
                                   "Não há atualizações esperando reinício.", None))

    def _chk_windows(self, ctx):
        probe = self.probes.get("windows")
        w = probe() if probe else None
        if not w:
            si = ctx.call("system_info") or {}
            m = re.search(r"build\s+(\d+)", str(si.get("os", "")))
            if not m:
                return
            w = {"product": re.sub(r"\s*\(build.*", "", si.get("os", "")), "display": "", "build": int(m.group(1)),
                 "ubr": None, "edition": ""}
        build = int(w.get("build") or 0)
        if not build:
            return
        prod = str(w.get("product") or "Windows")
        disp = str(w.get("display") or "")
        ver = f"{prod}{(' ' + disp) if disp and disp not in prod else ''} (build {build}{('.' + str(w['ubr'])) if w.get('ubr') is not None else ''})"
        ed = (str(w.get("edition") or "") + " " + prod).lower()
        now = datetime.now()
        act = _act("Ver sistema", "system")
        if "ltsc" in ed or "ltsb" in ed or "server" in ed:
            ctx.items.append(_item("winver", "sistema", "ok", "Versão do Windows", f"{ver}.", None))
            return
        if build < 22000:
            if now >= WIN10_EOS:
                esu = (" e o programa de atualizações estendidas (ESU) para uso doméstico acabou em 13/10/2026"
                       if now >= WIN10_ESU_END else "; até 13/10/2026 só recebe correções com o ESU")
                ctx.items.append(_item("winver", "seguranca", "warning", "Windows 10 sem suporte",
                                       f"{ver}. O suporte do Windows 10 terminou em 14/10/2025{esu}. Sem correções "
                                       "de segurança, o PC fica mais exposto; considere migrar para o Windows 11 "
                                       "se o hardware for compatível.", act))
            else:
                ctx.items.append(_item("winver", "sistema", "ok", "Versão do Windows", f"{ver}.", None))
            return
        eos = WIN11_EOS.get(build)
        if eos:
            name, dt = eos
            if "enterprise" in ed or "education" in ed:
                dt = dt.replace(year=dt.year + 1)
            if now >= dt:
                ctx.items.append(_item("winver", "seguranca", "warning", f"Windows 11 {name} sem suporte",
                                       f"{ver}. Esta versão deixou de receber atualizações de segurança em "
                                       f"{dt.strftime('%d/%m/%Y')}. Instale a versão mais recente pelo Windows Update.",
                                       act))
                return
        ctx.items.append(_item("winver", "sistema", "ok", "Windows com suporte", f"{ver}.", None))

    def _chk_admin(self, ctx):
        ov = ctx.call("overview") or {}
        if ov.get("is_admin") is not False:
            return
        ctx.items.append(_item(
            "admin", "sistema", "info", "Análise parcial (sem administrador)",
            "Sem privilégios de administrador, não é possível ler os ajustes de boot, a temperatura e o desgaste dos "
            "discos, nem a temperatura da CPU. Reabra o SysPulse como administrador para a análise completa.",
            _act("Reiniciar como administrador", "system", call="relaunch_as_admin", args=[],
                 confirm="O SysPulse será fechado e reaberto com privilégios de administrador.")))

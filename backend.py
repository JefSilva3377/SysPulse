# -*- coding: utf-8 -*-
"""
SysPulse - backend de coleta e gerenciamento do sistema (Windows).
Exposto ao front-end via pywebview (window.pywebview.api.*).
"""
import os
import sys
import time
import ctypes
import ctypes.wintypes as wt
import platform
import subprocess
import threading
import socket
import glob
import shutil
import stat
import json
import re
import tempfile
import urllib.parse
import winreg
from collections import namedtuple
from datetime import datetime

import psutil

import tweaks
import settings_store

try:
    import procmeta  # caminho, ícone, descrição e assinatura digital dos executáveis
except Exception:  # pragma: no cover
    procmeta = None

try:
    from advanced import AdvancedTweaks  # aba "Avançado": ajustes com reversão ao padrão do Windows
except Exception:  # pragma: no cover
    AdvancedTweaks = None

try:
    from advisor import Advisor  # análise completa em segundo plano (aba "Análise")
except Exception:  # pragma: no cover
    Advisor = None

try:
    from bench import BenchRunner  # benchmarks + teste de estresse
except Exception:  # pragma: no cover
    BenchRunner = None

try:
    from sensors import SensorHub  # temperaturas, ventoinhas, consumo (nvidia-smi, discos, LHM, ACPI)
except Exception:  # pragma: no cover
    SensorHub = None

try:
    from gpu_fallback import GpuCounters  # GPU via contadores PDH (AMD/Intel/NVIDIA sem nvidia-smi)
except Exception:  # pragma: no cover
    GpuCounters = None

try:
    from gpu_fallback import get_nvml  # GPUs NVIDIA via nvml.dll (sem abrir nvidia-smi)
except Exception:  # pragma: no cover
    get_nvml = None

try:
    from fastproc import processes_fast_or_none  # snapshot nativo (~5 ms)
except Exception:  # pragma: no cover
    def processes_fast_or_none():
        return None

try:
    from fastproc import process_names  # {pid: nome} numa consulta NT (~3 ms)
except Exception:  # pragma: no cover
    def process_names():
        return {}

try:
    from fastproc import open_files as _open_files  # arquivos abertos sem segurar o GIL
except Exception:  # pragma: no cover
    def _open_files(pid, limit=60):
        return []

try:
    import win32api, win32con, win32security, win32serviceutil
    HAVE_WIN32 = True
except Exception:  # pragma: no cover
    HAVE_WIN32 = False

CREATE_NO_WINDOW = 0x08000000
NCPU = psutil.cpu_count(logical=True) or 1

# ----------------------------------------------------------------------------
# utilidades
# ----------------------------------------------------------------------------

def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _run(cmd, timeout=8):
    """Executa comando sem abrir janela e devolve (stdout, returncode)."""
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                             creationflags=CREATE_NO_WINDOW, shell=isinstance(cmd, str),
                             encoding="utf-8", errors="replace")
        return (out.stdout or "") + (out.stderr or ""), out.returncode
    except Exception:
        return "", -1


def struct_calcsize_p() -> int:
    return ctypes.sizeof(ctypes.c_void_p)


def _machine_arch() -> str:
    """Arquitetura (AMD64, ARM64, x86) sem platform.machine(), que no Python 3.11 executa
    o comando `ver` num console visível."""
    return (os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") or "").upper() or "AMD64"


def _expand(p: str) -> str:
    return os.path.expandvars(os.path.expanduser(p))


def _is_reparse(entry) -> bool:
    """True para symlinks E junções (reparse points). os.walk/is_symlink não detectam junções."""
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True  # na dúvida, não entra


def _lstat_reparse(path: str) -> bool:
    """Como _is_reparse, mas pelo caminho (lstat, sem seguir links). Usado imediatamente antes de
    descer numa pasta ou apagar algo, para pegar uma pasta trocada por junção no meio da limpeza."""
    try:
        st = os.lstat(path)
    except OSError:
        return True  # sumiu ou inacessível: não mexe
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p)).rstrip("\\/")


def _inside(root_real: str, path: str) -> bool:
    """True se a pasta-mãe REAL (realpath, links resolvidos) de `path` ainda está dentro de root_real."""
    try:
        parent = _norm(os.path.realpath(os.path.dirname(path)))
    except (OSError, ValueError):
        return False
    r = _norm(root_real)
    return parent == r or parent.startswith(r + os.sep)


# Logs de transação ESE (bancos do Windows Update e do WebCache): apagá-los corrompe o banco.
_EXCLUDED_RE = re.compile(r"\\softwaredistribution\\datastore\\logs\\|\\webcache\\(?:[^\\]*\.log|v01[^\\]*)$",
                          re.IGNORECASE)


def _is_excluded(path: str) -> bool:
    return bool(_EXCLUDED_RE.search(os.path.normpath(path)))


def _env_dirs(*names):
    out = []
    for n in names:
        v = os.environ.get(n)
        if v:
            out.append(_norm(v))
    return out


def _safe_root(p, require_temp=False) -> bool:
    """Valida uma raiz de limpeza antes de apagar qualquer coisa dentro dela.
    Recusa: variável não expandida, caminho relativo, raiz de unidade, a própria pasta do usuário,
    a própria pasta do Windows, Arquivos de Programas (e o que está dentro), caminhos com menos de
    3 partes (C:\\Windows) e raízes que são, elas mesmas, junções/symlinks.
    require_temp=True (alvo user_temp) exige que a pasta se chame Temp ou Tmp."""
    try:
        p = str(p or "")
    except Exception:
        return False
    if not p or "%" in p or not os.path.isabs(p):
        return False
    drive, rest = os.path.splitdrive(os.path.normpath(p))
    if not drive or not rest or rest in ("\\", "/"):
        return False  # raiz da unidade ou caminho sem unidade
    n = _norm(p)
    parts = [x for x in n.split(os.sep) if x]
    if len(parts) < 3:
        return False
    if n in _env_dirs("USERPROFILE", "SystemRoot", "windir", "SystemDrive"):
        return False
    for pf in _env_dirs("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        if n == pf or n.startswith(pf + os.sep):
            return False
    if require_temp and os.path.basename(n) not in ("temp", "tmp"):
        return False
    if os.path.lexists(p) and _lstat_reparse(p):
        return False
    return True


_FILE_ATTR_SPARSE = 0x200
_FILE_ATTR_COMPRESSED = 0x800
_BIG_FILE = 64 * 1024 * 1024


def _disk_size(path: str, st) -> int:
    """Bytes realmente ocupados no disco. Em arquivos esparsos ou compactados o tamanho lógico
    (st_size) é maior que o ocupado: a Otimização de Entrega reserva o tamanho total de cada
    download. A consulta extra só é feita nesses arquivos e nos grandes, para não pesar na análise."""
    size = int(st.st_size)
    attrs = getattr(st, "st_file_attributes", 0)
    if not attrs & (_FILE_ATTR_SPARSE | _FILE_ATTR_COMPRESSED) and size < _BIG_FILE:
        return size
    try:
        fn = ctypes.WinDLL("kernel32", use_last_error=True).GetCompressedFileSizeW
        fn.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.DWORD)]
        fn.restype = wt.DWORD
        high = wt.DWORD(0)
        ctypes.set_last_error(0)
        low = fn(path, ctypes.byref(high))
        if low == 0xFFFFFFFF and ctypes.get_last_error():
            return size
        return min(size, (high.value << 32) | low)
    except Exception:
        return size


def clear_delivery_optimization() -> bool:
    """Esvazia o cache da Otimização de Entrega pelo comando do próprio Windows, que coordena com
    o serviço DoSvc (apagar os arquivos por fora falha nos que ele mantém abertos)."""
    _out, rc = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                     "$ErrorActionPreference='Stop'; try { Delete-DeliveryOptimizationCache -Force; exit 0 } "
                     "catch { exit 1 }"], timeout=120)
    return rc == 0


def _dir_size(path: str):
    """Soma o espaço ocupado e conta arquivos recursivamente (rápido, com scandir)."""
    total = 0
    files = 0
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for e in it:
                    try:
                        if _is_reparse(e):
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += _disk_size(e.path, e.stat(follow_symlinks=False))
                            files += 1
                    except (PermissionError, FileNotFoundError, OSError):
                        continue
        except (PermissionError, FileNotFoundError, NotADirectoryError, OSError):
            continue
    return total, files


def _delete_contents(path: str, keep_root=True):
    """Apaga conteúdo de uma pasta. Pula arquivos em uso. Retorna (bytes, arquivos, erros)."""
    freed = 0
    deleted = 0
    errors = 0
    if not os.path.isdir(path):
        return freed, deleted, errors
    if _lstat_reparse(path):
        return freed, deleted, errors + 1  # a própria raiz é junção/symlink: não entra
    try:
        root_real = os.path.realpath(path)
    except (OSError, ValueError):
        return freed, deleted, errors + 1
    # Percorre com scandir para NÃO entrar em junções/symlinks (os.walk entra em junções no Windows,
    # o que apagaria o conteúdo do destino real do link).
    subdirs = []
    stack = [path]
    while stack:
        cur = stack.pop()
        # reconfere logo antes de descer: a pasta pode ter virado junção depois de listada
        if cur != path and (_lstat_reparse(cur) or not _inside(root_real, cur)):
            continue
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except (PermissionError, FileNotFoundError, NotADirectoryError, OSError):
            errors += 1
            continue
        for e in entries:
            if _is_reparse(e):
                continue  # junção/symlink: pula sem seguir
            try:
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                    subdirs.append(e.path)
                    continue
                if _is_excluded(e.path):
                    continue
                sz = _disk_size(e.path, e.stat(follow_symlinks=False))
                # reconfere imediatamente antes de apagar (lstat + pasta-mãe real ainda dentro da raiz)
                if _lstat_reparse(e.path) or not _inside(root_real, e.path):
                    continue
                try:
                    os.chmod(e.path, 0o666)
                except Exception:
                    pass
                os.remove(e.path)
                freed += sz
                deleted += 1
            except Exception:
                errors += 1
    for dp in sorted(subdirs, key=len, reverse=True):  # mais profundos primeiro
        try:
            if _lstat_reparse(dp) or not _inside(root_real, dp):
                continue
            os.rmdir(dp)
        except Exception:
            pass
    if not keep_root:
        try:
            os.rmdir(path)
        except Exception:
            pass
    return freed, deleted, errors


def _glob_files(patterns):
    """Expande padrões glob em arquivos regulares, sem seguir reparse points (junções/symlinks).

    Suporta `prefixo\\**\\nome*.ext` (recursivo) e `prefixo\\nome*.ext` (um nível).
    Implementado com scandir + fnmatch porque glob.glob(recursive=True) desce em junções.
    """
    import fnmatch
    out = []
    for pat in patterns:
        try:
            pat = os.path.normpath(pat)
            if "**" in pat:
                base, leaf = pat.split("**", 1)
                base = base.rstrip("\\/") or "."
                leaf = leaf.lstrip("\\/")
                recursive = True
            else:
                base, leaf = os.path.split(pat)
                recursive = False
            if not leaf or not os.path.isdir(base):
                continue
            stack = [base]
            while stack:
                cur = stack.pop()
                if cur != base and _lstat_reparse(cur):
                    continue
                try:
                    with os.scandir(cur) as it:
                        entries = list(it)
                except OSError:
                    continue
                for e in entries:
                    if _is_reparse(e):
                        continue
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if recursive:
                                stack.append(e.path)
                        elif e.is_file(follow_symlinks=False) and fnmatch.fnmatch(e.name.lower(), leaf.lower()) \
                                and not _is_excluded(e.path):
                            out.append(e.path)
                    except OSError:
                        continue
        except Exception:
            continue
    return out


def _delete_file(fp: str, root: str = None):
    """Apaga um arquivo regular. Nunca apaga reparse points nem arquivos excluídos (logs ESE).
    Com `root`, só apaga se a pasta-mãe real do arquivo ainda estiver dentro de root."""
    try:
        if _is_excluded(fp) or _lstat_reparse(fp):
            return 0, 0, 1
        if root is not None and not _inside(os.path.realpath(root), fp):
            return 0, 0, 1
        sz = _disk_size(fp, os.stat(fp))
        os.remove(fp)
        return sz, 1, 0
    except Exception:
        return 0, 0, 1


def _glob_base(pat: str) -> str:
    """Parte fixa (sem curingas) de um padrão de _glob_files."""
    pat = os.path.normpath(pat)
    if "**" in pat:
        return pat.split("**", 1)[0].rstrip("\\/")
    return os.path.dirname(pat)


# ----------------------------------------------------------------------------
# Cópias de segurança em JSON (gravação atômica)
# ----------------------------------------------------------------------------
def _atomic_write_json(path: str, data) -> None:
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        raise


def _appdata_dir() -> str:
    return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "SysPulse")


def _startup_backup_path() -> str:
    return os.path.join(_appdata_dir(), "startup_backup.json")


def _startup_backup_add(entry: dict) -> bool:
    """Acrescenta a entrada removida (hive, key, name, data, type) a startup_backup.json."""
    try:
        path = _startup_backup_path()
        items = []
        try:
            with open(path, encoding="utf-8") as f:
                items = json.load(f)
            if not isinstance(items, list):
                items = []
        except (OSError, ValueError):
            items = []
        e = dict(entry)
        data = e.get("data")
        if isinstance(data, (bytes, bytearray)):
            e["data"] = data.hex()
            e["data_encoding"] = "hex"
        elif not isinstance(data, (str, int, list, type(None))):
            e["data"] = str(data)
        e["removed_at"] = datetime.now().isoformat(timespec="seconds")
        items.append(e)
        _atomic_write_json(path, items)
        return True
    except Exception:
        return False


# ----------------------------------------------------------------------------
# Lixeira (shell32)
# ----------------------------------------------------------------------------
class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]


def recycle_bin_info():
    try:
        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
        r = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
        if r == 0:
            return int(info.i64Size), int(info.i64NumItems)
    except Exception:
        pass
    return 0, 0


def empty_recycle_bin():
    try:
        SHERB_NOCONFIRMATION, SHERB_NOPROGRESSUI, SHERB_NOSOUND = 1, 2, 4
        r = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND)
        return r in (0, -2147418113)  # S_OK ou "já vazia"
    except Exception:
        return False


# ----------------------------------------------------------------------------
# Memória: EmptyWorkingSet + purge standby list
# ----------------------------------------------------------------------------
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_SET_QUOTA = 0x0100


def _enable_privilege(name):
    if not HAVE_WIN32:
        return False
    try:
        flags = win32con.TOKEN_ADJUST_PRIVILEGES | win32con.TOKEN_QUERY
        htoken = win32security.OpenProcessToken(win32api.GetCurrentProcess(), flags)
        luid = win32security.LookupPrivilegeValue(None, name)
        win32security.AdjustTokenPrivileges(htoken, 0, [(luid, win32con.SE_PRIVILEGE_ENABLED)])
        return win32api.GetLastError() == 0
    except Exception:
        return False


# Nunca esvaziar: composição da tela, áudio e subsistema Win32 (causam engasgos/estalos ao
# recarregar as páginas), além do próprio SysPulse e seus filhos (webview, workers).
_TRIM_SKIP_NAMES = {"dwm.exe", "audiodg.exe", "csrss.exe"}


def _own_family():
    """PIDs do próprio app: este processo e todos os descendentes (WebView2, workers do benchmark)."""
    me = os.getpid()
    fam = {me}
    try:
        fam.update(c.pid for c in psutil.Process(me).children(recursive=True))
    except Exception:
        pass
    return fam


def trim_working_sets():
    """Esvazia o working set dos processos acessíveis (exceto os de _TRIM_SKIP_NAMES e o próprio app)."""
    _enable_privilege("SeDebugPrivilege")
    k32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    ok = 0
    fail = 0
    skip = _own_family()
    try:
        names = process_names() or {}
    except Exception:
        names = {}
    for p in psutil.process_iter(["pid", "name"]):
        pid = p.info["pid"]
        if pid in (0, 4) or pid in skip:
            continue
        if (names.get(pid) or p.info.get("name") or "").lower() in _TRIM_SKIP_NAMES:
            continue
        h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA, False, pid)
        if not h:
            fail += 1
            continue
        try:
            if psapi.EmptyWorkingSet(h):
                ok += 1
            else:
                fail += 1
        finally:
            k32.CloseHandle(h)
    return ok, fail


def purge_standby_list():
    """Limpa a memória em espera (standby list, cache de arquivos). Requer administrador."""
    if not _enable_privilege("SeProfileSingleProcessPrivilege"):
        return False, "Privilégio indisponível (execute como administrador)."
    try:
        SystemMemoryListInformation = 80
        MemoryPurgeStandbyList = 4
        cmd = ctypes.c_int(MemoryPurgeStandbyList)
        status = ctypes.windll.ntdll.NtSetSystemInformation(SystemMemoryListInformation, ctypes.byref(cmd), ctypes.sizeof(cmd))
        if status == 0:
            return True, "Memória em espera (standby) limpa."
        return False, f"NtSetSystemInformation retornou 0x{status & 0xFFFFFFFF:08X}"
    except Exception as e:
        return False, str(e)


# ----------------------------------------------------------------------------
# Proteção de processos (finalizar/suspender/prioridade)
# ----------------------------------------------------------------------------
PROTECTED_PROCESS_NAMES = {
    "system", "registry", "memory compression", "secure system", "smss.exe", "csrss.exe", "wininit.exe",
    "winlogon.exe", "services.exe", "lsass.exe", "lsaiso.exe", "dwm.exe", "fontdrvhost.exe",
}
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_ProcessBreakOnTermination = 29

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # instância própria: não altera windll.kernel32
_k32.OpenProcess.restype = wt.HANDLE
_k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_k32.CloseHandle.argtypes = [wt.HANDLE]
_k32.ProcessIdToSessionId.argtypes = [wt.DWORD, ctypes.POINTER(wt.DWORD)]
_ntdll = ctypes.WinDLL("ntdll")
_ntdll.NtQueryInformationProcess.restype = ctypes.c_long
_ntdll.NtQueryInformationProcess.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.ULONG,
                                             ctypes.POINTER(wt.ULONG)]


def is_critical_process(pid) -> bool:
    """True se o processo está marcado como crítico (ProcessBreakOnTermination): finalizá-lo gera
    tela azul. Se não der para consultar, devolve False (a lista de nomes cobre os conhecidos)."""
    try:
        pid = int(pid)
    except Exception:
        return False
    for access in (PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_QUERY_INFORMATION):
        h = _k32.OpenProcess(access, False, pid)
        if not h:
            continue
        try:
            val = wt.ULONG(0)
            st = _ntdll.NtQueryInformationProcess(h, _ProcessBreakOnTermination, ctypes.byref(val),
                                                  ctypes.sizeof(val), None)
            if st == 0:
                return val.value != 0
        except Exception:
            return False
        finally:
            _k32.CloseHandle(h)
    return False


def session_id(pid):
    """Sessão do Windows do processo (ProcessIdToSessionId) ou None."""
    try:
        sid = wt.DWORD(0)
        if _k32.ProcessIdToSessionId(int(pid), ctypes.byref(sid)):
            return int(sid.value)
    except Exception:
        pass
    return None


# ----------------------------------------------------------------------------
# Contadores globais (processos/threads/handles) via GetPerformanceInfo - ~2 ms
# ----------------------------------------------------------------------------
class PERFORMANCE_INFORMATION(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("CommitTotal", ctypes.c_size_t), ("CommitLimit", ctypes.c_size_t),
                ("CommitPeak", ctypes.c_size_t), ("PhysicalTotal", ctypes.c_size_t), ("PhysicalAvailable", ctypes.c_size_t),
                ("SystemCache", ctypes.c_size_t), ("KernelTotal", ctypes.c_size_t), ("KernelPaged", ctypes.c_size_t),
                ("KernelNonpaged", ctypes.c_size_t), ("PageSize", ctypes.c_size_t), ("HandleCount", wt.DWORD),
                ("ProcessCount", wt.DWORD), ("ThreadCount", wt.DWORD)]


def system_counts():
    """Retorna {procs, threads, handles} sem iterar processos. None se a API falhar."""
    try:
        pi = PERFORMANCE_INFORMATION()
        pi.cb = ctypes.sizeof(PERFORMANCE_INFORMATION)
        if ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb):
            return {"procs": int(pi.ProcessCount), "threads": int(pi.ThreadCount), "handles": int(pi.HandleCount)}
    except Exception:
        pass
    return None


# ----------------------------------------------------------------------------
# Swap (arquivo de paginação) sem o PDH do psutil
# ----------------------------------------------------------------------------
_SystemPageFileInformation = 18
_sswap = namedtuple("sswap", "total used free percent sin sout")
_pagefile_buf = None
_pagefile_lock = threading.Lock()


def _pagefile_usage():
    """(páginas em uso, páginas totais) somando todos os arquivos de paginação, via
    NtQuerySystemInformation (ctypes: solta o GIL; ~0,05 ms). None se falhar."""
    global _pagefile_buf
    try:
        with _pagefile_lock:
            if _pagefile_buf is None:
                _pagefile_buf = ctypes.create_string_buffer(16384)
            buf = _pagefile_buf
            ret = wt.ULONG(0)
            st = ctypes.windll.ntdll.NtQuerySystemInformation(_SystemPageFileInformation, buf, len(buf),
                                                              ctypes.byref(ret))
            if st != 0:
                return None
            raw = buf.raw[:ret.value]
        used = total = 0
        off = 0
        while off + 16 <= len(raw):
            nxt, size, inuse = int.from_bytes(raw[off:off + 4], "little"), \
                int.from_bytes(raw[off + 4:off + 8], "little"), int.from_bytes(raw[off + 8:off + 12], "little")
            total += size
            used += inuse
            if not nxt:
                break
            off += nxt
        return used, total
    except Exception:
        return None


def swap_memory():
    """Mesma semântica de psutil.swap_memory() no Windows (total = limite de commit − RAM;
    % = uso dos arquivos de paginação), mas SEM o PDH: a 1ª chamada de psutil.swap_memory()
    abre uma consulta PDH segurando o GIL por ~600 ms, o que congelava a janela ao abrir."""
    try:
        vm = psutil.virtual_memory()
        pi = PERFORMANCE_INFORMATION()
        pi.cb = ctypes.sizeof(PERFORMANCE_INFORMATION)
        if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb):
            raise OSError("GetPerformanceInfo")
        total = max(0, int(pi.CommitLimit) * int(pi.PageSize) - int(vm.total))
        pf = _pagefile_usage()
        if pf is None:
            raise OSError("pagefile")
        inuse, size = pf
        pct = (100.0 * inuse / size) if (size and total) else 0.0
        used = int(0.01 * pct * total)
        return _sswap(total, used, total - used, round(pct, 1), 0, 0)
    except Exception:
        return psutil.swap_memory()


# ----------------------------------------------------------------------------
# GPU (NVIDIA via NVML / nvidia-smi)
# ----------------------------------------------------------------------------
_GPU_KEYS = ("name", "util", "mem_used", "mem_total", "temp", "power", "power_limit", "fan", "clock_sm", "clock_mem")


class GpuReader:
    """NVML (nvml.dll, sem processo) quando existe; senão nvidia-smi; senão contadores PDH
    do Windows (qualquer fabricante)."""

    def __init__(self):
        self.nvml = None
        if get_nvml is not None:
            try:
                self.nvml = get_nvml()
            except Exception:
                self.nvml = None
        self.has_smi = self.nvml is None and (shutil.which("nvidia-smi") is not None
                                              or os.path.exists(r"C:\Windows\System32\nvidia-smi.exe"))
        self.fail_count = 0
        self.fallback = None
        if self.nvml is None and not self.has_smi and GpuCounters is not None:
            self.fallback = GpuCounters(background=True)  # setup PDH (~0,9 s) em thread
        self.available = self.nvml is not None or self.has_smi or self.fallback is not None
        self.source = "nvml" if self.nvml else ("nvidia-smi" if self.has_smi else ("pdh" if self.fallback else None))

    def _use_fallback(self):
        if self.fallback is None and GpuCounters is not None:
            self.fallback = GpuCounters(background=True)
        self.has_smi = False
        self.source = "pdh" if self.fallback else None

    def read(self):
        if self.nvml is not None:
            gpus = self.nvml.read()
            if gpus is not None:
                return [{k: g.get(k) for k in _GPU_KEYS} for g in gpus]
            self.nvml = None  # driver removido/reiniciado: cai para nvidia-smi
            self.has_smi = shutil.which("nvidia-smi") is not None
        if self.has_smi:
            if self.fail_count > 3:
                self._use_fallback()
            else:
                gpus = self._read_smi()
                if gpus is not None:
                    return gpus
                self.fail_count += 1
                return None
        if self.fallback is not None:
            return self.fallback.read()
        return None

    def _read_smi(self):
        out, rc = _run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit,fan.speed,clocks.sm,clocks.mem",
                        "--format=csv,noheader,nounits"], timeout=4)
        if rc != 0 or not out.strip():
            return None
        gpus = []
        for line in out.strip().splitlines():
            parts = [x.strip() for x in line.split(",")]
            if len(parts) < 10:
                continue
            def num(v):
                try:
                    return float(v)
                except Exception:
                    return None
            gpus.append({
                "name": parts[0], "util": num(parts[1]), "mem_used": num(parts[2]), "mem_total": num(parts[3]),
                "temp": num(parts[4]), "power": num(parts[5]), "power_limit": num(parts[6]), "fan": num(parts[7]),
                "clock_sm": num(parts[8]), "clock_mem": num(parts[9]),
            })
        return gpus


# ----------------------------------------------------------------------------
# API principal
# ----------------------------------------------------------------------------
class Api:
    def __dir__(self):
        """O pywebview percorre dir(api) recursivamente, na thread da janela, para montar
        window.pywebview.api. Sem isto ele entra em self.window (formulário WinForms) e em
        self.sensor_hub (objetos .NET do LibreHardwareMonitor) — um grafo sem fim que trava
        a janela ao abrir ("Não respondendo"). Só os métodos públicos da classe são expostos."""
        cls = type(self)
        return sorted(n for n in dir(cls) if not n.startswith("_") and callable(getattr(cls, n, None)))

    def __init__(self):
        self.window = None
        self.gpu = GpuReader()
        self._last_disk = psutil.disk_io_counters()
        self._last_net = psutil.net_io_counters()
        self._last_t = time.time()
        self._lock = threading.Lock()
        self._cpu_name = self._read_cpu_name()
        self._gpu_cache = None
        self._gpu_t = 0
        # psutil.cpu_percent(None) guarda o estado POR THREAD, e o pywebview atende cada chamada
        # numa thread nova (sempre 0%). Calculamos a partir de deltas de cpu_times, com estado aqui.
        self._cpu_lock = threading.Lock()
        self._cpu_prev = (psutil.cpu_times(), psutil.cpu_times(percpu=True), time.time())
        self._cpu_last = (0.0, [0.0] * NCPU)
        self.sensor_hub = None
        if SensorHub is not None:
            try:
                self.sensor_hub = SensorHub()
                self.sensor_hub.start()  # ~10 ms; amostras chegam em segundo plano
            except Exception:
                self.sensor_hub = None
        self.bench = None
        if BenchRunner is not None:
            try:
                self.bench = BenchRunner()
                if self.sensor_hub:
                    hub = self.sensor_hub
                    # estresse/benchmark param sozinhos se algum sensor chegar ao nível crítico
                    self.bench.set_sensor_probe(lambda: [(a.get("name"), a.get("value"), a.get("level"))
                                                         for a in hub.sensors().get("alerts", [])])
                    if hasattr(self.bench, "set_cpu_temp_probe"):
                        # sem temperatura de CPU, o bench limita o estresse a 10 min
                        self.bench.set_cpu_temp_probe(lambda: bool(hub.sensors().get("cpu_temp_available")))
            except Exception:
                self.bench = None
        self._adv = None
        if AdvancedTweaks is not None:
            try:
                self._adv = AdvancedTweaks()
                self._adv.startup()  # reaplica o timer 0,5 ms se "Ativar ao abrir" estiver salvo
                if "pytest" not in sys.modules and not os.environ.get("SYSPULSE_NO_ADV_STARTUP"):
                    # PC novo: aplica sozinho o perfil que veio junto do SysPulse.exe
                    t = threading.Timer(6.0, self._profile_autoapply)
                    t.daemon = True
                    t.start()
                if "pytest" not in sys.modules:
                    self._adv.warm(delay=8)  # leituras lentas (PowerShell) em segundo plano, só leitura
            except Exception:
                self._adv = None
        self.advisor = None
        if Advisor is not None and "pytest" not in sys.modules:
            try:
                self.advisor = Advisor(self)
                self.advisor.start()  # thread daemon; começa 3 s depois de abrir o app
            except Exception:
                self.advisor = None

    @staticmethod
    def _busy_pct(a, b):
        ta, tb = sum(a), sum(b)
        dt = tb - ta
        if dt <= 0:
            return None
        return round(max(0.0, min(100.0, 100.0 * (1.0 - (b.idle - a.idle) / dt))), 1)

    def _cpu_sample(self):
        """(total %, [por núcleo %]) desde a amostra anterior; mantém o último valor se < 0,4 s."""
        with self._cpu_lock:
            now = time.time()
            pt, ppc, pts = self._cpu_prev
            if now - pts < 0.4:
                return self._cpu_last
            t = psutil.cpu_times()
            pc = psutil.cpu_times(percpu=True)
            total = self._busy_pct(pt, t)
            cores = [self._busy_pct(a, b) for a, b in zip(ppc, pc)]
            last_total, last_cores = self._cpu_last
            total = last_total if total is None else total
            cores = [lc if c is None else c for c, lc in zip(cores, last_cores + [0.0] * len(cores))]
            self._cpu_prev = (t, pc, now)
            self._cpu_last = (total, cores)
            return self._cpu_last

    # ---- janela -----------------------------------------------------------
    def win_minimize(self):
        if self.window:
            self.window.minimize()

    def win_toggle_max(self):
        if self.window:
            self.window.toggle_fullscreen()

    tray = None              # ícone da bandeja (app.py); com ele, o X só esconde a janela
    _quitting = False
    _tray_hint = False

    def win_close(self):
        """X da janela: com a bandeja ativa, esconde (o app e o timer 0,5 ms continuam)."""
        if not self.window:
            return
        if self.tray is not None and not self._quitting:
            self.win_hide()
            return
        self.win_quit()

    def win_hide(self):
        if not self.window:
            return
        self.window.hide()
        if self.tray is not None and not self._tray_hint:
            self._tray_hint = True
            self.tray.notify("O SysPulse continua rodando",
                             "Ele fica aqui perto do relógio. Clique no ícone para abrir; "
                             "botão direito → Sair para fechar de vez.")

    def win_show(self):
        if not self.window:
            return
        try:
            self.window.show()
            self.window.restore()
        except Exception:
            pass
        hwnd = self._own_hwnd()
        if hwnd:
            u32 = ctypes.windll.user32
            if u32.IsIconic(hwnd):
                u32.ShowWindow(hwnd, 9)  # SW_RESTORE
            u32.SetForegroundWindow(hwnd)

    def win_quit(self):
        """Fecha de verdade (menu "Sair" da bandeja)."""
        self._quitting = True
        if self.tray is not None:
            self.tray.stop()
        if self.window:
            self.window.destroy()

    @staticmethod
    def _own_hwnd():
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        me, found = os.getpid(), []
        proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def cb(h, _):
            buf = ctypes.create_unicode_buffer(64)
            pid = wintypes.DWORD()
            u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if pid.value == me and u32.GetWindowTextW(h, buf, 64) and buf.value == "SysPulse":
                cls = ctypes.create_unicode_buffer(128)
                u32.GetClassNameW(h, cls, 128)
                if cls.value.startswith("WindowsForms10.Window"):
                    found.append(h)
                    return False
            return True
        try:
            u32.EnumWindows(proto(cb), 0)
        except Exception:
            return None
        return found[0] if found else None

    # ---- informações estáticas ---------------------------------------------
    def _read_cpu_name(self):
        try:
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            v, _ = winreg.QueryValueEx(k, "ProcessorNameString")
            return v.strip()
        except Exception:
            return os.environ.get("PROCESSOR_IDENTIFIER", "")  # platform.processor() executaria "ver"

    def system_info(self):
        boot = datetime.fromtimestamp(psutil.boot_time())
        vm = psutil.virtual_memory()
        try:
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion")
            prod = winreg.QueryValueEx(k, "ProductName")[0]
            build = winreg.QueryValueEx(k, "CurrentBuild")[0]
            try:
                disp = winreg.QueryValueEx(k, "DisplayVersion")[0]
            except Exception:
                disp = ""
            os_name = f"{prod} {disp} (build {build})"
        except Exception:
            wv = sys.getwindowsversion()  # platform.release() também executaria "ver"
            os_name = f"Windows {wv.major}.{wv.minor} (build {wv.build})"
        freq = psutil.cpu_freq()
        gpus = self.gpu.read() or []
        disks = []
        for part in psutil.disk_partitions(all=False):
            try:
                u = psutil.disk_usage(part.mountpoint)
                disks.append({"device": part.device, "mount": part.mountpoint, "fs": part.fstype,
                              "total": u.total, "used": u.used, "free": u.free, "percent": u.percent})
            except Exception:
                continue
        nics = []
        addrs = psutil.net_if_addrs()
        stats = psutil.net_if_stats()
        for name, lst in addrs.items():
            st = stats.get(name)
            ipv4 = [a.address for a in lst if a.family == socket.AF_INET]
            mac = [a.address for a in lst if a.family == psutil.AF_LINK]
            nics.append({"name": name, "ipv4": ipv4, "mac": mac[0] if mac else "", "up": bool(st and st.isup),
                         "speed": st.speed if st else 0})
        return {
            "hostname": socket.gethostname(),
            "user": os.environ.get("USERNAME", ""),
            "os": os_name,
            # platform.machine() roda "ver" num console SEM CREATE_NO_WINDOW (pisca uma janela)
            "arch": _machine_arch(),
            "cpu": self._cpu_name,
            "cores_physical": psutil.cpu_count(logical=False),
            "cores_logical": NCPU,
            "cpu_freq_max": freq.max if freq else None,
            "ram_total": vm.total,
            "gpus": gpus,
            "disks": disks,
            "nics": nics,
            "boot_time": boot.strftime("%d/%m/%Y %H:%M:%S"),
            "uptime": int(time.time() - psutil.boot_time()),
            "python": platform.python_version(),
            "is_admin": is_admin(),
        }

    # ---- visão geral (chamada a cada ~1.5s) --------------------------------
    def overview(self):
        now = time.time()
        with self._lock:
            dt = max(now - self._last_t, 0.001)
            d = psutil.disk_io_counters()
            n = psutil.net_io_counters()
            disk_r = (d.read_bytes - self._last_disk.read_bytes) / dt
            disk_w = (d.write_bytes - self._last_disk.write_bytes) / dt
            net_rx = (n.bytes_recv - self._last_net.bytes_recv) / dt
            net_tx = (n.bytes_sent - self._last_net.bytes_sent) / dt
            self._last_disk, self._last_net, self._last_t = d, n, now

        cpu_total, per_core = self._cpu_sample()
        freq = psutil.cpu_freq()
        vm = psutil.virtual_memory()
        sw = swap_memory()
        try:
            cst = psutil.cpu_stats()
            ctx, intr = cst.ctx_switches, cst.interrupts
        except Exception:
            ctx = intr = 0

        if now - self._gpu_t > 1.0:
            self._gpu_cache = self.gpu.read()
            self._gpu_t = now

        counts = system_counts()
        if counts is None:  # fallback lento (~300 ms)
            procs = threads = handles = 0
            for p in psutil.process_iter(["num_threads", "num_handles"]):
                procs += 1
                threads += p.info.get("num_threads") or 0
                handles += p.info.get("num_handles") or 0
            counts = {"procs": procs, "threads": threads, "handles": handles}

        bat = None
        try:
            b = psutil.sensors_battery()
            if b:
                bat = {"percent": b.percent, "plugged": b.power_plugged, "secsleft": b.secsleft}
        except Exception:
            pass

        disks = []
        for part in psutil.disk_partitions(all=False):
            try:
                u = psutil.disk_usage(part.mountpoint)
                disks.append({"mount": part.mountpoint, "total": u.total, "used": u.used, "free": u.free, "percent": u.percent})
            except Exception:
                continue

        return {
            "t": now,
            "cpu": {"total": cpu_total, "per_core": per_core, "freq": freq.current if freq else None,
                    "ctx": ctx, "intr": intr},
            "mem": {"total": vm.total, "used": vm.used, "available": vm.available, "percent": vm.percent,
                    "swap_total": sw.total, "swap_used": sw.used, "swap_percent": sw.percent},
            "disk_io": {"read": disk_r, "write": disk_w, "read_total": d.read_bytes, "write_total": d.write_bytes},
            "net_io": {"rx": net_rx, "tx": net_tx, "rx_total": n.bytes_recv, "tx_total": n.bytes_sent},
            "gpu": self._gpu_cache,
            "disks": disks,
            "counts": counts,
            "battery": bat,
            "uptime": int(now - psutil.boot_time()),
            "is_admin": is_admin(),
        }

    # ---- processos ----------------------------------------------------------
    def processes(self):
        fast = processes_fast_or_none()  # NtQuerySystemInformation: ~5 ms; None => fallback psutil
        if fast is not None:
            for row in fast:
                if row["pid"] == 0:
                    row["cpu"] = 0.0  # não mostrar o "ocioso" como maior consumidor
            self._annotate(fast)
            return fast
        out = []
        # psutil no Windows re-enumera TODOS os processos a cada p.ppid() (O(n^2), ~1,2 s em 200 procs).
        # Obtém o mapa pid->ppid uma única vez (~5 ms).
        try:
            ppids = psutil._psplatform.ppid_map()
        except Exception:
            ppids = {}

        def safe(fn, default=None):
            try:
                return fn()
            except Exception:
                return default

        # Um único oneshot() por processo: process_iter(attrs) + oneshot() próprio dobrava as consultas
        # (NtQuerySystemInformation por processo protegido), custando ~25% a mais.
        for p in psutil.process_iter():
            try:
                with p.oneshot():
                    pid = p.pid
                    name = safe(p.name) or "?"
                    cpu = (safe(lambda: p.cpu_percent(None), 0.0) or 0.0) / NCPU
                    mi = safe(p.memory_info)
                    io = safe(p.io_counters)
                    user = safe(p.username) or ""
                    if "\\" in user:
                        user = user.split("\\", 1)[1]
                    ppid = ppids.get(pid)
                    if ppid is None:
                        ppid = safe(p.ppid)
                    out.append({
                        "pid": pid, "ppid": ppid, "name": name,
                        "cpu": round(cpu, 1), "mem": mi.rss if mi else 0, "priv": mi.private if mi else 0,
                        "status": safe(p.status, "") or "", "user": user, "threads": safe(p.num_threads, 0) or 0,
                        "io_r": io.read_bytes if io else 0, "io_w": io.write_bytes if io else 0,
                        "started": safe(p.create_time, 0) or 0, "nice": safe(p.nice),
                    })
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            except Exception:
                continue
        self._annotate(out)
        return out

    @staticmethod
    def _annotate(rows):
        """Anexa path/dir/desc/company/icon/origin/publisher (cache; ~0,5 ms)."""
        if procmeta is None:
            return
        try:
            procmeta.get_meta().annotate(rows)
        except Exception:
            pass

    def process_icons(self, keys):
        try:
            return procmeta.get_meta().icons(list(keys or [])) if procmeta else {}
        except Exception:
            return {}

    def process_origin_summary(self):
        if procmeta is None:
            return {o: 0 for o in ("kernel", "windows", "microsoft", "signed", "unsigned", "invalid", "unknown", "pending")}
        try:
            return procmeta.get_meta().summary()
        except Exception:
            return {}

    def process_details(self, pid):
        try:
            p = psutil.Process(int(pid))
            with p.oneshot():
                d = {"pid": p.pid, "name": p.name(), "status": p.status()}

                def safe(fn, default=None):
                    try:
                        return fn()
                    except Exception:
                        return default
                d["exe"] = safe(p.exe, "")
                d["dir"] = os.path.dirname(d["exe"]) if d["exe"] else ""
                if procmeta is not None:
                    try:
                        d.update(procmeta.get_meta().details(d["exe"], pid=p.pid, name=d["name"]))
                    except Exception:
                        pass
                d["cmdline"] = " ".join(safe(p.cmdline, []) or [])
                d["cwd"] = safe(p.cwd, "")
                d["username"] = safe(p.username, "")
                ct_epoch = safe(p.create_time, 0) or 0
                d["created"] = datetime.fromtimestamp(ct_epoch).strftime("%d/%m/%Y %H:%M:%S") if ct_epoch > 0 else "-"
                par = safe(p.parent)
                d["parent"] = f"{par.name()} ({par.pid})" if par else "-"
                d["threads"] = safe(p.num_threads, 0)
                d["handles"] = safe(p.num_handles, 0)
                mi = safe(p.memory_info)
                d["mem"] = {"rss": mi.rss, "vms": mi.vms, "private": mi.private, "pagefile": mi.pagefile} if mi else {}
                io = safe(p.io_counters)
                d["io"] = {"read_bytes": io.read_bytes, "write_bytes": io.write_bytes, "read_count": io.read_count, "write_count": io.write_count} if io else {}
                d["nice"] = safe(p.nice)
                d["affinity"] = safe(p.cpu_affinity, [])
                ct = safe(p.cpu_times)
                d["cpu_times"] = {"user": ct.user, "system": ct.system} if ct else {}
                conns = []
                conn_fn = getattr(p, "net_connections", None) or p.connections
                for c in (safe(conn_fn, []) or [])[:50]:
                    conns.append({
                        "type": "TCP" if c.type == socket.SOCK_STREAM else "UDP",
                        "laddr": f"{c.laddr.ip}:{c.laddr.port}" if c.laddr else "",
                        "raddr": f"{c.raddr.ip}:{c.raddr.port}" if c.raddr else "",
                        "status": c.status,
                    })
                d["connections"] = conns
                # psutil.open_files() segura o GIL ~550 ms (janela congelada a cada 3 s com o
                # painel aberto); fastproc.open_files faz o mesmo soltando o GIL, com cache de 10 s
                d["open_files"] = safe(lambda: _open_files(p.pid, 60), []) or []
                ch = []
                for c in (safe(p.children, []) or [])[:50]:
                    try:
                        ch.append({"pid": c.pid, "name": c.name()})
                    except Exception:
                        pass
                d["children"] = ch
                return d
        except Exception as e:
            return {"error": str(e)}

    # Mensagens da proteção de processos
    _G_SELF = "Não é possível {op} o próprio SysPulse."
    _G_FAMILY = "Esse processo faz parte do SysPulse (janela ou tarefa em andamento) e foi protegido."
    _G_PARENT = "Finalizar essa árvore encerraria o próprio SysPulse; operação bloqueada."
    _G_SYSTEM = "{name} é um processo essencial do Windows; mexer nele pode travar ou reiniciar o computador. Operação bloqueada."
    _G_CRITICAL = "{name} está marcado pelo Windows como processo crítico (finalizá-lo causa tela azul). Operação bloqueada."
    _G_REUSED = "O processo já terminou e o número foi reutilizado por outro programa. Atualize a lista."
    _G_GONE = "O processo não existe mais."
    _G_OPS = {"kill": "finalizar", "kill_tree": "finalizar", "suspend": "suspender", "priority": "alterar a prioridade de"}

    def _guard(self, pid, op, started=None):
        """None se a operação `op` (kill/kill_tree/suspend/priority) pode ser feita no pid; senão a
        mensagem (pt-BR) explicando a recusa."""
        try:
            pid = int(pid)
        except Exception:
            return "PID inválido."
        if pid in (0, 4):
            return self._G_SYSTEM.format(name="O processo do sistema" if pid == 4 else "O processo ocioso do sistema")
        me = os.getpid()
        if pid == me:
            return self._G_SELF.format(op=self._G_OPS.get(op, "alterar"))
        try:
            mine = psutil.Process(me)
            if pid in {c.pid for c in mine.children(recursive=True)}:
                return self._G_FAMILY
            if op == "kill_tree" and pid in {pp.pid for pp in mine.parents()}:
                return self._G_PARENT
        except Exception:
            pass
        try:
            proc = psutil.Process(pid)
        except psutil.NoSuchProcess:
            return self._G_GONE
        except Exception:
            proc = None
        name = ""
        if proc is not None:
            try:
                name = proc.name() or ""
            except psutil.NoSuchProcess:
                return self._G_GONE
            except Exception:
                name = ""
        if name.lower() in PROTECTED_PROCESS_NAMES:
            return self._G_SYSTEM.format(name=name)
        if started not in (None, "", 0) and proc is not None:
            try:
                if abs(proc.create_time() - float(started)) > 0.5:
                    return self._G_REUSED
            except psutil.NoSuchProcess:
                return self._G_GONE
            except Exception:
                pass
        if is_critical_process(pid):
            return self._G_CRITICAL.format(name=name or f"O processo {pid}")
        return None

    def kill_process(self, pid, force=True, started=None):
        why = self._guard(pid, "kill", started)
        if why:
            return {"ok": False, "msg": why}
        try:
            p = psutil.Process(int(pid))
            name = p.name()
            if force:
                p.kill()
            else:
                p.terminate()
            try:
                p.wait(3)
            except Exception:
                pass
            return {"ok": True, "msg": f"{name} ({pid}) finalizado."}
        except psutil.AccessDenied:
            out, rc = _run(["taskkill", "/PID", str(int(pid)), "/F"])
            if rc == 0:
                return {"ok": True, "msg": f"Processo {pid} finalizado."}
            return {"ok": False, "msg": "Acesso negado. Execute como administrador."}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def kill_tree(self, pid, started=None):
        why = self._guard(pid, "kill_tree", started)
        if why:
            return {"ok": False, "msg": why}
        try:
            p = psutil.Process(int(pid))
            name = p.name()
            kids = p.children(recursive=True)
            if os.getpid() in {c.pid for c in kids}:
                return {"ok": False, "msg": self._G_PARENT}
            n = 0
            skipped = 0
            for c in kids:
                if self._guard(c.pid, "kill") is not None:
                    skipped += 1
                    continue
                try:
                    c.kill()
                    n += 1
                except Exception:
                    pass
            try:
                p.kill()
                n += 1
            except Exception:
                pass
            msg = f"Árvore de {name} finalizada ({n} processos)."
            if skipped:
                msg += f" {skipped} processo(s) protegido(s) foram mantidos."
            return {"ok": True, "msg": msg}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def suspend_process(self, pid, started=None):
        why = self._guard(pid, "suspend", started)
        if why:
            return {"ok": False, "msg": why}
        try:
            p = psutil.Process(int(pid))
            p.suspend()
            return {"ok": True, "msg": f"{p.name()} suspenso."}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def resume_process(self, pid):
        try:
            p = psutil.Process(int(pid))
            p.resume()
            return {"ok": True, "msg": f"{p.name()} retomado."}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def set_priority(self, pid, level, started=None):
        levels = {
            "idle": psutil.IDLE_PRIORITY_CLASS, "below": psutil.BELOW_NORMAL_PRIORITY_CLASS,
            "normal": psutil.NORMAL_PRIORITY_CLASS, "above": psutil.ABOVE_NORMAL_PRIORITY_CLASS,
            "high": psutil.HIGH_PRIORITY_CLASS,
        }
        if level == "realtime":
            return {"ok": False, "msg": "Prioridade “Tempo real” bloqueada: ela pode congelar o sistema "
                                        "(mouse, teclado e áudio deixam de responder). Use no máximo “Alta”."}
        if level not in levels:
            return {"ok": False, "msg": "Prioridade inválida."}
        why = self._guard(pid, "priority", started)
        if why:
            return {"ok": False, "msg": why}
        try:
            p = psutil.Process(int(pid))
            p.nice(levels[level])
            return {"ok": True, "msg": f"Prioridade de {p.name()} alterada."}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def open_location(self, pid):
        try:
            exe = psutil.Process(int(pid)).exe()
            subprocess.Popen(["explorer", "/select,", exe])
            return {"ok": True, "msg": exe}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def search_online(self, name):
        q = urllib.parse.quote_plus(str(name)[:120])
        url = f"https://www.google.com/search?q={q}+processo+o+que+%C3%A9"
        try:
            # via explorer.exe: o navegador abre na sessão do usuário, sem herdar o token de administrador
            subprocess.Popen(["explorer.exe", url], creationflags=CREATE_NO_WINDOW)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    @staticmethod
    def _session_procs(names):
        """Processos com nome em `names` (minúsculas) na MESMA sessão do Windows que o SysPulse."""
        mine = session_id(os.getpid())
        out = []
        for p in psutil.process_iter(["name"]):
            try:
                if (p.info["name"] or "").lower() in names and session_id(p.pid) == mine and mine is not None:
                    out.append(p)
            except Exception:
                continue
        return out

    def restart_explorer(self):
        procs = self._session_procs({"explorer.exe"})
        old = {p.pid for p in procs}
        # Sem fechamento "educado" aqui: WM_CLOSE (taskkill sem /F) na janela da área de trabalho
        # abre a caixa "Desligar o Windows". Finalizar à força só na nossa sessão faz o Windows
        # (AutoRestartShell) reabrir o Explorer como o usuário, sem privilégios de administrador.
        for p in procs:
            _run(["taskkill", "/PID", str(p.pid), "/F"])
        try:
            psutil.wait_procs(procs, timeout=3)
        except Exception:
            pass
        deadline = time.time() + 3
        back = False
        while time.time() < deadline:
            if any(p.pid not in old for p in self._session_procs({"explorer.exe"})):
                back = True
                break
            time.sleep(0.25)
        if not back:
            # AutoRestartShell desligado: abre manualmente (último recurso; herda o nosso token)
            subprocess.Popen(["explorer.exe"])
        return {"ok": True, "msg": "Explorer reiniciado."}

    # ---- rede -------------------------------------------------------------
    def connections(self):
        # nomes de todos os processos numa única leitura (~5 ms) em vez de um
        # psutil.Process(pid).name() por pid (~60 ms com ~100 pids)
        try:
            names = {pid: n for pid, n in process_names().items() if pid}
        except Exception:
            names = {}
        out = []
        try:
            conns = psutil.net_connections(kind="inet")
        except Exception:
            return []
        for c in conns:
            pid = c.pid or 0
            if pid and pid not in names:
                try:
                    names[pid] = psutil.Process(pid).name()
                except Exception:
                    names[pid] = "?"
            out.append({
                "pid": pid, "proc": names.get(pid, "Sistema" if pid == 0 else "?"),
                "type": "TCP" if c.type == socket.SOCK_STREAM else "UDP",
                "laddr": f"{c.laddr.ip}:{c.laddr.port}" if c.laddr else "",
                "raddr": f"{c.raddr.ip}:{c.raddr.port}" if c.raddr else "",
                "status": c.status if c.status != "NONE" else "",
            })
        return out

    def net_interfaces(self):
        res = []
        io = psutil.net_io_counters(pernic=True)
        stats = psutil.net_if_stats()
        addrs = psutil.net_if_addrs()
        for name, c in io.items():
            st = stats.get(name)
            ipv4 = [a.address for a in addrs.get(name, []) if a.family == socket.AF_INET]
            res.append({"name": name, "rx": c.bytes_recv, "tx": c.bytes_sent, "up": bool(st and st.isup),
                        "speed": st.speed if st else 0, "ip": ipv4[0] if ipv4 else ""})
        return res

    def flush_dns(self):
        out, rc = _run(["ipconfig", "/flushdns"])
        return {"ok": rc == 0, "msg": "Cache DNS limpo." if rc == 0 else out.strip()}

    # ---- serviços ---------------------------------------------------------
    # psutil.as_dict() abre cada serviço ~6 vezes (~330 ms para 280 serviços). A lista vem de
    # EnumServicesStatusEx (1 chamada, ~2 ms), o tipo de início do registro (~17 ms) e a
    # descrição (que quase nunca muda) fica em cache por nome.
    _SVC_STATES = {1: "stopped", 2: "start_pending", 3: "stop_pending", 4: "running",
                   5: "continue_pending", 6: "pause_pending", 7: "paused"}
    _SVC_START = {0: "boot", 1: "system", 2: "automatic", 3: "manual", 4: "disabled"}
    _svc_lock = threading.Lock()
    _svc_desc = {}

    def _service_desc(self, name, display):
        d = self._svc_desc.get(name)
        if d is None:
            try:
                d = (psutil.win_service_get(name).description() or "")[:200]
            except Exception:
                d = ""
            self._svc_desc[name] = d
        return d

    def _services_fast(self):
        import win32service
        scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_ENUMERATE_SERVICE)
        try:
            rows = win32service.EnumServicesStatusEx(scm, win32service.SERVICE_WIN32,
                                                     win32service.SERVICE_STATE_ALL, None)
        finally:
            win32service.CloseServiceHandle(scm)
        out = []
        for r in rows:
            name = r["ServiceName"]
            start = ""
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Services\{name}") as k:
                    start = self._SVC_START.get(int(winreg.QueryValueEx(k, "Start")[0]), "")
            except Exception:
                pass
            if not start:
                try:
                    start = psutil.win_service_get(name).start_type()
                except Exception:
                    start = ""
            out.append({"name": name, "display": r["DisplayName"],
                        "status": self._SVC_STATES.get(r["CurrentState"], "stopped"),
                        "start": start, "pid": int(r.get("ProcessId") or 0),
                        "desc": self._service_desc(name, r["DisplayName"])})
        return out

    def services(self):
        with self._svc_lock:  # chamadas simultâneas (UI + Análise) não repetem o trabalho
            if HAVE_WIN32:
                try:
                    return self._services_fast()
                except Exception:
                    pass
            out = []
            try:
                for s in psutil.win_service_iter():
                    try:
                        d = s.as_dict()
                        out.append({"name": d["name"], "display": d["display_name"], "status": d["status"],
                                    "start": d["start_type"], "pid": d.get("pid") or 0, "desc": (d.get("description") or "")[:200]})
                    except Exception:
                        continue
            except Exception:
                pass
            return out

    # Serviços essenciais: nunca parar nem desativar (sufixo por usuário _1a2b3c removido antes)
    SERVICE_DENYLIST = {n.lower() for n in (
        "RpcSs", "RpcEptMapper", "DcomLaunch", "LSM", "SamSs", "KeyIso", "BFE", "mpssvc", "CryptSvc",
        "Winmgmt", "EventLog", "PlugPlay", "Power", "ProfSvc", "UserManager", "CoreMessagingRegistrar",
        "BrokerInfrastructure", "SystemEventsBroker", "StateRepository", "Schedule", "gpsvc", "Appinfo",
        "AudioEndpointBuilder", "Audiosrv", "Dhcp", "Dnscache", "nsi", "NlaSvc", "netprofm", "Wcmsvc",
        "LanmanWorkstation", "TrustedInstaller", "msiserver", "WinDefend", "WdNisSvc",
        "SecurityHealthService", "wscsvc", "SgrmBroker", "TimeBrokerSvc", "VaultSvc")}
    _SVC_SUFFIX = re.compile(r"_[0-9a-f]{4,}$", re.IGNORECASE)

    @classmethod
    def _svc_is_essential(cls, name) -> bool:
        return cls._SVC_SUFFIX.sub("", str(name or "")).lower() in cls.SERVICE_DENYLIST

    @staticmethod
    def _svc_names():
        """Nomes dos serviços Win32 (sem drivers) — a mesma enumeração da lista da aba Serviços."""
        if HAVE_WIN32:
            try:
                import win32service
                scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_ENUMERATE_SERVICE)
                try:
                    rows = win32service.EnumServicesStatusEx(scm, win32service.SERVICE_WIN32,
                                                             win32service.SERVICE_STATE_ALL, None)
                finally:
                    win32service.CloseServiceHandle(scm)
                return [r["ServiceName"] for r in rows]
            except Exception:
                pass
        try:
            return [s.name() for s in psutil.win_service_iter()]
        except Exception:
            return []

    def _svc_resolve(self, name):
        """Nome canônico do serviço se ele existe na enumeração Win32; senão None."""
        if not isinstance(name, str) or not name or len(name) > 256:
            return None
        low = name.lower()
        return next((n for n in self._svc_names() if n.lower() == low), None)

    @staticmethod
    def _svc_err(e, prefix=""):
        code = getattr(e, "winerror", None)
        if code is None and getattr(e, "args", None) and isinstance(e.args[0], int):
            code = e.args[0]
        if code == 5:
            return "Acesso negado – execute como administrador."
        detail = getattr(e, "strerror", None) or str(e)
        return f"{prefix}{detail}"

    @staticmethod
    def _scm_action(name, action):
        if action == "start":
            win32serviceutil.StartService(name)
        elif action == "stop":
            win32serviceutil.StopService(name)
        elif action == "restart":
            win32serviceutil.RestartService(name)

    @staticmethod
    def _scm_set_start(name, start_type):
        """Altera o tipo de inicialização via ChangeServiceConfig (sem `sc config`)."""
        import win32service
        scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
        try:
            h = win32service.OpenService(scm, name, win32service.SERVICE_CHANGE_CONFIG | win32service.SERVICE_QUERY_CONFIG)
            try:
                nc = win32service.SERVICE_NO_CHANGE
                win32service.ChangeServiceConfig(h, nc, start_type, nc, None, None, 0, None, None, None, None)
            finally:
                win32service.CloseServiceHandle(h)
        finally:
            win32service.CloseServiceHandle(scm)

    _SVC_ESSENTIAL_MSG = ("{name} é um serviço essencial do Windows; pará-lo ou desativá-lo pode deixar o "
                          "sistema instável ou sem rede/som/segurança. Operação bloqueada.")
    _SVC_ACTIONS_PT = {"start": "iniciado", "stop": "parado", "restart": "reiniciado"}

    def service_action(self, name, action):
        if action not in ("start", "stop", "restart"):
            return {"ok": False, "msg": "Ação inválida"}
        if not HAVE_WIN32:
            return {"ok": False, "msg": "pywin32 indisponível."}
        real = self._svc_resolve(name)
        if not real:
            return {"ok": False, "msg": "Serviço não encontrado na lista de serviços do Windows."}
        if action in ("stop", "restart") and self._svc_is_essential(real):
            return {"ok": False, "msg": self._SVC_ESSENTIAL_MSG.format(name=real)}
        try:
            self._scm_action(real, action)
            return {"ok": True, "msg": f"Serviço {real} {self._SVC_ACTIONS_PT[action]}."}
        except Exception as e:
            return {"ok": False, "msg": self._svc_err(e)}

    def service_set_start(self, name, mode):
        # SERVICE_AUTO_START=2, SERVICE_DEMAND_START=3, SERVICE_DISABLED=4
        modes = {"auto": 2, "manual": 3, "disabled": 4}
        if mode not in modes:
            return {"ok": False, "msg": "Modo inválido"}
        if not HAVE_WIN32:
            return {"ok": False, "msg": "pywin32 indisponível."}
        real = self._svc_resolve(name)
        if not real:
            return {"ok": False, "msg": "Serviço não encontrado na lista de serviços do Windows."}
        if mode == "disabled" and self._svc_is_essential(real):
            return {"ok": False, "msg": self._SVC_ESSENTIAL_MSG.format(name=real)}
        try:
            self._scm_set_start(real, modes[mode])
            return {"ok": True, "msg": "Tipo de inicialização alterado."}
        except Exception as e:
            return {"ok": False, "msg": self._svc_err(e, "Não foi possível alterar o tipo de inicialização: ")}

    # ---- inicialização ----------------------------------------------------
    _RUN_KEYS = [
        ("HKCU", winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", "Run"),
        ("HKLM", winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run", "Run"),
        ("HKLM32", winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", "Run32"),
    ]

    def _approved_state(self, hive, sub, value_name):
        try:
            k = winreg.OpenKey(hive, rf"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\{sub}")
            v, _ = winreg.QueryValueEx(k, value_name)
            if v and len(v) >= 1:
                return v[0] not in (0x03, 0x01)  # 0x02/0x06 = habilitado, 0x03 = desabilitado
        except Exception:
            pass
        return True

    def startup_items(self):
        items = []
        for tag, hive, path, approved in self._RUN_KEYS:
            try:
                k = winreg.OpenKey(hive, path)
                i = 0
                while True:
                    try:
                        name, val, _ = winreg.EnumValue(k, i)
                        i += 1
                        items.append({"name": name, "cmd": str(val), "source": tag, "kind": "registry",
                                      "enabled": self._approved_state(hive, approved, name), "id": f"{tag}|{name}"})
                    except OSError:
                        break
            except Exception:
                continue
        folders = [
            ("HKCU", winreg.HKEY_CURRENT_USER, _expand(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup")),
            ("HKLM", winreg.HKEY_LOCAL_MACHINE, _expand(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs\StartUp")),
        ]
        for tag, hive, folder in folders:
            if not os.path.isdir(folder):
                continue
            for f in os.listdir(folder):
                if f.lower() == "desktop.ini":
                    continue
                items.append({"name": f, "cmd": os.path.join(folder, f), "source": tag + " (pasta)", "kind": "folder",
                              "enabled": self._approved_state(hive, "StartupFolder", f), "id": f"{tag}F|{f}"})
        return items

    def startup_toggle(self, item_id, enable):
        try:
            tag, name = item_id.split("|", 1)
            hive_map = {"HKCU": winreg.HKEY_CURRENT_USER, "HKLM": winreg.HKEY_LOCAL_MACHINE, "HKLM32": winreg.HKEY_LOCAL_MACHINE,
                        "HKCUF": winreg.HKEY_CURRENT_USER, "HKLMF": winreg.HKEY_LOCAL_MACHINE}
            sub_map = {"HKCU": "Run", "HKLM": "Run", "HKLM32": "Run32", "HKCUF": "StartupFolder", "HKLMF": "StartupFolder"}
            hive = hive_map[tag]
            sub = sub_map[tag]
            k = winreg.CreateKeyEx(hive, rf"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\{sub}", 0, winreg.KEY_SET_VALUE)
            if enable:
                data = bytes([0x02] + [0] * 11)
            else:
                ft = int((time.time() + 11644473600) * 10_000_000)
                data = bytes([0x03, 0, 0, 0]) + ft.to_bytes(8, "little")
            winreg.SetValueEx(k, name, 0, winreg.REG_BINARY, data)
            return {"ok": True, "msg": f"{name} {'habilitado' if enable else 'desabilitado'} na inicialização."}
        except PermissionError:
            return {"ok": False, "msg": "Acesso negado. Execute como administrador para itens HKLM."}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def startup_remove(self, item_id):
        try:
            tag, name = item_id.split("|", 1)
            for t, hive, path, _ in self._RUN_KEYS:
                if t == tag:
                    k = winreg.OpenKey(hive, path, 0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE)
                    try:
                        data, typ = winreg.QueryValueEx(k, name)
                        # com backups ligados (settings "backups": true): cópia ANTES de apagar; sem ela,
                        # nada é removido. Desligados (padrão): remove sem gravar startup_backup.json.
                        entry = {"hive": tag, "key": path, "name": name, "data": data, "type": typ}
                        if settings_store.backups_enabled() and not _startup_backup_add(entry):
                            return {"ok": False, "msg": "Não foi possível salvar a cópia de segurança da "
                                                        "entrada; nada foi removido."}
                        winreg.DeleteValue(k, name)
                    finally:
                        try:
                            winreg.CloseKey(k)
                        except Exception:
                            pass
                    return {"ok": True, "msg": f"{name} removido da inicialização."}
            return {"ok": False, "msg": "Só é possível remover entradas de registro."}
        except PermissionError:
            return {"ok": False, "msg": "Acesso negado. Execute como administrador."}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    # ---- limpeza ----------------------------------------------------------
    def _cleanup_targets(self):
        la = _expand("%LOCALAPPDATA%")
        chrome_like = []
        for base in [rf"{la}\Google\Chrome\User Data", rf"{la}\Microsoft\Edge\User Data",
                     rf"{la}\BraveSoftware\Brave-Browser\User Data", rf"{la}\Vivaldi\User Data"]:
            if os.path.isdir(base):
                for prof in glob.glob(os.path.join(base, "*")):
                    bn = os.path.basename(prof)
                    if os.path.isdir(prof) and (bn == "Default" or bn.startswith("Profile")):
                        for sub in ("Cache", "Code Cache", "GPUCache", "Service Worker\\CacheStorage", "DawnCache", "ShaderCache"):
                            chrome_like.append(os.path.join(prof, sub))
                for sub in ("ShaderCache", "GrShaderCache", "GraphiteDawnCache"):
                    chrome_like.append(os.path.join(base, sub))
        sw_like = []
        for base in [rf"{la}\Google\Chrome\User Data", rf"{la}\Microsoft\Edge\User Data",
                     rf"{la}\BraveSoftware\Brave-Browser\User Data", rf"{la}\Vivaldi\User Data"]:
            if os.path.isdir(base):
                for prof in glob.glob(os.path.join(base, "*")):
                    bn = os.path.basename(prof)
                    if os.path.isdir(prof) and (bn == "Default" or bn.startswith("Profile")):
                        for sub in ("Service Worker\\Database", "Service Worker\\ScriptCache", "Storage\\ext"):
                            sw_like.append(os.path.join(prof, sub))
        firefox = glob.glob(rf"{la}\Mozilla\Firefox\Profiles\*\cache2")
        opera = glob.glob(rf"{la}\Opera Software\Opera*Stable\Cache")
        return [
            {"id": "user_temp", "label": "Temporários do usuário (%TEMP%)", "desc": "Arquivos temporários de aplicativos do usuário atual.",
             "paths": [_expand("%TEMP%")], "admin": False, "icon": "temp", "require_temp": True},
            {"id": "win_temp", "label": "Temporários do Windows (C:\\Windows\\Temp)", "desc": "Temporários do sistema. Requer administrador.",
             "paths": [_expand(r"%SystemRoot%\Temp")], "admin": True, "icon": "temp"},
            {"id": "prefetch", "label": "Prefetch", "desc": "Cache de pré-carregamento de programas. O Windows o refaz sozinho, mas os programas podem abrir mais devagar até lá.",
             "paths": [_expand(r"%SystemRoot%\Prefetch")], "admin": True, "icon": "bolt"},
            {"id": "recent", "label": "Itens recentes (Recent)", "desc": "Histórico de arquivos recentes e jump lists.",
             "paths": [_expand(r"%APPDATA%\Microsoft\Windows\Recent")], "admin": False, "icon": "clock"},
            {"id": "thumbs", "label": "Cache de miniaturas e ícones", "desc": "thumbcache_*.db e iconcache. Arquivos em uso pelo Explorer são pulados.",
             "paths": glob.glob(rf"{la}\Microsoft\Windows\Explorer\thumbcache_*.db") + glob.glob(rf"{la}\Microsoft\Windows\Explorer\iconcache_*.db"),
             "admin": False, "icon": "image", "files": True},
            {"id": "wu_cache", "label": "Cache do Windows Update", "desc": "SoftwareDistribution\\Download. Requer administrador.",
             "paths": [_expand(r"%SystemRoot%\SoftwareDistribution\Download")], "admin": True, "icon": "update"},
            {"id": "do_cache", "label": "Otimização de Entrega", "desc": "Cache de Delivery Optimization. Requer administrador.",
             "paths": [_expand(r"%SystemRoot%\ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization\Cache")],
             "admin": True, "icon": "update", "delivery": True},
            {"id": "wer", "label": "Relatórios de erro (WER)", "desc": "Relatórios de erros do Windows enviados/arquivados.",
             "paths": [rf"{la}\Microsoft\Windows\WER", _expand(r"%ProgramData%\Microsoft\Windows\WER")], "admin": False, "icon": "bug"},
            {"id": "dumps", "label": "Despejos de memória (dumps)", "desc": "CrashDumps, Minidump e MEMORY.DMP.",
             "paths": [rf"{la}\CrashDumps", _expand(r"%SystemRoot%\Minidump")], "admin": False, "icon": "bug",
             "extra_files": [_expand(r"%SystemRoot%\MEMORY.DMP")]},
            {"id": "logs", "label": "Logs do Windows", "desc": "C:\\Windows\\Logs (CBS, DISM etc.). Requer administrador.",
             "paths": [_expand(r"%SystemRoot%\Logs")], "admin": True, "icon": "doc"},
            {"id": "browsers", "label": "Cache de navegadores", "desc": "Chrome, Edge, Brave, Vivaldi, Firefox e Opera. Feche os navegadores para limpar tudo.",
             "paths": chrome_like + firefox + opera, "admin": False, "icon": "globe"},
            {"id": "dx_cache", "label": "Cache de shaders DirectX / NVIDIA", "desc": "D3DSCache e NVIDIA DXCache/GLCache. São recriados pelos jogos.",
             "paths": [rf"{la}\D3DSCache", rf"{la}\NVIDIA\DXCache", rf"{la}\NVIDIA\GLCache", rf"{la}\NVIDIA Corporation\NV_Cache"],
             "admin": False, "icon": "gpu"},
            # --- categorias derivadas dos scripts pessoais de otimização ---
            # WebCache\*.log / V01* NÃO entram: são logs de transação ESE do WebCacheV01.dat (apagar corrompe o banco)
            {"id": "inetcache", "label": "Cache de Internet (INetCache)", "desc": "Cache do IE/Edge legado. Usado por apps antigos e pelo Explorer.",
             "paths": [rf"{la}\Microsoft\Windows\INetCache"], "admin": False, "icon": "globe"},
            {"id": "sys_logs", "label": "Logs de instalação e drivers", "desc": "Panther, inf, MoSetup, SoftwareDistribution e Microsoft.NET (*.log). Requer administrador.",
             "paths": [], "admin": True, "icon": "doc",
             "glob_files": [_expand(r"%SystemRoot%\Panther\**\*.log"), _expand(r"%SystemRoot%\inf\**\*.log"),
                            _expand(r"%SystemRoot%\Logs\MoSetup\*.log"), _expand(r"%SystemRoot%\SoftwareDistribution\**\*.log"),
                            _expand(r"%SystemRoot%\Microsoft.NET\**\*.log")]},
            {"id": "user_logs", "label": "Logs de apps do usuário", "desc": "SettingSync, ThumbCacheToDelete e cache do cliente de Área de Trabalho Remota.",
             "paths": [rf"{la}\Microsoft\Windows\Explorer\ThumbCacheToDelete"], "admin": False, "icon": "doc",
             "glob_files": [rf"{la}\Microsoft\Windows\SettingSync\**\*.log", rf"{la}\Microsoft\Terminal Server Client\Cache\*.bin"]},
            {"id": "sw_cache", "label": "Service Workers e extensões dos navegadores", "desc": "Service Worker (Database/ScriptCache) e Storage\\ext do Chrome, Edge, Brave e Vivaldi. Sites podem recarregar mais devagar na 1ª visita.",
             "paths": sw_like, "admin": False, "icon": "globe"},
            {"id": "ff_startup", "label": "Firefox: startupCache", "desc": "Cache de inicialização do Firefox. É recriado ao abrir.",
             "paths": glob.glob(rf"{la}\Mozilla\Firefox\Profiles\*\startupCache"), "admin": False, "icon": "globe"},
            {"id": "spool", "label": "Fila de impressão travada", "desc": "Arquivos presos em spool\\PRINTERS. O serviço Spooler é reiniciado. Requer administrador.",
             "paths": [], "admin": True, "icon": "doc", "special": "spool"},
            {"id": "recycle", "label": "Lixeira", "desc": "Esvazia a Lixeira de todas as unidades.", "paths": [], "admin": False, "icon": "trash", "special": "recycle"},
        ]

    # Categorias que mexem em perfis de navegador: só com o navegador fechado (arquivos em uso / corrupção)
    _BROWSER_CATS = {
        "browsers": None,  # None = qualquer navegador de tweaks.BROWSER_EXES
        "sw_cache": {"chrome.exe", "msedge.exe", "brave.exe", "vivaldi.exe"},
        "ff_startup": {"firefox.exe"},
    }
    _BROWSER_NOTE = "Navegador aberto: feche o navegador para limpar."

    @staticmethod
    def _running_browsers():
        exes = {x.lower() for x in tweaks.BROWSER_EXES}
        try:
            names = process_names() or {}
            running = {n.lower() for n in names.values() if n}
        except Exception:
            running = set()
        if not running:
            for p in psutil.process_iter(["name"]):
                try:
                    running.add((p.info["name"] or "").lower())
                except Exception:
                    continue
        return running & exes

    @staticmethod
    def _target_paths(t):
        """Caminhos do alvo que passam por _safe_root (pastas) ou pelas regras de arquivo."""
        req = bool(t.get("require_temp"))
        if t.get("files"):
            return [p for p in t["paths"] if _safe_root(p) and not _is_excluded(p)]
        return [p for p in t["paths"] if _safe_root(p, require_temp=req)]

    @staticmethod
    def _target_globs(t):
        """[(arquivo, raiz)] dos padrões glob_files cuja parte fixa passa por _safe_root."""
        out = []
        for pat in t.get("glob_files", []):
            base = _glob_base(pat)
            if not _safe_root(base):
                continue
            out.extend((fp, base) for fp in _glob_files([pat]))
        return out

    def _browser_blocks(self, cat, running):
        """True se a categoria depende de um navegador que está aberto agora."""
        if cat not in self._BROWSER_CATS:
            return False
        want = self._BROWSER_CATS[cat]
        return bool(running if want is None else running & want)

    def cleanup_scan(self):
        res = []
        running = self._running_browsers()
        for t in self._cleanup_targets():
            size = 0
            files = 0
            if t.get("special") == "recycle":
                size, files = recycle_bin_info()
            elif t.get("special") == "spool":
                size, files = _dir_size(tweaks.SPOOL_DIR)
            else:
                for p in self._target_paths(t):
                    if t.get("files"):
                        try:
                            size += _disk_size(p, os.stat(p))
                            files += 1
                        except Exception:
                            pass
                    elif os.path.isdir(p):
                        s, f = _dir_size(p)
                        size += s
                        files += f
                extra = [fp for fp in t.get("extra_files", []) if _safe_root(fp)]
                for fp in [g for g, _r in self._target_globs(t)] + extra:
                    try:
                        size += _disk_size(fp, os.stat(fp))
                        files += 1
                    except Exception:
                        pass
            res.append({"id": t["id"], "label": t["label"], "desc": t["desc"], "admin": t["admin"], "icon": t["icon"],
                        "size": size, "files": files, "paths": list(t["paths"])[:6],
                        "blocked": self._BROWSER_NOTE if self._browser_blocks(t["id"], running) else None})
        return {"items": res, "is_admin": is_admin()}

    def recycle_bin_info(self):
        """[bytes, itens] da Lixeira (só leitura; usado pela UI para mostrar o tamanho antes de esvaziar)."""
        size, n = recycle_bin_info()
        return [int(size), int(n)]

    def _clean_delivery(self, t):
        """(bytes, arquivos, restantes) usando o comando do Windows; None se ele não funcionar
        (aí o chamador apaga os arquivos diretamente)."""
        def measure():
            sizes = [_dir_size(p) for p in self._target_paths(t)]
            return sum(s for s, _n in sizes), sum(n for _s, n in sizes)
        size, files = measure()
        if not files or not clear_delivery_optimization():
            return None
        left, left_files = measure()
        return max(0, size - left), max(0, files - left_files), left_files

    def cleanup_run(self, ids):
        targets = {t["id"]: t for t in self._cleanup_targets()}
        results = []
        total = 0
        browsers = None
        for i in ids:
            t = targets.get(i)
            if not t:
                continue
            freed = deleted = errors = 0
            if i in self._BROWSER_CATS:
                if browsers is None:
                    browsers = self._running_browsers()
                if self._browser_blocks(i, browsers):
                    results.append({"id": i, "label": t["label"], "freed": 0, "deleted": 0, "errors": 0,
                                    "skipped": True, "note": self._BROWSER_NOTE})
                    continue
            if t.get("special") == "recycle":
                sz, n = recycle_bin_info()
                if empty_recycle_bin():
                    freed, deleted = sz, n
                else:
                    errors = 1
            elif t.get("special") == "spool":
                sz, _n = _dir_size(tweaks.SPOOL_DIR)
                r = tweaks.clear_print_queue()
                if r["ok"]:
                    freed, deleted = sz, r.get("deleted", 0)
                else:
                    errors = 1
            elif t.get("delivery") and (did := self._clean_delivery(t)):
                freed, deleted, errors = did
            else:
                for p in self._target_paths(t):
                    if t.get("files"):
                        a, b, c = _delete_file(p, root=os.path.dirname(p))
                    else:
                        a, b, c = _delete_contents(p, keep_root=True)
                    freed += a
                    deleted += b
                    errors += c
                for fp, base in self._target_globs(t):
                    a, b, c = _delete_file(fp, root=base)
                    freed += a
                    deleted += b
                    errors += c
                for fp in t.get("extra_files", []):
                    if os.path.exists(fp) and _safe_root(fp):
                        a, b, c = _delete_file(fp, root=os.path.dirname(fp))
                        freed += a
                        deleted += b
                        errors += c
            total += freed
            results.append({"id": i, "label": t["label"], "freed": freed, "deleted": deleted, "errors": errors})
        return {"results": results, "total": total}

    # ---- otimização de memória -------------------------------------------
    def free_memory(self, purge_standby=True):
        before = psutil.virtual_memory().available
        ok, fail = trim_working_sets()
        sb_ok, sb_msg = (False, "não solicitado")
        if purge_standby:
            sb_ok, sb_msg = purge_standby_list()
        time.sleep(0.6)
        after = psutil.virtual_memory().available
        msg = f"Memória de {ok} processos reduzida."
        if purge_standby:
            msg += " " + (sb_msg if sb_ok else f"Memória em espera (standby): {sb_msg}")
        return {"ok": True, "before": before, "after": after, "freed": max(after - before, 0),
                "trimmed": ok, "failed": fail, "standby_ok": sb_ok, "standby_msg": sb_msg, "msg": msg}

    def clear_clipboard(self):
        try:
            if ctypes.windll.user32.OpenClipboard(None):
                ctypes.windll.user32.EmptyClipboard()
                ctypes.windll.user32.CloseClipboard()
            return {"ok": True, "msg": "Área de transferência limpa."}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    @staticmethod
    def _system32():
        root = os.environ.get("SystemRoot") or r"C:\Windows"
        # processo 32 bits em Windows 64 bits: System32 é redirecionado; Sysnative é o real
        if struct_calcsize_p() == 4 and os.path.isdir(os.path.join(root, "Sysnative")):
            return root, os.path.join(root, "Sysnative")
        return root, os.path.join(root, "System32")

    _TOOLS = {
        "taskmgr": "taskmgr.exe", "resmon": "resmon.exe", "msconfig": "msconfig.exe", "cleanmgr": "cleanmgr.exe",
        "services": "services.msc", "devmgmt": "devmgmt.msc", "diskmgmt": "diskmgmt.msc", "dfrgui": "dfrgui.exe",
        "powercfg": "powercfg.cpl", "appwiz": "appwiz.cpl", "eventvwr": "eventvwr.msc", "perfmon": "perfmon.exe",
        "sysdm": "sysdm.cpl", "ncpa": "ncpa.cpl", "regedit": "regedit.exe", "winver": "winver.exe",
    }

    def _tool_path(self, tool):
        """Caminho absoluto da ferramenta em %SystemRoot%\\System32 (regedit fica em %SystemRoot%)."""
        fname = self._TOOLS.get(tool)
        if not fname:
            return None
        root, sys32 = self._system32()
        for d in (sys32, root):
            fp = os.path.join(d, fname)
            if os.path.isfile(fp):
                return fp
        return os.path.join(sys32, fname)

    def run_tool(self, tool):
        cmd = self._tool_path(tool)
        if not cmd:
            return {"ok": False, "msg": "Ferramenta desconhecida"}
        if not os.path.isfile(cmd):
            return {"ok": False, "msg": f"Ferramenta não encontrada: {cmd}"}
        try:
            os.startfile(cmd)
            return {"ok": True, "msg": f"Abrindo {os.path.basename(cmd)}"}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def relaunch_as_admin(self):
        try:
            if getattr(sys, "frozen", False):
                exe, args = sys.executable, "--relaunch"
            else:
                script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
                exe = sys.executable.replace("python.exe", "pythonw.exe")
                if not os.path.exists(exe):
                    exe = sys.executable
                args = f'"{script}" --relaunch'
            r = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, args, None, 1)
            if r > 32:
                threading.Timer(0.5, self.win_quit).start()
                return {"ok": True, "msg": "Reiniciando como administrador…"}
            return {"ok": False, "msg": "Elevação cancelada."}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    # ---- otimização avançada (aba "Avançado") -------------------------------
    _NO_ADV = {"ok": False, "msg": "Módulo de ajustes avançados indisponível"}

    def _advcall(self, name, *a):
        if not self._adv:
            return dict(self._NO_ADV)
        return getattr(self._adv, name)(*a)

    def adv_catalog(self):
        if not self._adv:
            return {"admin": is_admin(), "restore": {"enabled": None, "last": None}, "groups": [],
                    "error": self._NO_ADV["msg"]}
        return self._adv.catalog()

    def adv_apply(self, id, on):
        r = self._advcall("apply", id, on)
        if self._adv and isinstance(r, dict) and r.get("ok"):
            self._adv.keep_note(id, bool(on))
        return r

    def adv_revert(self, id):
        r = self._advcall("revert", id)
        if self._adv and isinstance(r, dict) and r.get("ok"):
            self._adv.keep_note(id, False)
        return r

    def adv_revert_all(self):
        r = self._advcall("revert_all")
        if self._adv and isinstance(r, dict) and r.get("ok"):
            self._adv.keep_clear()
        return r

    # ---- perfil (levar as configurações para outro PC) ------------------------------
    _profile_result = None

    def _profile_apply_data(self, data):
        ids = self._adv.profile_load(data)
        if data.get("keep_on_start") and is_admin():
            r = self.autostart_set(True)          # tarefa de logon + manter ajustes + timer
            if not r.get("ok"):
                self._adv.keep_set(True)
        if data.get("timer_res_on_start") or data.get("keep_on_start"):
            try:
                self._adv.timer_hold(True)
            except Exception:
                pass
        rep = self._adv.reapply_kept()
        done, failed = rep.get("done", []), rep.get("failed", [])
        reboot = any(self._adv._by_id[i].reboot for i in ids if i in self._adv._by_id and getattr(self._adv._by_id[i], "reboot", False))
        msg = "Perfil aplicado: %d ajustes" % len(ids)
        if done:
            msg += " (%d ligados agora)" % len(done)
        if failed:
            msg += "; %d não puderam ser aplicados neste PC" % len(failed)
        msg += ", timer 0,5 ms e início com o Windows." if data.get("keep_on_start") else "."
        if reboot and done:
            msg += " Reinicie o PC para alguns ajustes valerem."
        self._profile_result = {"ok": not failed, "msg": msg, "done": done, "failed": failed, "t": time.time()}
        return self._profile_result

    # ---- PawnIO (driver da temperatura da CPU) vem junto e é instalado sozinho -------
    def pawnio_installed(self):
        for root in (winreg.HKEY_LOCAL_MACHINE,):
            try:
                k = winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO")
                winreg.CloseKey(k)
                return True
            except OSError:
                pass
        return False

    @staticmethod
    def _pawnio_setup():
        bases = []
        if getattr(sys, "frozen", False):
            bases += [getattr(sys, "_MEIPASS", ""), os.path.dirname(os.path.abspath(sys.executable))]
        bases.append(os.path.dirname(os.path.abspath(__file__)))
        for b in bases:
            p = os.path.join(b, "vendor", "PawnIO", "PawnIO_setup.exe")
            if b and os.path.isfile(p):
                return p
        return None

    def pawnio_status(self):
        return {"installed": self.pawnio_installed(), "bundled": bool(self._pawnio_setup()), "admin": is_admin()}

    def pawnio_install(self):
        """Instala o PawnIO que vem junto do SysPulse (instalador oficial, assinado, sem modificação)."""
        if self.pawnio_installed():
            return {"ok": True, "msg": "O PawnIO já está instalado."}
        if not is_admin():
            return {"ok": False, "msg": "Requer administrador para instalar o driver de temperatura."}
        setup = self._pawnio_setup()
        if not setup:
            return {"ok": False, "msg": "O instalador do PawnIO não veio junto desta cópia do SysPulse."}
        try:
            r = subprocess.run([setup, "-install", "-silent"], capture_output=True, stdin=subprocess.DEVNULL,
                               timeout=120, creationflags=CREATE_NO_WINDOW)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": "Falha ao instalar o PawnIO: %s" % e}
        if not self.pawnio_installed():
            return {"ok": False, "msg": "O PawnIO não foi instalado (código %s)." % r.returncode}
        # recarrega os sensores para a temperatura da CPU aparecer sem reabrir o app
        hub = getattr(self, "sensor_hub", None)
        if hub is not None:
            try:
                hub.stop(timeout=2.0)
                hub.start()
            except Exception:
                pass
        return {"ok": True, "msg": "Driver PawnIO instalado: a temperatura da CPU já pode ser lida."}

    def _profile_autoapply(self):
        try:
            if not is_admin():
                return
            # 1) driver da temperatura (PC novo)
            if not self.pawnio_installed() and self._pawnio_setup():
                r = self.pawnio_install()
                self._pawnio_result = r
            if not self._adv:
                return
            data = self._adv.profile_pending()
            if data:
                self._profile_apply_data(data)
        except Exception as e:  # noqa: BLE001
            self._profile_result = {"ok": False, "msg": "Perfil não aplicado: %s" % e, "t": time.time()}

    _pawnio_result = None

    def profile_status(self):
        res = self._profile_result
        pw = self._pawnio_result
        if pw and res:
            res = dict(res, msg=res["msg"] + (" " + pw["msg"] if pw.get("ok") else ""))
        elif pw and not res:
            res = pw
        return {"result": res, "file": self._adv.profile_find() if self._adv else None}

    def profile_export(self):
        if not self._adv:
            return {"ok": False, "msg": "Ajustes avançados indisponíveis."}
        return self._adv.profile_export()

    def profile_import(self):
        """Escolhe um perfil.json e aplica neste PC."""
        if not self._adv:
            return {"ok": False, "msg": "Ajustes avançados indisponíveis."}
        if not is_admin():
            return {"ok": False, "msg": "Requer administrador para aplicar os ajustes."}
        try:
            import webview
            res = self.window.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=False,
                                                 file_types=("Perfil do SysPulse (*.json)",))
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": "Não foi possível abrir a janela de arquivos: %s" % e}
        if not res:
            return {"ok": False, "cancelled": True, "msg": "Nenhum arquivo escolhido."}
        try:
            data = self._adv.profile_read(res[0] if isinstance(res, (list, tuple)) else res)
            return self._profile_apply_data(data)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": "Perfil não aplicado: %s" % e}

    # ---- iniciar com o Windows + manter os ajustes ligados ---------------------------
    _TASK = "SysPulse"

    def _task_cmd(self):
        if getattr(sys, "frozen", False):
            return sys.executable, "--startup"
        exe = sys.executable.replace("python.exe", "pythonw.exe")
        if not os.path.exists(exe):
            exe = sys.executable
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
        return exe, f'"{script}" --startup'

    def _task_exists(self):
        _root, sys32 = self._system32()
        try:
            r = subprocess.run([os.path.join(sys32, "schtasks.exe"), "/query", "/tn", self._TASK],
                               capture_output=True, stdin=subprocess.DEVNULL, timeout=10,
                               creationflags=CREATE_NO_WINDOW)
            return r.returncode == 0
        except Exception:
            return False

    def autostart_status(self):
        keep = bool(self._adv.keep_on()) if self._adv else False
        ids = self._adv.keep_ids() if self._adv else []
        rep = self._adv.reapply_status() if self._adv else {}
        return {"task": self._task_exists(), "keep": keep, "count": len(ids), "admin": is_admin(),
                "last": rep.get("msg", "")}

    def autostart_set(self, on):
        """Liga: tarefa agendada no logon (como administrador, janela minimizada, sem limite de
        tempo e também na bateria) + reaplicar os ajustes ligados e o timer 0,5 ms ao abrir."""
        on = bool(on)
        if not is_admin():
            return {"ok": False, "msg": "Requer administrador. Clique no selo “Usuário padrão” no topo "
                                         "para reabrir como administrador e tente de novo."}
        _root, sys32 = self._system32()
        schtasks = os.path.join(sys32, "schtasks.exe")
        if on:
            exe, args = self._task_cmd()
            import getpass
            from xml.sax.saxutils import escape as _x
            user = os.environ.get("USERDOMAIN", "") + "\\" + getpass.getuser() if os.environ.get("USERDOMAIN") \
                else getpass.getuser()
            xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Abre o SysPulse ao entrar no Windows e mantém os ajustes ligados.</Description></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{_x(user)}</UserId><Delay>PT15S</Delay></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{_x(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author"><Exec><Command>{_x(exe)}</Command><Arguments>{_x(args)}</Arguments><WorkingDirectory>{_x(os.path.dirname(exe) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__)))}</WorkingDirectory></Exec></Actions>
</Task>"""
            import tempfile
            fd, tmp = tempfile.mkstemp(suffix=".xml")
            try:
                with os.fdopen(fd, "w", encoding="utf-16") as f:
                    f.write(xml)
                r = subprocess.run([schtasks, "/create", "/tn", self._TASK, "/xml", tmp, "/f"],
                                   capture_output=True, stdin=subprocess.DEVNULL, timeout=20,
                                   creationflags=CREATE_NO_WINDOW)
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            if r.returncode != 0:
                txt = (r.stdout or b"").decode("cp850", "replace") + (r.stderr or b"").decode("cp850", "replace")
                return {"ok": False, "msg": "Não foi possível criar a tarefa de início: " + txt.strip()[:200]}
            k = self._adv.keep_set(True) if self._adv else {"ok": True, "count": 0}
            return {"ok": True, "task": True, "keep": True,
                    "msg": "O SysPulse vai abrir minimizado ao entrar no Windows e reaplicar "
                           f"{k.get('count', 0)} ajustes e o timer de 0,5 ms."}
        subprocess.run([schtasks, "/delete", "/tn", self._TASK, "/f"], capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=20, creationflags=CREATE_NO_WINDOW)
        if self._adv:
            self._adv.keep_set(False)
        return {"ok": True, "task": False, "keep": False,
                "msg": "O SysPulse não abre mais com o Windows. Os ajustes continuam aplicados."}
    def adv_create_restore_point(self): return self._advcall("create_restore_point")
    def adv_diagnostics(self): return self._advcall("diagnostics")
    def adv_msi_set(self, instance, on): return self._advcall("msi_set", instance, on)
    def adv_appx_list(self): return self._adv.appx_list() if self._adv else []
    def adv_appx_remove(self, id): return self._advcall("appx_remove", id)
    def adv_open_tool(self, id): return self._advcall("open_tool", id)
    def adv_timer_measure(self): return self._advcall("timer_measure")
    def adv_timer_autostart(self, on): return self._advcall("timer_autostart", on)

    # ---- saúde dos SSDs/HDs (S.M.A.R.T.) --------------------------------------------
    _dh = None

    def disk_health(self, refresh=False):
        try:
            if self._dh is None:
                from diskhealth import DiskHealth
                self._dh = DiskHealth()
            return self._dh.read(0 if refresh else 60)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": "Não foi possível ler a saúde dos discos: %s" % e, "disks": [], "admin": is_admin()}

    # ---- teste de velocidade da internet -------------------------------------------
    _speed = None

    def _speedtest(self):
        if self._speed is None:
            from speedtest import SpeedTest
            self._speed = SpeedTest()
        return self._speed

    def speed_start(self):
        try:
            return self._speedtest().start()
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": "Teste indisponível: %s" % e}

    def speed_status(self):
        try:
            return self._speedtest().status()
        except Exception as e:  # noqa: BLE001
            return {"running": False, "phase": "error", "error": str(e), "history": [], "samples": []}

    def speed_cancel(self):
        try:
            return self._speedtest().cancel()
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": str(e)}

    # ---- análise / sugestões ------------------------------------------------
    def advisor_status(self):
        if not self.advisor:
            return {"running": False, "progress": 0, "phase": "", "started": None, "finished": None,
                    "score": None, "grade": None, "summary": "Análise indisponível", "categories": [],
                    "items": [], "counts": {"critical": 0, "warning": 0, "info": 0, "ok": 0},
                    "error": "Análise indisponível"}
        return self.advisor.status()

    def advisor_rerun(self):
        if not self.advisor and Advisor is not None:
            try:
                self.advisor = Advisor(self, delay=0)
                self.advisor.start()
                return {"ok": True}
            except Exception:
                self.advisor = None
        return self.advisor.rerun() if self.advisor else {"ok": False, "msg": "Análise indisponível"}

    # ---- benchmark / estresse -----------------------------------------------
    _NO_BENCH = {"ok": False, "msg": "Benchmark indisponível"}

    def bench_list(self):
        return self.bench.bench_list() if self.bench else []

    def bench_start(self, id, opts=None):
        return self.bench.bench_start(id, opts or {}) if self.bench else dict(self._NO_BENCH)

    def bench_status(self):
        if not self.bench:
            return {"running": False, "id": None, "step": 0, "phase": "", "progress": 0, "eta_s": None,
                    "live": {}, "result": None, "error": "Benchmark indisponível"}
        return self.bench.bench_status()

    def bench_cancel(self):
        return self.bench.bench_cancel() if self.bench else dict(self._NO_BENCH)

    def bench_history(self, id=None):
        return self.bench.bench_history(id) if self.bench else []

    def bench_save_result(self, result):
        return self.bench.bench_save_result(result) if self.bench else {"ok": False}

    def bench_clear_history(self):
        return self.bench.bench_clear_history() if self.bench else {"ok": False}

    def disk_drives(self):
        return self.bench.disk_drives() if self.bench else []

    def stress_start(self, opts=None):
        return self.bench.stress_start(opts or {}) if self.bench else dict(self._NO_BENCH)

    def stress_status(self):
        if not self.bench:
            return {"running": False, "elapsed_s": 0, "remaining_s": 0, "threads": 0, "targets": [], "stopped_reason": None}
        return self.bench.stress_status()

    def stress_stop(self):
        return self.bench.stress_stop() if self.bench else dict(self._NO_BENCH)

    # ---- sensores / temperaturas -----------------------------------------
    def sensors(self):
        if not self.sensor_hub:
            return {"interval": 2, "cpu_temp_available": False, "sources": [], "sensors": [], "alerts": []}
        return self.sensor_hub.sensors()

    def sensor_history(self, ids=None, seconds=300):
        return self.sensor_hub.sensor_history(ids, seconds) if self.sensor_hub else {"t": [], "series": {}}

    def sensor_set_thresholds(self, id, warn=None, crit=None):
        if not self.sensor_hub:
            return {"ok": False, "msg": "Sensores indisponíveis"}
        return self.sensor_hub.sensor_set_thresholds(id, warn, crit)

    def sensor_reset_minmax(self):
        return self.sensor_hub.sensor_reset_minmax() if self.sensor_hub else {"ok": False, "msg": "Sensores indisponíveis"}

    def lhm_status(self):
        if not self.sensor_hub:
            return {"available": False, "dll": None, "msg": "Sensores indisponíveis"}
        return self.sensor_hub.lhm_status()

    # ---- ajustes de boot / extras (derivados dos scripts do usuário) --------
    def boot_tweaks(self):
        return tweaks.boot_tweaks_status(is_admin())

    def boot_tweak_set(self, tweak_id, enable):
        if not is_admin():
            return {"ok": False, "msg": "Execute como administrador para alterar o boot."}
        return tweaks.boot_tweak_set(tweak_id, bool(enable))

    def boot_tweaks_apply_safe(self):
        """Aplica todos os ajustes de risco baixo de uma vez."""
        if not is_admin():
            return {"ok": False, "msg": "Execute como administrador para alterar o boot."}
        done, fail = 0, []
        for t in tweaks.BOOT_TWEAKS:
            if t["risk"] != "low":
                continue
            r = tweaks.boot_tweak_set(t["id"], True)
            if r["ok"]:
                done += 1
            else:
                fail.append(t["label"])
        msg = f"{done} ajustes aplicados. Reinicie para ter efeito."
        if fail:
            msg += " Falharam: " + ", ".join(fail)
        return {"ok": not fail, "msg": msg}

    def close_browsers(self):
        return tweaks.close_browsers()

    def clear_print_queue(self):
        if not is_admin():
            return {"ok": False, "msg": "Execute como administrador."}
        return tweaks.clear_print_queue()

    def power_action(self, action):
        if action not in ("sleep", "restart", "shutdown", "lock"):
            return {"ok": False, "msg": "Ação inválida"}
        _root, sys32 = self._system32()
        if action == "sleep":
            # SetSuspendState(hibernar=False, forçar=False, desativar eventos de despertar=False).
            # Numa thread: a chamada só retorna quando o PC acorda.
            def _sleep():
                time.sleep(0.3)
                ctypes.windll.powrprof.SetSuspendState(False, False, False)
            threading.Thread(target=_sleep, daemon=True).start()
        elif action == "lock":
            ctypes.windll.user32.LockWorkStation()
        else:
            flag = "/r" if action == "restart" else "/s"
            subprocess.Popen([os.path.join(sys32, "shutdown.exe"), flag, "/t", "10"], creationflags=CREATE_NO_WINDOW)
            return {"ok": True, "msg": ("Reiniciando" if action == "restart" else "Desligando") +
                    " em 10 s. Salve o que estiver aberto."}
        return {"ok": True, "msg": "Comando enviado."}

    def power_cancel(self):
        """Cancela um reinício/desligamento agendado (shutdown /a)."""
        try:
            _root, sys32 = self._system32()
            r = subprocess.run([os.path.join(sys32, "shutdown.exe"), "/a"], capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=10, creationflags=CREATE_NO_WINDOW)
            if r.returncode == 0:
                return {"ok": True, "msg": "Desligamento cancelado."}
            return {"ok": False, "msg": "Não havia desligamento agendado para cancelar."}
        except Exception as e:
            return {"ok": False, "msg": f"Não foi possível cancelar: {e}"}

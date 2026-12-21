# -*- coding: utf-8 -*-
"""SysPulse - benchmarks e teste de estresse (CONTRACT.md, ADENDO 2 > Benchmark).

`BenchRunner` executa um teste por vez numa thread de fundo; a interface consulta
`bench_status()` (fase em pt-BR, progresso 0..1, ETA e números ao vivo).

Testes
------
cpu_single  1 processo filho, 3 kernels de ~4 s: SHA-256 (MB/s), zlib nível 6 (MB/s,
            bytes de entrada) e laço de inteiros em Python puro (Mops/s, 5 ops/iteração).
cpu_multi   os mesmos kernels em N = núcleos lógicos processos (multiprocessing 'spawn'),
            todos ao mesmo tempo (janelas sincronizadas por perf_counter/QPC, que é global
            no Windows); vazão agregada + `scaling` = média geométrica(multi/single).
ram_bw      dois buffers de 512 MB (VirtualAlloc), uma thread por núcleo físico (ctypes
            libera o GIL): cópia = memmove (bytes contados 1x), escrita = memset,
            leitura = memcmp de dois buffers iguais (lê 2x o tamanho). Melhor de 3 passadas.
disk_seq    arquivo sem cache (FILE_FLAG_NO_BUFFERING|WRITE_THROUGH), blocos de 1 MiB.
disk_rand   4 KiB aleatório QD1, ~8 s leitura + ~8 s escrita.
suite       cpu_single -> cpu_multi -> ram_bw -> disk_seq -> disk_rand (unidade do sistema,
            512 MB); cada sub-resultado é salvo e um RESULT combinado é gerado.
gpu_webgl   roda na interface; chega por bench_save_result().

Unidades: MB = 10^6 bytes, GB = 10^9 bytes.

Fórmulas de pontuação (todas arredondadas para int)
---------------------------------------------------
cpu_single / cpu_multi:
    score = 500 * cbrt( (sha_mbs/100) * (zlib_mbs/2.5) * (int_mops/5) )
    (máquina de referência = 500 pontos: SHA-256 100 MB/s, zlib 2,5 MB/s, 5 Mops/s;
     no multi usa-se a vazão agregada, logo score_multi ~ score_single * scaling)
ram_bw:     score = 100 * cbrt(read_gbs * write_gbs * copy_gbs)
disk_seq:   score = 5 * sqrt(read_mbs * write_mbs)
disk_rand:  score = sqrt(read_iops * write_iops) / 4
suite:      score = 0.25*cpu_single + 0.05*cpu_multi + 0.20*ram_bw
                    + 0.25*disk_seq + 0.25*disk_rand
            (cpu_multi tem peso pequeno porque sua escala é ~N vezes maior)

Notas para o executável congelado (PyInstaller): os processos filhos usam o contexto
'spawn' e importam este módulo pelo nome `bench`; app.py precisa chamar
`multiprocessing.freeze_support()` logo no início do bloco `if __name__ == "__main__":`.
Todos os filhos entram num Job Object com KILL_ON_JOB_CLOSE (morrem junto com o app,
mesmo se ele for finalizado à força) e também são encerrados via atexit.
"""
import os
import sys
import time
import math
import json
import zlib
import random
import shutil
import hashlib
import tempfile
import threading
import uuid
import atexit
import subprocess
import ctypes
import ctypes.wintypes as wt
import multiprocessing as mp

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None

_CTX = mp.get_context("spawn")
CREATE_NO_WINDOW = 0x08000000
MB = 1_000_000
MiB = 1 << 20

# ---------------------------------------------------------------------------
# Catálogo
# ---------------------------------------------------------------------------
TESTS = [
    {"id": "cpu_single", "name": "CPU – 1 núcleo", "kind": "cpu", "est_s": 15, "needs": [],
     "desc": "SHA-256, compressão zlib e laço de inteiros em um único processo."},
    {"id": "cpu_multi", "name": "CPU – todos os núcleos", "kind": "cpu", "est_s": 20, "needs": [],
     "desc": "Os mesmos testes em um processo por núcleo lógico; mede vazão total e escalonamento."},
    {"id": "ram_bw", "name": "Memória RAM – largura de banda", "kind": "ram", "est_s": 10, "needs": [],
     "desc": "Leitura, escrita e cópia em buffers de 512 MB, uma thread por núcleo físico."},
    {"id": "disk_seq", "name": "Disco – sequencial", "kind": "disk", "est_s": 12, "needs": ["drive", "size_mb"],
     "desc": "Gravação e leitura sequencial sem cache do Windows, blocos de 1 MB."},
    {"id": "disk_rand", "name": "Disco – aleatório 4K", "kind": "disk", "est_s": 22, "needs": ["drive", "size_mb"],
     "desc": "Leitura e gravação aleatória de 4 KB, fila 1 (QD1), ~8 s cada."},
    {"id": "gpu_webgl", "name": "GPU – WebGL", "kind": "gpu", "est_s": 20, "needs": [],
     "desc": "Renderização WebGL executada pela interface (mede FPS e GFLOPS estimados)."},
    {"id": "suite", "name": "Suíte completa", "kind": "suite", "est_s": 75, "needs": [],
     "desc": "CPU (1 núcleo), CPU (todos os núcleos), RAM, disco sequencial e aleatório (unidade do sistema, "
             "512 MB)."},
]
_BY_ID = {t["id"]: t for t in TESTS}
SUITE_ORDER = ["cpu_single", "cpu_multi", "ram_bw", "disk_seq", "disk_rand"]
SUITE_WEIGHTS = {"cpu_single": 0.25, "cpu_multi": 0.05, "ram_bw": 0.20, "disk_seq": 0.25, "disk_rand": 0.25}

CPU_SINGLE_DUR = 4.0       # s por kernel
CPU_MULTI_DUR = 5.0
CPU_REF_DUR = 2.0          # referência rápida de 1 núcleo quando não há cpu_single no histórico
INT_CHUNK = 100_000        # iterações por unidade do laço de inteiros
INT_OPS_PER_ITER = 5       # mul, add, shift, xor, and
RAM_PASS_S = 1.0
RAM_PASSES = 3
RAND_DUR = 8.0
DISK_BLOCK = MiB
HISTORY_MAX = 200
BENCH_FILE_PREFIX = "SysPulseBench-"   # + uuid4 + ".tmp": nome imprevisível, criado com CREATE_NEW
STRESS_NO_TEMP_MAX_MIN = 10.0          # sem sensor de temperatura da CPU o estresse é limitado a 10 min


def _plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


def _fmt_min(minutes):
    """1.5 -> '1,5' (vírgula decimal)."""
    return f"{minutes:g}".replace(".", ",")

KERNEL_LABELS = ["SHA-256", "Compressão zlib", "Laço de inteiros (Python)"]
KERNEL_KEYS = ["sha_mbs", "zlib_mbs", "int_mops"]
KERNEL_UNITS = ["MB/s", "MB/s", "Mops/s"]


def cpu_score(sha_mbs, zlib_mbs, int_mops):
    v = (max(sha_mbs, 1e-9) / 100.0) * (max(zlib_mbs, 1e-9) / 2.5) * (max(int_mops, 1e-9) / 5.0)
    return int(round(500.0 * v ** (1.0 / 3.0)))


def ram_score(read_gbs, write_gbs, copy_gbs):
    return int(round(100.0 * (max(read_gbs, 1e-9) * max(write_gbs, 1e-9) * max(copy_gbs, 1e-9)) ** (1.0 / 3.0)))


def disk_seq_score(read_mbs, write_mbs):
    return int(round(5.0 * math.sqrt(max(read_mbs, 0.0) * max(write_mbs, 0.0))))


def disk_rand_score(read_iops, write_iops):
    return int(round(math.sqrt(max(read_iops, 0.0) * max(write_iops, 0.0)) / 4.0))


def suite_score(scores):
    return int(round(sum(SUITE_WEIGHTS[k] * float(scores.get(k, 0) or 0) for k in SUITE_WEIGHTS)))


# ---------------------------------------------------------------------------
# Win32 (instância PRÓPRIA de kernel32: não mexe nos argtypes de ctypes.windll.kernel32,
# que outros módulos do app compartilham)
# ---------------------------------------------------------------------------
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_INVALID = ctypes.c_void_p(-1).value


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                ("Offset", wt.DWORD), ("OffsetHigh", wt.DWORD), ("hEvent", wt.HANDLE)]


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in
                ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                 "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def _bind(name, argtypes, restype):
    f = getattr(_k32, name)
    f.argtypes = argtypes
    f.restype = restype
    return f


_CreateFileW = _bind("CreateFileW", [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE], wt.HANDLE)
_ReadFile = _bind("ReadFile", [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(_OVERLAPPED)], wt.BOOL)
_WriteFile = _bind("WriteFile", [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(_OVERLAPPED)], wt.BOOL)
_CloseHandle = _bind("CloseHandle", [wt.HANDLE], wt.BOOL)
_VirtualAlloc = _bind("VirtualAlloc", [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD], ctypes.c_void_p)
_VirtualFree = _bind("VirtualFree", [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD], wt.BOOL)
_GetDiskFreeSpaceW = _bind("GetDiskFreeSpaceW", [wt.LPCWSTR, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD),
                                                 ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)], wt.BOOL)
_GetVolumeInformationW = _bind("GetVolumeInformationW", [wt.LPCWSTR, wt.LPWSTR, wt.DWORD, ctypes.c_void_p, ctypes.c_void_p,
                                                         ctypes.c_void_p, wt.LPWSTR, wt.DWORD], wt.BOOL)
_DeviceIoControl = _bind("DeviceIoControl", [wt.HANDLE, wt.DWORD, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD,
                                             ctypes.POINTER(wt.DWORD), ctypes.c_void_p], wt.BOOL)
_CreateJobObjectW = _bind("CreateJobObjectW", [ctypes.c_void_p, wt.LPCWSTR], wt.HANDLE)
_SetInformationJobObject = _bind("SetInformationJobObject", [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD], wt.BOOL)
_AssignProcessToJobObject = _bind("AssignProcessToJobObject", [wt.HANDLE, wt.HANDLE], wt.BOOL)
_OpenProcess = _bind("OpenProcess", [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE)
_GetCurrentProcess = _bind("GetCurrentProcess", [], wt.HANDLE)
_SetPriorityClass = _bind("SetPriorityClass", [wt.HANDLE, wt.DWORD], wt.BOOL)

MEM_COMMIT_RESERVE = 0x3000
MEM_RELEASE = 0x8000
PAGE_READWRITE = 0x04


def _valloc(n):
    p = _VirtualAlloc(None, n, MEM_COMMIT_RESERVE, PAGE_READWRITE)
    if not p:
        raise MemoryError(f"VirtualAlloc({n}) falhou")
    return p


def _vfree(p):
    if p:
        _VirtualFree(p, 0, MEM_RELEASE)


def _memcmp_fn():
    """memcmp que libera o GIL; vcruntime/ucrt são vetorizados (~12 GB/s numa thread)."""
    for lib in ("vcruntime140", "ucrtbase", "msvcrt"):
        try:
            f = getattr(ctypes.CDLL(lib), "memcmp")
            f.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
            f.restype = ctypes.c_int
            return f
        except Exception:
            continue
    f = ctypes.WinDLL("ntdll").RtlCompareMemory
    f.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
    f.restype = ctypes.c_size_t
    return f


# ---------------------------------------------------------------------------
# Processos filhos: rastreio, Job Object e limpeza
# ---------------------------------------------------------------------------
_CHILDREN = set()
_CHILD_LOCK = threading.Lock()
_JOB = None


def _job_handle():
    global _JOB
    if _JOB is None:
        try:
            h = _CreateJobObjectW(None, None)
            if h:
                info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
                info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                _SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info))
                _JOB = h
            else:
                _JOB = 0
        except Exception:
            _JOB = 0
    return _JOB


def _track(p):
    with _CHILD_LOCK:
        _CHILDREN.add(p)
    try:
        job = _job_handle()
        if job and p.pid:
            hp = _OpenProcess(0x0100 | 0x0001, False, p.pid)  # SET_QUOTA | TERMINATE
            if hp:
                _AssignProcessToJobObject(job, hp)
                _CloseHandle(hp)
    except Exception:
        pass


def _reap(procs, grace=1.5):
    """Espera os processos saírem sozinhos; termina à força os que sobrarem."""
    end = time.monotonic() + grace
    for p in procs:
        try:
            p.join(max(0.0, end - time.monotonic()))
        except Exception:
            pass
    for p in procs:
        try:
            if p.is_alive():
                p.terminate()
                p.join(1.0)
            if p.is_alive() and psutil:
                psutil.Process(p.pid).kill()
                p.join(1.0)
        except Exception:
            pass
        with _CHILD_LOCK:
            _CHILDREN.discard(p)
        try:
            p.close()
        except Exception:
            pass


def _kill_all_children():
    with _CHILD_LOCK:
        procs = list(_CHILDREN)
    for p in procs:
        try:
            if p.is_alive():
                p.terminate()
        except Exception:
            pass
    _reap(procs, grace=0.5)


atexit.register(_kill_all_children)


# ---------------------------------------------------------------------------
# Kernels / workers (nível de módulo para o 'spawn' conseguir importar)
# ---------------------------------------------------------------------------
def _make_hash_buf(n):
    return random.Random(0x5EED).randbytes(n)


def _make_zlib_buf(n):
    """Dados semi-compressíveis determinísticos (razão ~0,53): blocos de 48 KiB de
    'texto' com vocabulário sintético intercalados com 16 KiB de bytes aleatórios."""
    rng = random.Random(12345)
    syl = [b"ka", b"ro", b"te", b"ni", b"su", b"ma", b"lo", b"vi", b"de", b"pa", b"qu", b"ex", b"an", b"or", b"is"]
    vocab = [b"".join(rng.choices(syl, k=rng.randint(1, 4))) for _ in range(3000)]
    text = b" ".join(rng.choices(vocab, k=200_000))[:MiB]
    noise = rng.randbytes(MiB)
    out = bytearray()
    while len(out) < n:
        o = rng.randrange(0, len(text) - 49152)
        out += text[o:o + 49152]
        o = rng.randrange(0, len(noise) - 16384)
        out += noise[o:o + 16384]
    return bytes(out[:n])


def _int_chunk(n):
    x = 0
    for i in range(n):
        x = ((x + i * 7) ^ (i >> 3)) & 0xFFFFFFFF
    return x


def _parent_alive():
    try:
        pp = mp.parent_process()
        return pp is None or pp.is_alive()
    except Exception:
        return True


_SLOTS = 8  # por worker: [pronto, qtd0, t0, qtd1, t1, qtd2, t2, concluído]


def _cpu_worker(idx, sha_bytes, zlib_bytes, dur, cancel, start, state):
    """Executa os 3 kernels em janelas [start + k*dur, start + (k+1)*dur)."""
    base = idx * _SLOTS
    hb = _make_hash_buf(sha_bytes)
    zb = _make_zlib_buf(zlib_bytes)
    state[base] = 1.0
    last_pc = time.perf_counter()
    while start.value <= 0:
        if cancel.wait(0.01):
            return
        if time.perf_counter() - last_pc > 1.0:
            last_pc = time.perf_counter()
            if not _parent_alive():
                return
    t0 = start.value
    hmv, zmv = memoryview(hb), memoryview(zb)
    for k in range(3):
        ks = t0 + k * dur
        w = ks - time.perf_counter()
        if w > 0 and cancel.wait(w):
            return
        if not _parent_alive():
            return
        ke = ks + dur
        s = time.perf_counter()
        amt = 0.0
        if k == 0:
            h = hashlib.sha256()
            pos, chunk, n = 0, 4 * MiB, len(hb)
            while True:
                h.update(hmv[pos:pos + chunk])
                amt += min(chunk, n - pos) / MB
                pos += chunk
                if pos >= n:
                    pos = 0
                now = time.perf_counter()
                state[base + 1] = amt
                state[base + 2] = now - s
                if now >= ke or cancel.is_set():
                    break
            h.digest()
        elif k == 1:
            co = zlib.compressobj(6)
            pos, chunk, n = 0, MiB, len(zb)
            while True:
                co.compress(zmv[pos:pos + chunk])
                amt += min(chunk, n - pos) / MB
                pos += chunk
                if pos >= n:
                    co.flush()
                    co = zlib.compressobj(6)
                    pos = 0
                now = time.perf_counter()
                state[base + 3] = amt
                state[base + 4] = now - s
                if now >= ke or cancel.is_set():
                    break
        else:
            while True:
                _int_chunk(INT_CHUNK)
                amt += INT_CHUNK * INT_OPS_PER_ITER / 1e6
                now = time.perf_counter()
                state[base + 5] = amt
                state[base + 6] = now - s
                if now >= ke or cancel.is_set():
                    break
        if cancel.is_set():
            return
    state[base + 7] = 1.0


def _stress_worker(mode, ram_bytes, stop, deadline):
    """mode 'cpu': SHA-256 + inteiros sem parar; 'ram': memmove contínuo num buffer grande.
    Sai sozinho em `deadline` (perf_counter) + 5 s, se o pai sumir ou se `stop` for sinalizado."""
    try:
        _SetPriorityClass(_GetCurrentProcess(), 0x4000)  # BELOW_NORMAL: a interface continua fluida
    except Exception:
        pass
    hard_end = deadline + 5.0
    last = time.perf_counter()
    if mode == "ram":
        half = max(16 * MiB, (ram_bytes // 2) & ~(MiB - 1))
        a = b = None
        while a is None and half >= 16 * MiB:
            try:
                a = _valloc(half)
                b = _valloc(half)
            except MemoryError:
                _vfree(a)
                a = b = None
                half //= 2
        if a is None:
            return
        try:
            ctypes.memset(a, 0x5A, half)
            step = 64 * MiB
            while True:
                off = 0
                while off < half:
                    n = min(step, half - off)
                    ctypes.memmove(b + off, a + off, n)
                    ctypes.memmove(a + off, b + off, n)
                    off += n
                    now = time.perf_counter()
                    if now - last >= 0.25:
                        last = now
                        if stop.is_set() or now > hard_end or not _parent_alive():
                            return
        finally:
            _vfree(a)
            _vfree(b)
    else:
        buf = random.Random(7).randbytes(MiB)
        while True:
            hashlib.sha256(buf).digest()
            _int_chunk(50_000)
            now = time.perf_counter()
            if now - last >= 0.25:
                last = now
                if stop.is_set() or now > hard_end or not _parent_alive():
                    return


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
class _Cancelled(Exception):
    pass


class _BenchError(Exception):
    pass


def _geomean(vals):
    vals = [max(float(v), 1e-12) for v in vals]
    return math.exp(sum(math.log(v) for v in vals) / len(vals))


def _metric(value, unit, label):
    return {"value": value, "unit": unit, "label": label}


def _avail_ram():
    try:
        return psutil.virtual_memory().available
    except Exception:
        return 4 << 30


_MACHINE = None
_MACHINE_LOCK = threading.Lock()


def machine_info():
    global _MACHINE
    with _MACHINE_LOCK:
        if _MACHINE is not None:
            return dict(_MACHINE)
        cpu = ""
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                cpu = " ".join(str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).split())
        except Exception:
            cpu = ""
        ram_gb = 0
        try:  # memória instalada (32 GB), não a utilizável (~29,9 GB)
            kb = ctypes.c_ulonglong()
            if _k32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kb)):
                ram_gb = round(kb.value / (1 << 20))
        except Exception:
            pass
        if not ram_gb:
            try:
                ram_gb = round(psutil.virtual_memory().total / (1 << 30), 1)
            except Exception:
                ram_gb = 0
        gpu = ""
        try:  # NVML primeiro (sem abrir processo); nvidia-smi só se a DLL faltar
            from gpu_fallback import get_nvml
            nv = get_nvml()
            g = nv.read() if nv is not None else None
            if g:
                gpu = str(g[0].get("name") or "")
        except Exception:
            gpu = ""
        if not gpu:
            try:
                smi = None
                for c in (shutil.which("nvidia-smi"), r"C:\Windows\System32\nvidia-smi.exe"):
                    if c and os.path.exists(c):
                        smi = c
                        break
                if smi:
                    r = subprocess.run([smi, "--query-gpu=name", "--format=csv,noheader"], capture_output=True,
                                       text=True, timeout=6, creationflags=CREATE_NO_WINDOW)
                    if r.returncode == 0:
                        gpu = (r.stdout.strip().splitlines() or [""])[0].strip()
            except Exception:
                gpu = ""
        _MACHINE = {"cpu": cpu, "ram_gb": ram_gb, "gpu": gpu}
        return dict(_MACHINE)


def _norm_root(drive):
    d = str(drive or "").strip()
    if not d:
        d = os.environ.get("SystemDrive", "C:")
    if len(d) >= 2 and d[1] == ":":
        return d[0].upper() + ":\\"
    raise _BenchError(f"Unidade inválida: {drive!r}")


def _bench_dir(root):
    sysd = (os.environ.get("SystemDrive", "C:")[:1] or "C").upper()
    if root[0] == sysd:
        return tempfile.gettempdir()
    return root


def _sector_size(root):
    spc, bps, nfc, tnc = wt.DWORD(), wt.DWORD(), wt.DWORD(), wt.DWORD()
    try:
        if _GetDiskFreeSpaceW(root, ctypes.byref(spc), ctypes.byref(bps), ctypes.byref(nfc), ctypes.byref(tnc)):
            return max(512, int(bps.value))
    except Exception:
        pass
    return 4096


def _media_type(root):
    """SSD/HDD via IOCTL_STORAGE_QUERY_PROPERTY(StorageDeviceSeekPenaltyProperty); não exige admin."""
    class Q(ctypes.Structure):
        _fields_ = [("PropertyId", wt.DWORD), ("QueryType", wt.DWORD), ("Extra", ctypes.c_ubyte * 4)]

    class D(ctypes.Structure):
        _fields_ = [("Version", wt.DWORD), ("Size", wt.DWORD), ("IncursSeekPenalty", ctypes.c_ubyte)]

    h = _CreateFileW("\\\\.\\" + root[:2], 0, 3, None, 3, 0, None)
    if not h or h == _INVALID:
        return "?"
    try:
        q, d, ret = Q(7, 0), D(), wt.DWORD()
        if _DeviceIoControl(h, 0x2D1400, ctypes.byref(q), ctypes.sizeof(q), ctypes.byref(d), ctypes.sizeof(d),
                            ctypes.byref(ret), None) and ret.value >= 9:
            return "HDD" if d.IncursSeekPenalty else "SSD"
    except Exception:
        pass
    finally:
        _CloseHandle(h)
    return "?"


# ---------------------------------------------------------------------------
# Arquivo de teste de disco (sem cache)
# ---------------------------------------------------------------------------
class _RawFile:
    GENERIC_RW = 0x80000000 | 0x40000000
    DELETE = 0x00010000
    # NO_BUFFERING|WRITE_THROUGH|DELETE_ON_CLOSE|NOT_INDEXED|OPEN_REPARSE_POINT
    FLAGS = 0x20000000 | 0x80000000 | 0x04000000 | 0x2000 | 0x00200000
    CREATE_NEW = 1  # falha se o nome já existir (arquivo, link ou junção plantados): sem corrida/redirecionamento

    def __init__(self, path):
        self.path = path
        self.h = None
        h = _CreateFileW(path, self.GENERIC_RW | self.DELETE, 0, None, self.CREATE_NEW, self.FLAGS, None)
        if not h or h == _INVALID:
            err = ctypes.get_last_error()
            raise _BenchError(f"Não foi possível criar o arquivo de teste em {os.path.dirname(path)} "
                              f"({ctypes.FormatError(err).strip()}).")
        self.h = h
        self.ov = _OVERLAPPED()
        self.n = wt.DWORD()

    def _io(self, fn, buf, size, offset, what):
        self.ov.Offset = offset & 0xFFFFFFFF
        self.ov.OffsetHigh = offset >> 32
        if not fn(self.h, buf, size, ctypes.byref(self.n), ctypes.byref(self.ov)):
            err = ctypes.get_last_error()
            raise _BenchError(f"Erro de {what} no disco: {ctypes.FormatError(err).strip()} (código {err}).")
        return self.n.value

    def write(self, buf, size, offset):
        return self._io(_WriteFile, buf, size, offset, "gravação")

    def read(self, buf, size, offset):
        return self._io(_ReadFile, buf, size, offset, "leitura")

    def close(self):
        if self.h:
            _CloseHandle(self.h)
            self.h = None
        try:
            if os.path.exists(self.path):
                os.remove(self.path)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# BenchRunner
# ---------------------------------------------------------------------------
class BenchRunner:
    def __init__(self, history_path=None):
        self._history_path = history_path
        self._lock = threading.RLock()
        self._hist_lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread = None
        self._probe = None
        self._temp_probe = None
        self._probe_t = 0.0
        self._st = self._blank_status()
        self._pbase, self._pspan, self._eta_after = 0.0, 1.0, 0.0
        # estresse
        self._s_lock = threading.RLock()
        self._s_stop = threading.Event()
        self._s_thread = None
        self._s = {"running": False, "elapsed_s": 0, "remaining_s": 0, "threads": 0, "targets": [],
                   "stopped_reason": None, "minutes": 0, "note": None}
        threading.Thread(target=machine_info, daemon=True).start()  # aquece o cache (NVML/registro)
        atexit.register(self._shutdown)

    # ---------------- sensores ----------------
    def set_sensor_probe(self, fn, cpu_temp=None):
        """fn() -> lista de (nome, valor, nível). Nível 'crit' interrompe estresse/benchmark.
        cpu_temp (opcional) -> callable() -> bool: há leitura de temperatura da CPU?"""
        self._probe = fn
        if cpu_temp is not None:
            self._temp_probe = cpu_temp

    def set_cpu_temp_probe(self, fn):
        """fn() -> bool. False limita o estresse a STRESS_NO_TEMP_MAX_MIN minutos."""
        self._temp_probe = fn

    def _cpu_temp_available(self):
        """True/False conforme a sonda; None se não há sonda (desconhecido)."""
        fn = self._temp_probe
        if not fn:
            return None
        try:
            return bool(fn())
        except Exception:
            return None

    def _crit_sensor(self):
        fn = self._probe
        if not fn:
            return None
        try:
            for item in fn() or []:
                name, value, level = item[0], item[1], item[2]
                if level == "crit":
                    return name, value
        except Exception:
            return None
        return None

    # ---------------- histórico ----------------
    def _hist_file(self):
        if self._history_path:
            return self._history_path
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "SysPulse", "bench_history.json")

    def _hist_load(self):
        p = self._hist_file()
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data = data.get("results", [])
            return [r for r in data if isinstance(r, dict) and r.get("id")] if isinstance(data, list) else []
        except FileNotFoundError:
            return []
        except Exception:
            try:  # arquivo corrompido: guarda uma cópia e recomeça
                os.replace(p, p + ".corrompido")
            except OSError:
                pass
            return []

    def _hist_write(self, items):
        p = self._hist_file()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items[-HISTORY_MAX:], f, ensure_ascii=False)
        os.replace(tmp, p)

    def _hist_append(self, result):
        with self._hist_lock:
            items = self._hist_load()
            items.append(result)
            try:
                self._hist_write(items)
            except Exception:
                pass

    def bench_history(self, id=None):
        with self._hist_lock:
            items = self._hist_load()
        if id:
            items = [r for r in items if r.get("id") == id]
        items.sort(key=lambda r: r.get("ts") or 0, reverse=True)
        return items

    def bench_clear_history(self):
        with self._hist_lock:
            try:
                self._hist_write([])
            except Exception:
                try:
                    os.remove(self._hist_file())
                except OSError:
                    pass
        return {"ok": True}

    def bench_save_result(self, result):
        if not isinstance(result, dict):
            return {"ok": False, "msg": "Resultado inválido"}
        rid = result.get("id")
        if rid not in _BY_ID:
            return {"ok": False, "msg": f"Teste desconhecido: {rid!r}"}
        try:
            score = int(round(float(result.get("score"))))
        except (TypeError, ValueError):
            return {"ok": False, "msg": "Pontuação inválida"}
        metrics_in = result.get("metrics") or {}
        if not isinstance(metrics_in, dict):
            return {"ok": False, "msg": "Métricas inválidas"}
        metrics = {}
        for k, v in metrics_in.items():
            if isinstance(v, dict) and "value" in v:
                val = v.get("value")
                metrics[str(k)] = _metric(val if isinstance(val, (int, float, str)) or val is None else str(val),
                                          str(v.get("unit") or ""), str(v.get("label") or k))
            elif isinstance(v, (int, float, str)) or v is None:
                metrics[str(k)] = _metric(v, "", str(k))
            else:
                return {"ok": False, "msg": f"Métrica inválida: {k}"}
        out = {
            "id": rid,
            "name": str(result.get("name") or _BY_ID[rid]["name"]),
            "score": score,
            "ts": float(result.get("ts") or time.time()),
            "duration_s": float(result.get("duration_s") or 0),
            "metrics": metrics,
            "machine": result.get("machine") if isinstance(result.get("machine"), dict) else machine_info(),
        }
        if isinstance(result.get("opts"), dict):
            out["opts"] = result["opts"]
        self._hist_append(out)
        return {"ok": True}

    # ---------------- discos ----------------
    def disk_drives(self):
        out = []
        try:
            parts = psutil.disk_partitions(all=False)
        except Exception:
            parts = []
        for p in parts:
            if "cdrom" in (p.opts or "") or not p.fstype:
                continue
            root = p.mountpoint
            try:
                u = psutil.disk_usage(root)
            except Exception:
                continue
            label = ""
            try:
                nb, fb = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
                if _GetVolumeInformationW(root, nb, 261, None, None, None, fb, 261):
                    label = nb.value
            except Exception:
                pass
            out.append({"mount": root, "label": label, "fs": p.fstype, "free": int(u.free),
                        "total": int(u.total), "media": _media_type(root)})
        return out

    # ---------------- API do benchmark ----------------
    def bench_list(self):
        return [dict(t, needs=list(t["needs"])) for t in TESTS]

    @staticmethod
    def _blank_status():
        return {"running": False, "id": None, "name": None, "step": 0, "steps": 0, "sub_id": None,
                "phase": "", "progress": 0.0, "eta_s": None, "live": {}, "result": None, "error": None,
                "started": None}

    def bench_status(self):
        with self._lock:
            st = dict(self._st)
            st["live"] = dict(st["live"])
        return st

    def _disk_opts(self, opts, default_size=1024):
        opts = opts or {}
        root = _norm_root(opts.get("drive"))
        if not os.path.exists(root):
            raise _BenchError(f"A unidade {root} não existe ou não está pronta.")
        try:
            size_mb = int(float(opts.get("size_mb") or default_size))
        except (TypeError, ValueError):
            size_mb = default_size
        size_mb = max(256, size_mb)
        d = _bench_dir(root)
        try:
            free = shutil.disk_usage(d).free
        except OSError as e:
            raise _BenchError(f"Não foi possível consultar o espaço livre de {root}: {e}")
        need = (size_mb + 512) * MiB
        if free < need:
            raise _BenchError(f"Espaço livre insuficiente em {root}: são necessários {size_mb + 512} MB "
                              f"(arquivo de {size_mb} MB + 512 MB de folga) e há {free // MiB} MB livres.")
        return {"drive": root, "size_mb": size_mb, "dir": d}

    def bench_start(self, id, opts=None):
        if id == "gpu_webgl":
            return {"ok": False, "msg": "executado pela interface"}
        if id not in _BY_ID:
            return {"ok": False, "msg": f"Teste desconhecido: {id}"}
        with self._lock:
            if self._st["running"]:
                return {"ok": False, "msg": "Já existe um benchmark em execução."}
            if self._s["running"]:
                return {"ok": False, "msg": "Pare o teste de estresse antes de iniciar um benchmark."}
            try:
                if id in ("disk_seq", "disk_rand"):
                    opts = self._disk_opts(opts)
                elif id == "suite":
                    opts = self._disk_opts({"drive": os.environ.get("SystemDrive", "C:"), "size_mb": 512})
                else:
                    opts = dict(opts or {})
            except _BenchError as e:
                return {"ok": False, "msg": str(e)}
            self._cancel.clear()
            st = self._blank_status()
            st.update(running=True, id=id, name=_BY_ID[id]["name"], phase="Preparando…",
                      eta_s=_BY_ID[id]["est_s"], started=time.time(),
                      steps=len(SUITE_ORDER) if id == "suite" else 1, step=1)
            self._st = st
            self._pbase, self._pspan, self._eta_after = 0.0, 1.0, 0.0
            self._thread = threading.Thread(target=self._job, args=(id, opts), name="bench-" + id, daemon=True)
            self._thread.start()
        return {"ok": True, "msg": f"{_BY_ID[id]['name']} iniciado"}

    def bench_cancel(self):
        t = self._thread
        if not (t and t.is_alive()):
            return {"ok": False, "msg": "Nenhum benchmark em execução."}
        self._cancel.set()
        with self._lock:
            self._st["phase"] = "Cancelando…"
        t.join(3.0)
        return {"ok": True, "msg": "Benchmark cancelado."}

    # ---------------- infraestrutura do job ----------------
    def _upd(self, **kw):
        with self._lock:
            self._st.update(kw)

    def _progress(self, p, eta=None, phase=None, live=None):
        p = min(1.0, max(0.0, float(p)))
        with self._lock:
            self._st["progress"] = round(self._pbase + self._pspan * p, 4)
            if eta is not None:
                self._st["eta_s"] = round(max(0.0, eta) + self._eta_after, 1)
            if phase is not None:
                self._st["phase"] = phase
            if live is not None:
                self._st["live"] = live

    def _chk(self):
        if self._cancel.is_set():
            raise _Cancelled()
        now = time.monotonic()
        if self._probe and now - self._probe_t >= 2.0:
            self._probe_t = now
            c = self._crit_sensor()
            if c:
                raise _BenchError(f"Interrompido por segurança: {c[0]} atingiu nível crítico ({c[1]}).")

    def _job(self, id, opts):
        try:
            result = self._run_suite(opts) if id == "suite" else self._run_one(id, opts)
            self._hist_append(result)
            self._upd(running=False, result=result, progress=1.0, eta_s=0, phase="Concluído", error=None)
        except _Cancelled:
            self._upd(running=False, error="Cancelado pelo usuário.", phase="Cancelado", eta_s=None)
        except _BenchError as e:
            self._upd(running=False, error=str(e), phase="Erro", eta_s=None)
        except MemoryError:
            self._upd(running=False, error="Memória insuficiente para o teste.", phase="Erro", eta_s=None)
        except Exception as e:  # pragma: no cover - imprevisto
            self._upd(running=False, error=f"Falha inesperada: {e}", phase="Erro", eta_s=None)
        finally:
            with self._lock:
                if self._st.get("running"):
                    self._st["running"] = False

    def _result(self, id, score, metrics, t0, opts=None, name=None):
        r = {"id": id, "name": name or _BY_ID[id]["name"], "score": int(score), "ts": time.time(),
             "duration_s": round(time.time() - t0, 1), "metrics": metrics, "machine": machine_info()}
        if opts:
            r["opts"] = {k: opts[k] for k in ("drive", "size_mb") if k in opts}
        return r

    def _run_one(self, id, opts):
        return {"cpu_single": self._run_cpu_single, "cpu_multi": self._run_cpu_multi, "ram_bw": self._run_ram,
                "disk_seq": self._run_disk_seq, "disk_rand": self._run_disk_rand}[id](opts)

    def _run_suite(self, opts):
        t0 = time.time()
        ests = {"cpu_single": 15, "cpu_multi": 20, "ram_bw": 10, "disk_seq": 6, "disk_rand": 20}
        total = float(sum(ests.values()))
        scores, metrics, done = {}, {}, 0.0
        for i, sid in enumerate(SUITE_ORDER):
            self._chk()
            with self._lock:
                self._pbase = done / total
                self._pspan = ests[sid] / total
                self._eta_after = sum(ests[s] for s in SUITE_ORDER[i + 1:])
                self._st.update(step=i + 1, sub_id=sid, live={})
            r = self._run_one(sid, opts)
            self._hist_append(r)
            scores[sid] = r["score"]
            metrics[sid] = _metric(r["score"], "pts", _BY_ID[sid]["name"])
            done += ests[sid]
        self._pbase, self._pspan, self._eta_after = 0.0, 1.0, 0.0
        return self._result("suite", suite_score(scores), metrics, t0, opts)

    # ---------------- CPU ----------------
    def _cpu_pass(self, nproc, dur, sha_bytes, zlib_bytes, label, p0=0.0, p1=1.0):
        """Roda os 3 kernels em `nproc` processos; devolve vazões agregadas [sha, zlib, int]."""
        cancel = _CTX.Event()
        start = _CTX.Value("d", 0.0, lock=False)
        state = _CTX.Array("d", nproc * _SLOTS, lock=False)
        procs = []
        setup_est = 1.5 + 0.08 * nproc
        try:
            self._progress(p0, eta=setup_est + 3 * dur, phase=f"Iniciando {_plural(nproc, 'processo', 'processos')} de teste…")
            for i in range(nproc):
                p = _CTX.Process(target=_cpu_worker, args=(i, sha_bytes, zlib_bytes, dur, cancel, start, state),
                                 daemon=True, name=f"syspulse-bench-{i}")
                p.start()
                procs.append(p)
                _track(p)
                self._chk()
            ts = time.monotonic()
            while True:
                self._chk()
                ready = sum(1 for i in range(nproc) if state[i * _SLOTS] > 0)
                if ready == nproc:
                    break
                if any(p.exitcode is not None for p in procs):
                    raise _BenchError("Um processo de teste encerrou inesperadamente.")
                if time.monotonic() - ts > 120:
                    raise _BenchError("Tempo esgotado ao iniciar os processos de teste.")
                el = time.monotonic() - ts
                self._progress(p0 + (p1 - p0) * 0.1 * min(1.0, el / setup_est), eta=max(0.5, setup_est - el) + 3 * dur,
                               phase=f"Preparando dados em {_plural(nproc, 'processo', 'processos')} ({ready}/{nproc} prontos)…")
                time.sleep(0.05)
            t0 = time.perf_counter() + 0.2
            start.value = t0
            end = t0 + 3 * dur
            while True:
                self._chk()
                now = time.perf_counter()
                k = min(2, max(0, int((now - t0) // dur)))
                live = {"Processos": nproc, "Teste": KERNEL_LABELS[k]}
                for kk in range(3):
                    rate = 0.0
                    for i in range(nproc):
                        a, e = state[i * _SLOTS + 1 + 2 * kk], state[i * _SLOTS + 2 + 2 * kk]
                        if e > 0:
                            rate += a / e
                    if rate > 0:
                        live[f"{KERNEL_LABELS[kk]} ({KERNEL_UNITS[kk]})"] = round(rate, 1)
                frac = min(1.0, max(0.0, (now - t0) / (3 * dur)))
                self._progress(p0 + (p1 - p0) * (0.1 + 0.9 * frac), eta=max(0.0, end - now),
                               phase=f"{label}: {KERNEL_LABELS[k]}", live=live)
                if all(state[i * _SLOTS + 7] > 0 for i in range(nproc)):
                    break
                if any(p.exitcode not in (None, 0) for p in procs):
                    raise _BenchError("Um processo de teste encerrou inesperadamente.")
                if now > end + 30:
                    raise _BenchError("Tempo esgotado aguardando os processos de teste.")
                time.sleep(0.2)
            rates = []
            for kk in range(3):
                rates.append(sum(state[i * _SLOTS + 1 + 2 * kk] / state[i * _SLOTS + 2 + 2 * kk]
                                 for i in range(nproc) if state[i * _SLOTS + 2 + 2 * kk] > 0))
            return rates
        finally:
            cancel.set()
            _reap(procs)

    def _cpu_metrics(self, rates):
        return {KERNEL_KEYS[k]: _metric(round(rates[k], 2), KERNEL_UNITS[k], KERNEL_LABELS[k]) for k in range(3)}

    def _run_cpu_single(self, opts):
        t0 = time.time()
        self._upd(phase="CPU 1 núcleo: preparando…")
        rates = self._cpu_pass(1, CPU_SINGLE_DUR, 64 * MiB, 16 * MiB, "CPU 1 núcleo")
        return self._result("cpu_single", cpu_score(*rates), self._cpu_metrics(rates), t0)

    def _single_reference(self):
        cpu = machine_info().get("cpu")
        for r in self.bench_history("cpu_single"):
            m = r.get("metrics") or {}
            if (r.get("machine") or {}).get("cpu") == cpu and all(k in m for k in KERNEL_KEYS):
                try:
                    return [float(m[k]["value"]) for k in KERNEL_KEYS]
                except (TypeError, ValueError, KeyError):
                    continue
        return None

    def _run_cpu_multi(self, opts):
        t0 = time.time()
        n = (psutil.cpu_count(logical=True) if psutil else None) or os.cpu_count() or 1
        ref = self._single_reference()
        p_split = 0.0
        if ref is None:  # sem cpu_single no histórico: referência curta de 1 núcleo
            p_split = 0.25
            ref = self._cpu_pass(1, CPU_REF_DUR, 32 * MiB, 8 * MiB, "Referência 1 núcleo", 0.0, p_split)
        # buffers por processo: até 32 + 16 MB, limitados a 40% da RAM disponível
        per = max(4 * MiB, min(48 * MiB, int(_avail_ram() * 0.4 / n)))
        sha_b = max(2 * MiB, (per * 2 // 3) & ~(MiB - 1))
        zl_b = max(2 * MiB, (per // 3) & ~(MiB - 1))
        rates = self._cpu_pass(n, CPU_MULTI_DUR, sha_b, zl_b, f"CPU ({_plural(n, 'processo', 'processos')})", p_split, 1.0)
        metrics = self._cpu_metrics(rates)
        scaling = _geomean([rates[k] / max(ref[k], 1e-9) for k in range(3)])
        metrics["scaling"] = _metric(round(scaling, 2), "x", "Escalonamento (multi/single)")
        metrics["processes"] = _metric(n, "", "Processos")
        return self._result("cpu_multi", cpu_score(*rates), metrics, t0)

    # ---------------- RAM ----------------
    def _run_ram(self, opts):
        t0 = time.time()
        size = 512 * MiB
        avail = _avail_ram()
        if avail < 3 * (1 << 30):
            size = max(64 * MiB, (avail // 6) & ~(MiB - 1))
        nth = (psutil.cpu_count(logical=False) if psutil else None) or max(1, (os.cpu_count() or 2) // 2)
        nth = max(1, min(nth, 32))
        sl = (size // nth) & ~0xFFFF
        size = sl * nth
        a = b = None
        memcmp = _memcmp_fn()
        try:
            self._progress(0.0, eta=10, phase=f"Alocando 2 × {size // MiB} MB…")
            a = _valloc(size)
            b = _valloc(size)
            for off in range(0, size, 64 * MiB):  # toca todas as páginas antes de medir
                self._chk()
                n = min(64 * MiB, size - off)
                ctypes.memset(a + off, 0x11, n)
                ctypes.memset(b + off, 0x11, n)
            kernels = [
                ("read_gbs", "Leitura", lambda k: memcmp(a + k * sl, b + k * sl, sl), 2),
                ("write_gbs", "Escrita", lambda k: ctypes.memset(a + k * sl, 0x11, sl), 1),
                ("copy_gbs", "Cópia", lambda k: ctypes.memmove(b + k * sl, a + k * sl, sl), 1),
            ]
            total_passes = len(kernels) * RAM_PASSES
            best, live, done = {}, {"Threads": nth, "Buffer (MB)": size // MiB}, 0
            for key, label, op, mult in kernels:
                for _ in range(RAM_PASSES):
                    self._chk()
                    self._progress(0.05 + 0.95 * done / total_passes,
                                   eta=(total_passes - done) * (RAM_PASS_S + 0.05),
                                   phase=f"RAM: {label.lower()} ({nth} threads)", live=dict(live))
                    gbs = self._bw_pass(op, nth, sl * mult)
                    best[key] = max(best.get(key, 0.0), gbs)
                    live[f"{label} (GB/s)"] = round(best[key], 2)
                    done += 1
            self._progress(1.0, eta=0, live=dict(live))
        finally:
            _vfree(a)
            _vfree(b)
        metrics = {
            "read_gbs": _metric(round(best["read_gbs"], 2), "GB/s", "Leitura"),
            "write_gbs": _metric(round(best["write_gbs"], 2), "GB/s", "Escrita"),
            "copy_gbs": _metric(round(best["copy_gbs"], 2), "GB/s", "Cópia"),
            "threads": _metric(nth, "", "Threads"),
        }
        return self._result("ram_bw", ram_score(best["read_gbs"], best["write_gbs"], best["copy_gbs"]), metrics, t0)

    def _bw_pass(self, op, nth, bytes_per_op):
        counts = [0] * nth
        bar = threading.Barrier(nth + 1)
        cancel = self._cancel

        def w(k):
            try:
                bar.wait(10)
            except threading.BrokenBarrierError:
                return
            end = time.perf_counter() + RAM_PASS_S
            while time.perf_counter() < end and not cancel.is_set():
                op(k)
                counts[k] += 1

        ths = [threading.Thread(target=w, args=(k,), daemon=True) for k in range(nth)]
        for t in ths:
            t.start()
        bar.wait(10)
        s = time.perf_counter()
        for t in ths:
            t.join()
        e = time.perf_counter() - s
        self._chk()
        return sum(counts) * bytes_per_op / max(e, 1e-9) / 1e9

    # ---------------- Disco ----------------
    def _disk_open(self, opts):
        root = opts["drive"]
        sector = _sector_size(root)
        block = max(DISK_BLOCK, sector)
        size = (int(opts["size_mb"]) * MiB // block) * block
        path = os.path.join(opts["dir"], f"{BENCH_FILE_PREFIX}{uuid.uuid4().hex}.tmp")
        return _RawFile(path), root, sector, block, size

    def _seq(self, f, buf, block, size, write, p0, p1, label, live):
        done, s, last = 0, time.perf_counter(), 0.0
        while done < size:
            self._chk()
            n = (f.write if write else f.read)(buf, block, done)
            if n <= 0:
                break
            done += n
            now = time.perf_counter()
            if now - last > 0.2:
                last = now
                rate = done / MB / max(now - s, 1e-9)
                live[label] = round(rate, 1)
                frac = done / size
                eta = (size - done) / MB / max(rate, 1e-9)
                self._progress(p0 + (p1 - p0) * frac, eta=eta, live=dict(live))
        e = time.perf_counter() - s
        return done / MB / max(e, 1e-9)

    def _run_disk_seq(self, opts):
        t0 = time.time()
        f, root, sector, block, size = self._disk_open(opts)
        buf = None
        try:
            buf = _valloc(block)
            ctypes.memmove(buf, os.urandom(block), block)
            live = {"Unidade": root, "Tamanho (MB)": size // MiB}
            self._progress(0.0, phase=f"Disco {root}: gravação sequencial")
            w = self._seq(f, buf, block, size, True, 0.0, 0.5, "Gravação (MB/s)", live)
            live["Gravação (MB/s)"] = round(w, 1)
            self._progress(0.5, phase=f"Disco {root}: leitura sequencial", live=dict(live))
            r = self._seq(f, buf, block, size, False, 0.5, 1.0, "Leitura (MB/s)", live)
        finally:
            f.close()
            _vfree(buf)
        metrics = {"read_mbs": _metric(round(r, 1), "MB/s", "Leitura sequencial"),
                   "write_mbs": _metric(round(w, 1), "MB/s", "Gravação sequencial")}
        return self._result("disk_seq", disk_seq_score(r, w), metrics, t0, opts)

    def _run_disk_rand(self, opts):
        t0 = time.time()
        f, root, sector, block, size = self._disk_open(opts)
        io = max(4096, sector)
        rbuf = wbuf = None
        try:
            wbuf = _valloc(block)
            rbuf = _valloc(block)
            ctypes.memmove(wbuf, os.urandom(block), block)
            live = {"Unidade": root, "Tamanho (MB)": size // MiB}
            # 1) arquivo precisa ter dados reais (leituras em área não escrita não tocam o disco)
            self._progress(0.0, eta=2 * RAND_DUR + size / MB / 400, phase=f"Disco {root}: preparando arquivo de teste")
            self._seq(f, wbuf, block, size, True, 0.0, 0.2, "Preparo (MB/s)", live)
            live.pop("Preparo (MB/s)", None)
            nblocks = size // io
            rng = random.Random(42)
            res = {}
            for i, (key, write) in enumerate((("read", False), ("write", True))):
                p0 = 0.2 + 0.4 * i
                lbl = "Leitura" if not write else "Gravação"
                self._progress(p0, eta=RAND_DUR * (2 - i), phase=f"Disco {root}: {lbl.lower()} aleatória 4K (QD1)",
                               live=dict(live))
                fn = f.write if write else f.read
                cnt, s, last = 0, time.perf_counter(), time.perf_counter()
                end = s + RAND_DUR
                wslots = block // io
                while True:
                    off = rng.randrange(nblocks) * io
                    src = (wbuf + (cnt % wslots) * io) if write else rbuf
                    fn(src, io, off)
                    cnt += 1
                    if cnt & 15 == 0:
                        now = time.perf_counter()
                        if now >= end:
                            break
                        if now - last > 0.25:
                            last = now
                            self._chk()
                            iops = cnt / (now - s)
                            live[f"{lbl} (IOPS)"] = int(iops)
                            self._progress(p0 + 0.4 * (now - s) / RAND_DUR,
                                           eta=(end - now) + RAND_DUR * (1 - i), live=dict(live))
                e = time.perf_counter() - s
                res[key] = cnt / e
                live[f"{lbl} (IOPS)"] = int(res[key])
        finally:
            f.close()
            _vfree(rbuf)
            _vfree(wbuf)
        ri, wi = res["read"], res["write"]
        metrics = {
            "read_iops": _metric(int(round(ri)), "IOPS", "Leitura 4K QD1"),
            "write_iops": _metric(int(round(wi)), "IOPS", "Gravação 4K QD1"),
            "read_mbs": _metric(round(ri * io / MB, 2), "MB/s", "Leitura 4K"),
            "write_mbs": _metric(round(wi * io / MB, 2), "MB/s", "Gravação 4K"),
            "read_lat_us": _metric(round(1e6 / max(ri, 1e-9), 1), "µs", "Latência média de leitura"),
            "write_lat_us": _metric(round(1e6 / max(wi, 1e-9), 1), "µs", "Latência média de gravação"),
        }
        return self._result("disk_rand", disk_rand_score(ri, wi), metrics, t0, opts)

    # ---------------- Estresse ----------------
    def stress_start(self, opts=None):
        opts = opts or {}
        has_temp = self._cpu_temp_available()  # fora dos locks: pode consultar o hub de sensores
        # _lock (benchmark) e _s_lock (estresse) juntos, sempre nessa ordem: bench_start checa _s sob _lock,
        # então benchmark e estresse nunca começam ao mesmo tempo.
        with self._lock, self._s_lock:
            if self._st["running"]:
                return {"ok": False, "msg": "Aguarde o benchmark terminar antes do teste de estresse."}
            if self._s["running"]:
                return {"ok": False, "msg": "O teste de estresse já está em execução."}
            cpu = bool(opts.get("cpu", True))
            ram = bool(opts.get("ram", False))
            if not cpu and not ram:
                return {"ok": False, "msg": "Selecione CPU e/ou RAM."}
            logical = (psutil.cpu_count(logical=True) if psutil else None) or os.cpu_count() or 1
            try:
                threads = int(opts.get("threads") or 0)
            except (TypeError, ValueError):
                threads = 0
            threads = logical if threads <= 0 else max(1, min(threads, logical))
            try:
                minutes = float(opts.get("minutes") or 10)
            except (TypeError, ValueError):
                minutes = 10
            minutes = max(1.0, min(60.0, minutes))
            note = ""
            if has_temp is False:
                minutes = min(minutes, STRESS_NO_TEMP_MAX_MIN)
                note = (f" Sem sensor de temperatura da CPU: duração limitada a {_fmt_min(STRESS_NO_TEMP_MAX_MIN)} min "
                        "por segurança.")
            if cpu and ram:
                n_ram = max(1, threads // 4)
                modes = ["ram"] * n_ram + ["cpu"] * max(0, threads - n_ram)
            else:
                modes = ["cpu" if cpu else "ram"] * threads
            targets = [t for t, on in (("cpu", cpu), ("ram", ram)) if on]
            self._s_stop.clear()
            self._s = {"running": True, "elapsed_s": 0, "remaining_s": int(minutes * 60), "threads": len(modes),
                       "targets": targets, "stopped_reason": None, "minutes": minutes, "ram_mb": 0,
                       "note": note.strip() or None}
            self._s_thread = threading.Thread(target=self._stress_main, args=(modes, minutes * 60.0),
                                              name="stress", daemon=True)
            self._s_thread.start()
        return {"ok": True, "msg": f"Teste de estresse iniciado: {_plural(len(modes), 'processo', 'processos')}, "
                                   f"{_fmt_min(minutes)} min.{note}"}

    def _stress_main(self, modes, seconds):
        stop = _CTX.Event()
        procs = []
        reason = None
        n_ram = modes.count("ram")
        ram_each = int(_avail_ram() * 0.5 / n_ram) if n_ram else 0
        with self._s_lock:
            self._s["ram_mb"] = (ram_each * n_ram) // MiB
        t_start = time.monotonic()
        deadline_pc = time.perf_counter() + seconds
        last_probe = 0.0
        try:
            for m in modes:
                if self._s_stop.is_set():
                    break
                p = _CTX.Process(target=_stress_worker, args=(m, ram_each, stop, deadline_pc), daemon=True,
                                 name=f"syspulse-stress-{m}")
                p.start()
                procs.append(p)
                _track(p)
            while True:
                el = time.monotonic() - t_start
                with self._s_lock:
                    self._s["elapsed_s"] = int(el)
                    self._s["remaining_s"] = max(0, int(seconds - el))
                if self._s_stop.is_set():
                    reason = "Interrompido pelo usuário"
                    break
                if el >= seconds:
                    reason = "Tempo concluído."
                    break
                if time.monotonic() - last_probe >= 2.0:
                    last_probe = time.monotonic()
                    c = self._crit_sensor()
                    if c:
                        reason = f"Parado automaticamente: {c[0]} atingiu nível crítico ({c[1]})."
                        break
                if procs and all(p.exitcode is not None for p in procs):
                    reason = "Os processos de estresse encerraram inesperadamente."
                    break
                self._s_stop.wait(0.5)
        except Exception as e:
            reason = f"Falha no teste de estresse: {e}"
        finally:
            stop.set()
            _reap(procs, grace=1.5)
            with self._s_lock:
                self._s["running"] = False
                self._s["elapsed_s"] = int(time.monotonic() - t_start)
                self._s["remaining_s"] = 0
                self._s["stopped_reason"] = reason or "Teste de estresse interrompido."

    def stress_status(self):
        with self._s_lock:
            s = dict(self._s)
            s["targets"] = list(s["targets"])
        return s

    def stress_stop(self):
        t = self._s_thread
        if not (t and t.is_alive()):
            return {"ok": False, "msg": "Nenhum teste de estresse em execução."}
        self._s_stop.set()
        t.join(5.0)
        return {"ok": True, "msg": "Teste de estresse interrompido."}

    # ---------------- encerramento ----------------
    def _shutdown(self):
        self._s_stop.set()
        self._cancel.set()
        for t in (self._s_thread, self._thread):
            try:
                if t and t.is_alive():
                    t.join(3.0)
            except Exception:
                pass
        _kill_all_children()

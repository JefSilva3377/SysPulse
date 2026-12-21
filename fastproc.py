"""
fastproc.py - enumeração rápida de processos via NtQuerySystemInformation.

Produz a mesma lista que ``Api.processes()`` (backend.py) em um único snapshot
do kernel (SystemProcessInformation = 5), em vez de ~10 chamadas por processo
via psutil. Tipicamente < 30 ms para ~250 processos.

Chaves de cada item: pid, ppid, name, cpu, mem, priv, status, user, threads,
io_r, io_w, started, nice.

Nunca levanta exceção para o chamador: ``snapshot()`` / ``processes_fast_or_none()``
devolvem ``None`` em qualquer falha para que o chamador caia no psutil.
"""
import ctypes
import os
import struct
import sys
import threading
import time
from ctypes import wintypes

__all__ = ["ProcessSnapshot", "processes_fast_or_none", "process_names", "image_path", "open_files"]

IS_WINDOWS = sys.platform == "win32"

# Janela mínima para calcular % de CPU por processo (chamadas mais próximas repetem o último valor)
MIN_CPU_WINDOW_S = 0.5

# ----------------------------------------------------------------------------
# Constantes
# ----------------------------------------------------------------------------
SystemProcessInformation = 5
STATUS_SUCCESS = 0x00000000
STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
STATUS_BUFFER_TOO_SMALL = 0xC0000023

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TokenUser = 1
ERROR_INSUFFICIENT_BUFFER = 122

# Estados de thread (KTHREAD_STATE)
THREAD_READY = 1
THREAD_RUNNING = 2
THREAD_WAITING = 5
# KWAIT_REASON
WAIT_SUSPENDED = 5

# FILETIME (100 ns desde 1601-01-01) -> epoch Unix
_EPOCH_DELTA_100NS = 116444736000000000

# BasePriority -> constantes de classe de prioridade (psutil.Priority / GetPriorityClass)
_NICE_MAP = {
    4: 64,       # IDLE_PRIORITY_CLASS
    6: 16384,    # BELOW_NORMAL_PRIORITY_CLASS
    8: 32,       # NORMAL_PRIORITY_CLASS
    10: 32768,   # ABOVE_NORMAL_PRIORITY_CLASS
    13: 128,     # HIGH_PRIORITY_CLASS
    24: 256,     # REALTIME_PRIORITY_CLASS
}


def _nice_from_base_priority(bp):
    v = _NICE_MAP.get(bp)
    if v is not None:
        return v
    # Valores intermediários (ex.: prioridade ajustada manualmente) -> classe mais próxima
    if bp <= 4:
        return 64
    if bp <= 6:
        return 16384
    if bp <= 8:
        return 32
    if bp <= 10:
        return 32768
    if bp <= 15:
        return 128
    return 256


# ----------------------------------------------------------------------------
# Estruturas (ctypes cuida do layout x86/x64 via c_void_p / c_size_t)
# ----------------------------------------------------------------------------
class UNICODE_STRING(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.USHORT),
        ("MaximumLength", wintypes.USHORT),
        ("Buffer", ctypes.c_void_p),
    ]


class CLIENT_ID(ctypes.Structure):
    _fields_ = [
        ("UniqueProcess", ctypes.c_void_p),
        ("UniqueThread", ctypes.c_void_p),
    ]


class SYSTEM_THREAD_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("KernelTime", ctypes.c_longlong),
        ("UserTime", ctypes.c_longlong),
        ("CreateTime", ctypes.c_longlong),
        ("WaitTime", wintypes.ULONG),
        ("StartAddress", ctypes.c_void_p),
        ("ClientId", CLIENT_ID),
        ("Priority", wintypes.LONG),
        ("BasePriority", wintypes.LONG),
        ("ContextSwitches", wintypes.ULONG),
        ("ThreadState", wintypes.ULONG),
        ("WaitReason", wintypes.ULONG),
    ]


class SYSTEM_PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("NextEntryOffset", wintypes.ULONG),
        ("NumberOfThreads", wintypes.ULONG),
        ("WorkingSetPrivateSize", ctypes.c_longlong),
        ("HardFaultCount", wintypes.ULONG),
        ("NumberOfThreadsHighWatermark", wintypes.ULONG),
        ("CycleTime", ctypes.c_ulonglong),
        ("CreateTime", ctypes.c_longlong),
        ("UserTime", ctypes.c_longlong),
        ("KernelTime", ctypes.c_longlong),
        ("ImageName", UNICODE_STRING),
        ("BasePriority", wintypes.LONG),
        ("UniqueProcessId", ctypes.c_void_p),
        ("InheritedFromUniqueProcessId", ctypes.c_void_p),
        ("HandleCount", wintypes.ULONG),
        ("SessionId", wintypes.ULONG),
        ("UniqueProcessKey", ctypes.c_size_t),
        # VM_COUNTERS_EX
        ("PeakVirtualSize", ctypes.c_size_t),
        ("VirtualSize", ctypes.c_size_t),
        ("PageFaultCount", wintypes.ULONG),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivatePageCount", ctypes.c_size_t),
        # IO_COUNTERS
        ("ReadOperationCount", ctypes.c_longlong),
        ("WriteOperationCount", ctypes.c_longlong),
        ("OtherOperationCount", ctypes.c_longlong),
        ("ReadTransferCount", ctypes.c_longlong),
        ("WriteTransferCount", ctypes.c_longlong),
        ("OtherTransferCount", ctypes.c_longlong),
        # SYSTEM_THREAD_INFORMATION Threads[NumberOfThreads] segue aqui
    ]


class SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


class TOKEN_USER(ctypes.Structure):
    _fields_ = [("User", SID_AND_ATTRIBUTES)]


_SPI_SIZE = ctypes.sizeof(SYSTEM_PROCESS_INFORMATION)
_STI_SIZE = ctypes.sizeof(SYSTEM_THREAD_INFORMATION)
_STI_STATE_OFF = SYSTEM_THREAD_INFORMATION.ThreadState.offset
_STI_REASON_OFF = SYSTEM_THREAD_INFORMATION.WaitReason.offset
_STATE_REASON = struct.Struct("<II")  # ThreadState, WaitReason (contíguos)
_threads_structs = {}  # n -> Struct que lê (ThreadState, WaitReason) das n threads numa chamada só


def _threads_struct(n):
    """Struct que desempacota os pares (estado, motivo) de n SYSTEM_THREAD_INFORMATION seguidos,
    a partir do campo ThreadState da primeira (pula o resto de cada registro): um laço em C no
    lugar de n chamadas Python por processo."""
    s = _threads_structs.get(n)
    if s is None:
        gap = _STI_SIZE - 8
        s = struct.Struct("<" + ("II%dx" % gap) * (n - 1) + "II")
        if len(_threads_structs) < 2048:
            _threads_structs[n] = s
    return s

# Sanidade do layout (x64: 256 / 80 bytes; x86: 184 / 64 bytes)
assert _STI_REASON_OFF == _STI_STATE_OFF + 4
assert _SPI_SIZE in (256, 184), _SPI_SIZE


# ----------------------------------------------------------------------------
# Bindings Win32 / NT
# ----------------------------------------------------------------------------
_ntdll = _kernel32 = _advapi32 = None
_NtQuerySystemInformation = None


def _bind():
    global _ntdll, _kernel32, _advapi32, _NtQuerySystemInformation
    if _NtQuerySystemInformation is not None:
        return True
    if not IS_WINDOWS:
        return False
    try:
        _ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
        _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

        fn = _ntdll.NtQuerySystemInformation
        fn.argtypes = [wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
        fn.restype = ctypes.c_uint32  # NTSTATUS (sem sinal para comparar com 0xC0000004)

        _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        _kernel32.OpenProcess.restype = wintypes.HANDLE
        _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        _kernel32.CloseHandle.restype = wintypes.BOOL
        _kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                         ctypes.POINTER(wintypes.DWORD)]
        _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

        _advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        _advapi32.OpenProcessToken.restype = wintypes.BOOL
        _advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                  wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        _advapi32.GetTokenInformation.restype = wintypes.BOOL
        _advapi32.LookupAccountSidW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p,
                                                wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
                                                wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
                                                ctypes.POINTER(wintypes.DWORD)]
        _advapi32.LookupAccountSidW.restype = wintypes.BOOL

        _NtQuerySystemInformation = fn
        return True
    except Exception:
        _NtQuerySystemInformation = None
        return False


def _cpu_count():
    try:
        import psutil  # noqa: WPS433 - opcional
        n = psutil.cpu_count(logical=True)
        if n:
            return n
    except Exception:
        pass
    return os.cpu_count() or 1


# ----------------------------------------------------------------------------
# Resolução do usuário dono do processo
# ----------------------------------------------------------------------------
_sid_name_cache = {}  # bytes(SID) -> nome da conta (sem domínio)


def _lookup_sid_name(sid_ptr):
    """Converte um PSID em nome de conta (sem domínio). '' se falhar."""
    # Chave de cache pelo conteúdo do SID (cabeçalho: Revision, SubAuthorityCount)
    try:
        sub_count = ctypes.c_ubyte.from_address(sid_ptr + 1).value
        sid_len = 8 + 4 * sub_count
        key = ctypes.string_at(sid_ptr, sid_len)
    except Exception:
        key = None
    if key is not None:
        hit = _sid_name_cache.get(key)
        if hit is not None:
            return hit

    name_len = wintypes.DWORD(256)
    dom_len = wintypes.DWORD(256)
    use = wintypes.DWORD(0)
    name = ctypes.create_unicode_buffer(256)
    dom = ctypes.create_unicode_buffer(256)
    ok = _advapi32.LookupAccountSidW(None, sid_ptr, name, ctypes.byref(name_len),
                                     dom, ctypes.byref(dom_len), ctypes.byref(use))
    if not ok and ctypes.get_last_error() == ERROR_INSUFFICIENT_BUFFER:
        name = ctypes.create_unicode_buffer(name_len.value + 1)
        dom = ctypes.create_unicode_buffer(dom_len.value + 1)
        ok = _advapi32.LookupAccountSidW(None, sid_ptr, name, ctypes.byref(name_len),
                                         dom, ctypes.byref(dom_len), ctypes.byref(use))
    result = name.value if ok else ""
    if key is not None:
        _sid_name_cache[key] = result
    return result


def _image_path_of(h):
    """Caminho Win32 do executável a partir de um handle aberto, ou '' (mesmo filtro do procmeta:
    Registry / MemCompression devolvem só o nome, sem pasta, e não são arquivos)."""
    size = 1024
    for _ in range(3):
        buf = ctypes.create_unicode_buffer(size)
        n = wintypes.DWORD(size)
        if _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            p = buf.value
            return p if ("\\" in p and ":" in p[:3]) or p.startswith("\\\\") else ""
        if ctypes.get_last_error() != ERROR_INSUFFICIENT_BUFFER:
            return ""
        size *= 4
    return ""


# (pid, started) -> caminho do executável ('' = sem acesso). Preenchido junto com o usuário (o mesmo
# OpenProcess serve para os dois) e consumido pelo procmeta, que assim não abre o processo de novo.
_image_paths = {}


def image_path(pid, started):
    """Caminho já resolvido no snapshot para (pid, started); None se não estiver no cache."""
    return _image_paths.get((pid, started))


def _resolve_user(pid):
    """Nome da conta dona do processo (sem domínio). '' quando sem acesso."""
    return _resolve_user_path(pid)[0]


def _resolve_user_path(pid):
    """(usuário, caminho do executável) com um único OpenProcess. '' no que não der para ler."""
    if pid <= 0:
        return "", ""
    h = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return "", ""
    try:
        try:
            path = _image_path_of(h)
        except Exception:
            path = ""
        return _token_user(h), path
    finally:
        _kernel32.CloseHandle(h)


def _token_user(h):
    try:
        tok = wintypes.HANDLE()
        if not _advapi32.OpenProcessToken(h, TOKEN_QUERY, ctypes.byref(tok)):
            return ""
        try:
            # TOKEN_USER + SID cabem em 256 bytes (SID máx. 68): uma chamada só, sem consultar o tamanho
            need = wintypes.DWORD(0)
            size = 256
            buf = ctypes.create_string_buffer(size)
            if not _advapi32.GetTokenInformation(tok, TokenUser, buf, size, ctypes.byref(need)):
                if not need.value or need.value <= size:
                    return ""
                size = need.value
                buf = ctypes.create_string_buffer(size)
                if not _advapi32.GetTokenInformation(tok, TokenUser, buf, size, ctypes.byref(need)):
                    return ""
            tu = ctypes.cast(buf, ctypes.POINTER(TOKEN_USER)).contents
            sid_ptr = tu.User.Sid
            if not sid_ptr:
                return ""
            return _lookup_sid_name(sid_ptr)
        finally:
            _kernel32.CloseHandle(tok)
    except Exception:
        return ""


# ----------------------------------------------------------------------------
# Snapshot
# ----------------------------------------------------------------------------
class ProcessSnapshot:
    """Mantém estado entre chamadas (tempos de CPU, cache de usuários, buffer)."""

    def __init__(self):
        self.ncpu = _cpu_count()
        self._buf = None
        self._buf_size = 512 * 1024
        self._prev_times = {}       # (pid, create_time) -> user+kernel (100 ns)
        self._prev_wall = None      # perf_counter da última chamada
        self._user_cache = {}       # (pid, create_time) -> nome
        self._last_cpu = {}         # (pid, create_time) -> último % calculado
        self._failures = 0
        # O pywebview atende cada chamada JS numa thread nova: duas chamadas simultâneas
        # disputariam o buffer (uma relendo enquanto a outra decodifica) e o estado de CPU.
        self._lock = threading.Lock()

    # -- leitura bruta -------------------------------------------------------
    def _query(self):
        """Retorna (buffer, tamanho_usado) ou None."""
        for _ in range(8):
            if self._buf is None or len(self._buf) < self._buf_size:
                self._buf = ctypes.create_string_buffer(self._buf_size)
            ret_len = wintypes.ULONG(0)
            status = _NtQuerySystemInformation(SystemProcessInformation, self._buf,
                                               len(self._buf), ctypes.byref(ret_len))
            if status == STATUS_SUCCESS:
                return self._buf, ret_len.value
            if status in (STATUS_INFO_LENGTH_MISMATCH, STATUS_BUFFER_TOO_SMALL):
                needed = ret_len.value
                # Margem para processos criados entre as duas chamadas
                self._buf_size = max(needed + 64 * 1024, int(self._buf_size * 1.5))
                self._buf = None
                continue
            return None
        return None

    # -- API pública ----------------------------------------------------------
    def snapshot(self):
        """Lista de processos no mesmo formato de Api.processes(); None em falha."""
        try:
            if not _bind():
                return None
            with self._lock:
                res = self._query()
                if res is None:
                    return None
                buf, used = res
                return self._parse(buf, used)
        except Exception:
            self._failures += 1
            return None

    # -- parsing ---------------------------------------------------------------
    def _parse(self, buf, used):
        now = time.perf_counter()
        prev_times = self._prev_times
        prev_wall = self._prev_wall
        new_times = {}
        user_cache = self._user_cache
        seen_keys = set()
        out = []

        base_addr = ctypes.addressof(buf)
        buf_len = len(buf)
        from_buffer = SYSTEM_PROCESS_INFORMATION.from_buffer
        wstring_at = ctypes.wstring_at
        threads_struct = _threads_struct
        image_paths = _image_paths
        ncpu = self.ncpu
        last_cpu = self._last_cpu
        reuse = False
        if prev_wall is not None:
            wall_delta = now - prev_wall
            # Chamadas muito próximas (UI + Análise + Rede ao mesmo tempo) dariam um delta de
            # poucos ms, com % de CPU ruidoso: repete o último valor e mantém a base anterior.
            reuse = wall_delta < MIN_CPU_WINDOW_S
            # delta em 100 ns -> percentual da máquina inteira
            cpu_scale = 100.0 / (wall_delta * 1e7 * ncpu) if (wall_delta > 0 and not reuse) else 0.0
        else:
            wall_delta = 0.0
            cpu_scale = 0.0
        new_cpu = {}

        off = 0
        guard = 0
        while True:
            guard += 1
            if guard > 100000 or off < 0 or off + _SPI_SIZE > buf_len:
                break
            p = from_buffer(buf, off)
            pid = p.UniqueProcessId or 0
            ppid = p.InheritedFromUniqueProcessId or 0
            nthreads = p.NumberOfThreads
            create_time = p.CreateTime
            total_time = p.UserTime + p.KernelTime

            # Nome (UNICODE_STRING aponta para dentro do mesmo buffer)
            name = ""
            img = p.ImageName
            if img.Buffer and img.Length:
                try:
                    name = wstring_at(img.Buffer, img.Length // 2)
                except Exception:
                    name = ""
            if pid == 0:
                name = "System Idle Process"
            elif pid == 4 and not name:
                name = "System"
            elif not name:
                name = "?"

            key = (pid, create_time)
            seen_keys.add(key)
            new_times[key] = total_time

            # CPU % (0-100 da máquina inteira)
            cpu = 0.0
            if reuse:
                cpu = last_cpu.get(key, 0.0)
            elif cpu_scale:
                prev = prev_times.get(key)
                if prev is not None:
                    d = total_time - prev
                    if d > 0:
                        cpu = d * cpu_scale
                        if cpu > 100.0:
                            cpu = 100.0

            # Status via estados das threads
            status = "running"
            if nthreads and _STI_SIZE:
                tbase = off + _SPI_SIZE
                tend = tbase + nthreads * _STI_SIZE
                if tend <= buf_len and (p.NextEntryOffset == 0 or tend <= off + p.NextEntryOffset):
                    vals = threads_struct(nthreads).unpack_from(buf, tbase + _STI_STATE_OFF)
                    states = vals[0::2]
                    if THREAD_RUNNING in states or THREAD_READY in states:
                        status = "running"
                    elif (states.count(THREAD_WAITING) == nthreads
                          and vals[1::2].count(WAIT_SUSPENDED) == nthreads):
                        status = "stopped"  # todas as threads em espera por suspensão
                    else:
                        status = "sleeping"

            # Usuário (cache por pid+create_time)
            if pid == 0:
                user = "Sistema ocioso"
            elif pid == 4:
                user = "SYSTEM"  # psutil também fixa NT AUTHORITY\\SYSTEM para o pid 4
            else:
                user = user_cache.get(key)

            started = (create_time - _EPOCH_DELTA_100NS) / 1e7 if create_time > 0 else 0.0
            if user is None:
                # processo novo: usuário e caminho do executável com o mesmo handle
                try:
                    user, path = _resolve_user_path(pid)
                except Exception:
                    user, path = "", ""
                user_cache[key] = user
                image_paths[(pid, started)] = path

            new_cpu[key] = cpu
            out.append({
                "pid": pid,
                "ppid": ppid,
                "name": name,
                "cpu": round(cpu, 1),
                "mem": p.WorkingSetSize,
                "priv": p.PrivatePageCount,
                "status": status,
                "user": user,
                "threads": nthreads,
                "io_r": p.ReadTransferCount,
                "io_w": p.WriteTransferCount,
                "started": started,
                "nice": _nice_from_base_priority(p.BasePriority),
            })

            nxt = p.NextEntryOffset
            if nxt == 0:
                break
            off += nxt

        # Mantém caches enxutos (remove pids que sumiram)
        if len(user_cache) > len(seen_keys) + 64:
            for k in list(user_cache.keys()):
                if k not in seen_keys:
                    del user_cache[k]
        if len(image_paths) > len(out) + 128:
            live = {(r["pid"], r["started"]) for r in out}
            for k in list(image_paths.keys()):
                if k not in live:
                    image_paths.pop(k, None)

        if not reuse:
            self._prev_times = new_times
            self._prev_wall = now
            self._last_cpu = new_cpu
        return out


# ----------------------------------------------------------------------------
# Singleton de conveniência
# ----------------------------------------------------------------------------
_singleton = None
_singleton_lock = threading.Lock()


def processes_fast_or_none():
    """Lista de processos via snapshot NT, ou None para o chamador cair no psutil."""
    global _singleton
    try:
        if _singleton is None:
            with _singleton_lock:
                if _singleton is None:
                    _singleton = ProcessSnapshot()
        return _singleton.snapshot()
    except Exception:
        return None


_names_snap = None


def process_names():
    """{pid: nome} de todos os processos (uma consulta NT, ~3 ms). Não mexe na base de
    % de CPU usada por processes_fast_or_none(). {} em falha."""
    global _names_snap
    try:
        if not _bind():
            return {}
        with _singleton_lock:
            if _names_snap is None:
                _names_snap = ProcessSnapshot()
        snap = _names_snap
        out = {}
        with snap._lock:
            res = snap._query()
            if res is None:
                return {}
            buf, _used = res
            buf_len = len(buf)
            off = 0
            for _ in range(100000):
                if off < 0 or off + _SPI_SIZE > buf_len:
                    break
                p = SYSTEM_PROCESS_INFORMATION.from_buffer(buf, off)
                pid = p.UniqueProcessId or 0
                img = p.ImageName
                name = ""
                if img.Buffer and img.Length:
                    try:
                        name = ctypes.wstring_at(img.Buffer, img.Length // 2)
                    except Exception:
                        name = ""
                if pid == 0:
                    name = "System Idle Process"
                elif pid == 4 and not name:
                    name = "System"
                out[pid] = name or "?"
                if p.NextEntryOffset == 0:
                    break
                off += p.NextEntryOffset
        return out
    except Exception:
        return {}


# ----------------------------------------------------------------------------
# Arquivos abertos de um processo (substitui psutil.Process.open_files)
# ----------------------------------------------------------------------------
# psutil.open_files() percorre a tabela de handles do sistema inteiro em C SEM soltar o GIL:
# ~550 ms com a janela congelada a cada atualização do painel de detalhes (3 s). Aqui cada
# chamada nativa é ctypes (solta o GIL) e o filtro é feito em blocos pequenos.
SystemExtendedHandleInformation = 64
_HANDLE_ENTRY = struct.Struct("<QQQIHHII")   # SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX (x64, 40 bytes)
_PROCESS_DUP_HANDLE = 0x0040
_DUPLICATE_SAME_ACCESS = 0x2
_FILE_TYPE_DISK = 1
_of_lock = threading.Lock()
_of_state = {"buf": None, "size": 4 << 20, "file_type": None, "bound": False}
_of_cache = {}   # pid -> (monotonic, [paths])
OPEN_FILES_TTL = 10.0


def _of_bind():
    if _of_state["bound"]:
        return True
    k = _kernel32
    k.DuplicateHandle.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
                                  ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.DuplicateHandle.restype = wintypes.BOOL
    k.GetCurrentProcess.argtypes = []
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.GetFileType.argtypes = [wintypes.HANDLE]
    k.GetFileType.restype = wintypes.DWORD
    k.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    k.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    _of_state["bound"] = True
    return True


def _handle_table():
    """(buffer, n_entries) da tabela de handles do sistema, ou None."""
    for _ in range(6):
        size = _of_state["size"]
        buf = _of_state["buf"]
        if buf is None or len(buf) < size:
            buf = _of_state["buf"] = ctypes.create_string_buffer(size)
        ret = wintypes.ULONG(0)
        st = _NtQuerySystemInformation(SystemExtendedHandleInformation, buf, len(buf), ctypes.byref(ret))
        if st == STATUS_SUCCESS:
            n = ctypes.c_size_t.from_buffer(buf).value  # NumberOfHandles
            return buf, n
        if st in (STATUS_INFO_LENGTH_MISMATCH, STATUS_BUFFER_TOO_SMALL):
            _of_state["size"] = max(ret.value + (1 << 20), int(size * 1.5))
            _of_state["buf"] = None
            continue
        return None
    return None


def _entries_of(buf, n, pid, chunk=4096):
    """Handles (valor, tipo) do pid. Lê a tabela em blocos e solta o GIL entre eles."""
    out = []
    mv = memoryview(buf)
    total = 16 + n * _HANDLE_ENTRY.size
    if total > len(buf):
        n = (len(buf) - 16) // _HANDLE_ENTRY.size
    off = 16
    step = _HANDLE_ENTRY.size * chunk
    end = 16 + n * _HANDLE_ENTRY.size
    while off < end:
        stop = min(end, off + step)
        for _obj, upid, hval, _acc, _cb, otype, _attr, _res in _HANDLE_ENTRY.iter_unpack(mv[off:stop]):
            if upid == pid:
                out.append((hval, otype))
        off = stop
        time.sleep(0)  # deixa a interface respirar entre os blocos
    return out


def _file_type_index():
    """ObjectTypeIndex de 'File' nesta versão do Windows: procura um handle de arquivo nosso."""
    if _of_state["file_type"] is not None:
        return _of_state["file_type"]
    import msvcrt
    me = os.getpid()
    fd = os.open(sys.executable, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        h = msvcrt.get_osfhandle(fd)
        res = _handle_table()
        if res is None:
            return None
        buf, n = res
        for hval, otype in _entries_of(buf, n, me):
            if hval == h:
                _of_state["file_type"] = otype
                return otype
    finally:
        os.close(fd)
    return None


def open_files(pid, limit=60):
    """Caminhos de arquivos comuns abertos pelo pid (como psutil.open_files), ou None se não deu
    para ler (sem acesso, etc.). Resultado guardado por OPEN_FILES_TTL s."""
    try:
        pid = int(pid)
        if pid <= 4 or not _bind():
            return None
        now = time.monotonic()
        hit = _of_cache.get(pid)
        if hit is not None and now - hit[0] < OPEN_FILES_TTL:
            return list(hit[1])
        with _of_lock:
            _of_bind()
            hp = _kernel32.OpenProcess(_PROCESS_DUP_HANDLE, False, pid)
            if not hp:
                return None
            try:
                ftype = _file_type_index()
                res = _handle_table()
                if res is None or ftype is None:
                    return None
                buf, n = res
                handles = [hv for hv, ot in _entries_of(buf, n, pid) if ot == ftype]
                me = _kernel32.GetCurrentProcess()
                paths, seen = [], set()
                pbuf = ctypes.create_unicode_buffer(1024)
                for hv in handles[:4000]:
                    dup = wintypes.HANDLE()
                    if not _kernel32.DuplicateHandle(hp, hv, me, ctypes.byref(dup), 0, False, _DUPLICATE_SAME_ACCESS):
                        continue
                    try:
                        # GetFileType não bloqueia em pipes (o NtQueryObject do psutil bloqueia)
                        if _kernel32.GetFileType(dup) != _FILE_TYPE_DISK:
                            continue
                        ln = _kernel32.GetFinalPathNameByHandleW(dup, pbuf, 1024, 0)
                        if not ln or ln >= 1024:
                            continue
                        p = pbuf.value
                    finally:
                        _kernel32.CloseHandle(dup)
                    if p.startswith("\\\\?\\UNC\\"):
                        p = "\\\\" + p[8:]
                    elif p.startswith("\\\\?\\"):
                        p = p[4:]
                    if p in seen:
                        continue
                    seen.add(p)
                    if os.path.isfile(p):
                        paths.append(p)
                        if len(paths) >= limit:
                            break
            finally:
                _kernel32.CloseHandle(hp)
                _of_state["buf"] = None  # a tabela tem vários MB: não fica presa entre chamadas
        if len(_of_cache) > 32:
            _of_cache.clear()
        _of_cache[pid] = (time.monotonic(), paths)
        return list(paths)
    except Exception:
        return None


if __name__ == "__main__":
    t0 = time.perf_counter()
    procs = processes_fast_or_none()
    t1 = time.perf_counter()
    time.sleep(0.5)
    t2 = time.perf_counter()
    procs = processes_fast_or_none()
    t3 = time.perf_counter()
    if procs is None:
        print("falha: snapshot indisponível")
    else:
        print(f"{len(procs)} processos | 1ª chamada {1000*(t1-t0):.1f} ms | 2ª {1000*(t3-t2):.1f} ms")
        for d in sorted(procs, key=lambda x: -x["cpu"])[:10]:
            print(f"{d['pid']:>6} {d['name'][:30]:<30} cpu={d['cpu']:>5} mem={d['mem']//1048576:>6} MB "
                  f"thr={d['threads']:>3} {d['status']:<8} {d['user']}")

"""
gpu_fallback.py — leitura de GPU para QUALQUER fabricante (AMD, Intel, NVIDIA)
usando os contadores de desempenho do Windows (PDH) via ctypes, sem dependências.

Usado quando `nvidia-smi` não existe. Lê:
  \\GPU Engine(*)\\Utilization Percentage      -> utilização por adaptador físico
  \\GPU Adapter Memory(*)\\Dedicated Usage      -> VRAM dedicada em uso (bytes)
  \\GPU Adapter Memory(*)\\Total Committed      -> memória total comprometida (bytes)
  \\GPU Adapter Memory(*)\\Shared Usage         -> memória compartilhada em uso (bytes)

Nomes/VRAM total dos adaptadores vêm do registro (casados por LUID):
  HKLM\\SOFTWARE\\Microsoft\\DirectX\\{guid}  -> AdapterLuid, Description, DedicatedVideoMemory, VendorId
  HKLM\\SYSTEM\\CurrentControlSet\\Control\\Class\\{4d36e968-...}\\000N
        -> DriverDesc, HardwareInformation.qwMemorySize (sem o teto de 4 GB do uint32)
e, como último recurso, WMI Win32_VideoController (PowerShell oculto, uma vez).

Saída de `GpuCounters.read()`: mesma forma de `backend.GpuReader.read()`:
  [{"name", "util", "mem_used" (MB), "mem_total" (MB), "temp", "power",
    "power_limit", "fan", "clock_sm", "clock_mem"}]   (temp/power/fan/clocks = None)

Nunca levanta exceção: qualquer falha -> available=False / read() -> None.
"""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import threading
import time

try:
    import ctypes.wintypes as wt
except Exception:  # pragma: no cover - não-Windows
    wt = None

try:
    import winreg
except Exception:  # pragma: no cover - não-Windows
    winreg = None

CREATE_NO_WINDOW = 0x08000000

# --- constantes PDH -----------------------------------------------------------
PDH_FMT_DOUBLE = 0x00000200
PDH_MORE_DATA = 0x800007D2
PDH_NO_DATA = 0x800007D5
PDH_CSTATUS_VALID_DATA = 0x00000000
PDH_CSTATUS_NEW_DATA = 0x00000001
PDH_INVALID_DATA = 0xC0000BC6
PDH_NO_MORE_DATA = 0xC0000BCC

_INST_RE = re.compile(
    r"^(?:pid_(?P<pid>\d+)_)?luid_0x(?P<hi>[0-9A-Fa-f]+)_0x(?P<lo>[0-9A-Fa-f]+)"
    r"_phys_(?P<phys>\d+)(?:_eng_(?P<eng>\d+)_engtype_(?P<etype>.+))?$"
)

_MICROSOFT_VENDOR = 0x1414  # Microsoft Basic Render Driver / Remote Display Adapter
_UINT32_CAP = 0xFFF00000    # AdapterRAM (uint32) satura perto de 4 GB


def _u32(rc) -> int:
    return rc & 0xFFFFFFFF


if wt is not None:
    class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
        _fields_ = [("CStatus", wt.DWORD), ("doubleValue", ctypes.c_double)]

    class _PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
        _fields_ = [("szName", wt.LPWSTR), ("FmtValue", _PDH_FMT_COUNTERVALUE)]


# ----------------------------------------------------------------------------
# Inventário de adaptadores (registro / WMI)
# ----------------------------------------------------------------------------
def _reg_values(key) -> dict:
    out = {}
    i = 0
    while True:
        try:
            n, v, _t = winreg.EnumValue(key, i)
        except OSError:
            break
        i += 1
        out[n] = v
    return out


def _reg_subkeys(root, path):
    try:
        k = winreg.OpenKey(root, path)
    except OSError:
        return
    i = 0
    while True:
        try:
            sub = winreg.EnumKey(k, i)
        except OSError:
            break
        i += 1
        try:
            yield sub, winreg.OpenKey(k, sub)
        except OSError:
            continue


def _directx_adapters() -> dict:
    """{luid:int -> {"name", "dedicated", "shared", "vendor"}} a partir de HKLM\\SOFTWARE\\Microsoft\\DirectX."""
    res = {}
    if winreg is None:
        return res
    try:
        for _sub, k in _reg_subkeys(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\DirectX"):
            v = _reg_values(k)
            luid = v.get("AdapterLuid")
            desc = v.get("Description")
            if not isinstance(luid, int) or luid == 0 or not desc:
                continue
            entry = {
                "name": str(desc).strip(),
                "dedicated": v.get("DedicatedVideoMemory") if isinstance(v.get("DedicatedVideoMemory"), int) else None,
                "shared": v.get("SharedSystemMemory") if isinstance(v.get("SharedSystemMemory"), int) else None,
                "vendor": v.get("VendorId") if isinstance(v.get("VendorId"), int) else None,
            }
            # mantém a entrada com mais informação se o mesmo LUID aparecer duas vezes
            if luid not in res or (entry["dedicated"] or 0) >= (res[luid]["dedicated"] or 0):
                res[luid] = entry
    except Exception:
        pass
    return res


def _class_adapters() -> list:
    """[{"name", "qw_mem"}] na ordem 0000, 0001... da classe Display."""
    res = []
    if winreg is None:
        return res
    try:
        path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        for sub, k in _reg_subkeys(winreg.HKEY_LOCAL_MACHINE, path):
            if not sub.isdigit():
                continue
            v = _reg_values(k)
            name = v.get("DriverDesc") or v.get("HardwareInformation.AdapterString")
            if isinstance(name, bytes):
                try:
                    name = name.decode("utf-16-le", "ignore").split("\x00")[0]
                except Exception:
                    name = None
            if not name:
                continue
            qw = v.get("HardwareInformation.qwMemorySize")
            if isinstance(qw, bytes):
                try:
                    qw = int.from_bytes(qw[:8], "little")
                except Exception:
                    qw = None
            if not isinstance(qw, int) or qw <= 0:
                ms = v.get("HardwareInformation.MemorySize")
                if isinstance(ms, bytes):
                    try:
                        ms = int.from_bytes(ms[:4], "little")
                    except Exception:
                        ms = None
                qw = ms if isinstance(ms, int) and 0 < ms < _UINT32_CAP else None
            res.append({"name": str(name).strip(), "qw_mem": qw})
    except Exception:
        pass
    return res


def _wmi_adapters(timeout=6) -> list:
    """[{"name", "ram"}] via Win32_VideoController (PowerShell oculto). Só usado como último recurso."""
    try:
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
               "Get-CimInstance Win32_VideoController | ForEach-Object { \"$($_.Name)|$($_.AdapterRAM)\" }"]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                             creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace")
        res = []
        for line in (out.stdout or "").splitlines():
            if "|" not in line:
                continue
            name, ram = line.rsplit("|", 1)
            try:
                ram = int(ram.strip())
            except Exception:
                ram = None
            if ram is not None and ram >= _UINT32_CAP:
                ram = None  # saturado no teto de 4 GB
            res.append({"name": name.strip(), "ram": ram})
        return res
    except Exception:
        return []


# ----------------------------------------------------------------------------
# Leitor PDH
# ----------------------------------------------------------------------------
class GpuCounters:
    """Lê utilização/VRAM de todas as GPUs via contadores PDH do Windows."""

    PATH_UTIL = r"\GPU Engine(*)\Utilization Percentage"
    PATH_DED = r"\GPU Adapter Memory(*)\Dedicated Usage"
    PATH_COMMIT = r"\GPU Adapter Memory(*)\Total Committed"
    PATH_SHARED = r"\GPU Adapter Memory(*)\Shared Usage"

    def __init__(self, use_wmi: bool = True, background: bool = False):
        """background=True: faz o setup PDH (~1 s, enumera as engines) numa thread daemon;
        `available` fica False e read() devolve None até terminar."""
        self._available = False
        self.ready = False
        self.last_latency_ms = 0.0
        self.fail_count = 0
        self._lock = threading.Lock()
        self._pdh = None
        self._query = None
        self._counters = {}
        self._adapters = []      # ordem estável dos adaptadores conhecidos
        self._dx = {}
        self._class = []
        self._wmi = None
        self._use_wmi = use_wmi
        self._names_cache = {}
        self._last_collect = 0.0
        if background:
            threading.Thread(target=self._safe_init, name="GpuCounters-init", daemon=True).start()
        else:
            self._safe_init()

    def _safe_init(self):
        try:
            self._init()
        except Exception:
            self.close()
            self._available = False
        finally:
            self.ready = True

    @property
    def available(self) -> bool:
        return self.ready and self._available

    @available.setter
    def available(self, v: bool):
        self._available = bool(v)

    # ---- inicialização -------------------------------------------------------
    def _init(self):
        if sys.platform != "win32" or wt is None:
            return
        pdh = ctypes.WinDLL("pdh.dll")
        pdh.PdhOpenQueryW.argtypes = [wt.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        pdh.PdhOpenQueryW.restype = wt.LONG
        pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        pdh.PdhAddEnglishCounterW.restype = wt.LONG
        pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
        pdh.PdhCollectQueryData.restype = wt.LONG
        pdh.PdhGetFormattedCounterArrayW.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
                                                     ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
        pdh.PdhGetFormattedCounterArrayW.restype = wt.LONG
        pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]
        pdh.PdhCloseQuery.restype = wt.LONG
        pdh.PdhRemoveCounter.argtypes = [ctypes.c_void_p]
        pdh.PdhRemoveCounter.restype = wt.LONG
        self._pdh = pdh

        q = ctypes.c_void_p()
        if _u32(pdh.PdhOpenQueryW(None, None, ctypes.byref(q))) != 0:
            return
        self._query = q

        for key, path in (("util", self.PATH_UTIL), ("ded", self.PATH_DED),
                          ("commit", self.PATH_COMMIT), ("shared", self.PATH_SHARED)):
            h = ctypes.c_void_p()
            rc = _u32(pdh.PdhAddEnglishCounterW(q, path, None, ctypes.byref(h)))
            if rc == 0 and h.value:
                self._counters[key] = h
        if "util" not in self._counters:
            # sem GPU Engine não há o que medir (driver WDDM < 2.4 ou sem GPU)
            self.close()
            return

        # primeira amostra (contadores de taxa precisam de 2 coletas)
        pdh.PdhCollectQueryData(q)
        self._last_collect = time.perf_counter()

        self._dx = _directx_adapters()
        self._class = _class_adapters()
        self._available = True

    def close(self):
        try:
            if self._pdh is not None and self._query is not None:
                self._pdh.PdhCloseQuery(self._query)
        except Exception:
            pass
        self._query = None
        self._counters = {}

    def __del__(self):  # pragma: no cover
        try:
            self.close()
        except Exception:
            pass

    # ---- PDH helpers ---------------------------------------------------------
    def _read_array(self, h) -> list:
        """Devolve [(instance_name, value)] de um contador curinga; [] se ainda não há dados."""
        pdh = self._pdh
        bs = wt.DWORD(0)
        n = wt.DWORD(0)
        rc = _u32(pdh.PdhGetFormattedCounterArrayW(h, PDH_FMT_DOUBLE, ctypes.byref(bs), ctypes.byref(n), None))
        if rc != PDH_MORE_DATA or bs.value == 0:
            return []
        buf = ctypes.create_string_buffer(bs.value + 64)
        rc = _u32(pdh.PdhGetFormattedCounterArrayW(h, PDH_FMT_DOUBLE, ctypes.byref(bs), ctypes.byref(n), buf))
        if rc != 0:
            return []
        items = ctypes.cast(buf, ctypes.POINTER(_PDH_FMT_COUNTERVALUE_ITEM_W))
        out = []
        for i in range(n.value):
            it = items[i]
            st = it.FmtValue.CStatus
            if st not in (PDH_CSTATUS_VALID_DATA, PDH_CSTATUS_NEW_DATA):
                continue
            name = it.szName
            if not name:
                continue
            out.append((name, float(it.FmtValue.doubleValue)))
        return out

    # ---- nomes ---------------------------------------------------------------
    def _resolve(self, luid: int, order: int) -> tuple:
        """-> (name, mem_total_bytes|None, shared_total_bytes|None, vendor|None)"""
        if luid in self._names_cache:
            return self._names_cache[luid]
        name = None
        total = None
        shared = None
        vendor = None
        dx = self._dx.get(luid)
        if dx:
            name = dx["name"]
            vendor = dx["vendor"]
            shared = dx["shared"]
            total = dx["dedicated"] or None
            # prefere qwMemorySize do driver (bate com nvidia-smi) quando o nome casa
            for c in self._class:
                if c["name"].lower() == name.lower() and c["qw_mem"]:
                    total = c["qw_mem"]
                    break
        if name is None and 0 <= order < len(self._class):
            c = self._class[order]
            name = c["name"]
            total = c["qw_mem"]
        if name is None and self._use_wmi:
            if self._wmi is None:
                self._wmi = _wmi_adapters()
            if 0 <= order < len(self._wmi):
                name = self._wmi[order]["name"]
                total = self._wmi[order]["ram"]
        if name is None:
            name = "GPU %d" % order
        res = (name, total, shared, vendor)
        self._names_cache[luid] = res
        return res

    # ---- leitura -------------------------------------------------------------
    def read(self):
        if not self.available or self.fail_count > 3:
            return None
        try:
            with self._lock:
                if self._query is None:
                    return None
                return self._read_locked()
        except Exception:
            self.fail_count += 1
            return None

    def _read_locked(self):
        t0 = time.perf_counter()
        pdh = self._pdh
        rc = _u32(pdh.PdhCollectQueryData(self._query))
        if rc != 0 and rc != PDH_NO_DATA:
            self.fail_count += 1
            return None

        # utilização: por adaptador -> por tipo de engine -> soma; util = max entre tipos
        per_adapter = {}   # key (luid, phys) -> {etype: sum}
        for inst, val in self._read_array(self._counters["util"]):
            m = _INST_RE.match(inst)
            if not m:
                continue
            luid = (int(m.group("hi"), 16) << 32) | int(m.group("lo"), 16)
            key = (luid, int(m.group("phys")))
            et = (m.group("etype") or "?")
            d = per_adapter.setdefault(key, {})
            d[et] = d.get(et, 0.0) + val

        mem = {}  # key -> {"ded":..., "commit":..., "shared":...}
        for ck in ("ded", "commit", "shared"):
            h = self._counters.get(ck)
            if not h:
                continue
            for inst, val in self._read_array(h):
                m = _INST_RE.match(inst)
                if not m:
                    continue
                luid = (int(m.group("hi"), 16) << 32) | int(m.group("lo"), 16)
                key = (luid, int(m.group("phys")))
                mem.setdefault(key, {})[ck] = val

        keys = set(per_adapter) | set(mem)
        if not keys:
            self.last_latency_ms = (time.perf_counter() - t0) * 1000
            return []

        # ordem estável: adaptadores já vistos mantêm a posição
        for k in sorted(keys):
            if k not in self._adapters:
                self._adapters.append(k)

        gpus = []
        for order, key in enumerate(self._adapters):
            if key not in keys:
                continue
            luid, _phys = key
            name, total_b, shared_b, vendor = self._resolve(luid, order)
            eng = per_adapter.get(key, {})
            util = max(eng.values()) if eng else 0.0
            util = max(0.0, min(100.0, util))
            m = mem.get(key, {})
            ded = m.get("ded")
            commit = m.get("commit")
            shared = m.get("shared")
            mem_used = None
            mem_total = None
            if total_b and total_b > 0 and total_b >= 256 * 1024 * 1024:
                mem_total = total_b / 1048576.0
                mem_used = (ded if ded is not None else commit)
                mem_used = mem_used / 1048576.0 if mem_used is not None else None
            else:
                # iGPU: pouca/nenhuma VRAM dedicada -> usa memória compartilhada
                if commit is not None:
                    mem_used = commit / 1048576.0
                elif shared is not None:
                    mem_used = shared / 1048576.0
                if shared_b:
                    mem_total = shared_b / 1048576.0
            if mem_used is not None and mem_total is not None and mem_used > mem_total:
                mem_total = mem_used
            gpus.append({
                "name": name,
                "util": round(util, 1),
                "mem_used": round(mem_used, 1) if mem_used is not None else None,
                "mem_total": round(mem_total, 1) if mem_total is not None else None,
                "temp": None, "power": None, "power_limit": None, "fan": None,
                "clock_sm": None, "clock_mem": None,
                "_vendor": vendor, "_luid": luid,
            })

        # esconde adaptadores de software da Microsoft (Basic Render/Remote Display)
        # quando existe pelo menos uma GPU real
        real = [g for g in gpus if g["_vendor"] != _MICROSOFT_VENDOR
                and "microsoft basic" not in g["name"].lower()
                and "remote display" not in g["name"].lower()]
        if real:
            gpus = real
        for g in gpus:
            g.pop("_vendor", None)
            g.pop("_luid", None)

        self.fail_count = 0
        self.last_latency_ms = (time.perf_counter() - t0) * 1000
        return gpus


# ----------------------------------------------------------------------------
# NVML (nvml.dll) — os mesmos dados do nvidia-smi, sem abrir um processo
# ----------------------------------------------------------------------------
class _NvmlUtil(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _NvmlMem(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class _NvmlMemV2(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint), ("total", ctypes.c_ulonglong), ("reserved", ctypes.c_ulonglong),
                ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class _NvmlFieldValue(ctypes.Structure):
    _fields_ = [("fieldId", ctypes.c_uint), ("scopeId", ctypes.c_uint), ("timestamp", ctypes.c_longlong),
                ("latencyUsec", ctypes.c_longlong), ("valueType", ctypes.c_int), ("nvmlReturn", ctypes.c_int),
                ("value", ctypes.c_ulonglong)]


_NVML_FI_DEV_MEMORY_TEMP = 82
_NVML_VALUE_TYPE_UINT = 1


class Nvml:
    """Leitura de GPUs NVIDIA via nvml.dll (ctypes; cada chamada solta o GIL e custa < 1 ms).

    Substitui o `nvidia-smi` em sondagem: antes o app abria ~70 processos nvidia-smi por
    minuto (overview a cada 1,5 s + sensores a cada 2 s, ~80 ms cada). `read()` devolve
    as mesmas grandezas que o nvidia-smi --query-gpu e guarda o resultado por `ttl` s,
    para que backend e SensorHub compartilhem uma única leitura."""

    def __init__(self, ttl=0.8):
        self.ok = False
        self.error = None
        self.ttl = ttl
        self._lock = threading.Lock()
        self._cache = None
        self._cache_t = 0.0
        self._dll = None
        self._handles = []
        self._names = []
        self._mem_v2 = True
        self._mem_temp = True
        try:
            self._init()
        except Exception as e:  # sem driver NVIDIA, DLL antiga etc.
            self.error = str(e)[:200]
            self.ok = False

    @staticmethod
    def _dll_paths():
        root = os.environ.get("SystemRoot", r"C:\Windows")
        pf = os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles", r"C:\Program Files")
        return [os.path.join(root, "System32", "nvml.dll"),
                os.path.join(pf, "NVIDIA Corporation", "NVSMI", "nvml.dll")]

    def _init(self):
        if sys.platform != "win32":
            raise OSError("NVML só no Windows")
        dll = None
        for p in self._dll_paths():
            if os.path.isfile(p):
                dll = ctypes.CDLL(p)
                break
        if dll is None:
            raise OSError("nvml.dll não encontrada")
        rc = dll.nvmlInit_v2()
        if rc != 0:
            raise OSError("nvmlInit_v2 falhou (%d)" % rc)
        self._dll = dll
        n = ctypes.c_uint(0)
        if dll.nvmlDeviceGetCount_v2(ctypes.byref(n)) != 0:
            raise OSError("nvmlDeviceGetCount falhou")
        for i in range(n.value):
            h = ctypes.c_void_p()
            if dll.nvmlDeviceGetHandleByIndex_v2(ctypes.c_uint(i), ctypes.byref(h)) != 0:
                continue
            buf = ctypes.create_string_buffer(96)
            name = "GPU NVIDIA %d" % i
            if dll.nvmlDeviceGetName(h, buf, ctypes.c_uint(96)) == 0:
                name = buf.value.decode("utf-8", "replace").strip() or name
            self._handles.append((i, h))
            self._names.append(name)
        self.ok = bool(self._handles)
        if not self.ok:
            self.error = "NVML não listou GPUs"

    def _uint(self, fn, h, *args):
        v = ctypes.c_uint(0)
        try:
            if fn(h, *args, ctypes.byref(v)) == 0:
                return int(v.value)
        except Exception:
            pass
        return None

    def _memory(self, h):
        d = self._dll
        if self._mem_v2:
            m = _NvmlMemV2()
            m.version = ctypes.sizeof(_NvmlMemV2) | (2 << 24)
            try:
                if d.nvmlDeviceGetMemoryInfo_v2(h, ctypes.byref(m)) == 0:
                    return m.used, m.total
            except Exception:
                pass
            self._mem_v2 = False
        m = _NvmlMem()
        if d.nvmlDeviceGetMemoryInfo(h, ctypes.byref(m)) == 0:
            return m.used, m.total
        return None, None

    def _memory_temp(self, h):
        if not self._mem_temp:
            return None
        fv = _NvmlFieldValue()
        fv.fieldId = _NVML_FI_DEV_MEMORY_TEMP
        try:
            rc = self._dll.nvmlDeviceGetFieldValues(h, ctypes.c_int(1), ctypes.byref(fv))
        except Exception:
            rc = -1
        if rc != 0 or fv.nvmlReturn != 0:
            self._mem_temp = False  # GDDR6 de consumo não informa: não pergunta de novo
            return None
        v = fv.value & 0xFFFFFFFF if fv.valueType == _NVML_VALUE_TYPE_UINT else fv.value
        return float(v) if 0 < v < 150 else None

    def _read_now(self):
        d = self._dll
        out = []
        for (i, h), name in zip(self._handles, self._names):
            u = _NvmlUtil()
            util = float(u.gpu) if d.nvmlDeviceGetUtilizationRates(h, ctypes.byref(u)) == 0 else None
            used, total = self._memory(h)
            temp = self._uint(d.nvmlDeviceGetTemperature, h, ctypes.c_int(0))
            pw = self._uint(d.nvmlDeviceGetPowerUsage, h)
            pl = self._uint(d.nvmlDeviceGetEnforcedPowerLimit, h)
            fan = self._uint(d.nvmlDeviceGetFanSpeed, h)
            out.append({
                "index": i, "name": name, "util": util,
                "mem_used": round(used / 1048576.0) if used is not None else None,
                "mem_total": round(total / 1048576.0) if total is not None else None,
                "temp": float(temp) if temp is not None else None,
                "power": round(pw / 1000.0, 2) if pw is not None else None,
                "power_limit": round(pl / 1000.0, 2) if pl is not None else None,
                "fan": float(fan) if fan is not None else None,
                "clock_gr": self._uint(d.nvmlDeviceGetClockInfo, h, ctypes.c_int(0)),
                "clock_sm": self._uint(d.nvmlDeviceGetClockInfo, h, ctypes.c_int(1)),
                "clock_mem": self._uint(d.nvmlDeviceGetClockInfo, h, ctypes.c_int(2)),
                "mem_temp": self._memory_temp(h),
            })
        return out

    def read(self):
        """Lista de GPUs (dicts novos a cada chamada) ou None se a NVML falhar."""
        if not self.ok:
            return None
        with self._lock:
            now = time.monotonic()
            if self._cache is None or now - self._cache_t >= self.ttl:
                try:
                    self._cache = self._read_now()
                except Exception as e:
                    self.error = str(e)[:200]
                    self._cache = None
                self._cache_t = now
            cache = self._cache
        return [dict(g) for g in cache] if cache is not None else None


_nvml_singleton = None
_nvml_lock = threading.Lock()


def get_nvml():
    """Instância compartilhada de Nvml (ou None se a NVML não estiver disponível)."""
    global _nvml_singleton
    with _nvml_lock:
        if _nvml_singleton is None:
            _nvml_singleton = Nvml()
        return _nvml_singleton if _nvml_singleton.ok else None


# ----------------------------------------------------------------------------
# Autoteste
# ----------------------------------------------------------------------------
def _nvidia_smi_snapshot():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=4,
                             creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace")
        if out.returncode != 0:
            return None
        return [l.strip() for l in out.stdout.strip().splitlines() if l.strip()]
    except Exception:
        return None


def gpu_fallback_selftest():
    """Imprime adaptadores e 3 leituras com 1 s de intervalo (e nvidia-smi, se existir, para comparar)."""
    print("gpu_fallback selftest")
    t0 = time.perf_counter()
    gc = GpuCounters()
    print("  init: %.1f ms, available=%s, counters=%s" % ((time.perf_counter() - t0) * 1000, gc.available,
                                                         sorted(gc._counters.keys())))
    if not gc.available:
        print("  contadores PDH de GPU indisponíveis nesta máquina.")
        return
    print("  adaptadores (registro DirectX, por LUID):")
    for luid, a in sorted(gc._dx.items()):
        ded = a["dedicated"]
        print("    luid=0x%08X_0x%08X vendor=0x%04X  %-40s dedicada=%s MB" % (
            luid >> 32, luid & 0xFFFFFFFF, a["vendor"] or 0, a["name"],
            ("%.0f" % (ded / 1048576)) if ded else "-"))
    for c in gc._class:
        print("    classe Display: %-40s qwMemorySize=%s MB" % (
            c["name"], ("%.0f" % (c["qw_mem"] / 1048576)) if c["qw_mem"] else "-"))
    for i in range(3):
        time.sleep(1.0)
        g = gc.read()
        smi = _nvidia_smi_snapshot()
        print("  leitura %d (%.2f ms):" % (i + 1, gc.last_latency_ms))
        for d in (g or []):
            print("    %-30s util=%5.1f%%  vram=%s/%s MB" % (
                d["name"], d["util"],
                ("%.0f" % d["mem_used"]) if d["mem_used"] is not None else "-",
                ("%.0f" % d["mem_total"]) if d["mem_total"] is not None else "-"))
        if g is None:
            print("    read() -> None")
        if smi:
            for line in smi:
                print("    nvidia-smi: %s" % line)
    gc.close()


if __name__ == "__main__":
    gpu_fallback_selftest()

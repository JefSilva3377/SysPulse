"""SysPulse – sensores de hardware (temperaturas, ventoinhas, clocks, consumo).

`SensorHub` amostra vários provedores a cada 2 s numa thread daemon e mantém um
buffer circular de 1 h por sensor (ADENDO 2 do CONTRACT.md, seção "Sensores").

Provedores (cada um isolado: a falha de um nunca derruba os outros):
  nvidia-smi  GPUs NVIDIA (temperatura, ventoinha, consumo, carga, clocks, VRAM)
  storage     temperatura/desgaste dos discos (WMI root\\Microsoft\\Windows\\Storage, requer admin)
  lhm         LibreHardwareMonitorLib.dll via pythonnet (CPU/placa/memória; driver de kernel, admin)
  lhm-wmi     aplicativo LibreHardwareMonitor/OpenHardwareMonitor em execução (WMI)
  acpi        zonas térmicas ACPI (raramente presentes em placas X99 "genéricas")
  pdh         carga da CPU, clocks efetivos por núcleo e uso de RAM (sempre disponível)

Tudo devolvido pelos métodos públicos é JSON-serializável e nenhum deles levanta exceção.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque

import psutil

import settings_store

try:
    from gpu_fallback import get_nvml as _get_nvml  # nvml.dll: leituras de GPU sem processo
except Exception:  # pragma: no cover
    _get_nvml = None

CREATE_NO_WINDOW = 0x08000000

INTERVAL = 2.0          # s entre amostras
HISTORY_LEN = 1800      # 1800 × 2 s = 1 h

LHM_HINT = ("A temperatura da CPU nesta placa só pode ser lida com a biblioteca LibreHardwareMonitor "
            "(driver de kernel). Coloque LibreHardwareMonitorLib.dll em vendor\\LibreHardwareMonitor\\ "
            "e execute como administrador.")

_HW_ORDER = {"cpu": 0, "gpu": 1, "memory": 2, "board": 3, "disk": 4}

# tipo de sensor LHM -> (kind do contrato, unidade, sufixo do id, fator)
_LHM_TYPES = {
    "Temperature": ("temp", "°C", "temp", 1.0),
    "Fan": ("fan", "RPM", "fan", 1.0),
    "Control": ("fan", "%", "fanpct", 1.0),
    "Power": ("power", "W", "power", 1.0),
    "Load": ("load", "%", "load", 1.0),
    "Clock": ("clock", "MHz", "clock", 1.0),
    "Voltage": ("voltage", "V", "voltage", 1.0),
    "Data": ("data", "MB", "data", 1024.0),        # LHM: GB
    "SmallData": ("data", "MB", "data", 1.0),      # LHM: MB
}


# ----------------------------------------------------------------------------
# utilidades
# ----------------------------------------------------------------------------
def _run(cmd, timeout=8):
    """Executa comando sem abrir janela e devolve (stdout+stderr, returncode)."""
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                             creationflags=CREATE_NO_WINDOW, shell=isinstance(cmd, str),
                             encoding="utf-8", errors="replace")
        return (out.stdout or "") + (out.stderr or ""), out.returncode
    except Exception:
        return "", -1


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _num(v):
    """Converte para float; '[N/A]', 'N/A', '', None -> None."""
    if v is None:
        return None
    try:
        f = float(str(v).strip())
    except Exception:
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def _plural(n, one, many) -> str:
    """'1 sensor', '3 sensores' (sem o '(es)' genérico)."""
    return f"{n} {one if n == 1 else many}"


def _slug(s) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(s or "").strip().lower()).strip("_")
    return s or "x"


def _settings_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "SysPulse", "settings.json")


def _project_dirs():
    dirs = [os.path.dirname(os.path.abspath(__file__))]
    try:
        dirs.append(os.path.dirname(os.path.abspath(sys.executable)))
    except Exception:
        pass
    mp = getattr(sys, "_MEIPASS", None)
    if mp:
        dirs.append(mp)
    out = []
    for d in dirs:
        if d and d not in out:
            out.append(d)
    return out


def find_lhm_dll():
    for d in _project_dirs():
        p = os.path.join(d, "vendor", "LibreHardwareMonitor", "LibreHardwareMonitorLib.dll")
        if os.path.isfile(p):
            return p
    return None


def default_thresholds(hw, kind, sid="", info=None):
    """Limites padrão (warn, crit) do contrato."""
    if kind != "temp":
        return None, None
    if hw == "cpu":
        return 80.0, 95.0
    if hw == "gpu":
        if sid.endswith(".mem_temp"):
            return 90.0, 105.0   # GDDR6/6X limita em ~110 °C
        return 80.0, 90.0
    if hw == "disk":
        media = (info or {}).get("media")
        return (50.0, 60.0) if media == "HDD" else (60.0, 70.0)
    if hw == "board":
        return 80.0, 95.0
    if hw == "memory":
        return 70.0, 85.0
    return None, None


def _reading(sid, hw, hw_name, kind, name, value, unit, info=None):
    return {"id": sid, "hw": hw, "hw_name": hw_name, "kind": kind, "name": name,
            "value": value, "unit": unit, "info": info}


class _WmiThread:
    """CoInitialize/CoUninitialize para threads que usam WMI via win32com."""

    def __enter__(self):
        self.ok = False
        try:
            import pythoncom
            pythoncom.CoInitialize()
            self.ok = True
        except Exception:
            pass
        return self

    def __exit__(self, *a):
        if self.ok:
            try:
                import pythoncom
                pythoncom.CoUninitialize()
            except Exception:
                pass
        return False


def _wmi(namespace):
    import win32com.client
    return win32com.client.GetObject("winmgmts:{impersonationLevel=impersonate}!\\\\.\\" + namespace)


# ----------------------------------------------------------------------------
# provedores
# ----------------------------------------------------------------------------
class Provider:
    id = "?"
    interval = INTERVAL     # > INTERVAL => roda na thread lenta e o resultado fica em cache
    first_delay = 0.0       # provedores lentos: atraso da 1ª leitura (espalha a carga ao abrir o app)

    def __init__(self):
        self.ok = False
        self.msg = "Aguardando primeira leitura…"
        self.ms = None
        self.cache = []
        self.next_due = 0.0

    def sample(self):  # pragma: no cover - sobrescrito
        return []

    def run(self):
        """Executa sample() com isolamento total; devolve lista de leituras."""
        t0 = time.perf_counter()
        try:
            res = self.sample() or []
        except Exception as e:
            self.ok = False
            self.msg = f"Erro: {e}"[:300]
            res = []
        self.ms = round((time.perf_counter() - t0) * 1000, 1)
        self.cache = res
        return res

    def close(self):
        pass

    def source(self):
        return {"id": self.id, "ok": bool(self.ok), "msg": str(self.msg), "ms": self.ms}


class NvidiaSmiProvider(Provider):
    id = "nvidia-smi"
    FIELDS = ["index", "name", "temperature.gpu", "fan.speed", "power.draw", "utilization.gpu",
              "clocks.gr", "clocks.mem", "memory.used", "temperature.memory"]
    # (campo, sufixo do id, kind, unidade, nome)
    MAP = [
        ("temperature.gpu", "temp", "temp", "°C", "Temperatura"),
        ("fan.speed", "fan", "fan", "%", "Ventoinha"),
        ("power.draw", "power", "power", "W", "Consumo"),
        ("utilization.gpu", "load", "load", "%", "Carga"),
        ("clocks.gr", "clock_core", "clock", "MHz", "Clock do núcleo"),
        ("clocks.mem", "clock_mem", "clock", "MHz", "Clock da memória"),
        ("memory.used", "vram", "data", "MB", "VRAM em uso"),
        ("temperature.memory", "mem_temp", "temp", "°C", "Temperatura da memória"),
    ]

    # campo da NVML (gpu_fallback.Nvml.read) para cada campo do nvidia-smi
    NVML_KEYS = {"temperature.gpu": "temp", "fan.speed": "fan", "power.draw": "power",
                 "utilization.gpu": "util", "clocks.gr": "clock_gr", "clocks.mem": "clock_mem",
                 "memory.used": "mem_used", "temperature.memory": "mem_temp"}

    def __init__(self, use_nvml=True):
        super().__init__()
        self.exe = shutil.which("nvidia-smi")
        if not self.exe and os.path.exists(r"C:\Windows\System32\nvidia-smi.exe"):
            self.exe = r"C:\Windows\System32\nvidia-smi.exe"
        self.fields = list(self.FIELDS)
        self.fails = 0
        # NVML: mesmas leituras sem abrir um processo nvidia-smi a cada 2 s
        self.nvml = None
        if use_nvml and _get_nvml is not None:
            try:
                self.nvml = _get_nvml()
            except Exception:
                self.nvml = None
        if not self.exe and self.nvml is None:
            self.msg = "nvidia-smi não encontrado (sem GPU NVIDIA ou driver sem a ferramenta)"

    def _sample_nvml(self):
        gpus = self.nvml.read()
        if gpus is None:
            return None
        res = []
        for g in gpus:
            gi, name = g.get("index", 0), g.get("name") or "GPU NVIDIA"
            for field, suf, kind, unit, label in self.MAP:
                key = self.NVML_KEYS[field]
                v = g.get(key)
                if key == "mem_temp" and v is None:
                    continue  # GPU sem sensor de memória: não cria a série
                res.append(_reading(f"gpu{gi}.{suf}", "gpu", name, kind, label, _num(v), unit))
        self.ok = bool(gpus)
        self.msg = f"{_plural(len(gpus), 'GPU', 'GPUs')} NVIDIA (NVML)" if gpus else "NVML não listou GPUs"
        return res

    def sample(self):
        if self.nvml is not None:
            res = self._sample_nvml()
            if res is not None:
                return res
            self.nvml = None  # NVML falhou: volta ao nvidia-smi
        if not self.exe:
            self.ok = False
            return []
        if self.fails >= 5:  # recua: tenta só a cada ~30 s
            if time.time() < self.next_due:
                return []
        out, rc = _run([self.exe, "--query-gpu=" + ",".join(self.fields),
                        "--format=csv,noheader,nounits"], timeout=5)
        if rc != 0 and "temperature.memory" in self.fields and "field" in out.lower():
            self.fields.remove("temperature.memory")  # driver antigo
            out, rc = _run([self.exe, "--query-gpu=" + ",".join(self.fields),
                            "--format=csv,noheader,nounits"], timeout=5)
        if rc != 0 or not out.strip():
            self.fails += 1
            self.next_due = time.time() + 30
            self.ok = False
            self.msg = "nvidia-smi falhou: " + (out.strip().splitlines() or ["sem saída"])[0][:200]
            return []
        self.fails = 0
        res = []
        n = len(self.fields)
        gpus = 0
        for line in out.strip().splitlines():
            parts = [x.strip() for x in line.split(",")]
            if len(parts) < n:
                continue
            # o nome pode conter vírgulas: índice é o 1º, valores numéricos são os últimos n-2
            idx = parts[0]
            nums = parts[len(parts) - (n - 2):]
            name = ", ".join(parts[1:len(parts) - (n - 2)])
            vals = dict(zip(self.fields[2:], nums))
            try:
                gi = int(idx)
            except Exception:
                gi = gpus
            gpus += 1
            for field, suf, kind, unit, label in self.MAP:
                if field not in vals:
                    continue
                v = _num(vals[field])
                res.append(_reading(f"gpu{gi}.{suf}", "gpu", name, kind, label, v, unit))
        self.ok = gpus > 0
        self.msg = f"{_plural(gpus, 'GPU', 'GPUs')} NVIDIA" if gpus else "nvidia-smi não listou GPUs"
        return res


class StorageProvider(Provider):
    id = "storage"
    interval = 30.0
    first_delay = 5.0   # WMI de armazenamento (~200 ms de CPU no WmiPrvSE) depois da abertura

    MEDIA = {3: "HDD", 4: "SSD", 5: "SSD"}  # 5 = SCM

    def sample(self):
        with _WmiThread():
            w = _wmi(r"root\Microsoft\Windows\Storage")
            disks = {}
            rel = {}
            for d in w.ExecQuery("SELECT * FROM MSFT_PhysicalDisk"):
                try:
                    dev = str(d.DeviceId)
                    mt = int(d.MediaType or 0)
                    bus = int(d.BusType or 0)
                    media = self.MEDIA.get(mt) or ("SSD" if bus == 17 else "?")
                    disks[dev] = {"name": (d.FriendlyName or f"Disco {dev}").strip(),
                                  "serial": (d.SerialNumber or "").strip(), "media": media}
                    rel[dev] = d.Path_.RelPath
                except Exception:
                    continue
            if not disks:
                self.ok = False
                self.msg = "Nenhum disco físico encontrado"
                return []
            counters = {}
            try:
                # A enumeração direta de MSFT_StorageReliabilityCounter volta vazia;
                # os contadores só aparecem pela associação com cada disco físico.
                for dev, rp in rel.items():
                    for r in w.ExecQuery("ASSOCIATORS OF {%s} WHERE AssocClass = "
                                         "MSFT_PhysicalDiskToStorageReliabilityCounter" % rp):
                        counters[dev] = r
            except Exception as e:
                code = getattr(e, "args", [None])[0]
                txt = str(e)
                if code == -2147217405 or "80041003" in txt or not is_admin():
                    self.ok = False
                    self.msg = "Requer administrador"
                    return []
                raise
        if not counters:
            self.ok = False
            self.msg = "Requer administrador" if not is_admin() else "Discos não informam contadores de confiabilidade"
            return []
        res = []
        n_temp = 0
        for dev, d in sorted(disks.items(), key=lambda kv: kv[0]):
            r = counters.get(dev)
            if r is None:
                continue
            key = _slug(d["serial"]) if d["serial"] else dev
            temp = _num(getattr(r, "Temperature", None))
            if temp is not None and temp <= 0:
                temp = None
            tmax = _num(getattr(r, "TemperatureMax", None))
            wear = _num(getattr(r, "Wear", None))
            poh = _num(getattr(r, "PowerOnHours", None))
            info = {"device_id": dev, "serial": d["serial"], "media": d["media"],
                    "power_on_hours": int(poh) if poh is not None else None,
                    "wear": wear, "temp_max": tmax if tmax else None}
            if temp is not None:
                n_temp += 1
            res.append(_reading(f"disk.{key}.temp", "disk", d["name"], "temp", "Temperatura",
                                temp, "°C", info))
            if wear is not None:
                res.append(_reading(f"disk.{key}.wear", "disk", d["name"], "load", "Desgaste",
                                    wear, "%", info))
        self.ok = n_temp > 0
        self.msg = (f"{_plural(n_temp, 'disco', 'discos')} com temperatura" if n_temp
                    else "Discos não informam temperatura")
        return res


def _lhm_hw_kind(hwtype: str, ident: str = ""):
    t = (hwtype or "").lower()
    i = (ident or "").lower()
    if t == "cpu" or "cpu/" in i:
        return "cpu"
    if t in ("motherboard", "superio", "embeddedcontroller") or i.startswith(("/lpc", "/motherboard", "/mainboard")):
        return "board"
    if t == "memory" or i.startswith(("/ram", "/memory")):
        return "memory"
    return None  # GPU/armazenamento/rede: cobertos por outros provedores


_MEM_PT = {
    "memory": "Uso da memória",
    "memory used": "Memória em uso",
    "memory available": "Memória disponível",
    "total memory": "Memória total",
    "virtual memory": "Uso da memória virtual",
    "virtual memory used": "Memória virtual em uso",
    "virtual memory available": "Memória virtual disponível",
}


def _lhm_reading(hw, hw_idx, hw_name, sname, stype, value, used):
    """Mapeia um sensor LHM para uma leitura do contrato (ou None para ignorar)."""
    m = _LHM_TYPES.get(str(stype))
    if m is None:
        return None
    kind, unit, suf, factor = m
    sname = str(sname or "").strip()
    if "distance to tjmax" in sname.lower():
        return None
    prefix = hw if hw_idx == 0 or hw != "cpu" else f"{hw}{hw_idx}"
    low = sname.lower()
    sid = None
    if hw == "cpu":
        if kind == "load" and low in ("cpu total", "total"):
            sid = f"{prefix}.load"
        else:
            mm = re.match(r"^(?:cpu )?core #(\d+)(?: thread #(\d+))?$", low)
            if mm:
                core = int(mm.group(1)) - 1
                mid = f"core{core}" + (f".t{int(mm.group(2)) - 1}" if mm.group(2) else "")
            elif low in ("cpu package", "package"):
                mid = "package"
            elif low == "core max":
                mid = "coremax"
            elif low in ("core average", "core avg"):
                mid = "coreavg"
            else:
                mid = _slug(sname)
            sid = f"{prefix}.{mid}.{suf}"
    elif hw == "memory":
        if kind == "load" and low == "memory":
            sid = "memory.load"
        elif kind == "data" and low == "memory used":
            sid = "memory.used.data"  # mesmo id da leitura do PDH: aparece uma vez só
        else:
            sid = f"memory.{_slug(sname)}.{suf}"
        sname = _MEM_PT.get(low, sname)
    else:
        sid = f"{prefix}.{_slug(sname)}.{suf}"
    base, k = sid, 2
    while sid in used:
        sid = base.rsplit(".", 1)[0] + f"_{k}." + suf if "." in base else f"{base}_{k}"
        k += 1
    used.add(sid)
    v = _num(value)
    if v is not None:
        v = v * factor
    return _reading(sid, hw, hw_name, kind, sname, v, unit)


# Um único Computer do LibreHardwareMonitor por processo. Vários Computer abertos ao
# mesmo tempo (ex.: duas instâncias do SensorHub) disputam o driver/Super I/O e o
# Update() pode causar "access violation" nativo, que nenhum except do Python pega.
_LHM_LOCK = threading.RLock()
_LHM_SHARED = {"computer": None, "error": None, "refs": 0}


class LhmProvider(Provider):
    """LibreHardwareMonitorLib.dll carregada via pythonnet (somente se a DLL existir)."""
    id = "lhm"

    def __init__(self):
        super().__init__()
        self.dll = None if os.environ.get("SYSPULSE_NO_LHM") else find_lhm_dll()
        self.computer = None
        self._ref = False
        self._closed = False
        self.init_error = None
        self.cpu_temp_ok = False
        self.inited = False
        if not self.dll:
            self.msg = "LibreHardwareMonitorLib.dll não encontrada em vendor\\LibreHardwareMonitor\\"

    def _init(self):
        self.inited = True
        with _LHM_LOCK:
            if _LHM_SHARED["computer"] is not None or _LHM_SHARED["error"]:
                self.computer = _LHM_SHARED["computer"]
                self.init_error = _LHM_SHARED["error"]
                if self.computer is not None and not self._ref:
                    _LHM_SHARED["refs"] += 1
                    self._ref = True
                return
            self._open_computer()
            _LHM_SHARED["computer"] = self.computer
            _LHM_SHARED["error"] = self.init_error
            if self.computer is not None:
                _LHM_SHARED["refs"] += 1
                self._ref = True

    def _open_computer(self):
        try:
            import clr  # pythonnet (já instalado como dependência do pywebview)
            d = os.path.dirname(self.dll)
            if d not in sys.path:
                sys.path.append(d)
            clr.AddReference(self.dll)
            from LibreHardwareMonitor.Hardware import Computer  # type: ignore
            c = Computer()
            for prop, val in (("IsCpuEnabled", True), ("IsMotherboardEnabled", True),
                              ("IsMemoryEnabled", True), ("IsStorageEnabled", False),
                              ("IsGpuEnabled", False), ("IsNetworkEnabled", False),
                              ("IsControllerEnabled", False)):
                try:
                    setattr(c, prop, val)
                except Exception:
                    pass
            c.Open()  # o pythonnet solta o GIL durante a chamada .NET (medido: < 15 ms de pausa)
            self.computer = c
        except Exception as e:
            txt = str(e)
            hint = ""
            if "0x80131515" in txt or "NotSupported" in txt or "loadFromRemoteSources" in txt:
                hint = " Desbloqueie o arquivo (Propriedades → Desbloquear) e as DLLs ao lado dele."
            elif "FileNotFound" in txt or "Could not load" in txt or "Não foi possível carregar" in txt:
                hint = " Copie também as DLLs dependentes (ex.: HidSharp.dll) para a mesma pasta."
            self.init_error = f"LibreHardwareMonitorLib.dll encontrada, mas não pôde ser carregada: {txt[:200]}.{hint}"
            self.computer = None

    def _walk(self, hw, out):
        try:
            hw.Update()
        except Exception:
            pass
        out.append(hw)
        try:
            for sub in hw.SubHardware:
                self._walk(sub, out)
        except Exception:
            pass

    def sample(self):
        if not self.dll:
            self.ok = False
            return []
        with _LHM_LOCK:  # abrir, Update() e leitura dos valores nunca em paralelo
            if self._closed:
                return []
            if not self.inited:
                self._init()
            if self.computer is None:
                self.ok = False
                self.msg = self.init_error or "LibreHardwareMonitor indisponível"
                return []
            return self._sample_locked()

    def _sample_locked(self):
        hws = []
        for hw in self.computer.Hardware:
            self._walk(hw, hws)
        res, used, idx = [], set(), {}
        top_kind = {}
        cpu_temps = 0
        cpu_temp_vals = 0
        for hw in hws:
            try:
                ident = str(hw.Identifier)
                kind = _lhm_hw_kind(str(hw.HardwareType), ident)
                if kind is None:
                    continue
                key = ident if kind == "cpu" else kind
                if key not in top_kind:
                    top_kind[key] = idx.get(kind, 0)
                    idx[kind] = idx.get(kind, 0) + 1
                hw_idx = top_kind[key]
                name = str(hw.Name)
                for s in hw.Sensors:
                    r = _lhm_reading(kind, hw_idx, name, str(s.Name), str(s.SensorType), s.Value, used)
                    if r is None:
                        continue
                    if r["hw"] == "cpu" and r["kind"] == "temp":
                        cpu_temps += 1
                        if r["value"] is not None:
                            cpu_temp_vals += 1
                    res.append(r)
            except Exception:
                continue
        res = _lhm_sane(res)
        self.cpu_temp_ok = cpu_temp_vals > 0
        if cpu_temp_vals:
            self.ok = True
            self.msg = f"{_plural(len(res), 'sensor', 'sensores')}; {_plural(cpu_temp_vals, 'temperatura', 'temperaturas')} de CPU"
        else:
            # sem driver, as leituras de CPU vêm zeradas (potência 0 W etc.): descartar
            res = [r for r in res if not (r["hw"] == "cpu" and r["kind"] != "load" and not r["value"])]
            self.ok = False
            extra = "" if is_admin() else " Execute o SysPulse como administrador."
            self.msg = ("LibreHardwareMonitor carregado, mas o driver de kernel não foi iniciado: "
                        "sem temperatura da CPU." + extra +
                        " (Versões ≥ 0.9.5 também exigem o PawnIO instalado.)")
        return res

    def close(self):
        with _LHM_LOCK:
            if self._ref:
                self._ref = False
                _LHM_SHARED["refs"] = max(0, _LHM_SHARED["refs"] - 1)
                if _LHM_SHARED["refs"] == 0 and _LHM_SHARED["computer"] is not None:
                    try:
                        _LHM_SHARED["computer"].Close()
                    except Exception:
                        pass
                    _LHM_SHARED["computer"] = None
                    _LHM_SHARED["error"] = None
            self.computer = None
            self.inited = False
            self._closed = True  # amostras atrasadas depois do close() não reabrem o LHM

    def reopen(self):
        with _LHM_LOCK:
            self._closed = False


_GENERIC_RE = re.compile(r"^board\.(temperature|voltage|fan)_(\d+)\.")


def _lhm_sane(res):
    """Descarta entradas que o chip Super I/O expõe sem nada ligado: temperaturas
    genéricas impossíveis (≥100 °C ou ≤0), ventoinhas paradas em 0 RPM (e o % delas),
    tensões genéricas quase zero e potências de CPU zeradas."""
    dead_fans = set()
    for r in res:
        m = _GENERIC_RE.match(r["id"])
        if m and m.group(1) == "fan" and r["kind"] == "fan" and not r["value"]:
            dead_fans.add(m.group(2))
    out = []
    for r in res:
        v = r["value"]
        m = _GENERIC_RE.match(r["id"])
        if r["kind"] == "temp" and v is not None and (v > 115 or (m and (v >= 100 or v <= 0))):
            continue
        if m and m.group(1) == "fan" and m.group(2) in dead_fans:
            continue
        if m and m.group(1) == "voltage" and v is not None and abs(v) < 0.5:
            continue
        if r["hw"] == "cpu" and r["kind"] == "power" and not v:
            continue
        out.append(r)
    return out


class LhmWmiProvider(Provider):
    """Lê o namespace WMI publicado pelo aplicativo LibreHardwareMonitor/OpenHardwareMonitor."""
    id = "lhm-wmi"
    NAMESPACES = (r"root\LibreHardwareMonitor", r"root\OpenHardwareMonitor")

    def __init__(self):
        super().__init__()
        self.conn = None
        self.ns = None
        self.hw = {}
        self.hw_t = 0.0
        self.retry_t = 0.0
        self.msg = "Aplicativo LibreHardwareMonitor/OpenHardwareMonitor não está em execução"
        self.cpu_temp_ok = False

    def _connect(self):
        for ns in self.NAMESPACES:
            try:
                self.conn = _wmi(ns)
                self.ns = ns
                self.hw_t = 0.0
                return True
            except Exception:
                continue
        self.conn = None
        return False

    def sample(self):
        now = time.time()
        if self.conn is None:
            if now < self.retry_t:
                return []
            self.retry_t = now + 30
            if not self._connect():
                self.ok = False
                self.cpu_temp_ok = False
                self.msg = "Aplicativo LibreHardwareMonitor/OpenHardwareMonitor não está em execução"
                return []
        try:
            if now - self.hw_t > 30 or not self.hw:
                hw = {}
                for h in self.conn.ExecQuery("SELECT Identifier,Name,HardwareType FROM Hardware"):
                    hw[str(h.Identifier)] = (str(h.HardwareType), str(h.Name))
                self.hw, self.hw_t = hw, now
            rows = list(self.conn.ExecQuery("SELECT Identifier,Name,SensorType,Value,Parent FROM Sensor"))
        except Exception:
            self.conn = None
            self.ok = False
            self.cpu_temp_ok = False
            self.msg = "Aplicativo LibreHardwareMonitor foi fechado"
            return []
        res, used, idx, top = [], set(), {}, {}
        cpu_vals = 0
        for s in rows:
            try:
                parent = str(s.Parent)
                htype, hname = self.hw.get(parent, ("", parent))
                kind = _lhm_hw_kind(htype, parent)
                if kind is None:
                    continue
                key = parent if kind == "cpu" else kind
                if key not in top:
                    top[key] = idx.get(kind, 0)
                    idx[kind] = idx.get(kind, 0) + 1
                r = _lhm_reading(kind, top[key], hname, s.Name, s.SensorType, s.Value, used)
                if r is None:
                    continue
                if r["hw"] == "cpu" and r["kind"] == "temp" and r["value"] is not None:
                    cpu_vals += 1
                res.append(r)
            except Exception:
                continue
        self.cpu_temp_ok = cpu_vals > 0
        self.ok = bool(res)
        self.msg = (f"{_plural(len(res), 'sensor', 'sensores')} via {self.ns}" if res
                    else f"{self.ns} sem sensores")
        return res


class AcpiProvider(Provider):
    id = "acpi"
    interval = 10.0
    first_delay = 8.0

    def __init__(self):
        super().__init__()
        self.disabled = False

    def sample(self):
        if self.disabled:
            return []
        res = []
        errs = []
        with _WmiThread():
            try:
                w = _wmi(r"root\wmi")
                for i, z in enumerate(w.ExecQuery("SELECT InstanceName,CurrentTemperature FROM MSAcpi_ThermalZoneTemperature")):
                    k = _num(z.CurrentTemperature)
                    v = round(k / 10.0 - 273.15, 1) if k else None
                    if v is not None and not (1 <= v <= 150):
                        v = None
                    res.append(_reading(f"board.acpi{i}.temp", "board", "ACPI", "temp",
                                        f"Zona térmica {i} ({z.InstanceName})", v, "°C"))
            except Exception as e:
                errs.append(str(e)[:80])
            if not res:
                try:
                    w = _wmi(r"root\cimv2")
                    for i, z in enumerate(w.ExecQuery(
                            "SELECT Name,Temperature,HighPrecisionTemperature FROM "
                            "Win32_PerfFormattedData_Counters_ThermalZoneInformation")):
                        hp = _num(getattr(z, "HighPrecisionTemperature", None))
                        k = hp / 10.0 if hp else _num(z.Temperature)
                        v = round(k - 273.15, 1) if k else None
                        if v is not None and not (1 <= v <= 150):
                            v = None
                        res.append(_reading(f"board.tz{i}.temp", "board", "ACPI", "temp",
                                            f"Zona térmica {z.Name}", v, "°C"))
                except Exception as e:
                    errs.append(str(e)[:80])
        if not any(r["value"] is not None for r in res):
            # placa sem zonas térmicas: não insiste (consulta custa ~1 s)
            self.disabled = True
            self.ok = False
            self.msg = "Sem zonas térmicas ACPI nesta placa"
            return []
        self.ok = True
        self.msg = _plural(len(res), "zona térmica", "zonas térmicas")
        return res


class PdhProvider(Provider):
    """Carga da CPU (psutil), clock efetivo por processador lógico (PDH) e uso de RAM."""
    id = "pdh"

    def __init__(self):
        super().__init__()
        self.cpu_name = self._cpu_name()
        self.base_mhz = None
        try:
            f = psutil.cpu_freq()
            if f and f.max:
                self.base_mhz = float(f.max)
        except Exception:
            pass
        if not self.base_mhz:
            try:
                import winreg
                k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
                self.base_mhz = float(winreg.QueryValueEx(k, "~MHz")[0])
            except Exception:
                self.base_mhz = None
        self.last_times = None
        self.last_load = None
        self.q = None
        self.c_all = None
        self.pdh_err = None
        self.pdh_tried = False   # abre a consulta PDH na 1ª amostra (custa ~0,9 s; fora do __init__)

    @staticmethod
    def _cpu_name():
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        except Exception:
            return "CPU"

    def _open_pdh(self):
        if not self.base_mhz:
            return
        try:
            import win32pdh
            q = win32pdh.OpenQuery()
            self.c_all = win32pdh.AddEnglishCounter(q, r"\Processor Information(*)\% Processor Performance")
            win32pdh.CollectQueryData(q)
            self.q = q
        except Exception as e:
            self.pdh_err = str(e)[:120]
            self.q = None

    @staticmethod
    def _times():
        t = psutil.cpu_times()
        busy = t.user + t.system + getattr(t, "interrupt", 0) + getattr(t, "dpc", 0)
        return busy, busy + t.idle

    def _cpu_load(self):
        # delta próprio de cpu_times: não interfere no psutil.cpu_percent(None) do backend
        busy, total = self._times()
        prev = self.last_times
        if prev is None:
            # 1ª leitura: base curta (thread de sensores, nunca a principal)
            time.sleep(0.1)
            prev = (busy, total)
            busy, total = self._times()
        elif total - prev[1] < 0.05:
            # amostras muito próximas (o relógio do Windows avança em ~15,6 ms):
            # mantém a base e repete o último valor em vez de devolver vazio
            return self.last_load
        self.last_times = (busy, total)
        if total <= prev[1]:
            return self.last_load
        self.last_load = max(0.0, min(100.0, (busy - prev[0]) / (total - prev[1]) * 100.0))
        return self.last_load

    def sample(self):
        res = []
        try:
            res.append(_reading("cpu.load", "cpu", self.cpu_name, "load", "Carga total", self._cpu_load(), "%"))
        except Exception:
            pass
        try:
            vm = psutil.virtual_memory()
            res.append(_reading("memory.load", "memory", "Memória RAM", "load", "Uso da memória",
                                float(vm.percent), "%"))
            res.append(_reading("memory.used.data", "memory", "Memória RAM", "data", "Memória em uso",
                                round(vm.used / 1048576.0), "MB"))
        except Exception:
            pass
        n_clock = 0
        if not self.pdh_tried:
            self.pdh_tried = True
            self._open_pdh()
        if self.q is not None:
            try:
                import win32pdh
                win32pdh.CollectQueryData(self.q)
                arr = win32pdh.GetFormattedCounterArray(self.c_all, win32pdh.PDH_FMT_DOUBLE)
                lps = []
                total = None
                for inst, v in arr.items():
                    if "_total" in inst.lower():
                        if inst.lower() == "_total":
                            total = v
                        continue
                    try:
                        g, n = inst.split(",")
                        lps.append(((int(g), int(n)), v))
                    except Exception:
                        continue
                lps.sort()
                if total is not None:
                    res.append(_reading("cpu.clock", "cpu", self.cpu_name, "clock", "Clock efetivo",
                                        round(self.base_mhz * total / 100.0), "MHz"))
                    n_clock += 1
                for i, (_, v) in enumerate(lps):
                    res.append(_reading(f"cpu.lp{i}.clock", "cpu", self.cpu_name, "clock",
                                        f"Clock CPU {i}", round(self.base_mhz * v / 100.0), "MHz"))
                    n_clock += 1
            except Exception as e:
                self.pdh_err = str(e)[:120]
        self.ok = bool(res)
        self.msg = "Carga da CPU e uso de RAM" + (f"; clocks de {_plural(n_clock - 1, 'processador lógico', 'processadores lógicos')}"
                                                   if n_clock > 1 else
                                                   (f" (clocks indisponíveis: {self.pdh_err})" if self.pdh_err else ""))
        return res

    def close(self):
        try:
            if self.q is not None:
                import win32pdh
                win32pdh.CloseQuery(self.q)
        except Exception:
            pass
        self.q = None


# ----------------------------------------------------------------------------
# hub
# ----------------------------------------------------------------------------
class SensorHub:
    # ordem de prioridade na mesclagem (primeiro valor não nulo vence)
    PRIORITY = ("lhm", "lhm-wmi", "nvidia-smi", "storage", "acpi", "pdh")
    # ordem de exibição em `sources` (como no contrato)
    SOURCE_ORDER = ("nvidia-smi", "storage", "lhm", "lhm-wmi", "acpi", "pdh")

    def __init__(self, settings_path=None, interval=INTERVAL, history_len=HISTORY_LEN, providers=None):
        self.interval = float(interval)
        self.settings_path = settings_path or _settings_path()
        self._lock = threading.RLock()
        self._settings_lock = threading.Lock()
        self._stop = threading.Event()
        self._threads = []
        self._t = deque(maxlen=history_len)
        self._hist = {}            # id -> deque
        self._meta = {}            # id -> dict(hw, hw_name, kind, name, unit, info)
        self._order = []           # ids em ordem de registro
        self._value = {}           # id -> último valor
        self._stats = {}           # id -> [min, max, soma, n]
        self._since = {}           # id -> (level, epoch)
        self._history_len = history_len
        self._thresholds = self._load_thresholds()
        if providers is None:
            providers = [LhmProvider(), LhmWmiProvider(), NvidiaSmiProvider(), StorageProvider(),
                         AcpiProvider(), PdhProvider()]
        self._providers = {p.id: p for p in providers}
        self._samples = 0

    # ---- ciclo de vida --------------------------------------------------------
    def start(self):
        try:
            if any(t.is_alive() for t in self._threads):
                return
            # O pythonnet (clr) também é importado pelo pywebview na thread principal.
            # Importá-lo pela primeira vez numa thread de amostragem, ao mesmo tempo,
            # deixa o módulo pela metade ("clr has no attribute AddReference") e a janela
            # não abre. Por isso ele é carregado aqui, na thread que chama start().
            for prov in self._providers.values():
                if hasattr(prov, "reopen"):
                    prov.reopen()
            dll = None if os.environ.get("SYSPULSE_NO_LHM") else find_lhm_dll()
            if dll:
                try:
                    import clr  # noqa: F401
                    # Carregar o assembly segura o GIL ~120 ms (o Open/Update seguintes soltam).
                    # Aqui, antes de a janela existir, isso só atrasa a abertura; na thread de
                    # amostragem congelava a janela recém-criada.
                    d = os.path.dirname(dll)
                    if d not in sys.path:
                        sys.path.append(d)
                    clr.AddReference(dll)
                except Exception:
                    pass
            self._stop.clear()
            t0 = time.monotonic()
            for p in self._slow():
                p.next_due = max(p.next_due, t0 + float(getattr(p, "first_delay", 0.0) or 0.0))
            self._threads = [threading.Thread(target=self._loop_fast, name="SensorHub", daemon=True),
                             threading.Thread(target=self._loop_slow, name="SensorHub-slow", daemon=True)]
            for t in self._threads:
                t.start()
        except Exception:
            pass

    def stop(self, timeout=3.0):
        try:
            self._stop.set()
            for t in self._threads:
                t.join(timeout)
        except Exception:
            pass
        for p in self._providers.values():
            try:
                p.close()
            except Exception:
                pass

    def _fast(self):
        return [p for p in self._providers.values() if p.interval <= self.interval]

    def _slow(self):
        return [p for p in self._providers.values() if p.interval > self.interval]

    def _loop_fast(self):
        with _WmiThread():
            nxt = time.monotonic()
            while not self._stop.is_set():
                try:
                    self.sample_once()
                except Exception:
                    pass
                nxt += self.interval
                now = time.monotonic()
                if nxt < now:          # atrasou (máquina ocupada): realinha
                    nxt = now + self.interval
                self._stop.wait(nxt - now)

    def _loop_slow(self):
        with _WmiThread():
            while not self._stop.is_set():
                now = time.monotonic()
                for p in self._slow():
                    if self._stop.is_set():
                        break
                    if now >= p.next_due:
                        p.run()
                        p.next_due = time.monotonic() + p.interval
                self._stop.wait(1.0)

    # ---- amostragem -------------------------------------------------------------
    def sample_once(self):
        """Coleta uma amostra de todos os provedores (rápidos ao vivo, lentos do cache)."""
        for p in self._fast():
            p.run()
        merged = {}
        for pid in self.PRIORITY:
            p = self._providers.get(pid)
            if p is None:
                continue
            for r in list(p.cache or []):
                cur = merged.get(r["id"])
                if cur is None or (cur["value"] is None and r["value"] is not None):
                    merged[r["id"]] = r
        now = time.time()
        with self._lock:
            # registra sensores novos (somente depois de ter tido algum valor)
            for sid, r in merged.items():
                if sid not in self._meta and r["value"] is not None:
                    self._meta[sid] = {}
                    self._order.append(sid)
                    self._hist[sid] = deque([None] * len(self._t), maxlen=self._history_len)
                    self._stats[sid] = [None, None, 0.0, 0]
                if sid in self._meta:
                    self._meta[sid].update({k: r[k] for k in ("hw", "hw_name", "kind", "name", "unit", "info")})
            self._t.append(round(now, 3))
            for sid in self._order:
                r = merged.get(sid)
                v = r["value"] if r is not None else None
                if v is not None:
                    v = round(float(v), 1)
                    st = self._stats[sid]
                    st[0] = v if st[0] is None else min(st[0], v)
                    st[1] = v if st[1] is None else max(st[1], v)
                    st[2] += v
                    st[3] += 1
                self._value[sid] = v
                self._hist[sid].append(v)
                lvl = self._level(sid, v)
                prev = self._since.get(sid)
                if lvl == "ok":
                    self._since.pop(sid, None)
                elif prev is None or prev[0] != lvl:
                    self._since[sid] = (lvl, round(now, 3))
            self._samples += 1

    # ---- limites ----------------------------------------------------------------
    def _thr(self, sid):
        o = self._thresholds.get(sid)
        if isinstance(o, dict):
            return _num(o.get("warn")), _num(o.get("crit"))
        m = self._meta.get(sid, {})
        return default_thresholds(m.get("hw"), m.get("kind"), sid, m.get("info"))

    def _level(self, sid, v):
        if v is None:
            return "ok"
        warn, crit = self._thr(sid)
        if crit is not None and v >= crit:
            return "crit"
        if warn is not None and v >= warn:
            return "warn"
        return "ok"

    def _load_settings(self):
        return settings_store.load(self.settings_path)

    def _load_thresholds(self):
        thr = self._load_settings().get("thresholds")
        return dict(thr) if isinstance(thr, dict) else {}

    def _save_thresholds(self):
        with self._lock:  # cópia consistente: outra chamada pode estar alterando os limites
            thr = dict(self._thresholds)
        with self._settings_lock:
            # trava global + relê + mescla + grava atômico: preserva chaves de outros módulos
            settings_store.update("thresholds", thr, self.settings_path)

    # ---- API pública (contrato) -------------------------------------------------
    def sensors(self):
        try:
            with self._lock:
                out, alerts = [], []
                for sid in self._order:
                    m = self._meta[sid]
                    v = self._value.get(sid)
                    mn, mx, sm, n = self._stats[sid]
                    warn, crit = self._thr(sid)
                    lvl = self._level(sid, v)
                    s = {"id": sid, "hw": m.get("hw"), "hw_name": m.get("hw_name"), "kind": m.get("kind"),
                         "name": m.get("name"), "value": v, "unit": m.get("unit"),
                         "min": mn, "max": mx, "avg": round(sm / n, 1) if n else None,
                         "warn": warn, "crit": crit, "level": lvl}
                    if m.get("info"):
                        s["info"] = dict(m["info"])
                    out.append(s)
                    if lvl != "ok":
                        since = self._since.get(sid)
                        alerts.append({"id": sid, "name": f"{m.get('hw_name')} – {m.get('name')}",
                                       "value": v, "level": lvl,
                                       "since": since[1] if since and since[0] == lvl else round(time.time(), 3)})
                out.sort(key=lambda s: _HW_ORDER.get(s["hw"], 9))
                alerts.sort(key=lambda a: (a["level"] != "crit", a["since"]))
                srcs = []
                for pid in self.SOURCE_ORDER:
                    p = self._providers.get(pid)
                    if p is not None:
                        srcs.append(p.source())
                cpu_temp = any(s["hw"] == "cpu" and s["kind"] == "temp" and s["value"] is not None for s in out)
                return {"interval": int(self.interval) if self.interval == int(self.interval) else self.interval,
                        "cpu_temp_available": cpu_temp, "sources": srcs, "sensors": out, "alerts": alerts}
        except Exception as e:
            return {"interval": self.interval, "cpu_temp_available": False,
                    "sources": [{"id": "hub", "ok": False, "msg": f"Erro: {e}"[:200]}],
                    "sensors": [], "alerts": []}

    def sensor_history(self, ids=None, seconds=300):
        try:
            if isinstance(ids, str):
                ids = [x.strip() for x in ids.split(",") if x.strip()]
            try:
                seconds = float(seconds)
            except Exception:
                seconds = 300.0
            seconds = max(1.0, min(seconds, self._history_len * self.interval))
            with self._lock:
                ts = list(self._t)
                if not ids:
                    ids = list(self._order)
                cutoff = time.time() - seconds
                i = 0
                while i < len(ts) and ts[i] < cutoff:
                    i += 1
                series = {}
                for sid in ids:
                    sid = str(sid)
                    h = self._hist.get(sid)
                    series[sid] = list(h)[i:] if h is not None else [None] * (len(ts) - i)
                return {"t": ts[i:], "series": series}
        except Exception:
            return {"t": [], "series": {}}

    def sensor_set_thresholds(self, id, warn=None, crit=None):
        try:
            sid = str(id or "").strip()
            if not sid:
                return {"ok": False, "msg": "Sensor não informado"}
            w = _num(warn) if warn not in (None, "") else None
            c = _num(crit) if crit not in (None, "") else None
            if (warn not in (None, "") and w is None) or (crit not in (None, "") and c is None):
                return {"ok": False, "msg": "Limites inválidos"}
            if w is not None and c is not None and w >= c:
                return {"ok": False, "msg": "O limite de atenção deve ser menor que o crítico."}
            with self._lock:
                if w is None and c is None:
                    self._thresholds.pop(sid, None)
                    msg = "Limites restaurados para o padrão"
                else:
                    self._thresholds[sid] = {"warn": w, "crit": c}
                    msg = "Limites salvos"
                self._since.pop(sid, None)
            try:
                self._save_thresholds()
            except Exception as e:
                return {"ok": False, "msg": f"Limites aplicados, mas não foi possível salvar: {e}"[:200]}
            return {"ok": True, "msg": msg}
        except Exception as e:
            return {"ok": False, "msg": f"Erro: {e}"[:200]}

    def sensor_reset_minmax(self):
        try:
            with self._lock:
                for sid in self._stats:
                    v = self._value.get(sid)
                    self._stats[sid] = [v, v, v or 0.0, 1 if v is not None else 0]
            return {"ok": True, "msg": "Mínimos, máximos e médias zerados"}
        except Exception as e:
            return {"ok": False, "msg": f"Erro: {e}"[:200]}

    def lhm_status(self):
        try:
            lhm = self._providers.get("lhm")
            wmi = self._providers.get("lhm-wmi")
            dll = getattr(lhm, "dll", None) if lhm else find_lhm_dll()
            if wmi is not None and getattr(wmi, "cpu_temp_ok", False):
                return {"available": True, "dll": dll,
                        "msg": f"Temperatura da CPU lida do aplicativo em execução ({wmi.ns})."}
            if not dll:
                return {"available": False, "dll": None, "msg": LHM_HINT}
            if lhm is None or not lhm.inited:
                return {"available": False, "dll": dll, "msg": "Carregando LibreHardwareMonitor…"}
            if lhm.cpu_temp_ok:
                return {"available": True, "dll": dll, "msg": "Temperatura da CPU via LibreHardwareMonitor. " + lhm.msg}
            return {"available": False, "dll": dll, "msg": lhm.msg}
        except Exception as e:
            return {"available": False, "dll": None, "msg": f"{LHM_HINT} (erro: {e})"[:400]}

    # ---- auxiliares para outros módulos ------------------------------------------
    def max_level(self):
        """'ok' | 'warn' | 'crit' – nível mais alto entre todos os sensores (usado pelo stress)."""
        try:
            with self._lock:
                lv = {self._level(s, self._value.get(s)) for s in self._order}
            return "crit" if "crit" in lv else ("warn" if "warn" in lv else "ok")
        except Exception:
            return "ok"

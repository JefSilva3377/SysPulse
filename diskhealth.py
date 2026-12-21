# -*- coding: utf-8 -*-
"""Saúde dos SSDs/HDs: S.M.A.R.T. (SATA) + contadores de confiabilidade do Windows (NVMe).

Fontes (todas do próprio Windows, só leitura; S.M.A.R.T. exige administrador):
  - root\\Microsoft\\Windows\\Storage: MSFT_PhysicalDisk + MSFT_StorageReliabilityCounter
  - root\\wmi: MSStorageDriver_FailurePredictData / FailurePredictStatus (atributos S.M.A.R.T. brutos)
  - Win32_DiskDrive: liga o índice do disco físico ao PNPDeviceID usado no root\\wmi
"""
import json
import os
import subprocess
import threading
import time

CREATE_NO_WINDOW = 0x08000000

_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$out = @()
$trim = $null
$q = (fsutil behavior query DisableDeleteNotify) -join ' '
if ($q -match 'NTFS DisableDeleteNotify\s*=\s*(\d)') { $trim = ($matches[1] -eq '0') }
$dd = @{}
Get-CimInstance Win32_DiskDrive | ForEach-Object { $dd[[string]$_.Index] = $_ }
$smart = @{}
Get-CimInstance -Namespace root\wmi -ClassName MSStorageDriver_FailurePredictData | ForEach-Object {
  $smart[($_.InstanceName -replace '_\d+$','').ToUpper()] = ($_.VendorSpecific -join ',') }
$pred = @{}
Get-CimInstance -Namespace root\wmi -ClassName MSStorageDriver_FailurePredictStatus | ForEach-Object {
  $pred[($_.InstanceName -replace '_\d+$','').ToUpper()] = [bool]$_.PredictFailure }
$thr = @{}
Get-CimInstance -Namespace root\wmi -ClassName MSStorageDriver_FailurePredictThresholds | ForEach-Object {
  $thr[($_.InstanceName -replace '_\d+$','').ToUpper()] = ($_.VendorSpecific -join ',') }
Get-PhysicalDisk | ForEach-Object {
  $r = $_ | Get-StorageReliabilityCounter
  $d = $dd[[string]$_.DeviceId]
  $pnp = if ($d) { ([string]$d.PNPDeviceID).ToUpper() } else { '' }
  $letters = @()
  Get-Partition -DiskNumber $_.DeviceId | Where-Object DriveLetter | ForEach-Object { $letters += [string]$_.DriveLetter }
  $out += [pscustomobject]@{
    id = [string]$_.DeviceId; name = $_.FriendlyName; serial = ([string]$_.SerialNumber).Trim(); firmware = $_.FirmwareVersion
    media = [string]$_.MediaType; bus = [string]$_.BusType; size = [double]$_.Size
    health = [string]$_.HealthStatus; op = ($_.OperationalStatus -join ', ')
    wear = $r.Wear; temp = $r.Temperature; temp_max = $r.TemperatureMax; hours = $r.PowerOnHours
    read_err = $r.ReadErrorsTotal; write_err = $r.WriteErrorsTotal; starts = $r.StartStopCycleCount
    smart = $smart[$pnp]; thresholds = $thr[$pnp]; predict = $pred[$pnp]; letters = ($letters -join ',')
    spindle = $_.SpindleSpeed; trim = $trim; iface = if ($d) { [string]$d.InterfaceType } else { '' }
    partstyle = [string](Get-Disk -Number $_.DeviceId).PartitionStyle
  }
}
$out | ConvertTo-Json -Depth 3 -Compress
"""

# atributos S.M.A.R.T. conhecidos (id → nome em pt-BR)
ATTR = {
    1: "Taxa de erros de leitura", 5: "Setores realocados", 9: "Horas ligado", 12: "Ciclos de liga/desliga",
    167: "Blocos ruins (SSD)", 169: "Vida útil restante", 170: "Blocos reserva", 171: "Falhas de programação",
    172: "Falhas de apagamento", 173: "Desgaste médio", 174: "Desligamentos inesperados", 177: "Nivelamento de desgaste",
    181: "Falhas de programação", 182: "Falhas de apagamento", 187: "Erros não corrigíveis", 192: "Desligamentos inesperados",
    194: "Temperatura", 195: "Erros corrigidos (ECC)", 196: "Eventos de realocação", 197: "Setores pendentes",
    198: "Setores irrecuperáveis", 199: "Erros de cabo (CRC)", 202: "Vida útil usada", 231: "Vida útil restante",
    232: "Reserva disponível", 233: "Total gravado na NAND", 241: "Total gravado", 242: "Total lido",
}
BAD = (5, 187, 196, 197, 198)    # >0 = atenção (setores/erros)


def _parse_smart(raw, thr_raw):
    """VendorSpecific: 2 bytes de versão + 30 entradas de 12 bytes (id, flags[2], atual, pior, bruto[6], reservado)."""
    if not raw:
        return {}
    try:
        b = [int(x) for x in str(raw).split(",") if x.strip() != ""]
    except ValueError:
        return {}
    th = {}
    if thr_raw:
        try:
            t = [int(x) for x in str(thr_raw).split(",") if x.strip() != ""]
            for i in range(2, len(t) - 11, 12):
                if t[i]:
                    th[t[i]] = t[i + 1]
        except ValueError:
            pass
    attrs = {}
    for i in range(2, len(b) - 11, 12):
        aid = b[i]
        if not aid:
            continue
        cur, worst = b[i + 3], b[i + 4]
        rawv = 0
        for k in range(6):
            rawv |= b[i + 5 + k] << (8 * k)
        attrs[aid] = {"id": aid, "name": ATTR.get(aid, "Atributo %d" % aid), "value": cur, "worst": worst,
                      "raw": rawv, "threshold": th.get(aid)}
    return attrs


def _num(v):
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def _summarize(d):
    attrs = _parse_smart(d.get("smart"), d.get("thresholds"))
    media = (d.get("media") or "").upper()
    ssd = media == "SSD" or any(a in attrs for a in (169, 173, 177, 202, 231, 233, 241)) and media != "HDD"
    hours = _num(d.get("hours"))
    if hours is None and 9 in attrs:
        hours = float(attrs[9]["raw"] & 0xFFFFFFFF)
    temp = _num(d.get("temp"))
    if (temp is None or temp == 0) and 194 in attrs:
        temp = float(attrs[194]["raw"] & 0xFF)
    life = None
    wear = _num(d.get("wear"))
    if wear is not None and (wear > 0 or not attrs):
        life = max(0.0, 100.0 - wear)
    for aid in (231, 169):                 # % restante (Kingston, Crucial, etc.)
        if life is None and aid in attrs and 0 < attrs[aid]["value"] <= 100:
            life = float(attrs[aid]["value"])
    if life is None and 202 in attrs and attrs[202]["raw"] <= 100:
        life = 100.0 - attrs[202]["raw"]
    if life is None and 177 in attrs and 0 < attrs[177]["value"] <= 100:
        life = float(attrs[177]["value"])
    written_gb = None
    if 241 in attrs:
        raw = attrs[241]["raw"]
        name = (d.get("name") or "").upper()
        # muitos SSDs (Kingston, Crucial MX) contam em GB; outros em LBAs de 512 bytes
        written_gb = float(raw) if ("KINGSTON" in name or raw < 50_000_000) else raw * 512 / 1e9
    bad = {aid: attrs[aid]["raw"] for aid in BAD if aid in attrs and attrs[aid]["raw"] > 0}
    below = [a["name"] for a in attrs.values() if a.get("threshold") and a["value"] <= a["threshold"]]
    health_win = (d.get("health") or "").lower()
    status, reasons = "ok", []
    if d.get("predict") or below or health_win in ("unhealthy",):
        status = "critical"
        if d.get("predict"):
            reasons.append("O próprio disco prevê falha (S.M.A.R.T.). Faça backup já.")
        reasons += ["%s abaixo do limite do fabricante" % n for n in below]
        if health_win == "unhealthy":
            reasons.append("O Windows marcou o disco como com problema.")
    if status == "ok" and (bad or health_win == "warning" or (life is not None and life < 20)):
        status = "warn"
    for aid, v in bad.items():
        reasons.append("%s: %d" % (ATTR.get(aid, aid), v))
    if life is not None and life < 20:
        reasons.append("Vida útil restante baixa (%d%%)." % life)
    if temp is not None and temp >= (70 if ssd else 55):
        reasons.append("Temperatura alta (%d °C)." % temp)
        if status == "ok":
            status = "warn"
    if not reasons:
        reasons.append("Nenhum problema encontrado.")
    letters = [x for x in (d.get("letters") or "").split(",") if x]
    cycles = attrs[12]["raw"] & 0xFFFFFFFF if 12 in attrs else _num(d.get("starts"))
    read_gb = None
    if 242 in attrs:
        raw = attrs[242]["raw"]
        read_gb = float(raw) if ("KINGSTON" in (d.get("name") or "").upper() or raw < 50_000_000) else raw * 512 / 1e9
    unsafe = attrs[174]["raw"] if 174 in attrs else (attrs[192]["raw"] if 192 in attrs else None)
    spindle = _num(d.get("spindle"))
    if ssd:
        rotation = "SSD (sem rotação)"
    elif spindle and 0 < spindle < 50000:
        rotation = "%d RPM" % spindle
    else:
        rotation = "—"
    feats = []
    if attrs or d.get("smart"):
        feats.append("S.M.A.R.T.")
    if ssd and d.get("trim") is True:
        feats.append("TRIM")
    if (d.get("bus") or "").upper() == "NVME":
        feats.append("NVMe")
    if d.get("partstyle"):
        feats.append(str(d.get("partstyle")))
    # "nota" de saúde em % (como os leitores S.M.A.R.T.): vida útil, rebaixada por setores ruins
    score = life if life is not None else (100.0 if status == "ok" else None)
    if score is not None:
        if bad:
            score = min(score, 70.0 if status == "warn" else score)
        if status == "critical":
            score = min(score, 20.0)
    for a in attrs.values():
        a["hex"] = "%012X" % a["raw"]
        a["state"] = ("bad" if (a.get("threshold") and a["value"] <= a["threshold"]) else
                      "warn" if (a["id"] in BAD and a["raw"] > 0) else "ok")
    return {
        "id": d.get("id"), "name": (d.get("name") or "Disco").strip(), "serial": d.get("serial") or "",
        "firmware": d.get("firmware") or "", "media": "SSD" if ssd else ("HDD" if media == "HDD" else (media or "?")),
        "bus": d.get("bus") or "", "size": _num(d.get("size")), "letters": letters,
        "status": status, "reasons": reasons, "life_pct": None if life is None else round(life),
        "temp_c": None if temp is None else round(temp), "temp_max_c": _num(d.get("temp_max")),
        "hours": None if hours is None else int(hours), "written_gb": None if written_gb is None else round(written_gb),
        "read_errors": _num(d.get("read_err")), "write_errors": _num(d.get("write_err")),
        "has_smart": bool(attrs), "power_cycles": None if cycles is None else int(cycles),
        "read_gb": None if read_gb is None else round(read_gb), "unsafe_shutdowns": unsafe,
        "rotation": rotation, "features": feats, "interface": (d.get("bus") or d.get("iface") or ""),
        "health_pct": None if score is None else round(score),
        "attrs": [attrs[k] for k in sorted(attrs)],
    }


class DiskHealth:
    def __init__(self):
        self._lock = threading.Lock()
        self._cache = None
        self._t = 0.0

    def read(self, max_age=60.0):
        with self._lock:
            if self._cache is not None and time.time() - self._t < max_age:
                return self._cache
        res = self._read()
        with self._lock:
            self._cache, self._t = res, time.time()
        return res

    def _read(self):
        root = os.environ.get("SystemRoot", r"C:\Windows")
        ps = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        try:
            r = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", _PS],
                               capture_output=True, stdin=subprocess.DEVNULL, timeout=40, creationflags=CREATE_NO_WINDOW)
            txt = (r.stdout or b"").decode("utf-8", "replace").strip()
            if not txt:
                txt = (r.stdout or b"").decode("cp850", "replace").strip()
            data = json.loads(txt) if txt else []
            if isinstance(data, dict):
                data = [data]
            disks = [_summarize(d) for d in data]
            disks.sort(key=lambda x: int(x["id"]) if str(x["id"]).isdigit() else 99)
            return {"ok": True, "disks": disks, "admin": _is_admin(), "t": time.time()}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": "Não foi possível ler a saúde dos discos: %s" % e, "disks": [],
                    "admin": _is_admin(), "t": time.time()}


def _is_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False

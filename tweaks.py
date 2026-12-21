# -*- coding: utf-8 -*-
"""
Ajustes de boot (bcdedit) e ações extras de otimização.
Derivado dos scripts pessoais de otimização do usuário, com estado atual,
reversão e classificação de risco. Tudo exige administrador.
"""
import json
import os
import re
import subprocess
import tempfile
import time
from datetime import datetime

import settings_store

CREATE_NO_WINDOW = 0x08000000


def _run(cmd, timeout=15):
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW,
                             stdin=subprocess.DEVNULL, shell=isinstance(cmd, str))
        txt = (out.stdout or b"") + (out.stderr or b"")
        for enc in ("utf-8", "cp850", "cp1252"):
            try:
                return txt.decode(enc), out.returncode
            except Exception:
                continue
        return txt.decode("utf-8", "replace"), out.returncode
    except Exception as e:
        return str(e), -1


# ----------------------------------------------------------------------------
# Definição dos ajustes
# check: (store, key, expected)  expected=None → "aplicado" quando a chave NÃO existe
# ----------------------------------------------------------------------------
BOOT_TWEAKS = [
    {"id": "hpet", "label": "Não forçar HPET (useplatformclock)", "risk": "low",
     "desc": "Remove o HPET forçado e deixa o Windows escolher o timer (restaura o padrão).",
     "apply": [["bcdedit", "/deletevalue", "useplatformclock"]],
     "revert": [["bcdedit", "/set", "useplatformclock", "true"]],
     "check": ("{current}", "useplatformclock", None)},
    {"id": "dynamictick", "label": "Desativar dynamic tick", "risk": "low",
     "desc": "Desliga o tick dinâmico do kernel (economia de energia de notebooks). Timer mais constante em desktops.",
     "apply": [["bcdedit", "/set", "disabledynamictick", "yes"]],
     "revert": [["bcdedit", "/deletevalue", "disabledynamictick"]],
     "check": ("{current}", "disabledynamictick", "yes")},
    {"id": "platformtick", "label": "Desativar timers sintéticos (useplatformtick)", "risk": "low",
     "desc": "Força o uso do tick da plataforma em vez de timers sintéticos.",
     "apply": [["bcdedit", "/set", "useplatformtick", "yes"]],
     "revert": [["bcdedit", "/deletevalue", "useplatformtick"]],
     "check": ("{current}", "useplatformtick", "yes")},
    {"id": "timeout", "label": "Timeout do menu de boot = 0", "risk": "low",
     "desc": "Inicia o Windows imediatamente sem esperar no menu de boot (só importa com múltiplos sistemas).",
     "apply": [["bcdedit", "/timeout", "0"]],
     "revert": [["bcdedit", "/timeout", "30"]],
     "check": ("{bootmgr}", "timeout", "0")},
    {"id": "bootux", "label": "Desativar animação da tela de boot", "risk": "low",
     "desc": "Remove a animação de carregamento durante o boot.",
     "apply": [["bcdedit", "/set", "bootux", "disabled"]],
     "revert": [["bcdedit", "/deletevalue", "bootux"]],
     "check": ("{current}", "bootux", "disabled")},
    {"id": "bootmenupolicy", "label": "Menu de boot padrão (bootmenupolicy standard)", "risk": "low",
     "desc": "Usa o menu de boot gráfico padrão do Windows 10/11.",
     "apply": [["bcdedit", "/set", "bootmenupolicy", "standard"]],
     "revert": [["bcdedit", "/set", "bootmenupolicy", "legacy"]],
     "check": ("{current}", "bootmenupolicy", "standard")},
    {"id": "quietboot", "label": "Ocultar logo do Windows no boot (quietboot)", "risk": "low",
     "desc": "Remove o logo do Windows durante o carregamento.",
     "apply": [["bcdedit", "/set", "quietboot", "yes"]],
     "revert": [["bcdedit", "/deletevalue", "quietboot"]],
     "check": ("{current}", "quietboot", "yes")},
    {"id": "bootlogo", "label": "Desativar logo de boot (globalsettings)", "risk": "low",
     "desc": "custom:16000067 – desliga o logo do fabricante/Windows na inicialização.",
     "apply": [["bcdedit", "/set", "{globalsettings}", "custom:16000067", "true"]],
     "revert": [["bcdedit", "/deletevalue", "{globalsettings}", "custom:16000067"]],
     "check": ("{globalsettings}", "custom:16000067", "yes")},
    {"id": "bootspinner", "label": "Desativar círculo giratório do boot", "risk": "low",
     "desc": "custom:16000069 – remove a animação dos pontinhos girando.",
     "apply": [["bcdedit", "/set", "{globalsettings}", "custom:16000069", "true"]],
     "revert": [["bcdedit", "/deletevalue", "{globalsettings}", "custom:16000069"]],
     "check": ("{globalsettings}", "custom:16000069", "yes")},
    {"id": "bootmsgs", "label": "Desativar mensagens de boot", "risk": "low",
     "desc": "custom:16000068 – oculta mensagens de texto durante o boot.",
     "apply": [["bcdedit", "/set", "{globalsettings}", "custom:16000068", "true"]],
     "revert": [["bcdedit", "/deletevalue", "{globalsettings}", "custom:16000068"]],
     "check": ("{globalsettings}", "custom:16000068", "yes")},
    {"id": "tpmentropy", "label": "Desativar entropia do TPM no boot", "risk": "medium",
     "desc": "tpmbootentropy ForceDisable. Pode afetar BitLocker e recursos que dependem do TPM. Reversível.",
     "apply": [["bcdedit", "/set", "tpmbootentropy", "ForceDisable"]],
     "revert": [["bcdedit", "/deletevalue", "tpmbootentropy"]],
     "check": ("{current}", "tpmbootentropy", "forcedisable")},
    {"id": "nx", "label": "DEP em modo OptOut (nx optout)", "risk": "high",
     "desc": "Reduz a proteção de execução de dados (DEP) para programas não listados. Diminui a segurança do sistema.",
     "apply": [["bcdedit", "/set", "nx", "OptOut"]],
     "revert": [["bcdedit", "/set", "nx", "OptIn"]],
     "check": ("{current}", "nx", "optout")},
    {"id": "hypervisor", "label": "Desligar hypervisor (Hyper-V / VBS)", "risk": "high",
     "desc": "hypervisorlaunchtype off. Quebra WSL2, Docker Desktop, Hyper-V, Sandbox, Subsistema Android e a Segurança Baseada em Virtualização. Em alguns jogos pode render um pequeno ganho de desempenho.",
     "apply": [["bcdedit", "/set", "hypervisorlaunchtype", "off"]],
     "revert": [["bcdedit", "/set", "hypervisorlaunchtype", "auto"]],
     "check": ("{current}", "hypervisorlaunchtype", "off")},
]

# Valores padrão de uma instalação limpa do Windows 10/11, usados para reverter quando os backups
# automáticos estão desligados (padrão) e, portanto, não há valor original salvo.
# None = o estado "aplicado" já é o padrão do Windows: não há para onde voltar sem backup.
#  - hpet: useplatformclock não existe numa instalação limpa (é o que o ajuste aplica).
#  - bootmenupolicy: Standard é o padrão desde o Windows 8 (é o que o ajuste aplica).
#  - timeout: o instalador do Windows grava {bootmgr} timeout 30.
#  - nx: OptIn é o padrão das edições cliente (OptOut é o de servidor).
#  - dynamictick, platformtick, bootux, quietboot, tpmentropy e os custom:1600006x do
#    {globalsettings}: ausentes numa instalação limpa → /deletevalue.
#  - hypervisor: ver _hypervisor_default_cmds (depende dos recursos opcionais instalados).
BOOT_DEFAULTS = {
    "hpet": None,
    "dynamictick": [["bcdedit", "/deletevalue", "disabledynamictick"]],
    "platformtick": [["bcdedit", "/deletevalue", "useplatformtick"]],
    "timeout": [["bcdedit", "/timeout", "30"]],
    "bootux": [["bcdedit", "/deletevalue", "bootux"]],
    "bootmenupolicy": None,
    "quietboot": [["bcdedit", "/deletevalue", "quietboot"]],
    "bootlogo": [["bcdedit", "/deletevalue", "{globalsettings}", "custom:16000067"]],
    "bootspinner": [["bcdedit", "/deletevalue", "{globalsettings}", "custom:16000069"]],
    "bootmsgs": [["bcdedit", "/deletevalue", "{globalsettings}", "custom:16000068"]],
    "tpmentropy": [["bcdedit", "/deletevalue", "tpmbootentropy"]],
    "nx": [["bcdedit", "/set", "nx", "OptIn"]],
    "hypervisor": "hyperv",
}
BOOT_ALREADY_DEFAULT_MSG = ("Sem backup, não há valor anterior para voltar: o estado aplicado deste ajuste já é o "
                            "padrão do Windows. Nada foi alterado.")
# Recursos opcionais cujo instalador grava hypervisorlaunchtype Auto no BCD.
HYPERV_FEATURES = ("Microsoft-Hyper-V-Hypervisor", "VirtualMachinePlatform", "HypervisorPlatform",
                   "Containers-DisposableClientVM")

_YES = {"yes", "sim", "true", "on", "1"}


def _parse_bcd(store, raw=False):
    """Devolve dict chave(lower) → valor(lower) de `bcdedit /enum store`.
    raw=True mantém o valor como o bcdedit mostrou (para guardar e restaurar o original)."""
    out, rc = _run(["bcdedit", "/enum", store])
    if rc != 0:
        return None
    res = {}
    for line in out.splitlines():
        m = re.match(r"^\s*([A-Za-z0-9:_\-]+)\s+(.+?)\s*$", line)
        if not m:
            continue
        key, val = m.group(1).lower(), m.group(2).strip()
        res[key] = val if raw else val.lower()
    return res


# ----------------------------------------------------------------------------
# Segurança das alterações de boot: BitLocker, exportação do BCD e valores originais
# ----------------------------------------------------------------------------
DATA_DIR = None  # None → %ProgramData%\SysPulse (os testes apontam para uma pasta temporária)
_SESSION = {"exported": None}  # caminho do bcd-*.bak exportado nesta sessão
_BITLOCKER = {"t": 0.0, "on": None}

BITLOCKER_MSG = ("O BitLocker está ativo na unidade do sistema. Alterar o boot agora faria o Windows pedir a "
                 "chave de recuperação na próxima inicialização. Suspenda o BitLocker primeiro (Painel de "
                 "Controle › Criptografia de Unidade de Disco BitLocker › Suspender proteção) e tente de novo.")

_NO_VALUES = {"no", "não", "nao", "false", "off", "0"}


def _data_dir():
    return DATA_DIR or os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData", "SysPulse")


def _boot_backup_path():
    return os.path.join(_data_dir(), "boot_backup.json")


def _atomic_write_json(path, data):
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


def _backup_load():
    try:
        with open(_boot_backup_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _protection_on(out):
    """Interpreta `manage-bde -status`: True (ligada), False (desligada) ou None (não achou a linha)."""
    for line in out.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip().lower(), v.strip().lower()
        if "prote" not in k or "status" not in k:
            continue
        if "off" in v or "desativ" in v or "desligad" in v:
            return False
        if "protection on" in v or "ativad" in v or "ligad" in v or v == "on":
            return True
        return None
    return None


def _bitlocker_on():
    """True se a proteção do BitLocker está ligada na unidade do sistema (cache de 30 s)."""
    now = time.time()
    if _BITLOCKER["on"] is not None and now - _BITLOCKER["t"] < 30:
        return _BITLOCKER["on"]
    drive = os.environ.get("SystemDrive") or "C:"
    on = None
    out, rc = _run(["manage-bde", "-status", drive], timeout=20)
    if rc == 0:
        on = _protection_on(out)
    if on is None:  # sem manage-bde (ou saída desconhecida): WMI Win32_EncryptableVolume.ProtectionStatus
        ps = ("(Get-CimInstance -Namespace root/CIMV2/Security/MicrosoftVolumeEncryption -ClassName "
              f"Win32_EncryptableVolume -Filter \"DriveLetter='{drive}'\").ProtectionStatus")
        out, rc = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=20)
        on = rc == 0 and out.strip() == "1"
    _BITLOCKER.update(t=now, on=bool(on))
    return bool(on)


def _bcd_export():
    """Exporta o BCD inteiro uma vez por sessão. None se ok; senão a mensagem de erro."""
    if _SESSION["exported"]:
        return None
    try:
        os.makedirs(_data_dir(), exist_ok=True)
    except OSError as e:
        return f"Não foi possível criar a pasta da cópia de segurança do boot: {e}. Nada foi alterado."
    path = os.path.join(_data_dir(), f"bcd-{datetime.now():%Y%m%d-%H%M%S}.bak")
    out, rc = _run(["bcdedit", "/export", path], timeout=30)
    if rc != 0:
        last = out.strip().splitlines()[-1] if out.strip() else f"código {rc}"
        return f"Não foi possível exportar a configuração de boot (bcdedit /export): {last}. Nada foi alterado."
    _SESSION["exported"] = path
    return None


def _backups_on():
    """Backups automáticos ligados? Padrão: não (settings.json "backups": true os religa)."""
    try:
        return settings_store.backups_enabled()
    except Exception:
        return False


def _preflight():
    """Checagens antes de QUALQUER alteração do BCD. None se pode seguir; senão a mensagem.
    O BitLocker é sempre checado (segurança); a exportação bcd-*.bak só com backups ligados."""
    if _bitlocker_on():
        return BITLOCKER_MSG
    if not _backups_on():
        return None
    return _bcd_export()


def _hyperv_features_on():
    """True se algum recurso que usa o hypervisor (Hyper-V, WSL2/Plataforma de Máquina Virtual,
    Plataforma do Hipervisor do Windows, Área Restrita) está habilitado; False se nenhum; None se
    não deu para consultar."""
    names = ",".join("'%s'" % n for n in HYPERV_FEATURES)
    ps = ("$n=0;foreach($f in @(%s)){try{$x=Get-WindowsOptionalFeature -Online -FeatureName $f "
          "-ErrorAction Stop;if($x -and [string]$x.State -eq 'Enabled'){$n++}}catch{}};$n" % names)
    out, rc = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=90)
    if rc != 0:
        return None
    m = re.search(r"^\s*(\d+)\s*$", out or "", re.M)
    if not m:
        return None
    return int(m.group(1)) > 0


def _hypervisor_default_cmds():
    """Padrão do Windows para hypervisorlaunchtype quando não há valor original salvo.
    Numa instalação limpa (sem Hyper-V/WSL2/Área Restrita) o valor NÃO existe no {current}: a VBS
    (Integridade de Memória) ainda inicia o hypervisor quando precisa, porque só "Off" a bloqueia.
    Ao habilitar Hyper-V, Plataforma de Máquina Virtual (WSL2), Plataforma do Hipervisor ou a
    Área Restrita, o próprio instalador grava "Auto". Então: com um desses recursos → Auto; sem
    nenhum → /deletevalue; sem conseguir verificar → None (não mexe)."""
    on = _hyperv_features_on()
    if on is None:
        return None
    if on:
        return [["bcdedit", "/set", "hypervisorlaunchtype", "auto"]]
    return [["bcdedit", "/deletevalue", "hypervisorlaunchtype"]]


def _restore_value(val):
    low = str(val).strip().lower()
    if low in _YES:
        return "yes"
    if low in _NO_VALUES:
        return "no"
    return str(val).strip()


def _restore_cmds(store, key, orig):
    """Comandos que devolvem `key` ao valor original salvo."""
    target = [] if store == "{current}" else [store]
    if not orig.get("present"):
        return [["bcdedit", "/deletevalue"] + target + [key]]
    val = _restore_value(orig.get("value", ""))
    if key == "timeout" and store == "{bootmgr}":
        return [["bcdedit", "/timeout", val]]
    return [["bcdedit", "/set"] + target + [key, val]]


def boot_tweaks_status(is_admin: bool):
    stores = {}
    readable = is_admin
    if is_admin:
        for s in ("{current}", "{bootmgr}", "{globalsettings}"):
            d = _parse_bcd(s)
            if d is None:
                readable = False
                break
            stores[s] = d
    items = []
    for t in BOOT_TWEAKS:
        store, key, expected = t["check"]
        state = None  # None = desconhecido
        current = ""
        if readable:
            d = stores.get(store, {})
            current = d.get(key, "")
            if expected is None:
                state = key not in d
            else:
                norm = current.replace(" ", "")
                if expected == "yes":
                    state = norm in _YES
                else:
                    state = norm == expected
        items.append({"id": t["id"], "label": t["label"], "desc": t["desc"], "risk": t["risk"],
                      "applied": state, "current": current or ("(não definido)" if readable else "")})
    return {"readable": readable, "is_admin": is_admin, "items": items}


def boot_tweak_set(tweak_id: str, enable: bool):
    t = next((x for x in BOOT_TWEAKS if x["id"] == tweak_id), None)
    if not t:
        return {"ok": False, "msg": "Ajuste desconhecido."}
    why = _preflight()  # BitLocker ligado / falha ao exportar o BCD → não altera nada
    if why:
        return {"ok": False, "msg": why}
    store, key, _exp = t["check"]
    bkey = f"{store}|{key}"
    backups = _backups_on()
    if not backups:
        # sem backup: não lê nem grava boot_backup.json; reverter = padrão do Windows (BOOT_DEFAULTS)
        if enable:
            cmds = t["apply"]
        else:
            cmds = BOOT_DEFAULTS.get(t["id"])
            if cmds == "hyperv":
                cmds = _hypervisor_default_cmds()
                if cmds is None:
                    return {"ok": False, "msg": "Não foi possível verificar se Hyper-V, WSL2 ou a Área Restrita "
                                                "estão instalados para escolher o padrão do Windows; nada foi "
                                                "alterado."}
            elif cmds is None:
                return {"ok": False, "msg": BOOT_ALREADY_DEFAULT_MSG}
        return _boot_run(t, cmds, enable)
    backup = _backup_load()
    if enable:
        cur = _parse_bcd(store, raw=True)
        if cur is None:
            return {"ok": False, "msg": "Não foi possível ler a configuração de boot atual (bcdedit /enum); "
                                        "nada foi alterado."}
        if bkey not in backup:  # guarda só o primeiro original (reaplicar não sobrescreve)
            backup[bkey] = {"present": key in cur, "value": cur.get(key, ""), "tweak": t["id"],
                            "saved_at": datetime.now().isoformat(timespec="seconds")}
            try:
                _atomic_write_json(_boot_backup_path(), backup)
            except Exception as e:
                return {"ok": False, "msg": f"Não foi possível salvar o valor original ({e}); nada foi alterado."}
        cmds = t["apply"]
    else:
        orig = backup.get(bkey)
        # com o original salvo, restaura exatamente ele; sem ele (ajuste feito por versão antiga), usa o padrão
        cmds = _restore_cmds(store, key, orig) if isinstance(orig, dict) else t["revert"]
    r = _boot_run(t, cmds, enable)
    if r["ok"] and not enable and bkey in backup:
        backup.pop(bkey, None)
        try:
            _atomic_write_json(_boot_backup_path(), backup)
        except Exception:
            pass
    return r


def _boot_run(t, cmds, enable):
    errs = []
    for c in cmds:
        out, rc = _run(c)
        if rc != 0:
            low = out.lower()
            # deletevalue em chave inexistente não é erro real
            if "/deletevalue" in c and ("não foi possível localizar" in low or "could not be" in low or "not found" in low or "elemento" in low):
                continue
            errs.append(out.strip().splitlines()[-1] if out.strip() else f"código {rc}")
    if errs:
        msg = "; ".join(errs)
        if "acesso" in msg.lower() or "access" in msg.lower() or "privil" in msg.lower():
            msg = "Acesso negado. Execute como administrador."
        return {"ok": False, "msg": msg}
    return {"ok": True, "msg": f"{t['label']}: {'aplicado' if enable else 'revertido'}. Reinicie para ter efeito."}


# ----------------------------------------------------------------------------
# Fila de impressão (spool\PRINTERS)
# ----------------------------------------------------------------------------
SPOOL_DIR = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "spool", "PRINTERS")


def _spooler_state():
    """Estado do serviço Spooler (4 = em execução, 1 = parado) ou None se não der para consultar."""
    try:
        import win32serviceutil
        return int(win32serviceutil.QueryServiceStatus("Spooler")[1])
    except Exception:
        return None


def clear_print_queue():
    spool = SPOOL_DIR
    state = _spooler_state()
    was_running = state is None or state not in (1,)  # sem consulta: assume que estava rodando
    if was_running:
        # /y responde "sim" às dependências; stdin=DEVNULL (em _run) evita travar esperando confirmação
        _run(["net", "stop", "spooler", "/y"], timeout=30)
        deadline = time.time() + 10
        while time.time() < deadline and _spooler_state() not in (None, 1):
            time.sleep(0.3)
    deleted = 0
    errors = 0
    try:
        with os.scandir(spool) as it:
            entries = list(it)
        for e in entries:
            try:
                if e.is_symlink() or not e.is_file(follow_symlinks=False):
                    continue
                os.remove(e.path)
                deleted += 1
            except Exception:
                errors += 1
    except Exception:
        errors += 1
    restarted = False
    if was_running:
        out, rc = _run(["net", "start", "spooler"], timeout=30)
        restarted = rc == 0
    if errors and deleted == 0:
        return {"ok": False, "msg": "Não foi possível limpar a fila (precisa de administrador)."}
    msg = f"Fila de impressão limpa ({deleted} arquivos)."
    if was_running:
        msg += " Spooler reiniciado." if restarted else " Atenção: o Spooler não voltou a iniciar."
    return {"ok": True, "msg": msg, "deleted": deleted}


# ----------------------------------------------------------------------------
# Fechar navegadores antes da limpeza
# ----------------------------------------------------------------------------
BROWSER_EXES = ["chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "vivaldi.exe", "opera.exe", "opera_gx.exe"]


def _session_id(pid):
    import ctypes
    import ctypes.wintypes as wt
    try:
        sid = wt.DWORD(0)
        if ctypes.windll.kernel32.ProcessIdToSessionId(wt.DWORD(int(pid)), ctypes.byref(sid)):
            return int(sid.value)
    except Exception:
        pass
    return None


def close_browsers():
    """Fecha os navegadores da sessão do usuário atual: primeiro pede para fechar (taskkill sem /F,
    o navegador salva a sessão), espera 3 s e só então força os que sobraram."""
    import psutil
    mine = _session_id(os.getpid())
    procs = []
    for p in psutil.process_iter(["name", "ppid"]):
        try:
            if (p.info["name"] or "").lower() in BROWSER_EXES and mine is not None and _session_id(p.pid) == mine:
                procs.append(p)
        except Exception:
            pass
    if not procs:
        return {"ok": True, "msg": "0 processos de navegador encerrados.", "closed": 0}
    pids = {p.pid for p in procs}
    # processos principais (o pai não é o mesmo navegador): são eles que têm janelas
    roots = [p for p in procs if p.info.get("ppid") not in pids]
    for p in roots:
        _run(["taskkill", "/PID", str(p.pid)], timeout=10)
    gone, alive = psutil.wait_procs(procs, timeout=3)
    for p in alive:
        try:
            p.kill()
        except Exception:
            pass
    if alive:
        gone2, alive = psutil.wait_procs(alive, timeout=2)
    closed = len(procs) - len(alive)
    return {"ok": True, "msg": f"{closed} processos de navegador encerrados.", "closed": closed}

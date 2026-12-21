# -*- coding: utf-8 -*-
"""
Aba "Avançado" (CONTRACT.md, ADENDO 4): ajustes de otimização individuais, com
estado real lido do sistema, risco, backup do valor original e reversão exata.

Estrutura
- `RealSystem`: camada fina sobre registro, powercfg, serviços, tarefas agendadas,
  PowerShell, PDH e ntdll. É a ÚNICA parte que toca a máquina; os testes injetam
  um sistema falso em memória. Todos os métodos que alteram algo estão listados em
  `RealSystem.WRITE_METHODS` (o conftest bloqueia todos eles).
- Entradas declarativas (`RegE`, `PowE`, `SvcE`, `TaskE`, ...) descrevem cada valor
  que um ajuste lê/escreve; `Tweak` junta entradas com textos e metadados.
- `AdvancedTweaks`: motor público (catalog/apply/revert/...); nunca levanta exceção
  para quem chama: erros viram {"ok": False, "msg": "<pt-BR>"}.

Backup: %APPDATA%\\SysPulse\\adv_backup.json → {id: {"saved": iso, "values": [snapshot...]}}
gravado ANTES da primeira alteração de cada item: temporário único + fsync + os.replace,
com cópia rotativa do último arquivo bom em adv_backup.json.bak. Cada ciclo
lê → altera → grava roda sob uma trava entre processos (adv_backup.json.lock, msvcrt).
Se o arquivo e a cópia .bak estiverem ilegíveis, nada é alterado (o catálogo avisa em
"backup_error") para não sobrescrever os valores originais.

Backups automáticos vêm DESLIGADOS (settings_store.backups_enabled(): "backups": true em
settings.json os religa). Desligados, nenhum arquivo é lido nem gravado (adv_backup.json, .bak,
.lock, .corrompido); "desligar"/"Reverter"/"Restaurar tudo" usam os valores padrão do Windows.
"""
import contextlib
import ctypes
import datetime
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid

try:
    import msvcrt  # só Windows
except ImportError:  # pragma: no cover
    msvcrt = None

import settings_store

CREATE_NO_WINDOW = 0x08000000

REG_SZ, REG_EXPAND_SZ, REG_BINARY, REG_DWORD, REG_MULTI_SZ, REG_QWORD = 1, 2, 3, 4, 7, 11

DEL = "__ausente__"          # valor-alvo "remover o valor do registro"

GUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

# Planos de energia
ULTIMATE = "e9a42b02-d5df-448d-aa00-03f14749eb61"
BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
ULTIMATE_NAMES = ("desempenho máximo", "desempenho maximo", "ultimate performance")

SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
CPMINCORES = "0cc5b647-c1df-4637-891a-dec35c318583"
CPMINCORES1 = "0cc5b647-c1df-4637-891a-dec35c318584"   # núcleos de eficiência (CPUs híbridas)
PROCTHROTTLEMIN = "893dee8e-2bef-41e0-89c6-b55d0929964c"
SUB_PCIEXPRESS = "501a4d13-42af-4429-9fd1-a8218c268e20"
ASPM = "ee12f906-d277-404b-b6da-e5fa1a576df5"
SUB_USB = "2a737441-1930-4402-8d77-b2bebba308a3"
USBSELSUSPEND = "48e6b7a6-50f5-4782-a5d4-53bb8f07e226"

TELEMETRY_TASKS = [
    r"\Microsoft\Windows\Application Experience\Microsoft Compatibility Appraiser",
    r"\Microsoft\Windows\Application Experience\ProgramDataUpdater",
    r"\Microsoft\Windows\Customer Experience Improvement Program\Consolidator",
    r"\Microsoft\Windows\Customer Experience Improvement Program\UsbCeip",
    r"\Microsoft\Windows\Autochk\Proxy",
    r"\Microsoft\Windows\DiskDiagnostic\Microsoft-Windows-DiskDiagnosticDataCollector",
    r"\Microsoft\Windows\Feedback\Siuf\DmClient",
    r"\Microsoft\Windows\Feedback\Siuf\DmClientOnScenarioDownload",
]
# Desativada por padrão no Windows: "desligar" o ajuste a mantém desativada.
TELEMETRY_TASKS_OFF_BY_DEFAULT = {r"\Microsoft\Windows\DiskDiagnostic\Microsoft-Windows-DiskDiagnosticDataCollector"}

# Classes de dispositivo PCI listadas no diagnóstico de MSI (GUIDs = independentes de idioma)
MSI_CLASSES = {
    "{4d36e968-e325-11ce-bfc1-08002be10318}": "Vídeo",
    "{4d36e972-e325-11ce-bfc1-08002be10318}": "Rede",
    "{4d36e97b-e325-11ce-bfc1-08002be10318}": "Armazenamento",
    "{4d36e96a-e325-11ce-bfc1-08002be10318}": "Armazenamento",
    "{36fc9e60-c465-11cf-8056-444553540000}": "USB",
}
# SCSI/NVMe/RAID e HDC/AHCI: só leitura (o disco de boot pode deixar de ser encontrado)
MSI_READONLY_CLASSES = {
    "{4d36e97b-e325-11ce-bfc1-08002be10318}",
    "{4d36e96a-e325-11ce-bfc1-08002be10318}",
}
MSI_BOOT_REASON = "controlador de disco de boot – alterar pode impedir o Windows de iniciar"
# DEVPKEY_PciDevice_InterruptSupport: bit 0x1 = por linha, 0x2 = MSI, 0x4 = MSI-X
PCI_IRQ_SUPPORT_FMTID = "3ab22e31-8264-4b4e-9af5-a8d2d8e33e62"
PCI_IRQ_SUPPORT_PID = 14

BACKUP_DAMAGED_MSG = "O arquivo de backup está danificado; nada foi alterado para não perder os valores originais."
NO_DEFAULT_MSG = "Sem backup, este ajuste não tem um padrão do Windows conhecido para voltar."
BACKUP_BUSY_MSG = ("Outra janela do SysPulse está gravando o backup dos ajustes agora; nada foi alterado. "
                   "Tente de novo em alguns segundos.")
_BACKUP_LOCK_TIMEOUT = 5.0   # segundos esperando a outra instância liberar o backup
_REPLACE_TRIES = 20          # os.replace pode falhar no Windows se alguém estiver lendo o destino
STATE_TXT = {"on": "aplicado", "off": "padrão", "partial": "parcial", "unknown": "desconhecido"}
DISPLAY_CLASS_KEY = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
MSI_SUBKEY = r"Device Parameters\Interrupt Management\MessageSignaledInterruptProperties"

TOOLS = {
    "latencymon": "https://www.resplendence.com/latencymon",
    "procexp": "https://learn.microsoft.com/sysinternals/downloads/process-explorer",
    "autoruns": "https://learn.microsoft.com/sysinternals/downloads/autoruns",
    "rammap": "https://learn.microsoft.com/sysinternals/downloads/rammap",
    "wpt": "https://learn.microsoft.com/windows-hardware/test/wpt/",
    "capframex": "https://www.capframex.com/",
    "nvpi": "https://github.com/Orbmu2k/nvidiaProfileInspector/releases",
    "msiutil": "https://forums.guru3d.com/threads/windows-line-based-vs-message-signaled-based-interrupts-msi-tool.378044/",
}

# Apps pré-instalados dispensáveis (só usuário atual; todos reinstaláveis pela Microsoft Store).
# Nunca: Store, StorePurchaseApp, DesktopAppInstaller, Calculadora, Fotos, Terminal, Xbox, VCLibs, .NET.
APPX = [
    ("bingnews", "Microsoft.BingNews", "Notícias", "App de notícias do MSN."),
    ("bingweather", "Microsoft.BingWeather", "Clima", "Previsão do tempo do MSN (o widget da barra de tarefas é outro componente)."),
    ("gethelp", "Microsoft.GetHelp", "Obter Ajuda", "Assistente de suporte da Microsoft."),
    ("getstarted", "Microsoft.Getstarted", "Dicas", "Dicas e tutoriais do Windows."),
    ("solitaire", "Microsoft.MicrosoftSolitaireCollection", "Microsoft Solitaire Collection", "Jogos de cartas com anúncios."),
    ("officehub", "Microsoft.MicrosoftOfficeHub", "Office / Microsoft 365 (atalho)", "Atalho promocional do Microsoft 365; não remove o Office instalado."),
    ("people", "Microsoft.People", "Pessoas", "Contatos; quase não é usado fora do app Email."),
    ("skype", "Microsoft.SkypeApp", "Skype", "Versão pré-instalada do Skype (descontinuado)."),
    ("feedbackhub", "Microsoft.WindowsFeedbackHub", "Hub de Feedback", "Envio de feedback para a Microsoft."),
    ("maps", "Microsoft.WindowsMaps", "Mapas", "Mapas offline da Microsoft."),
    ("zunevideo", "Microsoft.ZuneVideo", "Filmes e TV", "Player de vídeo da loja; o VLC ou o Media Player fazem o mesmo."),
    ("zunemusic", "Microsoft.ZuneMusic", "Groove Música / Media Player",
     "No Windows 10 é o Groove Música; no Windows 11 é o novo Media Player (remova só se usar outro player)."),
    ("3dviewer", "Microsoft.Microsoft3DViewer", "Visualizador 3D", "Visualizador de modelos 3D."),
    ("mixedreality", "Microsoft.MixedReality.Portal", "Portal de Realidade Misturada", "Só serve para óculos Windows Mixed Reality."),
    ("print3d", "Microsoft.Print3D", "Print 3D", "Preparação de impressões 3D."),
    ("wallet", "Microsoft.Wallet", "Carteira", "Carteira da Microsoft (sem uso no Brasil)."),
    ("oneconnect", "Microsoft.OneConnect", "Planos Móveis", "Compra de planos de dados celulares."),
    ("messaging", "Microsoft.Messaging", "Mensagens", "App de SMS antigo, sem função em desktop."),
    ("candycrush", "king.com.CandyCrush*", "Candy Crush (promoção)", "Jogo instalado como propaganda."),
    ("clipchamp", "Clipchamp.Clipchamp", "Clipchamp", "Editor de vídeo online da Microsoft."),
]
APPX_FULLNAME_RE = re.compile(r"^[A-Za-z0-9._~\-]+$")
# No Windows 11 (build 22000+) o "Obter Ajuda" é usado pelos solucionadores de problemas do sistema.
APPX_WIN10_ONLY = {"gethelp"}


class AdvError(Exception):
    """Erro com mensagem em pt-BR pronta para o usuário."""


class _Skip(Exception):
    """Entrada não se aplica a este PC (ex.: tarefa agendada inexistente)."""


# ============================================================================
# Utilidades
# ============================================================================
def _decode(b):
    if not b:
        return ""
    for enc in ("utf-8", "cp850", "cp1252"):
        try:
            return b.decode(enc)
        except Exception:
            continue
    return b.decode("utf-8", "replace")


def _run(cmd, timeout=15):
    """Executa oculto; devolve (texto, código). Nunca levanta exceção."""
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW,
                           stdin=subprocess.DEVNULL)
        return _decode((r.stdout or b"") + (r.stderr or b"")), r.returncode
    except subprocess.TimeoutExpired:
        return "tempo esgotado", -2
    except Exception as e:  # noqa: BLE001
        return str(e), -1


def _ps(script, timeout=20):
    """PowerShell oculto com saída UTF-8. Devolve (texto, código)."""
    pre = "[Console]::OutputEncoding=[Text.Encoding]::UTF8;$ProgressPreference='SilentlyContinue';"
    return _run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-Command", pre + script], timeout=timeout)


def _ps_json(script, timeout=20):
    out, rc = _ps(script, timeout)
    txt = out.strip()
    if not txt:
        return None
    # pega o último bloco JSON da saída (avisos podem vir antes)
    for start in (txt.rfind("\n{"), txt.rfind("\n["), 0):
        if start < 0:
            continue
        try:
            return json.loads(txt[start:].strip())
        except Exception:
            continue
    return None


def _ps_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def _now_iso():
    return datetime.datetime.now().replace(microsecond=0).isoformat()


def _appdata_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "SysPulse")


def _remove_quiet(p):
    try:
        os.remove(p)
    except OSError:
        pass


def _replace_retry(src, dst):
    """os.replace com novas tentativas curtas (antivírus/leitor segurando o destino)."""
    for i in range(_REPLACE_TRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == _REPLACE_TRIES - 1:
                raise
            time.sleep(0.01 * (i + 1))


def _atomic_write_text(path, text):
    """Temporário único na mesma pasta + flush + fsync + os.replace."""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        _replace_retry(tmp, path)
    except BaseException:
        _remove_quiet(tmp)
        raise


def _read_json_dict(path, tries=5):
    """Conteúdo de um arquivo de backup. None = não existe. Levanta OSError/ValueError se ilegível
    ou com estrutura inesperada."""
    for i in range(tries):
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            break
        except FileNotFoundError:
            return None
        except PermissionError:
            # os.replace de outra instância pode segurar o arquivo por um instante
            if i == tries - 1:
                raise
            time.sleep(0.02 * (i + 1))
    if not isinstance(d, dict):
        raise ValueError("conteúdo inesperado")
    for v in d.values():
        if not isinstance(v, dict) or not isinstance(v.get("values", []), list) \
                or not all(isinstance(x, dict) for x in v.get("values", [])):
            raise ValueError("estrutura inesperada")
    return d


def _atomic_write_json(path, data, keep_bak=False):
    """Grava JSON de forma atômica. keep_bak: antes, copia o arquivo atual (se for válido) para
    <path>.bak — a cópia rotativa do último arquivo bom."""
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if keep_bak:
        try:
            with open(path, "r", encoding="utf-8") as f:
                prev = f.read()
            if isinstance(json.loads(prev), dict):
                _atomic_write_text(path + ".bak", prev)
        except (OSError, ValueError):
            pass   # não existe ou não é bom: mantém o .bak anterior
    _atomic_write_text(path, text)


class _FileLock:
    """Trava exclusiva entre processos (msvcrt.locking em <arquivo>.lock) com espera limitada.
    acquire() devolve False se outra instância não liberou a tempo."""

    def __init__(self, lock_path, timeout):
        self.lock_path = lock_path
        self.timeout = timeout
        self._fd = None
        self._locked = False

    def acquire(self):
        if msvcrt is None:
            return True
        try:
            self._fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o666)
        except OSError:
            self._fd = None
            return True   # sem arquivo de trava: a gravação dirá se a pasta é utilizável
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                os.lseek(self._fd, 0, os.SEEK_SET)
                msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                self._locked = True
                return True
            except OSError:
                if time.monotonic() >= deadline:
                    self.release()
                    return False
                time.sleep(0.01)

    def release(self):
        if self._fd is not None:
            try:
                if self._locked:
                    os.lseek(self._fd, 0, os.SEEK_SET)
                    msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
        self._fd = None
        self._locked = False


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, s):
        return cls.from_buffer_copy(uuid.UUID(str(s)).bytes_le)


class _DEVPROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_ulong)]


def _hexval(v):
    try:
        return "0x%X" % int(v)
    except Exception:
        return str(v)


def _clean_desc(s):
    """'@oem.inf,%x%;Nome' → 'Nome'; resolve '%1 ... %3;(a,b,c)'."""
    if not s:
        return ""
    parts = str(s).split(";")
    if len(parts) >= 3 and parts[-1].startswith("(") and parts[-1].endswith(")"):
        fmt = parts[-2]
        args = parts[-1][1:-1].split(",")
        for i, a in enumerate(args, 1):
            fmt = fmt.replace("%%%d" % i, a)
        return fmt.strip()
    return parts[-1].strip()


def _ms(v100ns):
    return round(v100ns / 10000.0, 3) if v100ns else None


# ============================================================================
# Camada de sistema real
# ============================================================================
class RealSystem:
    """Acesso real ao Windows. Leituras são baratas e seguras; escritas listadas em WRITE_METHODS."""

    WRITE_METHODS = (
        "reg_set", "reg_delete", "power_set", "power_set_active", "power_duplicate", "power_delete",
        "service_set_start", "service_control", "task_set_enabled", "tcp_set", "mmagent_set",
        "fsutil_set", "appx_remove", "restore_point", "open_url", "timer_set",
    )

    def __init__(self):
        self._pdh_lock = threading.Lock()
        self._pdh = None
        self._timer_lock = threading.Lock()

    # ---- básicos --------------------------------------------------------------
    def is_admin(self):
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    def build(self):
        try:
            return int(sys.getwindowsversion().build)
        except Exception:
            return 0

    # ---- registro -------------------------------------------------------------
    @staticmethod
    def _hive(h):
        import winreg
        return {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}[h]

    def reg_get(self, hive, path, name):
        """(dados, tipo) ou None se o valor/chave não existe. PermissionError se negado."""
        import winreg
        try:
            with winreg.OpenKey(self._hive(hive), path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                v, t = winreg.QueryValueEx(k, name)
                return v, t
        except FileNotFoundError:
            return None

    def reg_key_exists(self, hive, path):
        import winreg
        try:
            with winreg.OpenKey(self._hive(hive), path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY):
                return True
        except FileNotFoundError:
            return False
        except PermissionError:
            return True

    def reg_subkeys(self, hive, path):
        import winreg
        out = []
        try:
            with winreg.OpenKey(self._hive(hive), path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                i = 0
                while True:
                    try:
                        out.append(winreg.EnumKey(k, i))
                    except OSError:
                        break
                    i += 1
        except OSError:
            pass
        return out

    def reg_set(self, hive, path, name, data, rtype):
        import winreg
        with winreg.CreateKeyEx(self._hive(hive), path, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
            winreg.SetValueEx(k, name, 0, rtype, data)

    def reg_delete(self, hive, path, name):
        import winreg
        try:
            with winreg.OpenKey(self._hive(hive), path, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
                winreg.DeleteValue(k, name)
        except FileNotFoundError:
            pass

    # ---- powercfg ---------------------------------------------------------------
    def power_active(self):
        v = None
        try:
            v = self.reg_get("HKLM", r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes", "ActivePowerScheme")
        except OSError:
            v = None
        if v and GUID_RE.fullmatch(str(v[0])):
            return str(v[0]).lower()
        out, rc = _run(["powercfg", "/getactivescheme"])
        m = GUID_RE.search(out)
        return m.group(0).lower() if m else None

    def power_schemes(self):
        out, rc = _run(["powercfg", "/list"])
        res = []
        for line in out.splitlines():
            m = GUID_RE.search(line)
            if not m:
                continue
            n = re.search(r"\(([^()]*)\)\s*\*?\s*$", line)
            res.append((m.group(0).lower(), n.group(1).strip() if n else ""))
        return res

    def power_get(self, scheme, sub, setting):
        """(ac, dc) do índice atual. None se a configuração não existe."""
        out, rc = _run(["powercfg", "/qh", scheme, sub, setting])
        if rc != 0:
            return None
        hexes = re.findall(r":\s*0x([0-9a-fA-F]+)\s*$", out, re.M)
        if len(hexes) < 2:
            return None
        return int(hexes[-2], 16), int(hexes[-1], 16)

    def power_default(self, scheme, sub, setting):
        """(ac, dc) do valor PADRÃO do Windows para o plano (PowerRead*DefaultIndex; não exige admin).
        None se não deu para ler (ex.: plano criado pelo usuário sem padrão próprio)."""
        try:
            pp = ctypes.WinDLL("powrprof")
            gs, gsub, gset = _GUID.of(scheme), _GUID.of(sub), _GUID.of(setting)
            out = []
            for fn in (pp.PowerReadACDefaultIndex, pp.PowerReadDCDefaultIndex):
                v = ctypes.c_ulong()
                rc = fn(None, ctypes.byref(gs), ctypes.byref(gsub), ctypes.byref(gset), ctypes.byref(v))
                out.append(int(v.value) if rc == 0 else None)
            if out[0] is None:
                return None
            return out[0], out[1]
        except Exception:
            return None

    def cpu_hybrid(self):
        """True se a CPU tem núcleos de classes de eficiência diferentes (P/E)."""
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            size = ctypes.c_ulong(0)
            k32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(size))   # RelationProcessorCore
            if not size.value:
                return False
            buf = ctypes.create_string_buffer(size.value)
            if not k32.GetLogicalProcessorInformationEx(0, buf, ctypes.byref(size)):
                return False
            raw, off, classes = buf.raw, 0, set()
            while off + 10 <= size.value:
                rel = int.from_bytes(raw[off:off + 4], "little")
                n = int.from_bytes(raw[off + 4:off + 8], "little")
                if n <= 0:
                    break
                if rel == 0:
                    classes.add(raw[off + 9])   # PROCESSOR_RELATIONSHIP.EfficiencyClass
                off += n
            return len(classes) > 1
        except Exception:
            return False

    def pci_interrupt_support(self, instance):
        """Bits de DEVPKEY_PciDevice_InterruptSupport (0x1 linha, 0x2 MSI, 0x4 MSI-X) ou None."""
        try:
            cm = ctypes.WinDLL("cfgmgr32")
            dn = ctypes.c_ulong()
            if cm.CM_Locate_DevNodeW(ctypes.byref(dn), ctypes.c_wchar_p(str(instance)), 0) != 0:
                return None
            key = _DEVPROPKEY(_GUID.of(PCI_IRQ_SUPPORT_FMTID), PCI_IRQ_SUPPORT_PID)
            ptype, val, sz = ctypes.c_ulong(), ctypes.c_uint32(), ctypes.c_ulong(4)
            if cm.CM_Get_DevNode_PropertyW(dn, ctypes.byref(key), ctypes.byref(ptype), ctypes.byref(val),
                                           ctypes.byref(sz), 0) != 0:
                return None
            if ptype.value != 7:   # DEVPROP_TYPE_UINT32
                return None
            return int(val.value)
        except Exception:
            return None

    def power_set(self, scheme, sub, setting, ac=None, dc=None):
        for flag, val in (("/setacvalueindex", ac), ("/setdcvalueindex", dc)):
            if val is None:
                continue
            out, rc = _run(["powercfg", flag, scheme, sub, setting, str(int(val))])
            if rc != 0:
                raise AdvError("powercfg recusou a alteração (código %d)." % rc)

    def power_set_active(self, guid):
        out, rc = _run(["powercfg", "/setactive", guid])
        if rc != 0:
            raise AdvError("Não foi possível ativar o plano de energia (código %d)." % rc)

    def power_duplicate(self, src, dst=None):
        # Sem GUID de destino: o Windows gera um novo. Passar o próprio GUID do modelo oculto
        # (e9a42b02…) falha com "já existe um esquema de energia com o GUID especificado".
        cmd = ["powercfg", "/duplicatescheme", src] + ([dst] if dst else [])
        out, rc = _run(cmd)
        if rc != 0:
            raise AdvError("Não foi possível criar o plano de energia: %s" % (out.strip()[:160] or "código %d" % rc))
        found = [g.lower() for g in GUID_RE.findall(out) if g.lower() != src.lower()]
        if found:
            return found[0]
        if dst:
            return dst
        raise AdvError("O Windows criou o plano, mas não informou o identificador dele.")

    def power_delete(self, guid):
        _run(["powercfg", "/delete", guid])

    # ---- serviços ---------------------------------------------------------------
    def service_get(self, name):
        """(start, delayed) lidos do registro, ou None se o serviço não existe."""
        p = r"SYSTEM\CurrentControlSet\Services" + "\\" + name
        v = self.reg_get("HKLM", p, "Start")
        if v is None:
            return None
        d = self.reg_get("HKLM", p, "DelayedAutostart")
        return int(v[0]), int(d[0]) if d else 0

    def service_set_start(self, name, start, delayed=0):
        mode = {2: "delayed-auto" if delayed else "auto", 3: "demand", 4: "disabled", 1: "system", 0: "boot"}[int(start)]
        out, rc = _run(["sc.exe", "config", name, "start=", mode])
        if rc != 0:
            raise AdvError("sc.exe não alterou o serviço %s (código %d)." % (name, rc))

    def service_control(self, name, action):
        _run(["sc.exe", "stop" if action == "stop" else "start", name], timeout=20)

    # ---- tarefas agendadas (COM; sem texto localizado) -----------------------------
    def tasks_get(self, paths):
        """{path: True/False (habilitada) | None (não existe) | 'unknown'}"""
        res = {}
        try:
            import pythoncom
            import pywintypes
            import win32com.client
        except Exception:
            return {p: "unknown" for p in paths}
        pythoncom.CoInitialize()
        svc = fld = task = None
        try:
            svc = win32com.client.Dispatch("Schedule.Service")
            svc.Connect()
            for p in paths:
                folder, name = p.rsplit("\\", 1)
                try:
                    fld = svc.GetFolder(folder or "\\")
                    task = fld.GetTask(name)
                    res[p] = bool(task.Enabled)
                except pywintypes.com_error as e:
                    codes = {e.hresult}
                    if e.excepinfo and len(e.excepinfo) > 5:
                        codes.add(e.excepinfo[5])
                    res[p] = None if codes & {-2147024894, -2147024893} else "unknown"
                except Exception:
                    res[p] = "unknown"
        except Exception:
            for p in paths:
                res.setdefault(p, "unknown")
        finally:
            svc = fld = task = None  # solta as referências COM antes de desinicializar
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass
        return res

    def task_set_enabled(self, path, enabled):
        out, rc = _run(["schtasks", "/change", "/tn", path, "/enable" if enabled else "/disable"])
        if rc != 0:
            raise AdvError("Não foi possível alterar a tarefa %s (código %d)." % (path.rsplit("\\", 1)[-1], rc))

    # ---- leituras lentas reunidas em UMA chamada de PowerShell ---------------------
    def probe(self):
        script = (
            "$ErrorActionPreference='SilentlyContinue';$r=[ordered]@{};"
            "try{$t=Get-NetTCPSetting -SettingName Internet -ErrorAction Stop;$r.autotuning=[string]$t.AutoTuningLevelLocal}catch{};"
            "try{$o=Get-NetOffloadGlobalSetting -ErrorAction Stop;$r.rss=[string]$o.ReceiveSideScaling}catch{};"
            "try{$m=Get-MMAgent -ErrorAction Stop;$r.mc=[bool]$m.MemoryCompression}catch{};"
            "try{$p=Get-ComputerRestorePoint -ErrorAction Stop|Sort-Object SequenceNumber|Select-Object -Last 1;"
            "if($p){$r.rp_last=([Management.ManagementDateTimeConverter]::ToDateTime($p.CreationTime)).ToString('s')}else{$r.rp_last=''}}catch{};"
            "$r|ConvertTo-Json -Compress"
        )
        d = _ps_json(script, timeout=25)
        return d if isinstance(d, dict) else {}

    def mem_compression_process(self):
        """True se o processo 'Memory Compression' existe (compressão ativa); None se não deu para ver."""
        try:
            import psutil
            for p in psutil.process_iter(["name"]):
                if (p.info.get("name") or "").lower() == "memory compression":
                    return True
            return False
        except Exception:
            return None

    def tcp_set(self, rss, autotuning):
        out, rc = _run(["netsh", "int", "tcp", "set", "global", "rss=" + ("enabled" if rss else "disabled"),
                        "autotuninglevel=" + str(autotuning).lower()])
        if rc != 0:
            raise AdvError("netsh não aplicou a configuração TCP (código %d)." % rc)

    def mmagent_set(self, on):
        cmd = ("Enable-MMAgent" if on else "Disable-MMAgent") + " -MemoryCompression -ErrorAction Stop;'ok'"
        out, rc = _ps(cmd, timeout=30)
        if rc != 0 or "ok" not in out:
            raise AdvError("O Windows recusou a alteração da compressão de memória.")

    def fsutil_set(self, name, value):
        out, rc = _run(["fsutil", "behavior", "set", name, str(int(value))])
        if rc != 0:
            raise AdvError("fsutil recusou a alteração (código %d)." % rc)

    # ---- Appx ---------------------------------------------------------------------
    def appx_installed(self):
        d = _ps_json("Get-AppxPackage|Select-Object Name,PackageFullName|ConvertTo-Json -Compress", timeout=30)
        if d is None:
            raise AdvError("Não foi possível listar os apps instalados.")
        if isinstance(d, dict):
            d = [d]
        return [{"Name": x.get("Name") or "", "PackageFullName": x.get("PackageFullName") or ""} for x in d]

    def appx_remove(self, full):
        if not APPX_FULLNAME_RE.match(full or ""):
            raise AdvError("Nome de pacote inválido.")
        d = _ps_json("try{Remove-AppxPackage -Package %s -ErrorAction Stop;@{ok=1}|ConvertTo-Json -Compress}"
                     "catch{@{ok=0;hr=$_.Exception.HResult}|ConvertTo-Json -Compress}" % _ps_quote(full), timeout=180)
        if not isinstance(d, dict) or not d.get("ok"):
            hr = (d or {}).get("hr") if isinstance(d, dict) else None
            raise AdvError("O Windows não removeu o app%s." % (" (código 0x%08X)" % (hr & 0xFFFFFFFF) if hr else ""))

    # ---- restauração ------------------------------------------------------------------
    def restore_point(self, desc):
        script = (
            "$ErrorActionPreference='Stop';"
            "function S{try{$x=Get-ComputerRestorePoint|Sort-Object SequenceNumber|Select-Object -Last 1;if($x){[int]$x.SequenceNumber}else{0}}catch{-1}};"
            "$b=S;$ok=1;$hr=$null;"
            "try{Checkpoint-Computer -Description %s -RestorePointType MODIFY_SETTINGS -WarningAction SilentlyContinue}"
            "catch{$ok=0;$hr=$_.Exception.HResult};"
            "$a=S;@{ok=$ok;before=$b;after=$a;hr=$hr}|ConvertTo-Json -Compress" % _ps_quote(desc)
        )
        d = _ps_json(script, timeout=120)
        return d if isinstance(d, dict) else {"ok": 0, "before": -1, "after": -1, "hr": None, "timeout": True}

    # ---- navegador ----------------------------------------------------------------------
    def open_url(self, url):
        os.startfile(url)  # noqa: S606 (URL de lista fixa)

    # ---- diagnóstico: PDH (nomes em inglês = independentes de idioma) ---------------------
    PDH_COUNTERS = {
        "dpc_pct": r"\Processor(_Total)\% DPC Time",
        "isr_pct": r"\Processor(_Total)\% Interrupt Time",
        "dpc_rate": r"\Processor(_Total)\DPCs Queued/sec",
        "isr_rate": r"\Processor(_Total)\Interrupts/sec",
        "hard_faults_s": r"\Memory\Page Reads/sec",
        "ctx_switch_s": r"\System\Context Switches/sec",
    }

    def pdh_sample(self):
        import win32pdh
        with self._pdh_lock:
            first = False
            if self._pdh is None:
                q = win32pdh.OpenQuery()
                hs = {}
                for k, path in self.PDH_COUNTERS.items():
                    try:
                        hs[k] = win32pdh.AddEnglishCounter(q, path)
                    except Exception:
                        pass
                self._pdh = (q, hs)
                first = True
            q, hs = self._pdh
            win32pdh.CollectQueryData(q)
            if first:
                time.sleep(0.25)
                win32pdh.CollectQueryData(q)
            out = {}
            for k in self.PDH_COUNTERS:
                h = hs.get(k)
                try:
                    out[k] = round(float(win32pdh.GetFormattedCounterValue(h, win32pdh.PDH_FMT_DOUBLE)[1]), 2)
                except Exception:
                    out[k] = None
            return out

    # ---- timer do kernel (unidades de 100 ns) ------------------------------------------------
    def timer_query(self):
        """(atual, mais_fino, mais_grosso) em 100 ns."""
        a, b, c = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_ulong()
        st = ctypes.WinDLL("ntdll").NtQueryTimerResolution(ctypes.byref(a), ctypes.byref(b), ctypes.byref(c))
        if st != 0:
            raise AdvError("NtQueryTimerResolution falhou.")
        return int(c.value), min(a.value, b.value), max(a.value, b.value)

    def timer_set(self, res100ns, on):
        """Pede (on) ou libera (off) a resolução para ESTE processo. Devolve a resolução atual."""
        cur = ctypes.c_ulong()
        with self._timer_lock:
            st = ctypes.WinDLL("ntdll").NtSetTimerResolution(ctypes.c_ulong(int(res100ns)), bool(on), ctypes.byref(cur))
        # STATUS_TIMER_RESOLUTION_NOT_SET (0xC0000245) ao liberar sem ter pedido: não é erro
        if st not in (0, 0xC0000245 - (1 << 32), 0xC0000245):
            raise AdvError("NtSetTimerResolution falhou (0x%08X)." % (st & 0xFFFFFFFF))
        return int(cur.value)

    def sleep_measure(self, n=200, budget_s=0.8):
        """Mede Sleep(1) real: lista de durações em ms (para cedo se passar do orçamento)."""
        k32 = ctypes.windll.kernel32
        pc = time.perf_counter
        out = []
        t_end = pc() + budget_s
        for _ in range(n):
            t0 = pc()
            k32.Sleep(1)
            t1 = pc()
            out.append((t1 - t0) * 1000.0)
            if t1 > t_end:
                break
        return out

    # ---- arquivo de paginação ------------------------------------------------------------------
    def swap_total(self):
        try:
            import psutil
            return int(psutil.swap_memory().total)
        except Exception:
            return None


# ============================================================================
# Entradas declarativas
# ============================================================================
def _norm(v):
    if isinstance(v, (bytes, bytearray)):
        return bytes(v).hex()
    if isinstance(v, int):
        return str(v & 0xFFFFFFFFFFFFFFFF)
    if isinstance(v, str):
        s = v.strip()
        if re.fullmatch(r"-?\d+", s):
            return str(int(s) & 0xFFFFFFFFFFFFFFFF)
        return s.lower()
    return str(v)


class Entry:
    affects_state = True
    has_off = True

    def target(self, eng):
        raise NotImplementedError

    def read(self, eng):
        raise NotImplementedError

    def matches_on(self, v):
        raise NotImplementedError

    def write(self, eng, on):
        raise NotImplementedError

    def label(self, v):
        return str(v)


class RegE(Entry):
    def __init__(self, hive, path, name, rtype, on, off, accept=None, absent_is=None, label=None, state=True):
        self.hive, self.path, self.name, self.rtype = hive, path, name, rtype
        self.on, self.off, self.accept, self.absent_is = on, off, accept, absent_is
        self._label = label
        self.affects_state = state and _norm(on) != _norm(off)
        self.has_off = off is not None

    def target(self, eng):
        return {"kind": "reg", "hive": self.hive, "path": self.path, "name": self.name}

    def read(self, eng):
        v = eng.sys.reg_get(self.hive, self.path, self.name)
        return None if v is None else v[0]

    def matches_on(self, v):
        if v is None:
            v = self.absent_is
            if v is None:
                return self.on == DEL
        if self.accept:
            return bool(self.accept(v))
        if self.on == DEL:
            return False
        return _norm(v) == _norm(self.on)

    def write(self, eng, on):
        val = self.on if on else self.off
        if val is None:
            raise AdvError("Este ajuste não tem modo desligado.")
        if val == DEL:
            eng.sys.reg_delete(self.hive, self.path, self.name)
        else:
            eng.sys.reg_set(self.hive, self.path, self.name, val, self.rtype)

    def label(self, v):
        if self._label:
            try:
                return self._label(v)
            except Exception:
                pass
        if v is None:
            return "%s ausente" % self.name
        if isinstance(v, (bytes, bytearray)):
            return "%s=%s" % (self.name, bytes(v).hex(" ").upper())
        if isinstance(v, int) and v > 0xFFFF:
            return "%s=%s" % (self.name, _hexval(v))
        return "%s=%s" % (self.name, v)


class FsE(RegE):
    """Comportamento NTFS: lido no registro (sem admin, sem texto localizado), escrito com fsutil."""

    def __init__(self, regname, fsname, on, off, accept, label, absent_is=None):
        super().__init__("HKLM", r"SYSTEM\CurrentControlSet\Control\FileSystem", regname, REG_DWORD, on, off,
                         accept=accept, label=label, absent_is=absent_is)
        self.fsname = fsname

    def write(self, eng, on):
        val = self.on if on else self.off
        if val is None:
            raise AdvError("Este ajuste não tem modo desligado.")
        try:
            eng.sys.fsutil_set(self.fsname, val)
        except AdvError:
            eng.sys.reg_set(self.hive, self.path, self.name, val, self.rtype)


class RegKvE(Entry):
    """Uma chave 'K=V;' dentro de uma string separada por ';' (preserva as demais)."""

    def __init__(self, hive, path, name, key, on, off=DEL):
        self.hive, self.path, self.name, self.key, self.on, self.off = hive, path, name, key, on, off

    def target(self, eng):
        return {"kind": "reg", "hive": self.hive, "path": self.path, "name": self.name}

    @staticmethod
    def parse(s):
        out = []
        for part in (s or "").split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                out.append([k.strip(), v.strip()])
        return out

    def read(self, eng):
        v = eng.sys.reg_get(self.hive, self.path, self.name)
        for k, val in self.parse(v[0] if v else ""):
            if k.lower() == self.key.lower():
                return val
        return None

    def matches_on(self, v):
        return v is not None and _norm(v) == _norm(self.on)

    def write(self, eng, on):
        val = self.on if on else self.off
        cur = eng.sys.reg_get(self.hive, self.path, self.name)
        kv = [p for p in self.parse(cur[0] if cur else "") if p[0].lower() != self.key.lower()]
        if val != DEL:
            kv.append([self.key, str(val)])
        if not kv and cur is None:
            return
        if not kv:
            eng.sys.reg_delete(self.hive, self.path, self.name)
            return
        eng.sys.reg_set(self.hive, self.path, self.name, "".join("%s=%s;" % (k, v) for k, v in kv), REG_SZ)

    def label(self, v):
        return "%s=%s" % (self.key, v if v is not None else "(padrão)")


class PowE(Entry):
    """Índice AC de uma configuração do plano de energia ativo.

    "Desligar" sem backup grava o valor PADRÃO do Windows para o plano ativo (lido com
    PowerReadACDefaultIndex). `off` é só o reserva quando esse padrão não pode ser lido;
    None = sem reserva (recusa em vez de chutar)."""

    def __init__(self, sub, setting, on, off, label):
        self.sub, self.setting, self.on, self.off, self._label = sub, setting, on, off, label

    def target(self, eng):
        return {"kind": "power", "scheme": eng.active_scheme(), "sub": self.sub, "setting": self.setting}

    def read(self, eng):
        v = eng.power_get(self.sub, self.setting)
        if v is None:
            raise AdvError("configuração de energia indisponível")
        return v[0]

    def matches_on(self, v):
        return int(v) == int(self.on)

    def off_value(self, eng):
        d = eng.power_default(self.sub, self.setting)
        if d is not None and d[0] is not None:
            return int(d[0])
        if self.off is None:
            raise AdvError("Não foi possível ler o valor padrão do Windows para esta configuração de energia; "
                           "nada foi alterado.")
        return int(self.off)

    def write(self, eng, on):
        scheme = eng.active_scheme()
        if not scheme:
            raise AdvError("Plano de energia ativo desconhecido.")
        eng.sys.power_set(scheme, self.sub, self.setting, ac=self.on if on else self.off_value(eng))
        eng.power_dirty = True

    def label(self, v):
        return self._label(v)


class SvcE(Entry):
    START_TXT = {0: "Boot", 1: "Sistema", 2: "Automático", 3: "Manual", 4: "Desativado"}

    def __init__(self, name, on, off, stop_on=False):
        self.name, self.on, self.off, self.stop_on = name, on, off, stop_on

    def target(self, eng):
        return {"kind": "service", "name": self.name}

    def read(self, eng):
        v = eng.sys.service_get(self.name)
        if v is None:
            raise _Skip()
        return v

    def matches_on(self, v):
        return int(v[0]) == int(self.on)

    def write(self, eng, on):
        if eng.sys.service_get(self.name) is None:
            return
        eng.sys.service_set_start(self.name, self.on if on else self.off, 0)   # padrões: sem atraso
        if on and self.stop_on:
            eng.sys.service_control(self.name, "stop")

    def label(self, v):
        txt = self.START_TXT.get(int(v[0]), str(v[0]))
        if int(v[0]) == 2 and v[1]:
            txt += " (atraso)"
        return "%s: %s" % (self.name, txt)


class TaskE(Entry):
    """on = tarefa desativada. off_enabled=False: o padrão do Windows já é desativada, então
    "desligar" mantém desativada (e a entrada não conta para o estado)."""

    def __init__(self, path, off_enabled=True):
        self.path = path
        self.off_enabled = bool(off_enabled)
        self.affects_state = self.off_enabled

    def target(self, eng):
        return {"kind": "task", "path": self.path}

    def read(self, eng):
        v = eng.tasks().get(self.path, "unknown")
        if v is None:
            raise _Skip()
        if v == "unknown":
            raise AdvError("tarefa ilegível")
        return v

    def matches_on(self, v):
        return v is False

    def write(self, eng, on):
        eng.sys.task_set_enabled(self.path, False if on else self.off_enabled)

    def label(self, v):
        return "%s: %s" % (self.path.rsplit("\\", 1)[-1], "ativa" if v else "desativada")


class TcpE(Entry):
    has_off = False

    def target(self, eng):
        return {"kind": "tcp"}

    def read(self, eng):
        p = eng.probe()
        rss, at = p.get("rss"), p.get("autotuning")
        if not rss or not at:
            raise AdvError("TCP ilegível")
        return (str(rss).lower() == "enabled", str(at).lower())

    def matches_on(self, v):
        return v[0] and v[1] == "normal"

    def write(self, eng, on):
        eng.sys.tcp_set(True, "normal")
        eng.probe_dirty = True

    AT_TXT = {"normal": "normal", "disabled": "desativado", "restricted": "restrito",
              "highlyrestricted": "muito restrito", "experimental": "experimental"}

    def label(self, v):
        return "RSS %s · autoajuste %s" % ("ativado" if v[0] else "desativado", self.AT_TXT.get(v[1], v[1]))


class MmE(Entry):
    """on = compressão DESLIGADA."""

    def target(self, eng):
        return {"kind": "mmagent"}

    def read(self, eng):
        mc = eng.probe().get("mc")
        if mc is None:
            raise AdvError("compressão ilegível")
        return bool(mc)

    def matches_on(self, v):
        return v is False

    def write(self, eng, on):
        eng.sys.mmagent_set(not on)
        eng.probe_dirty = True

    def label(self, v):
        return "Compressão %s" % ("ativa" if v else "desligada")


# ============================================================================
# Ajustes
# ============================================================================
class Tweak:
    def __init__(self, id, group, name, desc, why, risk="low", reboot=False, admin=True, recommended=False,
                 entries=None, entries_fn=None, available_fn=None, current_fn=None, check_fn=None,
                 apply_fn=None, targets_fn=None, no_off_msg=None, note=None, backup=True, has_off=None):
        self.id, self.group, self.name, self.desc, self.why = id, group, name, desc, why
        self.risk, self.reboot, self.admin, self.recommended = risk, reboot, admin, recommended
        self._entries, self._entries_fn = entries or [], entries_fn
        self.available_fn, self.current_fn, self.check_fn = available_fn, current_fn, check_fn
        self.apply_fn, self.targets_fn, self.no_off_msg, self.note = apply_fn, targets_fn, no_off_msg, note
        self.backup = backup
        self._has_off = has_off

    def entries(self, eng):
        return self._entries_fn(eng) if self._entries_fn else list(self._entries)

    def available(self, eng):
        if self.available_fn:
            return self.available_fn(eng)
        return True, None

    def has_off(self, eng):
        if self._has_off is not None:
            return bool(self._has_off)
        if self.apply_fn:
            return True
        return all(e.has_off for e in self.entries(eng))

    def _pow_entries(self, eng):
        if self.apply_fn:
            return []
        ents = [e for e in self.entries(eng) if e.affects_state]
        return ents if ents and all(isinstance(e, PowE) for e in ents) else []

    def off_is_on(self, eng):
        """Ajuste só de energia cujo padrão do Windows (no plano ativo) já é o valor otimizado."""
        ents = self._pow_entries(eng)
        try:
            return bool(ents) and all(e.off_value(eng) == int(e.on) for e in ents)
        except Exception:
            return False

    def off_reached(self, eng):
        """Depois de "desligar": todas as configurações de energia estão no padrão do Windows."""
        ents = self._pow_entries(eng)
        try:
            return bool(ents) and all(int(e.read(eng)) == e.off_value(eng) for e in ents)
        except Exception:
            return False

    def check_off_values(self, eng):
        """Levanta AdvError antes de qualquer alteração se faltar um valor padrão necessário."""
        if self.apply_fn:
            return
        for e in self.entries(eng):
            if isinstance(e, PowE):
                e.off_value(eng)

    def targets(self, eng):
        if self.targets_fn:
            return self.targets_fn(eng)
        out = []
        for e in self.entries(eng):
            try:
                if isinstance(e, (SvcE, TaskE)):
                    e.read(eng)  # pula o que não existe neste PC
            except _Skip:
                continue
            except Exception:
                pass
            out.append(e.target(eng))
        return out

    def check(self, eng):
        if self.check_fn:
            return self.check_fn(eng)
        res, labels, readings = [], [], []
        for e in self.entries(eng):
            try:
                v = e.read(eng)
            except _Skip:
                continue
            except Exception:
                if e.affects_state:
                    res.append(None)
                continue
            if not e.affects_state:
                continue
            m = e.matches_on(v)
            res.append(m)
            labels.append(e.label(v))
            readings.append((e, v, m))
        if not res:
            return "unknown", "—"
        if any(r is None for r in res):
            state = "unknown"
        elif all(res):
            state = "on"
        elif not any(res):
            state = "off"
        else:
            state = "partial"
        if self.current_fn:
            cur = self.current_fn(eng, readings)
        else:
            cur = " · ".join(labels[:3]) + (" (+%d)" % (len(labels) - 3) if len(labels) > 3 else "")
            if state == "unknown" and not labels:
                cur = "Não foi possível ler"
        return state, cur

    def apply(self, eng, on):
        if self.apply_fn:
            return self.apply_fn(eng, on)
        for e in self.entries(eng):
            if isinstance(e, (SvcE, TaskE)):
                try:
                    e.read(eng)
                except _Skip:
                    continue
                except Exception:
                    pass
            e.write(eng, on)


# ---- ajustes com lógica própria ------------------------------------------------------
def _plan_check(eng):
    act = eng.active_scheme()
    if not act:
        return "unknown", "Não foi possível ler o plano ativo"
    name = eng.scheme_name(act)
    on = act == ULTIMATE or name.strip().lower() in ULTIMATE_NAMES
    return ("on" if on else "off"), "Plano ativo: %s" % (name or act)


def _plan_find(eng):
    for g, n in eng.schemes():
        if g == ULTIMATE or n.strip().lower() in ULTIMATE_NAMES:
            return g
    return None


def _plan_apply(eng, on):
    if on:
        g = _plan_find(eng)
        if not g:
            g = eng.sys.power_duplicate(ULTIMATE)
            eng.note_created_scheme("plan_ultimate", g)
        eng.sys.power_set_active(g)
    else:
        eng.sys.power_set_active(BALANCED)
    eng.invalidate()


def _nagle_entries(eng):
    base = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
    out = []
    for g in eng.sys.reg_subkeys("HKLM", base):
        p = base + "\\" + g

        def val(n):
            try:
                v = eng.sys.reg_get("HKLM", p, n)
            except OSError:
                return None
            return v[0] if v else None

        ips = []
        if val("EnableDHCP") == 1:
            ips.append(val("DhcpIPAddress") or "")
        ip = val("IPAddress")
        ips.extend(ip if isinstance(ip, list) else [ip or ""])
        if not any(x and x != "0.0.0.0" for x in ips):
            continue
        out.append(RegE("HKLM", p, "TcpAckFrequency", REG_DWORD, 1, DEL))
        out.append(RegE("HKLM", p, "TCPNoDelay", REG_DWORD, 1, DEL))
    return out


def _nagle_current(eng, readings):
    n_if = len(readings) // 2
    n_ok = sum(1 for i in range(0, len(readings) - 1, 2) if readings[i][2] and readings[i + 1][2])
    return "%d de %d interface(s) com IP ajustada(s)" % (n_ok, n_if)


def _tasks_current(eng, readings):
    st = eng.tasks()
    exist = [p for p in TELEMETRY_TASKS if st.get(p) in (True, False)]
    off = sum(1 for p in exist if st.get(p) is False)
    return "%d de %d tarefas desativadas" % (off, len(exist))


def _tasks_available(eng):
    st = eng.tasks()
    if st and all(v is None for v in st.values()):
        return False, "Nenhuma dessas tarefas existe neste Windows."
    return True, None


def _win11_only(eng):
    if eng.build() >= 22000:
        return True, None
    return False, "Só no Windows 11 (build 22000 ou superior)."


def _win11_22h2_only(eng):
    if eng.build() >= 22621:
        return True, None
    return False, "Só no Windows 11 22H2 ou superior (build 22621)."


def _win10_only(eng):
    if eng.build() < 22000:
        return True, None
    return False, "No Windows 11 isso é controlado por app em Configurações › Aplicativos."


def _hags_available(eng):
    if eng.build() < 19041:
        return False, "Requer Windows 10 2004 ou superior."
    wddm = eng.wddm_major()
    if wddm is None:
        return False, "Não foi possível identificar o driver de vídeo."
    if wddm < 27:
        return False, "O driver de vídeo não oferece suporte (requer WDDM 2.7 ou superior)."
    return True, None


def _core_parking_entries(eng):
    out = [PowE(SUB_PROCESSOR, CPMINCORES, 100, 10, lambda v: "Núcleos mínimos: %d%%" % v)]
    # CPUs híbridas: CPMINCORES1 vale para os núcleos de eficiência (E-cores). Sem padrão legível, recusa.
    if eng.cpu_hybrid() and eng.power_get(SUB_PROCESSOR, CPMINCORES1) is not None:
        out.append(PowE(SUB_PROCESSOR, CPMINCORES1, 100, None,
                        lambda v: "Núcleos de eficiência mínimos: %d%%" % v))
    return out


def _lastaccess_label(v):
    low = int(v) & 3
    sysm = bool(int(v) & 0x80000000)
    return "%s, %s" % ("Gerenciado pelo sistema" if sysm else "Definido pelo usuário",
                       "atualização desligada" if low in (1, 3) else "atualização ligada")


def _timer_check(eng):
    try:
        cur, fine, coarse = eng.sys.timer_query()
    except Exception:
        return "unknown", "Não foi possível ler o timer"
    txt = "atual %s ms (mín %s / máx %s)" % (_fmt_ms(cur), _fmt_ms(fine), _fmt_ms(coarse))
    return ("on" if eng.timer_held else "off"), txt


def _fmt_ms(v):
    ms = v / 10000.0
    return ("%.3f" % ms).rstrip("0").rstrip(".").replace(".", ",")


def _timer_apply(eng, on):
    eng.timer_hold(on)


HKLM_MM = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"
CDM = r"Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager"
DESK = r"Control Panel\Desktop"
PCT = (lambda v: "%d%%" % int(v))


def build_tweaks():
    T = []
    # ---------------------------------------------------------------- energia
    T.append(Tweak(
        "plan_ultimate", "energia", "Plano \"Desempenho máximo\"",
        "Cria (se não existir) e ativa o plano oculto Desempenho Máximo (Ultimate Performance).",
        "Remove as micro-economias de energia do plano (núcleos estacionados, estados ociosos mais profundos). "
        "Em desktop o ganho costuma ser pequeno em FPS médio, mas pode ajudar na consistência. Desligar volta ao plano Equilibrado (padrão do Windows).",
        risk="low", recommended=True, check_fn=_plan_check, apply_fn=_plan_apply,
        targets_fn=lambda eng: [{"kind": "scheme"}]))
    T.append(Tweak(
        "core_parking", "energia", "Estacionamento de núcleos desligado",
        "Mínimo de núcleos ativos = 100% na tomada (CPMINCORES; em CPUs híbridas também CPMINCORES1, "
        "dos núcleos de eficiência), no plano ativo.",
        "Evita que núcleos sejam \"estacionados\" e precisem acordar quando um jogo pede carga, o que pode reduzir picos "
        "de latência. Nos planos Alto desempenho/Desempenho máximo já vem assim. Desligar volta ao padrão do Windows "
        "para o plano ativo.",
        recommended=True, entries_fn=_core_parking_entries))
    T.append(Tweak(
        "pcie_aspm", "energia", "PCIe ASPM desligado",
        "Gerenciamento de energia do estado do link PCI Express = Desligado (na tomada).",
        "Evita que o link da placa de vídeo/NVMe entre em economia e leve microssegundos para acordar. "
        "Ganho pequeno, mas sem custo real em desktop.",
        recommended=True,
        entries=[PowE(SUB_PCIEXPRESS, ASPM, 0, 1,
                      lambda v: "ASPM: " + {0: "desligado", 1: "economia moderada", 2: "economia máxima"}.get(v, str(v)))]))
    T.append(Tweak(
        "usb_suspend", "energia", "Suspensão seletiva de USB desligada",
        "Impede que o Windows suspenda portas USB ociosas (na tomada).",
        "Evita atrasos/desconexões em mouse, teclado, headset e controles que \"dormem\". Útil em periféricos sensíveis; "
        "o gasto extra de energia é desprezível em desktop.",
        recommended=True,
        entries=[PowE(SUB_USB, USBSELSUSPEND, 0, 1, lambda v: "Suspensão seletiva: " + ("desativada" if v == 0 else "ativada"))]))
    T.append(Tweak(
        "proc_min_100", "energia", "Estado mínimo do processador 100%",
        "Mantém a CPU no clock máximo mesmo ociosa (na tomada).",
        "Pode reduzir a latência ao sair do ocioso, mas aumenta calor, ruído e consumo; com turbo moderno o ganho é pequeno. "
        "Só use se medir diferença.",
        recommended=False, entries=[PowE(SUB_PROCESSOR, PROCTHROTTLEMIN, 100, 5, lambda v: "Estado mínimo: %d%%" % v)]))
    # ---------------------------------------------------------------- gpu
    T.append(Tweak(
        "hags", "gpu", "Agendamento de GPU acelerado por hardware",
        "A própria GPU gerencia sua fila de trabalho (HwSchMode).",
        "Pode reduzir um pouco a latência e o uso de CPU; é exigido pelo DLSS Frame Generation. Teste com e sem: depende do jogo; "
        "em alguns aparecem mais engasgos (stutter).",
        risk="low", reboot=True, recommended=False, available_fn=_hags_available,
        entries=[RegE("HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode", REG_DWORD, 2, 1,
                      absent_is=1, label=lambda v: "HwSchMode=%s" % ("2 (ativado)" if v == 2 else ("1 (desativado)" if v == 1 else "ausente (padrão)" if v is None else v)))]))
    T.append(Tweak(
        "game_mode", "gpu", "Modo de Jogo",
        "Ativa o Modo de Jogo do Windows.",
        "Prioriza o jogo em primeiro plano e segura atualizações/notificações durante a partida. Desde o Windows 10 1903 "
        "é estável; ganho pequeno, mas positivo em CPUs mais carregadas. Ligado é o padrão do Windows.",
        admin=False, recommended=True, has_off=False,
        no_off_msg="O Modo de Jogo ligado é o padrão do Windows; não desligamos.",
        entries=[RegE("HKCU", r"Software\Microsoft\GameBar", "AutoGameModeEnabled", REG_DWORD, 1, 0, absent_is=1,
                      label=lambda v: "Modo de Jogo: " + ("desativado" if v == 0 else "ativado" + (" (padrão)" if v is None else ""))),
                 RegE("HKCU", r"Software\Microsoft\GameBar", "AllowAutoGameMode", REG_DWORD, 1, DEL, state=False)]))
    T.append(Tweak(
        "game_dvr", "gpu", "Gravação em segundo plano (Game DVR) desligada",
        "Desliga a captura de jogos da Xbox Game Bar.",
        "A gravação contínua usa o encoder da GPU e um pouco de memória; desligar pode recuperar alguns FPS e reduzir engasgos (stutter). "
        "Use o ShadowPlay/OBS se quiser gravar.",
        admin=False, recommended=True,
        entries=[RegE("HKCU", r"System\GameConfigStore", "GameDVR_Enabled", REG_DWORD, 0, 1),
                 RegE("HKCU", r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", REG_DWORD, 0, DEL)]))
    T.append(Tweak(
        "windowed_opt", "gpu", "Otimizações para jogos em janela",
        "Usa o modelo flip (como em tela cheia) em jogos DirectX 10/11 em janela/sem borda.",
        "Reduz a latência e permite VRR/G-Sync em janela sem borda. Ganho real em jogos DX10/11 em janela; nenhum efeito em tela cheia exclusiva.",
        admin=False, recommended=True, available_fn=_win11_22h2_only,
        entries=[RegKvE("HKCU", r"Software\Microsoft\DirectX\UserGpuPreferences", "DirectXUserGlobalSettings",
                        "SwapEffectUpgradeEnable", "1")]))
    # ---------------------------------------------------------------- latência
    T.append(Tweak(
        "mmcss_profile", "latencia", "MMCSS: responsividade e rede",
        "SystemResponsiveness=10 e NetworkThrottlingIndex sem limite.",
        "Reserva menos CPU para tarefas de fundo durante áudio/jogos e tira o limitador de pacotes de rede do MMCSS. "
        "Ganho pequeno; ajuda mais em quem joga com áudio/stream aberto.",
        risk="medium", recommended=True,
        entries=[RegE("HKLM", HKLM_MM, "SystemResponsiveness", REG_DWORD, 10, 20),
                 RegE("HKLM", HKLM_MM, "NetworkThrottlingIndex", REG_DWORD, 0xFFFFFFFF, 10)]))
    T.append(Tweak(
        "mmcss_games", "latencia", "MMCSS: perfil \"Games\"",
        "Prioridade 6, categoria Alta e prioridade de E/S alta para tarefas registradas como jogo.",
        "Só afeta jogos que se registram no MMCSS (muitos não fazem isso). Ganho pequeno e situacional, sem efeito colateral.",
        risk="low", recommended=True,
        entries=[RegE("HKLM", HKLM_MM + r"\Tasks\Games", "GPU Priority", REG_DWORD, 8, 8),
                 RegE("HKLM", HKLM_MM + r"\Tasks\Games", "Priority", REG_DWORD, 6, 2),
                 RegE("HKLM", HKLM_MM + r"\Tasks\Games", "Scheduling Category", REG_SZ, "High", "Medium"),
                 RegE("HKLM", HKLM_MM + r"\Tasks\Games", "SFIO Priority", REG_SZ, "High", "Normal")]))
    T.append(Tweak(
        "win32prio", "latencia", "Separação de prioridade (Win32PrioritySeparation 0x26)",
        "Quantum curto e variável com mais prioridade para o programa em primeiro plano.",
        "Ganho discutível: testes independentes mostram diferença dentro da margem de erro na maioria dos jogos. "
        "O padrão do Windows (2) já favorece o primeiro plano.",
        risk="medium", recommended=False,
        entries=[RegE("HKLM", r"SYSTEM\CurrentControlSet\Control\PriorityControl", "Win32PrioritySeparation", REG_DWORD, 0x26, 2)]))
    T.append(Tweak(
        "timer_res", "latencia", "Resolução do timer 0,5 ms (Timer Resolution)",
        "Pede ao Windows o timer de 0,5 ms enquanto o SysPulse estiver aberto (nada é gravado no sistema).",
        "No Windows 10 (2004 ou superior) e no 11, o pedido de 0,5 ms vale só para o próprio SysPulse; os jogos continuam "
        "com a resolução que eles mesmos pedem (a maioria pede 1 ms). No Windows 11, ative também “Resolução de timer "
        "global” para que valha para todos. Aumenta um pouco o consumo de energia.",
        risk="low", admin=False, recommended=False, backup=False, check_fn=_timer_check, apply_fn=_timer_apply,
        targets_fn=lambda eng: []))
    T.append(Tweak(
        "timer_global", "latencia", "Resolução de timer global",
        "GlobalTimerResolutionRequests=1 no kernel (Windows 11).",
        "Faz a resolução pedida por um programa (como o SysPulse) valer para todos, como no Windows antigo.",
        risk="low", reboot=True, recommended=False, available_fn=_win11_only,
        entries=[RegE("HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel", "GlobalTimerResolutionRequests",
                      REG_DWORD, 1, DEL)]))
    # ---------------------------------------------------------------- rede
    T.append(Tweak(
        "nagle", "rede", "Algoritmo de Nagle desligado",
        "TcpAckFrequency=1 e TCPNoDelay=1 nas interfaces de rede com IP.",
        "Só ajuda jogos/apps que usam TCP sem TCP_NODELAY (alguns MMOs antigos); a maioria dos jogos usa UDP e não muda nada. "
        "Aumenta um pouco o número de pacotes.",
        risk="medium", recommended=False, entries_fn=_nagle_entries, current_fn=_nagle_current))
    T.append(Tweak(
        "tcp_rss", "rede", "RSS e autoajuste TCP",
        "Receive Side Scaling ativado e autoajuste da janela TCP em \"normal\".",
        "Distribui o processamento de rede entre núcleos e permite downloads na velocidade total. É o padrão do Windows: "
        "se estiver ligado, não há nada a fazer.",
        recommended=True, entries=[TcpE()],
        no_off_msg="RSS e autoajuste ligados são o padrão recomendado do Windows; não desligamos."))
    # ---------------------------------------------------------------- privacidade
    T.append(Tweak(
        "telemetry", "privacidade", "Telemetria mínima",
        "Política AllowTelemetry=1 (mínimo no Pro) e serviço DiagTrack desativado.",
        "Reduz envio de dados de diagnóstico e uso de disco/rede em segundo plano. O ganho de desempenho é pequeno; "
        "o benefício é principalmente de privacidade. (Nível 0 só vale no Enterprise.)",
        risk="medium", recommended=True,
        entries=[RegE("HKLM", r"SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry", REG_DWORD, 1, DEL,
                      accept=lambda v: int(v) in (0, 1)),
                 SvcE("DiagTrack", 4, 2, stop_on=True)]))
    T.append(Tweak(
        "telemetry_tasks", "privacidade", "Tarefas agendadas de telemetria",
        "Desativa as tarefas de coleta (Compatibility Appraiser, CEIP, DiskDiagnostic, Feedback).",
        "Pode evitar picos de CPU/disco quando elas rodam (o Compatibility Appraiser é famoso por isso). Sem efeito "
        "colateral para uso doméstico.",
        recommended=True, entries=[TaskE(p, off_enabled=p not in TELEMETRY_TASKS_OFF_BY_DEFAULT) for p in TELEMETRY_TASKS],
        current_fn=_tasks_current,
        available_fn=_tasks_available))
    T.append(Tweak(
        "ad_id", "privacidade", "ID de publicidade desligado",
        "Impede apps de usar seu ID de anúncios.",
        "Benefício só de privacidade (anúncios menos personalizados); nenhum efeito em desempenho.",
        admin=False, recommended=True,
        entries=[RegE("HKCU", r"Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled", REG_DWORD, 0, 1)]))
    T.append(Tweak(
        "suggestions", "privacidade", "Sugestões, dicas e apps automáticos",
        "Desliga sugestões no Iniciar, dicas e a instalação silenciosa de apps promovidos.",
        "Impede que o Windows instale jogos/apps de propaganda sozinho e reduz atividade em segundo plano.",
        admin=False, recommended=True,
        entries=[RegE("HKCU", CDM, n, REG_DWORD, 0, 1) for n in (
            "SilentInstalledAppsEnabled", "SystemPaneSuggestionsEnabled", "SubscribedContent-338388Enabled",
            "SubscribedContent-338389Enabled", "SubscribedContent-353694Enabled", "SoftLandingEnabled")]))
    T.append(Tweak(
        "bing_search", "privacidade", "Pesquisa na web (Bing) no Iniciar",
        "A busca do menu Iniciar procura só no PC.",
        "A busca fica mais rápida e não envia o que você digita para a Microsoft. Em algumas versões novas o Windows ignora "
        "esta chave.",
        admin=False, recommended=True,
        entries=[RegE("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Search", "BingSearchEnabled", REG_DWORD, 0, DEL),
                 RegE("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Search", "CortanaConsent", REG_DWORD, 0, DEL)]))
    # ---------------------------------------------------------------- apps
    T.append(Tweak(
        "bg_apps", "apps", "Apps da Store em segundo plano desligados",
        "Impede apps da Microsoft Store de rodar em segundo plano (Windows 10).",
        "Economiza um pouco de RAM/CPU, mas alguns apps (Email, Calendário, Mensagens, notificações) deixam de atualizar sozinhos.",
        admin=False, recommended=False, available_fn=_win10_only,
        entries=[RegE("HKCU", r"Software\Microsoft\Windows\CurrentVersion\BackgroundAccessApplications",
                      "GlobalUserDisabled", REG_DWORD, 1, 0)]))
    # ---------------------------------------------------------------- armazenamento
    T.append(Tweak(
        "trim", "armazenamento", "TRIM ativo",
        "Garante que o Windows envie TRIM ao SSD (DisableDeleteNotify=0).",
        "Mantém a velocidade de escrita do SSD ao longo do tempo. É o padrão: se já estiver ativo, nada muda.",
        recommended=True,
        entries=[FsE("DisableDeleteNotification", "disabledeletenotify", 0, None, accept=lambda v: int(v) == 0,
                     label=lambda v: "TRIM " + ("ativo" if v == 0 else "desativado" if v is not None else "padrão (ativo)"),
                     absent_is=0)],
        no_off_msg="TRIM ativo é o padrão recomendado; não desativamos."))
    T.append(Tweak(
        "last_access", "armazenamento", "Registro de \"último acesso\" do NTFS desligado",
        "Não grava a data de último acesso a cada leitura de arquivo.",
        "Elimina escritas extras em pastas com muitos arquivos (jogos, projetos). Ganho pequeno em SSD; nada depende disso em uso doméstico.",
        reboot=True, recommended=True,
        entries=[FsE("NtfsDisableLastAccessUpdate", "disablelastaccess", 1, 2,
                     accept=lambda v: int(v) & 3 in (1, 3), label=_lastaccess_label)]))
    T.append(Tweak(
        "no_8dot3", "armazenamento", "Nomes curtos 8.3 desligados",
        "Novos arquivos deixam de ganhar o nome curto estilo DOS (ARQUIV~1.TXT).",
        "Acelera um pouco a criação de arquivos em pastas enormes. Não remove nomes já existentes; programas muito antigos podem depender disso.",
        reboot=True, recommended=False,
        entries=[FsE("NtfsDisable8dot3NameCreation", "disable8dot3", 1, 2, accept=lambda v: int(v) == 1,
                     label=lambda v: "8dot3=%s" % v)]))
    # ---------------------------------------------------------------- memória
    T.append(Tweak(
        "mem_compression", "memoria", "Compressão de memória desligada",
        "Desativa a compressão de páginas na RAM (MMAgent).",
        "Com bastante RAM (16–32 GB) a compressão quase não atua; desligar só faz sentido se você medir ganho. "
        "Com pouca RAM, desligar piora (mais uso do arquivo de paginação).",
        risk="medium", reboot=True, recommended=False, entries=[MmE()]))
    T.append(Tweak(
        "sysmain", "memoria", "SysMain (Superfetch) em manual",
        "O serviço que pré-carrega programas na RAM deixa de iniciar sozinho.",
        "Em SSD o ganho é pequeno; pode reduzir uso de disco logo após ligar o PC. Em HDD, deixe ligado.",
        risk="medium", reboot=True, recommended=False, entries=[SvcE("SysMain", 3, 2)]))
    # ---------------------------------------------------------------- visual
    T.append(Tweak(
        "visual_fx", "visual", "Efeitos visuais para desempenho",
        "Desliga animações e transparências, mantendo fontes suaves e miniaturas.",
        "Deixa a interface mais \"seca\" e responsiva; em GPU dedicada moderna o ganho em jogos é praticamente nulo. "
        "Vale após sair e entrar na conta.",
        admin=False, reboot=True, recommended=False,
        entries=[RegE("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Explorer\VisualEffects", "VisualFXSetting", REG_DWORD, 3, 0),
                 RegE("HKCU", DESK, "UserPreferencesMask", REG_BINARY, bytes.fromhex("9012038010000000"),
                      bytes.fromhex("9E1E078012000000")),
                 RegE("HKCU", DESK, "FontSmoothing", REG_SZ, "2", "2"),
                 RegE("HKCU", DESK, "DragFullWindows", REG_SZ, "0", "1"),
                 RegE("HKCU", DESK + r"\WindowMetrics", "MinAnimate", REG_SZ, "0", "1"),
                 RegE("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "TaskbarAnimations", REG_DWORD, 0, 1),
                 RegE("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "IconsOnly", REG_DWORD, 0, 0)]))
    T.append(Tweak(
        "startup_delay", "visual", "Atraso dos programas de inicialização desligado",
        "Os programas de inicialização abrem logo após o login, sem a espera de ~10 s.",
        "A área de trabalho fica pronta para uso mais cedo. Em SSD não há desvantagem.",
        admin=False, reboot=True, recommended=True,
        entries=[RegE("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Explorer\Serialize", "StartupDelayInMSec", REG_DWORD, 0, DEL)]))
    T.append(Tweak(
        "menu_delay", "visual", "Atraso dos menus reduzido",
        "MenuShowDelay de 400 ms para 100 ms.",
        "Submenus abrem mais rápido. Só sensação de agilidade; sem efeito em jogos. Vale após sair e entrar na conta.",
        admin=False, reboot=True, recommended=True,
        entries=[RegE("HKCU", DESK, "MenuShowDelay", REG_SZ, "100", "400", label=lambda v: "Atraso: %s ms" % (v if v is not None else "400"))]))
    return T


GROUPS = [
    ("energia", "Energia", "bolt", "Plano de energia e economias que acordam devagar."),
    ("gpu", "GPU e jogos", "gpu", "Recursos do Windows que afetam jogos e a placa de vídeo."),
    ("latencia", "Latência", "timer", "Agendador multimídia (MMCSS), prioridade e timer."),
    ("rede", "Rede", "net", "Ajustes de TCP; a maioria dos jogos usa UDP."),
    ("privacidade", "Privacidade", "shield", "Telemetria, anúncios e sugestões do Windows."),
    ("apps", "Apps", "apps", "Apps em segundo plano e apps pré-instalados dispensáveis."),
    ("armazenamento", "Armazenamento", "disk", "Comportamento do NTFS e do SSD."),
    ("memoria", "Memória", "memory", "Compressão de memória e pré-carregamento."),
    ("visual", "Visual", "eye", "Animações e atrasos da interface."),
]


# ============================================================================
# Motor
# ============================================================================
class AdvancedTweaks:
    def __init__(self, system=None, backup_path=None, settings_path=None):
        self.sys = system or RealSystem()
        self.backup_path = backup_path or os.path.join(_appdata_dir(), "adv_backup.json")
        self.settings_path = settings_path or os.path.join(_appdata_dir(), "settings.json")
        self.tweaks = build_tweaks()
        self._by_id = {t.id: t for t in self.tweaks}
        self._lock = threading.RLock()        # alterações e arquivo de backup
        self._ipc_depth = 0                   # trava entre processos já obtida por esta instância
        self._backup_error = None             # texto pt-BR se o backup (e o .bak) estiverem ilegíveis
        self._appx_lock = threading.Lock()    # remoções de app (PowerShell lento) fora de self._lock
        self._cache_lock = threading.Lock()
        self._cache = {}
        self._gen = 0                         # sobe a cada invalidate(); valores de geração antiga são descartados
        self._probe_lock = threading.Lock()
        self._probe_thread = None
        self._probe_val = None
        self._probe_ts = 0.0
        self._probe_gen = 0
        self.power_dirty = False
        self.probe_dirty = False
        self.timer_held = False
        self._timer_req = None
        self._diag = None
        self._diag_ts = 0.0

    # ------------------------------------------------------------------ caches
    _KEEP_ON_INVALIDATE = ("appx", "build", "wddm", "hybrid")

    def _cached(self, key, ttl, fn):
        now = time.monotonic()
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit and now - hit[1] < ttl:
                return hit[0]
            gen = self._gen
        val = fn()
        with self._cache_lock:
            # lido antes de um invalidate() concorrente (ex.: apply terminou no meio): não guarda,
            # senão a checagem pós-alteração veria o valor velho e diria "não aceitou"
            if gen == self._gen:
                self._cache[key] = (val, time.monotonic())
        return val

    def _drop(self, *keys):
        with self._cache_lock:
            self._gen += 1
            for k in keys:
                self._cache.pop(k, None)

    def invalidate(self, probe=False):
        with self._cache_lock:
            self._gen += 1
            self._cache = {k: v for k, v in self._cache.items()
                           if k in self._KEEP_ON_INVALIDATE or (isinstance(k, tuple) and k[0] == "powdef")}
        self._diag = None
        if probe:
            with self._probe_lock:
                self._probe_gen += 1
                self._probe_val = None
                self._probe_ts = 0.0

    def build(self):
        return self._cached("build", 3600, self.sys.build)

    def cpu_hybrid(self):
        fn = getattr(self.sys, "cpu_hybrid", None)
        if fn is None:
            return False
        return bool(self._cached("hybrid", 3600, fn))

    def power_default(self, sub, setting):
        """(ac, dc) padrão do Windows no plano ativo, ou None."""
        scheme = self.active_scheme()
        fn = getattr(self.sys, "power_default", None)
        if not scheme or fn is None:
            return None
        key = ("powdef", scheme, sub, setting)
        with self._cache_lock:
            hit = self._cache.get(key)
        if hit:
            return hit[0]
        v = fn(scheme, sub, setting)
        if v is not None:   # o padrão não muda; falha de leitura não fica guardada
            with self._cache_lock:
                self._cache[key] = (v, time.monotonic())
        return v

    def active_scheme(self):
        return self._cached("active", 5, self.sys.power_active)

    def schemes(self):
        return self._cached("schemes", 60, self.sys.power_schemes)

    def scheme_name(self, guid):
        for g, n in self.schemes():
            if g == guid:
                return n
        return ""

    def power_get(self, sub, setting):
        scheme = self.active_scheme()
        if not scheme:
            return None
        return self._cached(("pow", scheme, sub, setting), 15, lambda: self.sys.power_get(scheme, sub, setting))

    def tasks(self):
        return self._cached("tasks", 30, lambda: self.sys.tasks_get(TELEMETRY_TASKS))

    def wddm_major(self):
        def fn():
            best = None
            for sk in self.sys.reg_subkeys("HKLM", DISPLAY_CLASS_KEY):
                if not re.fullmatch(r"\d{4}", sk):
                    continue
                try:
                    v = self.sys.reg_get("HKLM", DISPLAY_CLASS_KEY + "\\" + sk, "DriverVersion")
                except OSError:
                    continue
                m = re.match(r"(\d+)\.", str(v[0])) if v else None
                if m:
                    best = max(best or 0, int(m.group(1)))
            return best
        return self._cached("wddm", 300, fn)

    # PowerShell lento (TCP, compressão, último ponto de restauração) em segundo plano
    def _probe_run(self, gen=None):
        # sem admin o Get-MMAgent falha: a checagem pelo processo roda em paralelo ao PowerShell
        side = {}

        def mc_proc():
            try:
                side["mc"] = self.sys.mem_compression_process()
            except Exception:
                side["mc"] = None
        th = None
        try:
            if not self.sys.is_admin():
                th = threading.Thread(target=mc_proc, daemon=True)
                th.start()
        except Exception:
            th = None
        try:
            d = dict(self.sys.probe() or {})
        except Exception:
            d = {}
        if d.get("mc") is None:
            if th is None:
                mc_proc()
            else:
                th.join(10)
            d["mc"] = side.get("mc")
        with self._probe_lock:
            # leitura começada antes de um invalidate(probe=True): descarta (é o estado antigo)
            if gen is None or gen == self._probe_gen:
                self._probe_val = d
                self._probe_ts = time.monotonic()
            if self._probe_thread is threading.current_thread():
                self._probe_thread = None

    def probe_start(self):
        with self._probe_lock:
            fresh = self._probe_val is not None and time.monotonic() - self._probe_ts < 60
            if fresh or self._probe_thread is not None:
                return self._probe_thread
            th = threading.Thread(target=self._probe_run, args=(self._probe_gen,), name="adv-probe", daemon=True)
            self._probe_thread = th
        th.start()
        return th

    def probe(self, wait=None):
        deadline = time.monotonic() + (wait if wait is not None else 30)
        for _ in range(3):   # se a leitura em curso foi descartada (geração velha), lê de novo
            th = self.probe_start()
            if th is None:
                break
            th.join(max(0.0, deadline - time.monotonic()))
            if th.is_alive():
                break
            with self._probe_lock:
                if self._probe_val is not None:
                    break
        with self._probe_lock:
            return dict(self._probe_val or {})

    def warm(self, delay=6.0):
        """Aquece em segundo plano as leituras lentas (chamar opcionalmente no início do app)."""
        def run():
            time.sleep(max(0.0, delay))
            self.probe_start()
        threading.Thread(target=run, name="adv-warm", daemon=True).start()

    # ------------------------------------------------------------------ backup
    def backups_on(self):
        """Backups automáticos ligados? (padrão: não; ver settings_store.backups_enabled)."""
        try:
            return settings_store.backups_enabled(self.settings_path)
        except Exception:  # noqa: BLE001
            return False

    def _keep_corrupt_copy(self):
        """Guarda uma cópia do arquivo ilegível em .corrompido (sem apagar o original nem
        repetir a cópia a cada leitura)."""
        try:
            with open(self.backup_path, "rb") as f:
                raw = f.read()
        except OSError:
            return
        dst = self.backup_path + ".corrompido"
        try:
            if os.path.exists(dst):
                with open(dst, "rb") as f:
                    if f.read() == raw:
                        return
                dst += "." + datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                if os.path.exists(dst):
                    return
            shutil.copyfile(self.backup_path, dst)
        except OSError:
            pass

    def _load_backup(self):
        """Backup atual. Arquivo ausente → {}. Ilegível/corrompido → tenta o .bak; se os dois
        falharem, guarda a cópia .corrompido, devolve {} e marca self._backup_error (as rotinas
        que gravam recusam enquanto isso). Backups desligados → {} sem ler arquivo nenhum."""
        if not self.backups_on():
            self._backup_error = None
            return {}
        try:
            d = _read_json_dict(self.backup_path)
            self._backup_error = None
            return {} if d is None else d
        except Exception:  # noqa: BLE001
            pass
        self._keep_corrupt_copy()
        try:
            d = _read_json_dict(self.backup_path + ".bak")
        except Exception:  # noqa: BLE001
            d = None
        if d is not None:
            self._backup_error = None
            return d
        self._backup_error = (
            "O arquivo de backup dos ajustes (%s) está danificado e não foi possível recuperá-lo. Para não perder "
            "os valores originais, nenhum ajuste será alterado até que ele seja corrigido ou removido." % self.backup_path)
        return {}

    def _load_backup_strict(self):
        """Para quem vai gravar: levanta AdvError em vez de partir de um backup vazio."""
        d = self._load_backup()
        if self._backup_error:
            raise AdvError(BACKUP_DAMAGED_MSG)
        return d

    @contextlib.contextmanager
    def _backup_txn(self):
        """self._lock + trava entre processos (espera limitada) para um ciclo lê → altera → grava.
        Backups desligados: só self._lock (não cria o arquivo .lock)."""
        with self._lock:
            if not self.backups_on():
                yield
                return
            if self._ipc_depth:
                self._ipc_depth += 1
                try:
                    yield
                finally:
                    self._ipc_depth -= 1
                return
            os.makedirs(os.path.dirname(self.backup_path) or ".", exist_ok=True)
            lk = _FileLock(self.backup_path + ".lock", _BACKUP_LOCK_TIMEOUT)
            if not lk.acquire():
                raise AdvError(BACKUP_BUSY_MSG)
            self._ipc_depth = 1
            try:
                yield
            finally:
                self._ipc_depth = 0
                lk.release()

    def _save_backup(self, data):
        if not self.backups_on():
            return
        _atomic_write_json(self.backup_path, data, keep_bak=True)

    @staticmethod
    def _tkey(t):
        return json.dumps({k: (str(v).lower() if isinstance(v, str) else v) for k, v in t.items()
                           if k in ("kind", "hive", "path", "name", "scheme", "sub", "setting")}, sort_keys=True)

    def _snapshot(self, t):
        k = t["kind"]
        s = dict(t)
        if k == "reg":
            try:
                v = self.sys.reg_get(t["hive"], t["path"], t["name"])
            except PermissionError:
                raise AdvError("Sem permissão para ler %s; nada foi alterado." % t["name"])
            if v is None:
                s["absent"] = True
            else:
                data, rtype = v
                s["absent"] = False
                s["type"] = int(rtype)
                if isinstance(data, (bytes, bytearray)):
                    # qualquer tipo que o winreg devolve como bytes (REG_BINARY, REG_NONE, big-endian...)
                    s["data"], s["enc"] = bytes(data).hex(), "hex"
                elif isinstance(data, (list, tuple)):
                    s["data"] = [str(x) for x in data]          # REG_MULTI_SZ
                else:
                    s["data"] = data                            # str / int (DWORD, QWORD) / None
        elif k == "power":
            if not t.get("scheme"):
                raise AdvError("Plano de energia ativo desconhecido; nada foi alterado.")
            v = self.sys.power_get(t["scheme"], t["sub"], t["setting"])
            if v is None:
                raise AdvError("Não foi possível ler a configuração de energia; nada foi alterado.")
            s["ac"], s["dc"] = v
        elif k == "scheme":
            a = self.sys.power_active()
            if not a:
                raise AdvError("Não foi possível ler o plano ativo; nada foi alterado.")
            s["active"], s["created"] = a, None
        elif k == "service":
            v = self.sys.service_get(t["name"])
            if v is None:
                s["absent"] = True
            else:
                s["absent"] = False
                s["start"], s["delayed"] = v
        elif k == "task":
            v = self.sys.tasks_get([t["path"]]).get(t["path"], "unknown")
            if v == "unknown":
                raise AdvError("Não foi possível ler a tarefa agendada; nada foi alterado.")
            s["absent"] = v is None
            s["enabled"] = bool(v)
        elif k == "tcp":
            p = self.probe()
            if not p.get("rss") or not p.get("autotuning"):
                raise AdvError("Não foi possível ler as configurações TCP; nada foi alterado.")
            s["rss"], s["autotuning"] = str(p["rss"]).lower() == "enabled", str(p["autotuning"]).lower()
        elif k == "mmagent":
            mc = self.probe().get("mc")
            if mc is None:
                raise AdvError("Não foi possível ler a compressão de memória (execute como administrador).")
            s["mc"] = bool(mc)
        else:
            raise AdvError("Tipo de valor desconhecido.")
        return s

    def _restore(self, s):
        k = s.get("kind")
        if k == "reg":
            if s.get("absent"):
                self.sys.reg_delete(s["hive"], s["path"], s["name"])
            else:
                data, rtype = s.get("data"), int(s["type"])
                if s.get("enc") == "hex" or (rtype == REG_BINARY and isinstance(data, str)):
                    data = bytes.fromhex(data or "")          # "hex" vale para qualquer tipo (REG_NONE etc.)
                elif rtype == REG_MULTI_SZ:
                    data = [str(x) for x in data] if isinstance(data, list) else ([] if data is None else [str(data)])
                elif rtype in (REG_DWORD, REG_QWORD) and isinstance(data, str) and re.fullmatch(r"\d+", data.strip()):
                    data = int(data.strip())
                self.sys.reg_set(s["hive"], s["path"], s["name"], data, rtype)
        elif k == "power":
            if s["scheme"] not in [g for g, _ in self.sys.power_schemes()]:
                return  # o plano não existe mais: nada a restaurar
            self.sys.power_set(s["scheme"], s["sub"], s["setting"], ac=s["ac"], dc=s["dc"])
            if self.sys.power_active() == s["scheme"]:
                self.sys.power_set_active(s["scheme"])
        elif k == "scheme":
            if s.get("active"):
                self.sys.power_set_active(s["active"])
            c = s.get("created")
            if c and c != s.get("active") and c in [g for g, _ in self.sys.power_schemes()]:
                self.sys.power_delete(c)
        elif k == "service":
            if s.get("absent") or self.sys.service_get(s["name"]) is None:
                return
            self.sys.service_set_start(s["name"], s["start"], s.get("delayed", 0))
            if int(s["start"]) == 2:
                self.sys.service_control(s["name"], "start")
        elif k == "task":
            if not s.get("absent"):
                self.sys.task_set_enabled(s["path"], bool(s["enabled"]))
        elif k == "tcp":
            self.sys.tcp_set(bool(s["rss"]), s["autotuning"])
        elif k == "mmagent":
            self.sys.mmagent_set(bool(s["mc"]))
        else:
            raise AdvError("Backup com tipo desconhecido.")

    def _ensure_backup(self, bid, targets):
        """Guarda os originais dos alvos ainda não salvos. Grava ANTES de qualquer alteração.
        As leituras (que podem esperar o PowerShell) ficam fora da trava entre processos; a mescla
        relê o arquivo sob a trava, então nada gravado por outra instância se perde.
        Backups desligados: não faz nada."""
        if not self.backups_on():
            return
        with self._lock:
            data = self._load_backup_strict()
            have = {self._tkey(v) for v in (data.get(bid) or {}).get("values", [])}
            snaps, seen = [], set(have)
            for t in targets:
                k = self._tkey(t)
                if k not in seen:
                    seen.add(k)
                    snaps.append(self._snapshot(t))
            if bid in data and not snaps:
                return
            if bid not in data and not targets:
                return
            with self._backup_txn():
                data = self._load_backup_strict()
                entry = data.get(bid)
                if entry is None:
                    entry = {"saved": _now_iso(), "values": []}
                have = {self._tkey(v) for v in entry.get("values", [])}
                new = [s for s in snaps if self._tkey(s) not in have]   # o original mais antigo vence
                if not new and bid in data:
                    return
                entry.setdefault("values", []).extend(new)
                data[bid] = entry
                self._save_backup(data)

    def note_created_scheme(self, bid, guid):
        if not self.backups_on():
            return
        with self._backup_txn():
            data = self._load_backup_strict()
            for v in data.get(bid, {}).get("values", []):
                if v.get("kind") == "scheme":
                    v["created"] = guid
            if bid in data:
                self._save_backup(data)

    # ------------------------------------------------------------------ itens
    def _item(self, t, admin, backup):
        try:
            avail, note = t.available(self)
        except Exception:
            avail, note = False, "Não foi possível verificar a compatibilidade."
        state, cur = "unknown", "—"
        if avail:
            try:
                state, cur = t.check(self)
            except Exception:
                state, cur = "unknown", "Não foi possível ler"
        if t.note and not note:
            note = t.note
        if avail and state == "unknown" and t.admin and not admin and not note:
            note = "Execute como administrador para ler/alterar."
        it = {"id": t.id, "name": t.name, "desc": t.desc, "why": t.why, "risk": t.risk, "reboot": bool(t.reboot),
              "admin": bool(t.admin), "available": bool(avail), "state": state, "current": cur,
              "recommended": bool(t.recommended and avail), "backup": t.id in backup, "note": note}
        if t.id == "timer_res":
            it["autostart"] = self.timer_autostart_on()
        return it

    def _restore_info(self, probe_wait):
        enabled = None
        try:
            pol = self.sys.reg_get("HKLM", r"SOFTWARE\Policies\Microsoft\Windows NT\SystemRestore", "DisableSR")
            v = self.sys.reg_get("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\SystemRestore", "RPSessionInterval")
            if pol and int(pol[0]) == 1:
                enabled = False
            elif v is not None:
                enabled = int(v[0]) != 0
        except Exception:
            enabled = None
        last = None
        with self._probe_lock:
            p = dict(self._probe_val or {})
        raw = p.get("rp_last")
        if raw:
            try:
                last = datetime.datetime.fromisoformat(raw).strftime("%d/%m/%Y %H:%M")
            except Exception:
                last = str(raw)
        return {"enabled": enabled, "last": last}

    # ================================================================== API pública
    def catalog(self, budget_s=1.3):
        t0 = time.monotonic()
        try:
            th = self.probe_start()  # PowerShell lento em paralelo
            admin = bool(self.sys.is_admin())
            with self._lock:   # não lê o backup no meio de um apply/revert desta instância
                backup = self._load_backup()
                backup_error = self._backup_error
            groups = {g[0]: {"id": g[0], "name": g[1], "icon": g[2], "desc": g[3], "items": []} for g in GROUPS}
            probe_kinds = ("tcp_rss", "mem_compression")
            later = []
            for t in self.tweaks:
                if t.id in probe_kinds:
                    later.append(t)
                    continue
                groups[t.group]["items"].append(self._item(t, admin, backup))
            if th is not None:
                th.join(max(0.05, budget_s - (time.monotonic() - t0)))
            with self._probe_lock:
                have_probe = self._probe_val is not None
            ready = (th is None or not th.is_alive()) and have_probe
            for t in later:
                if ready:
                    it = self._item(t, admin, backup)
                else:
                    it = {"id": t.id, "name": t.name, "desc": t.desc, "why": t.why, "risk": t.risk,
                          "reboot": bool(t.reboot), "admin": bool(t.admin), "available": True, "state": "unknown",
                          "current": "Lendo…", "recommended": bool(t.recommended), "backup": t.id in backup,
                          "note": "Ainda lendo; atualize em alguns segundos."}
                items = groups[t.group]["items"]
                pos = [x.id for x in self.tweaks if x.group == t.group].index(t.id)
                items.insert(min(pos, len(items)), it)
            out = {"admin": admin, "restore": self._restore_info(0),
                   "groups": [groups[g[0]] for g in GROUPS], "backups": self.backups_on(),
                   "no_off": self._no_off_ids()}
            if backup_error:
                out["backup_error"] = backup_error
            return out
        except Exception as e:  # noqa: BLE001
            return {"admin": False, "restore": {"enabled": None, "last": None}, "groups": [],
                    "backups": self.backups_on(),
                    "error": "Não foi possível carregar a lista de ajustes: %s" % e}

    def _no_off_ids(self):
        """Ajustes sem modo "desligar" (o estado ligado já é o padrão do Windows: TRIM, RSS/TCP...)."""
        out = []
        for t in self.tweaks:
            try:
                if not t.has_off(self):
                    out.append(t.id)
            except Exception:  # noqa: BLE001
                pass
        return out

    def _fail(self, msg, **extra):
        d = {"ok": False, "msg": msg}
        d.update(extra)
        return d

    def apply(self, id, on):
        t = self._by_id.get(str(id))
        if not t:
            return self._fail("Ajuste desconhecido.", reboot=False, state="unknown", current="")
        on = bool(on)
        with self._lock:
            try:
                avail, note = t.available(self)
                if not avail:
                    return self._fail(note or "Indisponível neste PC.", reboot=False, state="unknown", current="")
                if t.admin and not self.sys.is_admin():
                    return self._fail("Requer administrador. Clique no selo “Usuário padrão” no topo para reabrir "
                                      "como administrador e tente de novo.",
                                      reboot=False, state="unknown", current="")
                backup = {}
                if t.backup:
                    backup = self._load_backup()
                    if self._backup_error:
                        st, cur = self._check(t)
                        return self._fail(BACKUP_DAMAGED_MSG, reboot=False, state=st, current=cur)
                if not on and t.backup and t.id in backup:
                    # desfazer = voltar exatamente ao original; se o original já era "ligado", aplica o padrão
                    r = self._revert_locked(t.id)
                    if not r["ok"]:
                        return self._fail(r["msg"], reboot=t.reboot, state=r.get("state", "unknown"),
                                          current=r.get("current", ""))
                    st, cur = self._check(t)
                    if st not in ("on", "partial") or not t.has_off(self) or t.off_is_on(self):
                        return {"ok": True, "msg": "%s: valores originais restaurados.%s" % (
                            t.name, " Reinicie o PC para aplicar." if t.reboot else ""),
                            "reboot": bool(t.reboot), "state": st, "current": cur}
                if not on and not t.has_off(self):
                    st, cur = self._check(t)
                    dflt = "Este ajuste não tem modo desligado." if self.backups_on() else NO_DEFAULT_MSG
                    return self._fail(t.no_off_msg or dflt, reboot=False, state=st, current=cur)
                if not on:
                    t.check_off_values(self)   # falta um padrão do Windows: recusa antes de mexer
                    if t.off_is_on(self):
                        st, cur = self._check(t)
                        return self._fail("No plano de energia ativo, o padrão do Windows já é este valor; "
                                          "não há o que desligar.", reboot=False, state=st, current=cur)
                if t.backup:
                    self._ensure_backup(t.id, t.targets(self))
                self.power_dirty = False
                self.probe_dirty = False
                try:
                    t.apply(self, on)
                finally:
                    if self.power_dirty:
                        a = self.sys.power_active()
                        if a:
                            try:
                                self.sys.power_set_active(a)
                            except AdvError:
                                pass
                    self.invalidate(probe=self.probe_dirty)
                st, cur = self._check(t)
                want = "on" if on else "off"
                if not on and st in ("on", "partial") and t.off_reached(self):
                    # o padrão do plano ativo coincide em parte com o valor otimizado: é o resultado esperado
                    return {"ok": True, "msg": "%s: padrão do Windows restaurado no plano de energia ativo." % t.name,
                            "reboot": bool(t.reboot), "state": st, "current": cur}
                if st != want and st != "unknown" and not t.reboot:
                    if st == "partial":
                        msg = "O Windows aplicou a alteração só em parte."
                    else:
                        msg = "O Windows não aceitou a alteração (estado atual: %s)." % STATE_TXT.get(st, st)
                    return self._fail(msg, reboot=bool(t.reboot), state=st, current=cur)
                msg = "%s: %s." % (t.name, "ativado" if on else "desativado")
                if t.reboot:
                    msg += " Reinicie o PC para aplicar."
                return {"ok": True, "msg": msg, "reboot": bool(t.reboot), "state": st, "current": cur}
            except AdvError as e:
                self.invalidate()
                return self._fail(str(e), reboot=False, state="unknown", current="")
            except PermissionError:
                self.invalidate()
                return self._fail("Acesso negado. Execute o SysPulse como administrador.", reboot=False,
                                  state="unknown", current="")
            except Exception as e:  # noqa: BLE001
                self.invalidate()
                return self._fail("Falha ao aplicar: %s" % e, reboot=False, state="unknown", current="")

    def _check(self, t):
        try:
            if t.id in ("tcp_rss", "mem_compression"):
                self.probe(wait=30)
            return t.check(self)
        except Exception:
            return "unknown", ""

    def _needs_admin(self, values):
        return any(v.get("kind") != "reg" or v.get("hive") != "HKCU" for v in values)

    def _revert_locked(self, bid):
        t = self._by_id.get(bid)
        data = self._load_backup()
        if self._backup_error:
            st, cur = self._check(t) if t else ("unknown", "")
            return {"ok": False, "msg": BACKUP_DAMAGED_MSG, "state": st, "current": cur}
        entry = data.get(bid)
        if not entry:
            st, cur = self._check(t) if t else ("unknown", "")
            return {"ok": False, "msg": "Não há backup deste ajuste.", "state": st, "current": cur}
        vals = entry.get("values", [])
        if self._needs_admin(vals) and not self.sys.is_admin():
            return {"ok": False, "msg": "Requer administrador para restaurar.", "state": "unknown", "current": ""}
        errors = []
        self.power_dirty = False
        for s in vals:
            try:
                self._restore(s)
            except PermissionError:
                errors.append("acesso negado")
            except AdvError as e:
                errors.append(str(e))
            except Exception as e:  # noqa: BLE001
                errors.append(str(e))
        self.invalidate(probe=any(v.get("kind") in ("tcp", "mmagent") for v in vals))
        if errors:
            st, cur = self._check(t) if t else ("unknown", "")
            return {"ok": False, "msg": "Restauração incompleta: %s" % "; ".join(dict.fromkeys(errors)),
                    "state": st, "current": cur}
        with self._backup_txn():
            data = self._load_backup_strict()
            cur_entry = data.get(bid)
            if cur_entry is not None:
                # tira só o que foi restaurado (outra instância pode ter acrescentado valores nesse meio tempo)
                done = {self._tkey(v) for v in vals}
                rest = [v for v in cur_entry.get("values", []) if self._tkey(v) not in done]
                if rest:
                    cur_entry["values"] = rest
                else:
                    data.pop(bid, None)
                self._save_backup(data)
        st, cur = self._check(t) if t else ("unknown", "")
        name = t.name if t else bid
        return {"ok": True, "msg": "%s: valores originais restaurados." % name, "state": st, "current": cur}

    def _revert_default(self, bid):
        """Sem backup: "Reverter" = desligar o ajuste, gravando os valores padrão do Windows."""
        t = self._by_id.get(bid)
        if not t:
            return {"ok": False, "msg": "Ajuste desconhecido.", "state": "unknown", "current": ""}
        try:
            has_off = t.has_off(self)
        except Exception:  # noqa: BLE001
            has_off = False
        if not has_off:
            st, cur = self._check(t)
            return {"ok": False, "msg": t.no_off_msg or NO_DEFAULT_MSG, "state": st, "current": cur}
        r = self.apply(t.id, False)
        out = {"ok": bool(r.get("ok")), "msg": r.get("msg", ""), "state": r.get("state", "unknown"),
               "current": r.get("current", ""), "reboot": bool(r.get("reboot"))}
        if out["ok"]:
            out["msg"] = "%s: voltou ao padrão do Windows.%s" % (t.name, " Reinicie o PC para aplicar." if t.reboot else "")
        return out

    def _revert_all_default(self):
        """Sem backup: "Restaurar tudo" desliga (padrão do Windows) cada ajuste hoje aplicado."""
        admin = bool(self.sys.is_admin())
        count, errors, notes = 0, [], []
        # o plano de energia PRIMEIRO: sem backup não há plano anterior a reativar, então o resultado
        # final é o Equilibrado ativo e as configurações de energia dele no padrão do Windows
        for t in sorted(self.tweaks, key=lambda x: 0 if x.id == "plan_ultimate" else 1):
            if not t.backup:   # timer_res: nada é gravado no sistema
                continue
            try:
                if not t.available(self)[0]:
                    continue
            except Exception:  # noqa: BLE001
                continue
            try:
                # has_off False (TRIM, RSS/TCP, Modo de Jogo): o estado "ligado" já é o padrão do Windows
                if not t.has_off(self):
                    continue
            except Exception:  # noqa: BLE001
                continue
            st, _cur = self._check(t)
            if st not in ("on", "partial"):
                continue   # padrão/desconhecido: nada a fazer (ou não dá para saber)
            try:
                if t.off_is_on(self) or (st == "partial" and t.off_reached(self)):
                    continue   # energia: o padrão do plano ativo já é (em parte) o valor otimizado
            except Exception:  # noqa: BLE001
                pass
            if t.id == "plan_ultimate":
                # sem arquivo: só volta ao Equilibrado se o ativo for um plano "Desempenho Máximo"
                act = (self.active_scheme() or "").lower()
                if act != ULTIMATE and (self.scheme_name(act) or "").strip().lower() not in ULTIMATE_NAMES:
                    notes.append("o plano ativo (%s) não foi criado pelo SysPulse e foi mantido." % (
                        self.scheme_name(act) or act or "desconhecido"))
                    continue
            if t.admin and not admin:
                errors.append("%s: requer administrador." % t.name)
                continue
            r = self.apply(t.id, False)
            if r.get("ok"):
                count += 1
            else:
                errors.append("%s: %s" % (t.name, r.get("msg")))
        if not count and not errors:
            msg = "Nada a restaurar: os ajustes já estão no padrão do Windows."
        else:
            msg = "%d %s ao padrão do Windows." % (count, "ajuste voltou" if count == 1 else "ajustes voltaram")
            if errors:
                msg += " %d não %s ser revertido%s." % (len(errors), "pôde" if len(errors) == 1 else "puderam",
                                                        "" if len(errors) == 1 else "s")
        if notes:
            msg += " Observação: " + " ".join(notes)
        return {"ok": not errors, "msg": msg, "count": count, "errors": errors, "notes": notes}

    def revert(self, id):
        with self._lock:
            try:
                if not self.backups_on():
                    return self._revert_default(str(id))
                return self._revert_locked(str(id))
            except AdvError as e:
                return {"ok": False, "msg": str(e), "state": "unknown", "current": ""}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "msg": "Falha ao restaurar: %s" % e, "state": "unknown", "current": ""}

    def revert_all(self):
        with self._lock:
            if not self.backups_on():
                try:
                    return self._revert_all_default()
                except Exception as e:  # noqa: BLE001
                    return {"ok": False, "msg": "Falha ao restaurar: %s" % e, "count": 0, "errors": [str(e)]}
            try:
                ids = list(self._load_backup().keys())
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "msg": "Falha ao ler o backup: %s" % e, "count": 0, "errors": [str(e)]}
            if self._backup_error:
                return {"ok": False, "msg": BACKUP_DAMAGED_MSG, "count": 0, "errors": [BACKUP_DAMAGED_MSG]}
            # o plano de energia por último (outros ajustes podem ter backup no plano criado)
            ids.sort(key=lambda i: 1 if i == "plan_ultimate" else 0)
            count, errors = 0, []
            for i in ids:
                r = self.revert(i)
                if r.get("ok"):
                    count += 1
                else:
                    t = self._by_id.get(i)
                    errors.append("%s: %s" % (t.name if t else i, r.get("msg")))
            if not ids:
                return {"ok": True, "msg": "Nada a restaurar.", "count": 0, "errors": []}
            msg = "%d ajuste(s) restaurado(s)." % count
            if errors:
                msg += " %d com erro." % len(errors)
            return {"ok": not errors, "msg": msg, "count": count, "errors": errors}

    # ------------------------------------------------------------------ restauração do sistema
    def create_restore_point(self):
        # sob self._lock: o ponto não é criado no meio de um apply/revert (nem eles durante a criação)
        with self._lock:
            return self._create_restore_point_locked()

    def _create_restore_point_locked(self):
        try:
            if not self.sys.is_admin():
                return {"ok": False, "msg": "Criar ponto de restauração requer administrador."}
            info = self._restore_info(0)
            if info["enabled"] is False:
                return {"ok": False, "msg": "A Restauração do Sistema está desativada. Ative em Proteção do Sistema "
                                            "(SystemPropertiesProtection.exe) e tente de novo."}
            r = self.sys.restore_point("SysPulse - antes dos ajustes") or {}
            with self._probe_lock:
                self._probe_val = None
            if r.get("timeout"):
                return {"ok": False, "msg": "O Windows demorou demais para criar o ponto de restauração."}
            if not r.get("ok"):
                hr = r.get("hr")
                code = (" (código 0x%08X)" % (int(hr) & 0xFFFFFFFF)) if hr not in (None, "") else ""
                return {"ok": False, "msg": "Falha ao criar o ponto de restauração%s. Verifique se a Restauração do "
                                            "Sistema está ativa na unidade C:." % code}
            before, after = int(r.get("before", -1)), int(r.get("after", -1))
            if after >= 0 and before >= 0 and after <= before:
                return {"ok": False, "msg": "O Windows não criou um novo ponto: ele só permite um a cada 24 horas e já "
                                            "existe um recente. Esse ponto continua valendo."}
            return {"ok": True, "msg": "Ponto de restauração criado: \"SysPulse - antes dos ajustes\"."}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": "Falha ao criar o ponto de restauração: %s" % e}

    # ------------------------------------------------------------------ diagnóstico
    def _pagefile_text(self):
        try:
            v = self.sys.reg_get("HKLM", r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management", "PagingFiles")
        except Exception:
            v = None
        if v is None:
            return "Desconhecido"
        lines = v[0] if isinstance(v[0], list) else [v[0]]
        lines = [x for x in lines if x and x.strip()]
        if not lines:
            return "Desativado (não recomendado)"
        out = []
        for ln in lines:
            parts = ln.split()
            path = parts[0]
            drive = path[:2].upper()
            if path.startswith("?:"):
                out.append("Automático em todas as unidades")
            elif len(parts) >= 3 and parts[1] == "0" and parts[2] == "0" or len(parts) == 1:
                out.append("%s gerenciado pelo sistema" % drive)
            elif len(parts) >= 3:
                out.append("%s %s–%s MB" % (drive, parts[1], parts[2]))
            else:
                out.append(ln)
        txt = "; ".join(out)
        tot = self.sys.swap_total()
        if tot:
            txt += " (atual %s GB)" % ("%.1f" % (tot / 1024 ** 3)).replace(".", ",")
        return txt

    def _msi_list(self):
        def fn():
            out = []
            base = r"SYSTEM\CurrentControlSet\Enum\PCI"
            for dev in self.sys.reg_subkeys("HKLM", base):
                for inst in self.sys.reg_subkeys("HKLM", base + "\\" + dev):
                    p = base + "\\" + dev + "\\" + inst
                    try:
                        cg = self.sys.reg_get("HKLM", p, "ClassGUID")
                    except OSError:
                        continue
                    cguid = str(cg[0]).lower() if cg else ""
                    cls = MSI_CLASSES.get(cguid)
                    if not cls or not self.sys.reg_key_exists("HKLM", p + r"\Control"):
                        continue
                    name = ""
                    for n in ("FriendlyName", "DeviceDesc"):
                        try:
                            v = self.sys.reg_get("HKLM", p, n)
                        except OSError:
                            v = None
                        if v:
                            name = _clean_desc(v[0])
                            break
                    msi, limit = None, None
                    try:
                        mv = self.sys.reg_get("HKLM", p + "\\" + MSI_SUBKEY, "MSISupported")
                        msi = bool(mv and int(mv[0]) == 1)
                        lv = self.sys.reg_get("HKLM", p + "\\" + MSI_SUBKEY, "MessageNumberLimit")
                        limit = int(lv[0]) if lv else None
                    except PermissionError:
                        msi = None
                    except OSError:
                        msi = None
                    ro = cguid in MSI_READONLY_CLASSES
                    out.append({"name": name or dev, "cls": cls, "instance": "PCI\\%s\\%s" % (dev, inst),
                                "msi": msi, "limit": limit,
                                "read_only": ro, "reason": MSI_BOOT_REASON if ro else None})
            order = {"Vídeo": 0, "Rede": 1, "Armazenamento": 2, "USB": 3}
            out.sort(key=lambda d: (order.get(d["cls"], 9), d["name"].lower()))
            return out
        return self._cached("msi", 60, fn)

    def diagnostics(self):
        now = time.monotonic()
        if self._diag is not None and now - self._diag_ts < 2:
            return self._diag
        d = {"dpc_pct": None, "isr_pct": None, "dpc_rate": None, "isr_rate": None, "hard_faults_s": None,
             "ctx_switch_s": None,
             "timer": {"current_ms": None, "min_ms": None, "max_ms": None, "held": self.timer_held,
                       "autostart": self.timer_autostart_on()},
             "power_plan": {"name": "", "guid": ""}, "hags": None, "game_mode": None, "mem_compression": None,
             "trim": None, "pagefile": "", "msi": []}
        try:
            d.update({k: v for k, v in (self.sys.pdh_sample() or {}).items() if k in d})
        except Exception:
            pass
        try:
            cur, fine, coarse = self.sys.timer_query()
            d["timer"].update({"current_ms": _ms(cur), "min_ms": _ms(fine), "max_ms": _ms(coarse)})
        except Exception:
            pass

        def heavy():
            h = {}
            try:
                g = self.active_scheme() or ""
                h["power_plan"] = {"name": self.scheme_name(g) if g else "", "guid": g}
            except Exception:
                h["power_plan"] = {"name": "", "guid": ""}
            try:
                v = self.sys.reg_get("HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode")
                h["hags"] = (int(v[0]) == 2) if v else (False if self.build() < 22000 else None)
            except Exception:
                h["hags"] = None
            try:
                v = self.sys.reg_get("HKCU", r"Software\Microsoft\GameBar", "AutoGameModeEnabled")
                h["game_mode"] = (int(v[0]) != 0) if v else True
            except Exception:
                h["game_mode"] = None
            try:
                v = self.sys.reg_get("HKLM", r"SYSTEM\CurrentControlSet\Control\FileSystem", "DisableDeleteNotification")
                h["trim"] = (int(v[0]) == 0) if v else True
            except Exception:
                h["trim"] = None
            h["pagefile"] = self._pagefile_text()
            try:
                h["msi"] = self._msi_list()
            except Exception:
                h["msi"] = []
            return h

        d.update(self._cached("diag_heavy", 60, heavy))
        with self._probe_lock:
            p = self._probe_val
        if p is None:
            self.probe_start()  # não espera: na próxima chamada já haverá valor
        else:
            d["mem_compression"] = p.get("mc")
        self._diag, self._diag_ts = d, time.monotonic()
        return d

    def msi_set(self, instance, on):
        with self._lock:
            try:
                inst = str(instance or "")
                dev = next((x for x in self._msi_list() if x["instance"].lower() == inst.lower()), None)
                if not dev:
                    return {"ok": False, "msg": "Dispositivo não permitido (só placa de vídeo, rede e USB PCI).",
                            "reboot": False}
                if dev.get("read_only"):
                    return {"ok": False, "msg": "Não alteramos o MSI de %s: %s. Nada foi alterado." % (
                        dev["name"], dev.get("reason") or MSI_BOOT_REASON), "reboot": False}
                if not self.sys.is_admin():
                    return {"ok": False, "msg": "Requer administrador.", "reboot": False}
                if on:
                    fn = getattr(self.sys, "pci_interrupt_support", None)
                    sup = fn(dev["instance"]) if fn else None
                    if sup is not None and not (int(sup) & 0x6):
                        return {"ok": False, "msg": "%s não informa suporte a MSI; nada foi alterado." % dev["name"],
                                "reboot": False}
                path = r"SYSTEM\CurrentControlSet\Enum" + "\\" + dev["instance"] + "\\" + MSI_SUBKEY
                tgt = {"kind": "reg", "hive": "HKLM", "path": path, "name": "MSISupported"}
                self._ensure_backup("msi:" + dev["instance"], [tgt])   # no-op com backups desligados
                if not on and not self.backups_on():
                    # sem backup: "desativar" apaga o valor e o dispositivo volta ao padrão do driver
                    self.sys.reg_delete("HKLM", path, "MSISupported")
                    self._drop("msi", "diag_heavy")
                    self._diag = None
                    return {"ok": True, "msg": "Modo MSI de %s voltou ao padrão do driver. Reinicie o PC para "
                                              "aplicar." % dev["name"], "reboot": True}
                self.sys.reg_set("HKLM", path, "MSISupported", 1 if on else 0, REG_DWORD)
                self._drop("msi", "diag_heavy")
                self._diag = None
                return {"ok": True, "msg": "Modo MSI %s para %s. Reinicie o PC para aplicar. Se o dispositivo falhar, "
                                          "desative o MSI aqui de novo ou use o ponto de restauração." % (
                                              "ativado" if on else "desativado", dev["name"]),
                        "reboot": True}
            except PermissionError:
                return {"ok": False, "msg": "Acesso negado ao registro do dispositivo.", "reboot": False}
            except AdvError as e:
                return {"ok": False, "msg": str(e), "reboot": False}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "msg": "Falha ao alterar o modo MSI: %s" % e, "reboot": False}

    # ------------------------------------------------------------------ Appx
    def _appx_installed(self, fresh=False):
        if fresh:
            self._drop("appx")
        return self._cached("appx", 30, self.sys.appx_installed)

    @staticmethod
    def _appx_match(pattern, pkgs):
        return [p for p in pkgs if fnmatch.fnmatch((p.get("Name") or "").lower(), pattern.lower())]

    def _appx_entries(self):
        """Lista curada para este Windows (no 11 o "Obter Ajuda" sai: os solucionadores dependem dele)."""
        try:
            win11 = self.build() >= 22000
        except Exception:
            win11 = False
        return [a for a in APPX if not (win11 and a[0] in APPX_WIN10_ONLY)]

    def appx_list(self):
        try:
            pkgs = self._appx_installed()
        except Exception:
            pkgs = None
        out = []
        for aid, pattern, name, desc in self._appx_entries():
            m = self._appx_match(pattern, pkgs or [])
            out.append({"id": aid, "name": name, "package": m[0]["PackageFullName"] if m else "",
                        "installed": bool(m), "desc": desc})
        return out

    def appx_remove(self, id):
        # Remove-AppxPackage pode levar minutos: não segura self._lock (apply/catálogo seguem livres).
        # Não há backup a manter aqui (reinstala-se pela Microsoft Store); _appx_lock só evita remoções simultâneas.
        with self._appx_lock:
            try:
                ent = next((a for a in self._appx_entries() if a[0] == str(id)), None)
                if not ent:
                    return {"ok": False, "msg": "App fora da lista permitida."}
                pkgs = self._appx_match(ent[1], self._appx_installed(fresh=True))
                if not pkgs:
                    return {"ok": False, "msg": "%s não está instalado." % ent[2]}
                try:
                    for p in pkgs:
                        self.sys.appx_remove(p["PackageFullName"])
                finally:
                    self._drop("appx")
                return {"ok": True, "msg": "%s removido (só para este usuário; reinstalável pela Microsoft Store)." % ent[2]}
            except AdvError as e:
                return {"ok": False, "msg": str(e)}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "msg": "Falha ao remover: %s" % e}

    # ------------------------------------------------------------------ ferramentas
    def open_tool(self, id):
        url = TOOLS.get(str(id))
        if not url:
            return {"ok": False, "msg": "Ferramenta desconhecida."}
        try:
            self.sys.open_url(url)
            return {"ok": True, "msg": "Abrindo a página oficial no navegador."}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": "Não foi possível abrir o navegador: %s" % e}

    # ------------------------------------------------------------------ timer 0,5 ms
    def timer_hold(self, on):
        """Pede/libera 0,5 ms (ou o mínimo do aparelho) para este processo."""
        if on:
            if self.timer_held:
                return
            cur, fine, coarse = self.sys.timer_query()
            want = max(5000, int(fine or 5000))
            self.sys.timer_set(want, True)
            self._timer_req = want
            self.timer_held = True
        else:
            req = self._timer_req or 5000
            if self.timer_held:
                self.sys.timer_set(req, False)
            self.timer_held = False
            self._timer_req = None
        self._diag = None

    def _settings_load(self):
        return settings_store.load(self.settings_path)

    def timer_autostart_on(self):
        """Preferência salva."""   # chave timer_res_on_start em settings.json
        return bool(self._settings_load().get("timer_res_on_start"))

    def timer_autostart(self, on):
        try:
            # trava global + relê + mescla + grava atômico (não perde "thresholds" do sensors.py)
            settings_store.update("timer_res_on_start", bool(on), self.settings_path)
            self._diag = None
            return {"ok": True, "msg": "Timer de 0,5 ms %s ao abrir o SysPulse." % ("será ativado" if on else "não será ativado")}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": "Não foi possível salvar a preferência: %s" % e}

    # ---- manter os ajustes ligados (reaplicar ao abrir o SysPulse) ---------------------
    def keep_ids(self):
        v = self._settings_load().get("adv_keep")
        return [str(x) for x in v] if isinstance(v, list) else []

    def keep_on(self):
        return bool(self._settings_load().get("keep_on_start"))

    def keep_note(self, id, on):
        """Lembra quais ajustes o usuário deixou ligados (para reaplicar depois)."""
        try:
            ids = [i for i in self.keep_ids() if i != str(id) and i in self._by_id]
            if on:
                ids.append(str(id))
            settings_store.update("adv_keep", ids, self.settings_path)
        except Exception:  # noqa: BLE001
            pass

    def keep_clear(self):
        try:
            settings_store.update("adv_keep", [], self.settings_path)
        except Exception:  # noqa: BLE001
            pass

    def keep_set(self, on):
        """Liga/desliga "manter os ajustes": ao abrir, reaplica os ajustes ligados e o timer 0,5 ms.
        Ao ligar, guarda como "manter" todos os ajustes que já estão aplicados agora."""
        try:
            if on:
                ids = set(self.keep_ids())
                for t in self.tweaks:
                    try:
                        st, _c = self._check(t)
                    except Exception:  # noqa: BLE001
                        continue
                    if st in ("on", "partial"):
                        ids.add(t.id)
                settings_store.update_many({"keep_on_start": True, "timer_res_on_start": True,
                                            "adv_keep": sorted(ids)}, self.settings_path)
                return {"ok": True, "keep": True, "count": len(ids),
                        "msg": "Os %d ajustes ligados e o timer de 0,5 ms serão reaplicados sempre que o "
                               "SysPulse abrir." % len(ids)}
            settings_store.update("keep_on_start", False, self.settings_path)
            return {"ok": True, "keep": False, "msg": "Os ajustes não serão mais reaplicados ao abrir."}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": "Não foi possível salvar a preferência: %s" % e}

    def reapply_kept(self):
        """Reaplica os ajustes marcados que o Windows (ou outro programa) desfez."""
        done, failed, ok_already = [], [], 0
        if not self.sys.is_admin():
            self._reapply = {"ok": False, "msg": "Sem administrador: ajustes não reaplicados.", "done": [], "failed": []}
            return self._reapply
        for id in self.keep_ids():
            t = self._by_id.get(id)
            if not t:
                continue
            try:
                self.invalidate()
                st, _c = self._check(t)
                if st == "on":
                    ok_already += 1
                    continue
                r = self.apply(id, True)
                (done if r.get("ok") else failed).append(t.name if r.get("ok") else "%s: %s" % (t.name, r.get("msg", "")))
            except Exception as e:  # noqa: BLE001
                failed.append("%s: %s" % (t.name, e))
        msg = "%d ajustes já estavam ativos" % ok_already
        if done:
            msg += "; %d reaplicados (%s)" % (len(done), ", ".join(done))
        if failed:
            msg += "; %d falharam" % len(failed)
        self._reapply = {"ok": not failed, "msg": msg + ".", "done": done, "failed": failed}
        return self._reapply

    def reapply_status(self):
        return dict(getattr(self, "_reapply", None) or {"ok": True, "msg": "", "done": [], "failed": []})

    # ---- perfil: leva as configurações para outro PC ---------------------------------
    PROFILE_NAME = "perfil.json"

    @staticmethod
    def profile_dirs():
        """Pasta do SysPulse.exe (ou do código) e, no .exe, a pasta interna do PyInstaller."""
        dirs = []
        if getattr(sys, "frozen", False):
            dirs.append(os.path.dirname(os.path.abspath(sys.executable)))
            mei = getattr(sys, "_MEIPASS", None)
            if mei:
                dirs.append(mei)
        else:
            dirs.append(os.path.dirname(os.path.abspath(__file__)))
        return dirs

    def profile_find(self):
        for d in self.profile_dirs():
            p = os.path.join(d, self.PROFILE_NAME)
            if os.path.isfile(p):
                return p
        return None

    def profile_build(self):
        st = self._settings_load()
        return {"app": "SysPulse", "version": 1, "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "keep": [i for i in self.keep_ids() if i in self._by_id],
                "keep_on_start": bool(st.get("keep_on_start")),
                "timer_res_on_start": bool(st.get("timer_res_on_start"))}

    def profile_export(self, path=None):
        """Grava o perfil (ajustes ligados + timer + início com o Windows) em JSON."""
        try:
            data = self.profile_build()
            path = path or os.path.join(self.profile_dirs()[0], self.PROFILE_NAME)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
            # este PC já está com o perfil: não reaplicar na próxima abertura
            settings_store.update("profile_applied", data["created"], self.settings_path)
            return {"ok": True, "path": path, "count": len(data["keep"]),
                    "msg": "Perfil salvo com %d ajustes em %s" % (len(data["keep"]), path)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": "Não foi possível salvar o perfil: %s" % e}

    @staticmethod
    def profile_read(path):
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict) or data.get("app") != "SysPulse" or not isinstance(data.get("keep"), list):
            raise AdvError("Arquivo de perfil inválido.")
        return data

    def profile_load(self, data):
        """Grava as preferências do perfil neste PC (não aplica ainda)."""
        ids = sorted({str(i) for i in data.get("keep") or [] if str(i) in self._by_id})
        settings_store.update_many({"adv_keep": ids, "keep_on_start": bool(data.get("keep_on_start")),
                                    "timer_res_on_start": bool(data.get("timer_res_on_start") or data.get("keep_on_start")),
                                    "profile_applied": data.get("created") or "1"}, self.settings_path)
        return ids

    def profile_pending(self):
        """Perfil junto do .exe que ainda não foi aplicado neste PC → dados; senão None."""
        p = self.profile_find()
        if not p:
            return None
        try:
            data = self.profile_read(p)
        except Exception:  # noqa: BLE001
            return None
        if self._settings_load().get("profile_applied") == (data.get("created") or "1"):
            return None
        return data

    def startup(self):
        """Chamado no início do app: reaplica o timer e os ajustes marcados, se o usuário pediu.
        Nunca levanta exceção."""
        try:
            if os.environ.get("SYSPULSE_NO_ADV_STARTUP"):
                return {"ok": True, "msg": "desativado"}
            st = self._settings_load()
            msg = ""
            if st.get("timer_res_on_start") or st.get("keep_on_start"):
                self.timer_hold(True)
                msg = "Timer de 0,5 ms ativado."
            if st.get("keep_on_start") and st.get("adv_keep"):
                # em segundo plano e com atraso: não pesa na abertura da janela
                t = threading.Timer(12.0, self.reapply_kept)
                t.daemon = True
                t.start()
            return {"ok": True, "msg": msg}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": "Timer não reaplicado: %s" % e}

    def timer_measure(self):
        try:
            res = None
            try:
                res = _ms(self.sys.timer_query()[0])
            except Exception:
                pass
            vals = sorted(self.sys.sleep_measure(200, 0.8) or [])
            if not vals:
                return {"ok": False, "msg": "Medição falhou.", "avg_ms": None, "p99_ms": None, "min_ms": None,
                        "max_ms": None, "resolution_ms": res}
            p99 = vals[min(len(vals) - 1, int(round(0.99 * (len(vals) - 1))))]
            return {"ok": True, "avg_ms": round(sum(vals) / len(vals), 3), "p99_ms": round(p99, 3),
                    "min_ms": round(vals[0], 3), "max_ms": round(vals[-1], 3), "resolution_ms": res,
                    "samples": len(vals)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": "Medição falhou: %s" % e, "avg_ms": None, "p99_ms": None, "min_ms": None,
                    "max_ms": None, "resolution_ms": None}

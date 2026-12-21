# -*- coding: utf-8 -*-
"""SysPulse — metadados de processos: caminho, pasta, descrição, ícone e origem (assinatura).

Contrato: CONTRACT.md, "ADENDO 3 – Processos: ícone, pasta e origem".

Uso:
    meta = get_meta()
    meta.annotate(rows)          # acrescenta path, dir, desc, company, icon, origin, publisher (in-place)
    meta.icons(keys)             # {key: "data:image/png;base64,..."} 32x32 RGBA
    meta.summary(rows)           # {kernel:n, windows:n, ...}
    meta.details(path)           # desc, company, product, version, publisher, origin, sig_status

Desempenho:
  * caminho do executável: cache por (pid, started) via OpenProcess(QUERY_LIMITED) +
    QueryFullProcessImageNameW; só pids novos são resolvidos a cada chamada.
  * informações de versão: cache por caminho (minúsculas), lidas uma única vez
    (GetFileVersionInfoW + VerQueryValueW via ctypes — um só acesso ao arquivo) numa thread
    curta em segundo plano ("procmeta-vi"): annotate() nunca lê o conteúdo de arquivos, então a
    1ª chamada não depende do disco (cache frio do sistema). Até chegar: desc/company = "".
    details() lê na hora se ainda não houver.
  * assinatura Authenticode: thread daemon em segundo plano, um único powershell.exe oculto
    por lote (até 60 arquivos); resultados persistidos em %APPDATA%\\SysPulse\\sigcache.json
    (invalidados por tamanho+mtime). Enquanto não terminar: origin = 'pending'.

Nenhum método público lança exceção.
"""
import base64
import collections
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

IS_WINDOWS = sys.platform == "win32"

try:  # caminho do executável já lido pelo snapshot nativo (mesmo OpenProcess do usuário)
    from fastproc import image_path as _fast_image_path
except Exception:  # pragma: no cover
    def _fast_image_path(pid, started):
        return None

ORIGINS = ("kernel", "windows", "microsoft", "signed", "unsigned", "invalid", "unknown", "pending")

KERNEL_PIDS = (0, 4)
KERNEL_NAMES = frozenset(n.lower() for n in (
    "System Idle Process", "System", "Registry", "Memory Compression", "MemCompression",
    "Secure System", "Interrupts",
))
KERNEL_DESC = "Núcleo do Windows"

BATCH_MAX = 60
BATCH_BYTES = 48 * 1024 * 1024   # soma de tamanhos por lote (arquivos grandes vão em lotes próprios)
BATCH_TIMEOUT = 180.0
DETAIL_TIMEOUT = 8.0
FAIL_RETRY_S = 600.0
ICON_SIZE = 32
ICON_LRU = 512
CACHE_MAX_ENTRIES = 4000
CACHE_VERSION = 1

CREATE_NO_WINDOW = 0x08000000
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

_INVALID_STATUSES = {"HashMismatch", "NotTrusted", "Incompatible", "UnknownError",
                     "NotSupportedFileFormat"}
_CN_RE = re.compile(r'(?:^|,)\s*CN=("(?:[^"]|"")*"|[^,]*)', re.IGNORECASE)


# ----------------------------------------------------------------------------
# Win32 via ctypes (ligação preguiçosa)
# ----------------------------------------------------------------------------
class _W:
    ok = False


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


class BITMAP(ctypes.Structure):
    _fields_ = [
        ("bmType", wt.LONG), ("bmWidth", wt.LONG), ("bmHeight", wt.LONG),
        ("bmWidthBytes", wt.LONG), ("bmPlanes", wt.WORD), ("bmBitsPixel", wt.WORD),
        ("bmBits", ctypes.c_void_p),
    ]


class ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wt.BOOL), ("xHotspot", wt.DWORD), ("yHotspot", wt.DWORD),
        ("hbmMask", wt.HBITMAP), ("hbmColor", wt.HBITMAP),
    ]


class SHFILEINFOW(ctypes.Structure):
    _fields_ = [
        ("hIcon", wt.HICON), ("iIcon", ctypes.c_int), ("dwAttributes", wt.DWORD),
        ("szDisplayName", wt.WCHAR * 260), ("szTypeName", wt.WCHAR * 80),
    ]


SHGFI_ICON = 0x000000100
SHGFI_LARGEICON = 0x000000000
BI_RGB = 0
DIB_RGB_COLORS = 0


def _bind():
    if _W.ok:
        return True
    if not IS_WINDOWS:
        return False
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        g32 = ctypes.WinDLL("gdi32", use_last_error=True)
        s32 = ctypes.WinDLL("shell32", use_last_error=True)
        ver = ctypes.WinDLL("version", use_last_error=True)
        ole = ctypes.WinDLL("ole32", use_last_error=True)

        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.OpenProcess.restype = wt.HANDLE
        k32.CloseHandle.argtypes = [wt.HANDLE]
        k32.CloseHandle.restype = wt.BOOL
        k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        k32.QueryFullProcessImageNameW.restype = wt.BOOL
        k32.GetCurrentProcess.restype = wt.HANDLE

        ver.GetFileVersionInfoSizeW.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.DWORD)]
        ver.GetFileVersionInfoSizeW.restype = wt.DWORD
        ver.GetFileVersionInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p]
        ver.GetFileVersionInfoW.restype = wt.BOOL
        ver.VerQueryValueW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(wt.UINT)]
        ver.VerQueryValueW.restype = wt.BOOL

        s32.ExtractIconExW.argtypes = [wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.HICON),
                                       ctypes.POINTER(wt.HICON), wt.UINT]
        s32.ExtractIconExW.restype = wt.UINT
        s32.SHDefExtractIconW.argtypes = [wt.LPCWSTR, ctypes.c_int, wt.UINT, ctypes.POINTER(wt.HICON),
                                          ctypes.POINTER(wt.HICON), wt.UINT]
        s32.SHDefExtractIconW.restype = ctypes.c_long
        s32.SHGetFileInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.POINTER(SHFILEINFOW), wt.UINT, wt.UINT]
        s32.SHGetFileInfoW.restype = ctypes.c_size_t

        u32.GetIconInfo.argtypes = [wt.HICON, ctypes.POINTER(ICONINFO)]
        u32.GetIconInfo.restype = wt.BOOL
        u32.DestroyIcon.argtypes = [wt.HICON]
        u32.DestroyIcon.restype = wt.BOOL
        u32.GetDC.argtypes = [wt.HWND]
        u32.GetDC.restype = wt.HDC
        u32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        u32.ReleaseDC.restype = ctypes.c_int
        u32.GetGuiResources.argtypes = [wt.HANDLE, wt.DWORD]
        u32.GetGuiResources.restype = wt.DWORD

        g32.GetObjectW.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p]
        g32.GetObjectW.restype = ctypes.c_int
        g32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p,
                                  ctypes.POINTER(BITMAPINFO), wt.UINT]
        g32.GetDIBits.restype = ctypes.c_int
        g32.DeleteObject.argtypes = [wt.HANDLE]
        g32.DeleteObject.restype = wt.BOOL

        ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wt.DWORD]
        ole.CoInitializeEx.restype = ctypes.c_long

        _W.k32, _W.u32, _W.g32, _W.s32, _W.ver, _W.ole = k32, u32, g32, s32, ver, ole
        _W.ok = True
        return True
    except Exception:
        _W.ok = False
        return False


def gui_resources():
    """(GDI, USER) objetos do processo atual — usado para verificar vazamentos."""
    try:
        if not _bind():
            return (0, 0)
        h = _W.k32.GetCurrentProcess()
        return (int(_W.u32.GetGuiResources(h, 0)), int(_W.u32.GetGuiResources(h, 1)))
    except Exception:
        return (0, 0)


def _exe_path(pid):
    """Caminho Win32 completo do executável do pid, ou '' se inacessível."""
    h = _W.k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return ""
    try:
        size = 1024
        for _ in range(3):
            buf = ctypes.create_unicode_buffer(size)
            n = wt.DWORD(size)
            if _W.k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                p = buf.value
                # Registry / MemCompression devolvem só o nome (sem pasta): não é um arquivo
                return p if ("\\" in p and ":" in p[:3]) or p.startswith("\\\\") else ""
            if ctypes.get_last_error() != 122:  # ERROR_INSUFFICIENT_BUFFER
                return ""
            size *= 4
        return ""
    finally:
        _W.k32.CloseHandle(h)


def _version_info(path):
    """{desc, company, product, version} a partir do recurso VERSIONINFO (strings vazias se não houver)."""
    out = {"desc": "", "company": "", "product": "", "version": ""}
    try:
        dummy = wt.DWORD(0)
        size = _W.ver.GetFileVersionInfoSizeW(path, ctypes.byref(dummy))
        if not size:
            return out
        buf = ctypes.create_string_buffer(size)
        if not _W.ver.GetFileVersionInfoW(path, 0, size, buf):
            return out
        ptr = ctypes.c_void_p()
        ln = wt.UINT(0)

        def query(sub):
            if _W.ver.VerQueryValueW(buf, sub, ctypes.byref(ptr), ctypes.byref(ln)) and ptr.value and ln.value:
                return ptr.value, ln.value
            return None, 0

        blocks = []
        p, n = query("\\VarFileInfo\\Translation")
        if p and n >= 4:
            lang, cp = struct.unpack("<HH", ctypes.string_at(p, 4))
            blocks.append("%04x%04x" % (lang, cp))
        for b in ("040904b0", "041604b0", "040904e4", "000004b0"):
            if b not in blocks:
                blocks.append(b)

        def get_str(name):
            for b in blocks:
                sp, sn = query("\\StringFileInfo\\%s\\%s" % (b, name))
                if sp:
                    s = ctypes.wstring_at(sp, sn).split("\x00", 1)[0].strip()
                    if s:
                        return s
            return ""

        out["desc"] = get_str("FileDescription")
        out["company"] = get_str("CompanyName")
        out["product"] = get_str("ProductName")
        v = get_str("FileVersion")
        if v and v[0].isdigit():
            v = v.split(" ", 1)[0].replace(",", ".")
        if not v:
            fp, fn = query("\\")
            if fp and fn >= 52:
                sig, _sv, ms, ls = struct.unpack("<IIII", ctypes.string_at(fp, 16))
                if sig == 0xFEEF04BD:
                    v = "%d.%d.%d.%d" % (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)
        out["version"] = v
    except Exception:
        pass
    return out


# ----------------------------------------------------------------------------
# Ícones → PNG 32x32 RGBA
# ----------------------------------------------------------------------------
_com_tls = threading.local()


def _ensure_com():
    if not getattr(_com_tls, "done", False):
        try:
            _W.ole.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED; S_FALSE/RPC_E_CHANGED_MODE ok
        except Exception:
            pass
        _com_tls.done = True


class _Com:
    """CoInitializeEx/CoUninitialize balanceados. O pywebview atende cada chamada numa thread
    nova que morre em seguida: inicializar o COM sem desinicializar deixava o apartamento
    (e o que o shell carregou nele) preso a cada thread encerrada."""

    def __enter__(self):
        self.hr = None
        try:
            self.hr = _W.ole.CoInitializeEx(None, 0x2)
        except Exception:
            pass
        return self

    def __exit__(self, *a):
        if self.hr in (0, 1):  # S_OK / S_FALSE exigem CoUninitialize; RPC_E_CHANGED_MODE não
            try:
                _W.ole.CoUninitialize()
            except Exception:
                pass
        return False


def _png_rgba(w, h, rgba):
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    stride = w * 4
    raw = b"".join(b"\x00" + bytes(rgba[y * stride:(y + 1) * stride]) for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _dib_bits(hdc, hbm, w, h):
    """Pixels 32 bpp BGRA top-down do bitmap (ou None)."""
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = w
    bmi.bmiHeader.biHeight = -h
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = BI_RGB
    buf = ctypes.create_string_buffer(w * h * 4)
    if _W.g32.GetDIBits(hdc, hbm, 0, h, buf, ctypes.byref(bmi), DIB_RGB_COLORS) != h:
        return None
    return bytearray(buf.raw)


def _hicon_to_bgra(hicon):
    """(w, h, bytearray BGRA não-premultiplicado com alfa real) ou None. Libera os bitmaps."""
    ii = ICONINFO()
    if not _W.u32.GetIconInfo(hicon, ctypes.byref(ii)):
        return None
    hdc = None
    try:
        hdc = _W.u32.GetDC(None)
        if not hdc:
            return None
        if ii.hbmColor:
            bm = BITMAP()
            if not _W.g32.GetObjectW(ii.hbmColor, ctypes.sizeof(BITMAP), ctypes.byref(bm)):
                return None
            w, h = bm.bmWidth, abs(bm.bmHeight)
            if w <= 0 or h <= 0 or w > 512 or h > 512:
                return None
            px = _dib_bits(hdc, ii.hbmColor, w, h)
            if px is None:
                return None
            if not any(px[3::4]):  # ícone sem canal alfa: deriva do AND mask
                mask = _dib_bits(hdc, ii.hbmMask, w, h) if ii.hbmMask else None
                if mask is None:
                    px[3::4] = b"\xff" * (w * h)
                else:
                    px[3::4] = bytes(0 if m else 255 for m in mask[0::4])
            return w, h, px
        # ícone monocromático: máscara com altura 2h (AND em cima, XOR embaixo)
        if not ii.hbmMask:
            return None
        bm = BITMAP()
        if not _W.g32.GetObjectW(ii.hbmMask, ctypes.sizeof(BITMAP), ctypes.byref(bm)):
            return None
        w, h2 = bm.bmWidth, abs(bm.bmHeight)
        h = h2 // 2
        if w <= 0 or h <= 0 or w > 512:
            return None
        m = _dib_bits(hdc, ii.hbmMask, w, h2)
        if m is None:
            return None
        n = w * h * 4
        and_, xor = m[:n], m[n:2 * n]
        px = bytearray(xor)
        px[3::4] = bytes(0 if a else 255 for a in and_[0::4])
        return w, h, px
    finally:
        if hdc:
            _W.u32.ReleaseDC(None, hdc)
        if ii.hbmColor:
            _W.g32.DeleteObject(ii.hbmColor)
        if ii.hbmMask:
            _W.g32.DeleteObject(ii.hbmMask)


def _resample_bgra(w, h, px, size=ICON_SIZE):
    """Redimensiona BGRA para size x size (média por área com alfa premultiplicado)."""
    if w == size and h == size:
        return px
    out = bytearray(size * size * 4)
    sx, sy = w / size, h / size
    for oy in range(size):
        y0, y1 = int(oy * sy), max(int(oy * sy) + 1, int((oy + 1) * sy))
        for ox in range(size):
            x0, x1 = int(ox * sx), max(int(ox * sx) + 1, int((ox + 1) * sx))
            b = g = r = a = cnt = 0
            for yy in range(y0, min(y1, h)):
                base = yy * w * 4
                for xx in range(x0, min(x1, w)):
                    i = base + xx * 4
                    al = px[i + 3]
                    b += px[i] * al
                    g += px[i + 1] * al
                    r += px[i + 2] * al
                    a += al
                    cnt += 1
            o = (oy * size + ox) * 4
            if a and cnt:
                out[o] = min(255, b // a)
                out[o + 1] = min(255, g // a)
                out[o + 2] = min(255, r // a)
                out[o + 3] = min(255, a // cnt)
    return out


def _extract_icon_png(path):
    """PNG 32x32 RGBA (bytes) do ícone do arquivo, ou None."""
    hicons = []
    com = _Com().__enter__()
    try:
        large = wt.HICON()
        # 1) tamanho exato 32x32 do recurso embutido
        try:
            if _W.s32.SHDefExtractIconW(path, 0, 0, ctypes.byref(large), None, ICON_SIZE) == 0 and large.value:
                hicons.append(large.value)
        except Exception:
            pass
        # 2) ExtractIconExW (tamanho grande do sistema)
        if not hicons:
            large = wt.HICON()
            if _W.s32.ExtractIconExW(path, 0, ctypes.byref(large), None, 1) and large.value:
                hicons.append(large.value)
        # 3) ícone do shell (genérico de .exe para arquivos sem ícone embutido)
        if not hicons:
            sfi = SHFILEINFOW()
            if _W.s32.SHGetFileInfoW(path, 0, ctypes.byref(sfi), ctypes.sizeof(sfi),
                                     SHGFI_ICON | SHGFI_LARGEICON) and sfi.hIcon:
                hicons.append(sfi.hIcon)
        if not hicons:
            return None
        r = _hicon_to_bgra(hicons[0])
        if r is None:
            return None
        w, h, px = r
        px = _resample_bgra(w, h, px)
        rgba = bytearray(px)
        rgba[0::4], rgba[2::4] = px[2::4], px[0::4]
        return _png_rgba(ICON_SIZE, ICON_SIZE, rgba)
    except Exception:
        return None
    finally:
        for hi in hicons:
            try:
                _W.u32.DestroyIcon(hi)
            except Exception:
                pass
        com.__exit__()


# ----------------------------------------------------------------------------
# Assinaturas (PowerShell Get-AuthenticodeSignature em lote)
# ----------------------------------------------------------------------------
_PS_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$ProgressPreference = 'SilentlyContinue'
$in = [IO.File]::ReadAllLines('%IN%', [Text.Encoding]::UTF8)
$out = New-Object System.Collections.ArrayList
foreach ($p in $in) {
  if (-not $p) { continue }
  try {
    $s = Get-AuthenticodeSignature -LiteralPath $p -ErrorAction Stop
    $subj = ''
    if ($s.SignerCertificate) { $subj = [string]$s.SignerCertificate.Subject }
    [void]$out.Add([pscustomobject]@{ Path = $p; Status = [string]$s.Status; IsOSBinary = [bool]$s.IsOSBinary; Subject = $subj })
  } catch {
    [void]$out.Add([pscustomobject]@{ Path = $p; Status = 'Error'; IsOSBinary = $false; Subject = '' })
  }
}
$json = ConvertTo-Json -InputObject @($out) -Compress -Depth 3
[IO.File]::WriteAllText('%OUT%', $json, (New-Object System.Text.UTF8Encoding $false))
"""


def _powershell_exe():
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    p = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return p if os.path.isfile(p) else "powershell.exe"


def _ps_quote(s):
    return s.replace("'", "''")


def _run_authenticode(paths, timeout):
    """{path_lower: {"Status", "IsOSBinary", "Subject"}} para os caminhos dados. {} em falha total."""
    if not paths:
        return {}
    fin = fout = None
    try:
        fd, fin = tempfile.mkstemp(prefix="sp_sig_", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(paths))
        fd2, fout = tempfile.mkstemp(prefix="sp_sig_", suffix=".json")
        os.close(fd2)
        script = _PS_SCRIPT.replace("%IN%", _ps_quote(fin)).replace("%OUT%", _ps_quote(fout))
        enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        cmd = [_powershell_exe(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-WindowStyle", "Hidden", "-EncodedCommand", enc]
        si = None
        if hasattr(subprocess, "STARTUPINFO"):
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, startupinfo=si,
                                creationflags=CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(5)
            except Exception:
                pass
            return {}
        with open(fout, "r", encoding="utf-8-sig") as f:
            txt = f.read().strip()
        if not txt:
            return {}
        data = json.loads(txt)
        if isinstance(data, dict):
            data = [data]
        out = {}
        for d in data or []:
            if isinstance(d, dict) and d.get("Path"):
                out[str(d["Path"]).lower()] = {
                    "Status": str(d.get("Status") or ""),
                    "IsOSBinary": bool(d.get("IsOSBinary")),
                    "Subject": str(d.get("Subject") or ""),
                }
        return out
    except Exception:
        return {}
    finally:
        for p in (fin, fout):
            if p:
                try:
                    os.remove(p)
                except Exception:
                    pass


def parse_cn(subject):
    """CN=... de um Subject X.500 ('CN=NVIDIA Corporation, O=...' → 'NVIDIA Corporation')."""
    if not subject:
        return ""
    m = _CN_RE.search(subject)
    if not m:
        return ""
    v = m.group(1).strip()
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        v = v[1:-1].replace('""', '"')
    return v


def classify(status, is_os, subject):
    """(origin, publisher) a partir do resultado do Get-AuthenticodeSignature."""
    cn = parse_cn(subject)
    if status == "Valid":
        if is_os or cn in ("Microsoft Windows", "Microsoft Windows Publisher"):
            return "windows", cn
        if "microsoft corporation" in cn.lower():
            return "microsoft", cn
        return "signed", cn
    if status == "NotSigned":
        return "unsigned", ""
    if subject and status in _INVALID_STATUSES:
        return "invalid", cn
    if subject and status and status != "Error":
        return "invalid", cn
    return "unknown", cn


# ----------------------------------------------------------------------------
# ProcMeta
# ----------------------------------------------------------------------------
def _default_cache_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "SysPulse", "sigcache.json")


_KERNEL_FIELDS = {"path": "", "dir": "", "desc": KERNEL_DESC, "company": "Microsoft Corporation",
                  "icon": "", "origin": "kernel", "publisher": ""}
_NOPATH_FIELDS = {"path": "", "dir": "", "desc": "", "company": "", "icon": "", "origin": "unknown",
                  "publisher": ""}


def _is_kernel(pid, name, path):
    if path:
        return False
    try:
        if int(pid) in KERNEL_PIDS:
            return True
    except Exception:
        pass
    return bool(name) and str(name).lower() in KERNEL_NAMES


class ProcMeta:
    def __init__(self, cache_path=None):
        self._lock = threading.RLock()
        self._icon_lock = threading.Lock()
        self._save_lock = threading.Lock()
        self._cache_path = cache_path or _default_cache_path()
        self._pidpath = {}          # (pid, started) -> path ('' = inacessível)
        self._meta = {}             # lpath -> dict (path, dir, size, mtime, nofile, vi..., sig, fields)
        self._persist = {}          # lpath -> entrada persistida (json)
        self._dirty = False
        self._queue = collections.OrderedDict()  # lpath -> path, aguardando assinatura
        self._inflight = set()
        self._failed = {}           # lpath -> instante da falha (tenta de novo após FAIL_RETRY_S)
        self._wake = threading.Event()
        self._worker = None
        self._vi_queue = collections.OrderedDict()  # lpath -> (path, registro) aguardando VERSIONINFO
        self._vi_thread = None
        self._last = []             # [(lpath|'' , kernel)] da última anotação (para summary())
        self._icons = collections.OrderedDict()   # key -> data URI
        self._noicon = collections.OrderedDict()  # key -> True (sem ícone)
        self._bound = _bind()
        self._load_cache()

    # ---- persistência -------------------------------------------------------
    def _load_cache(self):
        try:
            with open(self._cache_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("v") == CACHE_VERSION and isinstance(data.get("e"), dict):
                self._persist = {k: v for k, v in data["e"].items() if isinstance(v, dict)}
        except Exception:
            self._persist = {}

    def _save_cache(self):
        # procmeta-sig e procmeta-vi podem salvar ao mesmo tempo: um escritor por vez
        with self._save_lock:
            self._save_cache_locked()

    def _save_cache_locked(self):
        with self._lock:
            if not self._dirty:
                return
            entries = {k: dict(v) for k, v in self._persist.items()}
            self._dirty = False
        try:
            if len(entries) > CACHE_MAX_ENTRIES:
                keep = sorted(entries.items(), key=lambda kv: kv[1].get("seen", 0), reverse=True)
                entries = dict(keep[:CACHE_MAX_ENTRIES])
            d = os.path.dirname(self._cache_path)
            os.makedirs(d, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix="sigcache_", suffix=".tmp", dir=d)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump({"v": CACHE_VERSION, "e": entries}, f, ensure_ascii=False, separators=(",", ":"))
                os.replace(tmp, self._cache_path)
            except Exception:
                try:
                    os.remove(tmp)
                except Exception:
                    pass
                raise
        except Exception:
            with self._lock:
                self._dirty = True

    # ---- metadados por caminho ----------------------------------------------
    @staticmethod
    def _stat(path):
        try:
            st = os.stat(path)
            return int(st.st_size), int(st.st_mtime)
        except Exception:
            return None

    def _build_fields(self, m):
        sig = m.get("sig")
        if m["nofile"]:
            origin, pub = "unknown", ""
        elif sig:
            origin, pub = sig["origin"], sig["publisher"]
        else:
            origin, pub = "pending", ""
        m["fields"] = {"path": m["path"], "dir": m["dir"], "desc": m["desc"], "company": m["company"],
                       "icon": m["lpath"], "origin": origin, "publisher": pub}

    def _load_meta(self, path, lp, st=None):
        """Cria/renova o registro do caminho (lock já adquirido). Não lê o conteúdo do arquivo:
        o VERSIONINFO que não estiver no cache persistido vai para a thread procmeta-vi
        (m["vi_pending"] = True até lá)."""
        if st is None:
            st = self._stat(path)
        m = {"path": path, "lpath": lp, "dir": os.path.dirname(path), "nofile": st is None,
             "size": st[0] if st else -1, "mtime": st[1] if st else -1,
             "desc": "", "company": "", "product": "", "version": "", "sig": None, "vi_pending": False}
        pe = self._persist.get(lp)
        if st is not None and pe and pe.get("size") == st[0] and pe.get("mtime") == st[1]:
            for k in ("desc", "company", "product", "version"):
                m[k] = str(pe.get(k) or "")
            if isinstance(pe.get("sig"), dict):
                m["sig"] = pe["sig"]
            pe["seen"] = int(time.time())
            # entradas antigas (sem "vi") sempre tiveram a versão lida na hora
            m["vi_pending"] = bool(self._bound) and not pe.get("vi", 1)
        elif st is not None:
            self._persist[lp] = {"size": st[0], "mtime": st[1], "desc": "", "company": "",
                                 "product": "", "version": "", "sig": None,
                                 "seen": int(time.time()), "vi": 0}
            self._dirty = True
            m["vi_pending"] = bool(self._bound)
        self._build_fields(m)
        self._meta[lp] = m
        if m["vi_pending"]:
            self._enqueue_vi(lp, path, m)
        if m["sig"] is None and not m["nofile"]:
            self._enqueue(lp, path)
        return m

    # ---- VERSIONINFO em segundo plano ---------------------------------------
    def _enqueue_vi(self, lp, path, m):
        """(lock já adquirido) Agenda a leitura do VERSIONINFO; a thread termina quando a fila esvazia."""
        self._vi_queue[lp] = (path, m)
        if self._vi_thread is None:
            t = threading.Thread(target=self._vi_loop, name="procmeta-vi", daemon=True)
            self._vi_thread = t
            try:
                t.start()
            except Exception:
                self._vi_thread = None

    def _apply_vi(self, lp, m, vi):
        """(lock já adquirido) Grava o VERSIONINFO lido no registro (se ainda for o atual) e no cache."""
        if self._meta.get(lp) is not m or not m.get("vi_pending"):
            return
        for k in ("desc", "company", "product", "version"):
            m[k] = str(vi.get(k) or "")
        m["vi_pending"] = False
        self._build_fields(m)
        pe = self._persist.get(lp)
        if pe is not None and pe.get("size") == m["size"] and pe.get("mtime") == m["mtime"]:
            for k in ("desc", "company", "product", "version"):
                pe[k] = m[k]
            pe["vi"] = 1
            self._dirty = True

    def _vi_loop(self):
        try:
            while True:
                with self._lock:
                    if not self._vi_queue:
                        self._vi_thread = None
                        break
                    lp, (path, m) = self._vi_queue.popitem(last=False)
                # GetFileVersionInfoW (E/S de disco) fora do lock; ctypes solta o GIL na chamada
                try:
                    vi = _version_info(path)
                except Exception:
                    vi = {}
                with self._lock:
                    self._apply_vi(lp, m, vi)
            self._save_cache()
        except Exception:
            with self._lock:
                self._vi_thread = None

    def _fill_vi_now(self, lp):
        """VERSIONINFO síncrono para um caminho (details()); devolve o registro atual."""
        with self._lock:
            m = self._meta.get(lp)
            if m is None or not m.get("vi_pending"):
                return m
            self._vi_queue.pop(lp, None)
            path = m["path"]
        try:
            vi = _version_info(path)
        except Exception:
            vi = {}
        with self._lock:
            self._apply_vi(lp, m, vi)
            return self._meta.get(lp)

    def _enqueue(self, lp, path):
        if lp in self._queue or lp in self._inflight:
            return
        t = self._failed.get(lp)
        if t is not None and time.time() - t < FAIL_RETRY_S:
            return
        self._queue[lp] = path
        self._ensure_worker()
        self._wake.set()

    def _set_sig(self, lp, res):
        status = res.get("Status", "")
        origin, pub = classify(status, res.get("IsOSBinary", False), res.get("Subject", ""))
        sig = {"status": status, "os": bool(res.get("IsOSBinary")), "publisher": pub, "origin": origin}
        m = self._meta.get(lp)
        if m is not None:
            m["sig"] = sig
            self._build_fields(m)
        pe = self._persist.get(lp)
        if pe is not None and status != "Error":
            pe["sig"] = sig
            self._dirty = True
        return sig

    # ---- thread de assinaturas ----------------------------------------------
    def _ensure_worker(self):
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._worker_loop, name="procmeta-sig", daemon=True)
        self._worker.start()

    def _worker_loop(self):
        while True:
            try:
                self._wake.wait(30.0)
                self._wake.clear()
                while True:
                    with self._lock:
                        if not self._queue:
                            break
                        # Menores primeiro: o hash de executáveis enormes (200+ MB) leva vários segundos,
                        # então eles vão em lotes próprios e não atrasam o resto.
                        order = sorted(self._queue.items(),
                                       key=lambda kv: (self._meta.get(kv[0]) or {}).get("size", 0))
                        batch, total = [], 0
                        for lp, path in order:
                            sz = max(0, (self._meta.get(lp) or {}).get("size", 0))
                            if batch and (len(batch) >= BATCH_MAX or total + sz > BATCH_BYTES):
                                break
                            batch.append((lp, path))
                            total += sz
                        for lp, _p in batch:
                            self._queue.pop(lp, None)
                            self._inflight.add(lp)
                    res = _run_authenticode([p for _, p in batch], BATCH_TIMEOUT)
                    with self._lock:
                        now = time.time()
                        for lp, _p in batch:
                            self._inflight.discard(lp)
                            r = res.get(lp)
                            if r is None or r.get("Status") == "Error":
                                self._failed[lp] = now
                                if r is not None:
                                    self._set_sig(lp, r)  # 'unknown' na memória, não persiste
                                else:
                                    self._set_sig(lp, {"Status": "Error", "IsOSBinary": False, "Subject": ""})
                            else:
                                self._failed.pop(lp, None)
                                self._set_sig(lp, r)
                    self._save_cache()
                self._save_cache()
            except Exception:
                time.sleep(1.0)

    def wait_idle(self, timeout=120.0):
        """Espera a fila de assinaturas esvaziar (para testes/validação). True se esvaziou."""
        end = time.time() + timeout
        while time.time() < end:
            with self._lock:
                if not self._queue and not self._inflight and not self._vi_queue and self._vi_thread is None:
                    return True
            time.sleep(0.1)
        return False

    # ---- API pública ---------------------------------------------------------
    def annotate(self, rows):
        """Acrescenta path, dir, desc, company, icon, origin, publisher em cada linha (in-place)."""
        try:
            if not rows:
                return rows
            with self._lock:
                old = self._pidpath
                new = {}
                meta = self._meta
                last = []
                checked = set()   # caminhos já conferidos nesta chamada
                bound = self._bound
                for row in rows:
                    try:
                        pid = row.get("pid")
                        key = (pid, row.get("started"))
                        path = old.get(key)
                        fresh = path is None
                        if fresh:
                            path = new.get(key)
                            fresh = path is None
                            if fresh:
                                path = None
                                if bound and pid not in KERNEL_PIDS:
                                    # o snapshot nativo já abriu o processo para ler o usuário
                                    path = _fast_image_path(pid, key[1])
                                    if path is None:
                                        path = _exe_path(pid)
                                if path is None:
                                    path = ""
                        new[key] = path
                        if not path:
                            if _is_kernel(pid, row.get("name"), path):
                                row.update(_KERNEL_FIELDS)
                                last.append(("", True))
                            else:
                                row.update(_NOPATH_FIELDS)
                                last.append(("", False))
                            continue
                        lp = path.lower()
                        m = meta.get(lp)
                        if m is None:
                            m = self._load_meta(path, lp)
                            checked.add(lp)
                        elif fresh and lp not in checked:
                            checked.add(lp)
                            # novo processo do mesmo executável: confere se o arquivo mudou
                            st = self._stat(path)
                            if (st is None) != m["nofile"] or (st and (st[0] != m["size"] or st[1] != m["mtime"])):
                                m = self._load_meta(path, lp, st)
                        row.update(m["fields"])
                        last.append((lp, False))
                    except Exception:
                        row.update(_NOPATH_FIELDS)
                        last.append(("", False))
                self._pidpath = new
                self._last = last
                if len(meta) > CACHE_MAX_ENTRIES:
                    live = {lp for lp, _k in last if lp}
                    for k in [k for k in meta if k not in live][: len(meta) - CACHE_MAX_ENTRIES // 2]:
                        meta.pop(k, None)
        except Exception:
            pass
        return rows

    def summary(self, rows=None):
        """Contagem por origem. Sem `rows`, usa a última lista anotada (origens atualizadas)."""
        out = {o: 0 for o in ORIGINS}
        try:
            if rows is not None:
                if any("origin" not in r for r in rows):
                    self.annotate(rows)
                for r in rows:
                    o = r.get("origin") or "unknown"
                    out[o if o in out else "unknown"] += 1
                return out
            with self._lock:
                for lp, kern in self._last:
                    if kern:
                        out["kernel"] += 1
                    elif not lp:
                        out["unknown"] += 1
                    else:
                        m = self._meta.get(lp)
                        o = m["fields"]["origin"] if m else "unknown"
                        out[o] += 1
        except Exception:
            pass
        return out

    def details(self, path, pid=None, name=None):
        """{desc, company, product, version, publisher, origin, sig_status}; verifica a assinatura na
        hora (até 8 s) se ainda não houver resultado para o arquivo."""
        out = {"desc": "", "company": "", "product": "", "version": "", "publisher": "",
               "origin": "unknown", "sig_status": ""}
        try:
            if not path:
                if _is_kernel(pid if pid is not None else -1, name, ""):
                    out.update(desc=KERNEL_DESC, company="Microsoft Corporation", origin="kernel")
                return out
            path = str(path)
            lp = path.lower()
            with self._lock:
                m = self._meta.get(lp)
                if m is None:
                    m = self._load_meta(path, lp)
                vi_pending = m.get("vi_pending")
            if vi_pending:
                m = self._fill_vi_now(lp) or m
            with self._lock:
                sig = m["sig"]
                nofile = m["nofile"]
                out.update(desc=m["desc"], company=m["company"], product=m["product"], version=m["version"])
            if nofile:
                return out
            if sig is None:
                res = _run_authenticode([path], DETAIL_TIMEOUT).get(lp)
                with self._lock:
                    if res is not None:
                        sig = self._set_sig(lp, res)
                        self._queue.pop(lp, None)
                    else:
                        sig = self._meta.get(lp, {}).get("sig")
            if sig:
                out.update(publisher=sig["publisher"], origin=sig["origin"],
                           sig_status=sig["status"] if sig["status"] != "Error" else "")
            else:
                out["origin"] = "pending"
            self._wake.set()
        except Exception:
            pass
        return out

    def icons(self, keys):
        """{key: 'data:image/png;base64,...'} (32x32 RGBA). Chaves sem arquivo/ícone ficam de fora."""
        out = {}
        try:
            if not keys or not self._bound:
                return out
            if isinstance(keys, str):
                keys = [keys]
            with _Com():  # um apartamento para o lote todo (cada ícone reaproveita)
                self._icons_into(keys, out)
        except Exception:
            pass
        return out

    def _icons_into(self, keys, out):
        for k in keys:
            try:
                if not k or not isinstance(k, str):
                    continue
                key = k.lower()
                with self._icon_lock:
                    uri = self._icons.get(key)
                    if uri is not None:
                        self._icons.move_to_end(key)
                        out[k] = uri
                        continue
                    if key in self._noicon:
                        continue
                    png = _extract_icon_png(key) if os.path.isfile(key) else None
                    if png is None:
                        self._noicon[key] = True
                        if len(self._noicon) > ICON_LRU:
                            self._noicon.popitem(last=False)
                        continue
                    uri = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
                    self._icons[key] = uri
                    if len(self._icons) > ICON_LRU:
                        self._icons.popitem(last=False)
                    out[k] = uri
            except Exception:
                continue

    def icon_png(self, key):
        """Bytes PNG crus (para testes/depuração) ou None."""
        try:
            return _extract_icon_png(str(key)) if self._bound else None
        except Exception:
            return None


_singleton = None
_singleton_lock = threading.Lock()


def get_meta():
    global _singleton
    if _singleton is None:
        with _singleton_lock:
            if _singleton is None:
                _singleton = ProcMeta()
    return _singleton

# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec do SysPulse (build onedir, Windows).

Uso:  python -m PyInstaller --noconfirm --clean SysPulse.spec
Saida: dist/SysPulse/SysPulse.exe  (+ dist/SysPulse/_internal/...)

- Entrada: app.py
- A pasta ui/ inteira vai para _internal/ui (app.py resolve HERE/ui/index.html,
  e no exe congelado __file__ aponta para _internal/app.py).
- Backend pywebview usado no Windows: WinForms + EdgeChromium (WebView2), que
  depende de pythonnet (clr / clr_loader) e dos DLLs em webview/lib.
- uac_admin=True grava requestedExecutionLevel=requireAdministrator no
  manifesto do exe: o proprio Windows mostra o UAC ao abrir.
"""
import os
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

block_cipher = None

ROOT = os.path.abspath(SPECPATH)

# ---- dados -----------------------------------------------------------------
datas = [
    (os.path.join(ROOT, "ui"), "ui"),                      # toda a pasta ui/
    (os.path.join(ROOT, "perfil.json"), "."),              # perfil: aplicado sozinho num PC novo
]
# LibreHardwareMonitorLib (opcional: temperatura da CPU), se estiver em vendor/
if os.path.isdir(os.path.join(ROOT, "vendor")):
    datas.append((os.path.join(ROOT, "vendor"), "vendor"))
# DLLs do WebView2 / WebBrowserInterop que o pywebview carrega em runtime
# (o hook-webview do hooks-contrib tambem faz isso; repetido por seguranca)
datas += collect_data_files("webview", subdir="lib")

binaries = []
binaries += collect_dynamic_libs("webview")
binaries += collect_dynamic_libs("clr_loader")   # loader do .NET Framework (pythonnet 3.x)

# ---- imports ocultos --------------------------------------------------------
hiddenimports = [
    # módulos do próprio SysPulse (importados por nome em backend.py)
    "backend", "tweaks", "fastproc", "gpu_fallback", "sensors", "bench", "procmeta", "advisor", "advanced", "settings_store", "tray", "speedtest", "diskhealth",
    "multiprocessing", "multiprocessing.spawn", "win32com", "win32com.client",
    # pywebview: backend Windows (WinForms + WebView2/EdgeChromium)
    "webview.platforms.winforms",
    "webview.platforms.edgechromium",
    "webview.platforms.mshtml",
    "webview.platforms.win32",
    "webview.util",
    "webview.window",
    "webview.dom",
    "webview.http",
    "webview.menu",
    "webview.js",
    "webview.screen",
    "webview.localization",
    # pythonnet (necessario para WinForms/WebView2)
    "clr",
    "clr_loader",
    "clr_loader.ffi",
    "clr_loader.netfx",
    # deps declaradas do pywebview
    "bottle",
    "proxy_tools",
    "typing_extensions",
    # hardware / sistema
    "psutil",
    "psutil._pswindows",
    # pywin32
    "pywintypes",
    "pythoncom",
    "win32api",
    "win32con",
    "win32security",
    "win32service",
    "win32serviceutil",
    "win32event",
    "win32timezone",     # exigido por win32serviceutil em runtime
    "winerror",
    # stdlib usados dinamicamente pelo backend
    "winreg",
    "webbrowser",
    "ctypes.wintypes",
    "socket",
    "platform",
    "glob",
    "shutil",
    "stat",
]
hiddenimports += collect_submodules("webview.js")

# ---- exclusoes (backends que nao existem no Windows / peso morto) ------------
excludes = [
    "tkinter", "_tkinter",
    "PyQt5", "PyQt6", "PySide2", "PySide6", "qtpy",
    "gi", "cefpython3",
    "webview.platforms.cef", "webview.platforms.qt", "webview.platforms.gtk",
    "webview.platforms.cocoa", "webview.platforms.android",
    "matplotlib", "numpy", "scipy", "pandas", "PIL",
    "unittest", "pydoc", "doctest", "test",
]

a = Analysis(
    [os.path.join(ROOT, "app.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,            # onedir: binarios ficam em _internal/
    name="SysPulse",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,                    # app de janela, sem console
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(ROOT, "ui", "icon.ico"),
    uac_admin=True,                   # requestedExecutionLevel=requireAdministrator
    uac_uiaccess=False,
    version=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="SysPulse",
)

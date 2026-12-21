# -*- coding: utf-8 -*-
"""SysPulse - monitor e otimizador do sistema. Ponto de entrada.

Por padrão o app se auto-eleva (pede UAC uma vez) para ter acesso completo:
Prefetch, Windows\\Temp, serviços, inicialização HKLM, standby list, bcdedit.
Use `--no-elevate` para abrir como usuário padrão.
"""
import os
import sys
import ctypes

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
FROZEN = bool(getattr(sys, "frozen", False))  # empacotado pelo PyInstaller (o manifesto já exige admin)


def _is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _elevate() -> bool:
    """Reinicia este script com privilégios de administrador. True se o pedido foi aceito."""
    fwd = [a for a in sys.argv[1:] if a != "--elevated"] + ["--elevated"]
    if FROZEN:
        exe = sys.executable
        args = " ".join(fwd)
    else:
        script = os.path.join(HERE, "app.py")
        exe = sys.executable
        pyw = exe.replace("python.exe", "pythonw.exe")
        if os.path.exists(pyw):
            exe = pyw
        args = " ".join([f'"{script}"'] + fwd)
    r = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, args, HERE, 1)
    return r > 32


_MUTEX = None  # mantido vivo enquanto o app roda
_MUTEX_NAME = "Local\\SysPulse.SingleInstance"


def _mutex_security():
    """SECURITY_ATTRIBUTES que deixam qualquer conta/nível de integridade da sessão abrir
    o mutex (sem isso, uma instância elevada com outra conta não consegue vê-lo)."""
    from ctypes import wintypes

    class SA(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                    ("bInheritHandle", wintypes.BOOL)]
    sd = ctypes.c_void_p()
    ok = ctypes.windll.advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        "D:(A;;GA;;;WD)S:(ML;;NW;;;LW)", 1, ctypes.byref(sd), None)
    if not ok:
        return None
    sa = SA(ctypes.sizeof(SA), sd, False)
    return sa


def _find_window():
    """Janela principal de outra instância do SysPulse (título exato + janela WinForms
    do pywebview), ignorando pastas do Explorer chamadas "SysPulse" e caixas de mensagem."""
    from ctypes import wintypes
    u32 = ctypes.windll.user32
    me = os.getpid()
    found = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        buf = ctypes.create_unicode_buffer(64)
        if u32.GetWindowTextW(hwnd, buf, 64) and buf.value == "SysPulse":
            cls = ctypes.create_unicode_buffer(128)
            u32.GetClassNameW(hwnd, cls, 128)
            pid = wintypes.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if cls.value.startswith("WindowsForms10.Window") and pid.value != me:
                found.append(hwnd)
                return False
        return True

    try:
        u32.EnumWindows(proto(cb), 0)
    except Exception:
        return None
    return found[0] if found else None


def _single_instance(wait_s: float) -> bool:
    """True se esta é a única instância. Senão traz a janela existente para a frente e
    devolve False. `wait_s` > 0 só na troca de instância (elevação / "reabrir como
    administrador"), quando a anterior está fechando."""
    global _MUTEX
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k32.WaitForSingleObject.restype = ctypes.c_uint32
    sa = _mutex_security()
    h = k32.CreateMutexW(ctypes.byref(sa) if sa else None, False, _MUTEX_NAME)
    if h:
        _MUTEX = h
        if k32.WaitForSingleObject(h, int(wait_s * 1000)) in (0, 0x80):  # OBJECT_0 / ABANDONED
            return True
    # outra instância está aberta (ou abrindo): mostra ela em vez de abrir outra
    try:
        from tray import show_existing
        if show_existing():
            return False
    except Exception:
        pass
    deadline = ctypes.windll.kernel32.GetTickCount64() + 10000
    import time
    while True:
        hwnd = _find_window()
        if hwnd:
            u32 = ctypes.windll.user32
            if u32.IsIconic(hwnd):
                u32.ShowWindow(hwnd, 9)  # SW_RESTORE
            u32.SetForegroundWindow(hwnd)
            return False
        if ctypes.windll.kernel32.GetTickCount64() > deadline:
            return False  # a outra instância ainda está iniciando: não abre uma segunda
        time.sleep(0.25)


def _storage_dir() -> str:
    """Pasta própria do WebView2 (separada para admin e usuário padrão). Dividir a
    pasta padrão do pywebview com outros programas faz a janela abrir vazia
    (erro 0x8007139F) e ficar travada, sem botão de fechar."""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "SysPulse", "WebView2-admin" if _is_admin() else "WebView2")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return d


def _log_error(text: str):
    try:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        d = os.path.join(base, "SysPulse")
        os.makedirs(d, exist_ok=True)
        import time
        with open(os.path.join(d, "erros.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text.rstrip() + "\n")
    except Exception:
        pass


def _watchdog(window, seconds=45):
    """Se a interface não carregar, pergunta se quer fechar em vez de deixar uma janela
    vazia e sem botão de fechar. A 1ª abertura cria a pasta do WebView2 e pode demorar."""
    import threading

    def run():
        while not window.events.loaded.wait(seconds):
            r = ctypes.windll.user32.MessageBoxW(
                None,
                "A interface do SysPulse ainda não carregou (WebView2 não respondeu).\n\n"
                "Sim: fechar o SysPulse.\nNão: continuar esperando.\n\n"
                "Se acontecer sempre, reinstale o Microsoft Edge WebView2 Runtime.",
                "SysPulse – aviso", 0x4 | 0x30 | 0x40000)  # YESNO | ICONWARNING | TOPMOST
            if window.events.loaded.is_set():
                return
            if r == 6:  # IDYES
                _log_error("Interface não carregou; fechado pelo usuário.")
                os._exit(1)

    threading.Thread(target=run, daemon=True).start()


def _setup_tray(api, window):
    """Ícone na bandeja: o X esconde a janela (o SysPulse e o timer 0,5 ms continuam)."""
    try:
        from tray import Tray
    except Exception:
        return
    icon = os.path.join(HERE, "ui", "icon.ico")
    tr = Tray(icon, on_open=api.win_show, on_exit=api.win_quit, tooltip="SysPulse – monitor e otimizador")
    if not tr.start():
        return
    api.tray = tr

    def on_closing():
        # Alt+F4 / fechar pela barra de tarefas: também só esconde
        if api.tray is not None and not api._quitting:
            import threading
            threading.Thread(target=api.win_hide, daemon=True).start()
            return False
        return True

    try:
        window.events.closing += on_closing
    except Exception:
        pass


def main():
    import multiprocessing
    multiprocessing.freeze_support()  # benchmarks/stress usam processos filhos (inclusive no .exe)
    switching = "--elevated" in sys.argv or "--relaunch" in sys.argv
    if not _single_instance(15.0 if switching else 0.0):
        return
    if not FROZEN and "--no-elevate" not in sys.argv and not _is_admin():
        if _elevate():
            return  # a instância elevada assume (espera este processo sair)
        # UAC cancelado: segue como usuário padrão

    import webview  # noqa: E402
    from backend import Api  # noqa: E402

    api = Api()
    window = webview.create_window(
        "SysPulse",
        os.path.join(HERE, "ui", "index.html"),
        js_api=api,
        width=1440,
        height=900,
        min_size=(1100, 700),
        background_color="#0a0e17",
        frameless=True,
        easy_drag=False,
        text_select=False,
        hidden="--startup" in sys.argv,  # aberto pela tarefa de início: já começa na bandeja
    )
    api.window = window
    _setup_tray(api, window)
    debug = "--debug" in sys.argv
    _watchdog(window)
    try:
        webview.start(debug=debug, private_mode=False, storage_path=_storage_dir())
    except Exception:
        import traceback
        _log_error(traceback.format_exc())
    finally:
        # Janela fechada: para os sensores (libera o LibreHardwareMonitor) e sai direto.
        # O desligamento normal do Python com o pythonnet carregado pode travar ou
        # gerar "access violation" enquanto o runtime .NET é descarregado.
        try:
            hub = getattr(api, "sensor_hub", None)
            if hub is not None:
                import threading
                t = threading.Thread(target=hub.stop, kwargs={"timeout": 0.7}, daemon=True)
                t.start()
                t.join(3.0)  # nunca segura o fechamento por mais de 3 s
        except Exception:
            pass
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        os._exit(0)


if __name__ == "__main__":
    main()

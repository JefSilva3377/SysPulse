# -*- coding: utf-8 -*-
"""Ícone do SysPulse na bandeja do Windows (área de notificação), só com pywin32.

Clique (ou duplo clique) → abre a janela. Botão direito → menu "Abrir SysPulse" / "Sair".
Outra instância pode pedir para mostrar a janela com PostMessage(janela da bandeja, WM_SHOW).
"""
import os
import threading

import win32api
import win32con
import win32gui

CLASS_NAME = "SysPulseTrayWnd"
WM_TRAY = win32con.WM_APP + 1     # callback do ícone
WM_SHOW = win32con.WM_APP + 2     # pedido de outra instância: mostrar a janela
WM_QUIT_TRAY = win32con.WM_APP + 3
ID_OPEN, ID_EXIT = 1001, 1002
NIIF_INFO = 0x1


class Tray:
    def __init__(self, icon_path, on_open, on_exit, tooltip="SysPulse"):
        self.icon_path = icon_path
        self.on_open = on_open
        self.on_exit = on_exit
        self.tooltip = tooltip
        self.hwnd = None
        self.hicon = None
        self._ready = threading.Event()
        self._added = False
        self._thread = None

    # ---- ciclo de vida ------------------------------------------------------------
    def start(self):
        self._thread = threading.Thread(target=self._run, name="tray", daemon=True)
        self._thread.start()
        self._ready.wait(5)
        return self.hwnd is not None

    def stop(self):
        if self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd, WM_QUIT_TRAY, 0, 0)
            except Exception:
                pass

    def notify(self, title, text):
        """Balão do Windows saindo do ícone (some sozinho)."""
        if not (self.hwnd and self._added):
            return
        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, (
                self.hwnd, 0, win32gui.NIF_INFO, WM_TRAY, self.hicon, self.tooltip,
                text[:255], 10, title[:63], NIIF_INFO))
        except Exception:
            pass

    # ---- thread da bandeja ----------------------------------------------------------
    def _run(self):
        try:
            hinst = win32api.GetModuleHandle(None)
            wc = win32gui.WNDCLASS()
            wc.hInstance = hinst
            wc.lpszClassName = CLASS_NAME
            wc.lpfnWndProc = self._wndproc
            try:
                win32gui.RegisterClass(wc)
            except win32gui.error:
                pass  # já registrada (reinício do ícone no mesmo processo)
            self.hwnd = win32gui.CreateWindow(CLASS_NAME, "SysPulse tray", 0, 0, 0, 0, 0, 0, 0, hinst, None)
            self._msg_taskbar = win32gui.RegisterWindowMessage("TaskbarCreated")
            # deixa uma instância com outro nível de integridade (não elevada) pedir "mostrar"
            try:
                import ctypes
                ctypes.windll.user32.ChangeWindowMessageFilterEx(self.hwnd, WM_SHOW, 1, None)
                ctypes.windll.user32.ChangeWindowMessageFilterEx(self.hwnd, self._msg_taskbar, 1, None)
            except Exception:
                pass
            self.hicon = self._load_icon(hinst)
            self._add()
        except Exception:
            self.hwnd = None
        finally:
            self._ready.set()
        if self.hwnd:
            win32gui.PumpMessages()

    def _load_icon(self, hinst):
        try:
            if self.icon_path and os.path.exists(self.icon_path):
                return win32gui.LoadImage(hinst, self.icon_path, win32con.IMAGE_ICON, 0, 0,
                                          win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE)
        except Exception:
            pass
        return win32gui.LoadIcon(0, win32con.IDI_APPLICATION)

    def _add(self):
        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, (
                self.hwnd, 0, win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP,
                WM_TRAY, self.hicon, self.tooltip))
            self._added = True
        except Exception:
            self._added = False

    def _remove(self):
        if self._added:
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (self.hwnd, 0))
            except Exception:
                pass
            self._added = False

    def _menu(self):
        m = win32gui.CreatePopupMenu()
        win32gui.AppendMenu(m, win32con.MF_STRING, ID_OPEN, "Abrir SysPulse")
        win32gui.AppendMenu(m, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(m, win32con.MF_STRING, ID_EXIT, "Sair (desliga o timer 0,5 ms)")
        win32gui.SetMenuDefaultItem(m, ID_OPEN, False)
        x, y = win32gui.GetCursorPos()
        win32gui.SetForegroundWindow(self.hwnd)  # sem isso o menu não fecha ao clicar fora
        win32gui.TrackPopupMenu(m, win32con.TPM_LEFTALIGN | win32con.TPM_RIGHTBUTTON, x, y, 0, self.hwnd, None)
        win32gui.PostMessage(self.hwnd, win32con.WM_NULL, 0, 0)
        win32gui.DestroyMenu(m)

    def _fire(self, fn):
        threading.Thread(target=self._safe, args=(fn,), daemon=True).start()

    @staticmethod
    def _safe(fn):
        try:
            fn()
        except Exception:
            pass

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY:
            if lparam in (win32con.WM_LBUTTONUP, win32con.WM_LBUTTONDBLCLK):
                self._fire(self.on_open)
            elif lparam == win32con.WM_RBUTTONUP:
                self._menu()
            return 0
        if msg == WM_SHOW:
            self._fire(self.on_open)
            return 0
        if msg == win32con.WM_COMMAND:
            cmd = win32api.LOWORD(wparam)
            if cmd == ID_OPEN:
                self._fire(self.on_open)
            elif cmd == ID_EXIT:
                self._fire(self.on_exit)
            return 0
        if msg == getattr(self, "_msg_taskbar", -1):
            self._added = False
            self._add()  # o Explorer reiniciou: recoloca o ícone
            return 0
        if msg == WM_QUIT_TRAY:
            self._remove()
            win32gui.DestroyWindow(hwnd)
            return 0
        if msg == win32con.WM_DESTROY:
            self._remove()
            win32gui.PostQuitMessage(0)
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)


def show_existing() -> bool:
    """Se outra instância tem o ícone na bandeja, pede para ela mostrar a janela."""
    try:
        hwnd = win32gui.FindWindow(CLASS_NAME, None)
        if hwnd:
            win32gui.PostMessage(hwnd, WM_SHOW, 0, 0)
            return True
    except Exception:
        pass
    return False

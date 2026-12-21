# SysPulse — notas para o executável congelado (PyInstaller)

O build (`build_exe.bat` → `SysPulse.spec`) gera `dist/SysPulse/SysPulse.exe` em modo
**onedir** com `uac_admin=True`: o manifesto do exe tem
`requestedExecutionLevel level="requireAdministrator"`, então o **próprio Windows**
mostra o UAC ao abrir o exe. Não é preciso (nem desejável) que o Python se re-eleve.

## O problema

Quando congelado, `sys.executable` **é o próprio `SysPulse.exe`**, não `python.exe`.
Dois trechos assumem Python instalado e passam `app.py` como argumento:

1. `app.py` → `_elevate()` monta `pythonw.exe "…\app.py" --elevated`.
   No exe isso viraria `SysPulse.exe "…\_internal\app.py" --elevated` — o argumento é
   ignorado pelo bootloader, mas o fluxo é inútil: o exe já abre elevado por causa do
   manifesto. Se o usuário cancelar o UAC, o Windows nem inicia o processo, então o
   fallback "segue como usuário padrão" nunca acontece no exe.
2. `backend.py` → `Api.relaunch_as_admin()` faz o mesmo (`sys.executable.replace("python.exe","pythonw.exe")`
   + `"…\app.py"`). No exe, `sys.executable` não contém `python.exe`, então o replace
   não muda nada; passar `app.py` é inofensivo mas errado.

Detecção padrão: `getattr(sys, "frozen", False)` é `True` dentro do exe
(PyInstaller também define `sys._MEIPASS` = pasta `_internal`).

Observação: `HERE = os.path.dirname(os.path.abspath(__file__))` em `app.py` continua
correto no exe — o PyInstaller define `__file__ = <_internal>/app.py`, e a pasta `ui/`
é copiada para `_internal/ui/`, logo `os.path.join(HERE, "ui", "index.html")` resolve.
Nada a mudar aí.

## Mudança 1 — `app.py`

```python
FROZEN = bool(getattr(sys, "frozen", False))


def _elevate() -> bool:
    """Reinicia este script com privilégios de administrador. True se o pedido foi aceito."""
    if FROZEN:
        # exe congelado: relança o próprio executável (sem app.py como argumento)
        exe = sys.executable
        args = " ".join([a for a in sys.argv[1:] if a != "--elevated"] + ["--elevated"])
    else:
        script = os.path.join(HERE, "app.py")
        exe = sys.executable
        pyw = exe.replace("python.exe", "pythonw.exe")
        if os.path.exists(pyw):
            exe = pyw
        args = " ".join([f'"{script}"'] + [a for a in sys.argv[1:] if a != "--elevated"] + ["--elevated"])
    r = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, args, HERE, 1)
    return r > 32


def main():
    # No exe, uac_admin=True (manifesto requireAdministrator) já elevou: pula _elevate().
    if not FROZEN and "--no-elevate" not in sys.argv and not _is_admin():
        if _elevate():
            return  # a instância elevada assume
        # UAC cancelado: segue como usuário padrão
    ...
```

Resumo: adiciona `FROZEN`, ramo `if FROZEN:` em `_elevate()` (usa `sys.executable`
sem `app.py`) e `not FROZEN and` na condição de `main()`.

## Mudança 2 — `backend.py` (`Api.relaunch_as_admin`)

```python
    def relaunch_as_admin(self):
        try:
            if getattr(sys, "frozen", False):
                # exe congelado (PyInstaller): relança o próprio SysPulse.exe
                exe, args = sys.executable, ""
            else:
                script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
                exe = sys.executable.replace("python.exe", "pythonw.exe")
                if not os.path.exists(exe):
                    exe = sys.executable
                args = f'"{script}"'
            r = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, args, None, 1)
            if r > 32:
                threading.Timer(0.5, lambda: self.window and self.window.destroy()).start()
                return {"ok": True, "msg": "Reiniciando como administrador..."}
            return {"ok": False, "msg": "Elevação cancelada."}
        except Exception as e:
            return {"ok": False, "msg": str(e)}
```

(Com `requireAdministrator` no manifesto o botão "reabrir como admin" quase nunca será
necessário no exe — o processo já nasce elevado — mas assim ele funciona se for usado.)

## Lembretes de build

- A pasta `ui/` é copiada **no momento do build**. Rode `build_exe.bat` de novo sempre
  que `ui/index.html`, `styles.css` ou `app.js` mudarem (ou após criá-los).
- Distribua a pasta `dist/SysPulse/` inteira (exe + `_internal/`). Precisa do
  WebView2 Runtime (já vem no Windows 10/11 atualizados) e do .NET Framework 4.x
  (pythonnet/WinForms) na máquina de destino.
- Para testar a build sem UAC não há como: o manifesto exige admin. Use
  `python app.py --no-elevate` no código-fonte para testar como usuário comum.

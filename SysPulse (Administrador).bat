@echo off
rem SysPulse - inicia o app elevado (um unico prompt do UAC), sem deixar console aberto.
rem Defina SYSPULSE_DRYRUN=1 para apenas mostrar o comando (teste).
setlocal
set "SP_DIR=%~dp0"
cd /d "%SP_DIR%"
rem ---- localiza pythonw.exe (sem console); fallback: python.exe ----
set "SP_PY="
for %%I in (pythonw.exe) do if not defined SP_PY set "SP_PY=%%~$PATH:I"
if not defined SP_PY for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if exist "%%~D\pythonw.exe" set "SP_PY=%%~D\pythonw.exe"
if not defined SP_PY for /d %%D in ("%ProgramFiles%\Python3*") do if exist "%%~D\pythonw.exe" set "SP_PY=%%~D\pythonw.exe"
if not defined SP_PY for %%I in (python.exe) do if not defined SP_PY set "SP_PY=%%~$PATH:I"
if not defined SP_PY (
    echo [SysPulse] Python nao foi encontrado.
    echo Instale o Python 3.10+ em https://www.python.org/downloads/ marcando "Add python.exe to PATH"
    echo e depois execute instalar_dependencias.bat
    pause
    exit /b 1
)
rem ---- confere dependencias (pythonw devolve so o codigo de saida) ----
"%SP_PY%" -c "import psutil, webview, win32api" 2>nul
if errorlevel 1 (
    echo [SysPulse] Dependencias ausentes ^(psutil, pywebview, pywin32^).
    choice /c SN /n /m "Instalar agora? [S/N] "
    if errorlevel 2 exit /b 1
    "%SP_PY%" -m pip install -r "%SP_DIR%requirements.txt"
    if errorlevel 1 (
        echo [SysPulse] Falha ao instalar. Rode instalar_dependencias.bat manualmente.
        pause
        exit /b 1
    )
)

rem Caminhos sao passados por variaveis de ambiente para evitar problemas de aspas.
set "SP_APP=%SP_DIR%app.py"
set "SP_PS=try { Start-Process -FilePath $env:SP_PY -ArgumentList ([char]34 + $env:SP_APP + [char]34) -WorkingDirectory $env:SP_DIR -Verb RunAs -ErrorAction Stop; exit 0 } catch { exit 1 }"
if defined SYSPULSE_DRYRUN (
    echo [dry-run] powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "%SP_PS%"
    echo [dry-run] SP_PY=%SP_PY%
    echo [dry-run] SP_APP=%SP_APP%
    exit /b 0
)
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "%SP_PS%"
if errorlevel 1 (
    echo [SysPulse] Elevacao cancelada pelo usuario.
    timeout /t 3 >nul
    exit /b 1
)
endlocal
exit /b 0

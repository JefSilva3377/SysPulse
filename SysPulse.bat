@echo off
rem SysPulse - inicia o app sem janela de console.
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

if defined SYSPULSE_DRYRUN (
    echo [dry-run] start "" "%SP_PY%" "%SP_DIR%app.py"
    exit /b 0
)
start "" "%SP_PY%" "%SP_DIR%app.py"
endlocal
exit /b 0

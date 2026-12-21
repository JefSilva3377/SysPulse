@echo off
rem SysPulse - instala as dependencias Python (psutil, pywebview, pywin32).
setlocal
set "SP_DIR=%~dp0"
cd /d "%SP_DIR%"
set "SP_PY="
for %%I in (python.exe) do if not defined SP_PY set "SP_PY=%%~$PATH:I"
if not defined SP_PY for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if exist "%%~D\python.exe" set "SP_PY=%%~D\python.exe"
if not defined SP_PY (
    where py >nul 2>&1 && set "SP_PY=py -3"
)
if not defined SP_PY (
    echo [SysPulse] Python nao foi encontrado. Instale o Python 3.10+ em https://www.python.org/downloads/
    echo marcando a opcao "Add python.exe to PATH".
    pause
    exit /b 1
)
echo [SysPulse] Usando: %SP_PY%
echo.
if defined SYSPULSE_DRYRUN (
    echo [dry-run] %SP_PY% -m pip install -r "%SP_DIR%requirements.txt"
    exit /b 0
)
%SP_PY% -m pip install --upgrade pip
%SP_PY% -m pip install -r "%SP_DIR%requirements.txt"
if errorlevel 1 (
    echo.
    echo [SysPulse] Falha na instalacao. Verifique sua conexao e tente novamente.
    pause
    exit /b 1
)
echo.
echo [SysPulse] Dependencias instaladas com sucesso. Agora execute SysPulse.bat
pause
endlocal
exit /b 0

@echo off
rem SysPulse - executa o script PowerShell que cria os atalhos na Area de Trabalho.
setlocal
set "SP_DIR=%~dp0"
if defined SYSPULSE_DRYRUN (
    echo [dry-run] powershell -NoProfile -ExecutionPolicy Bypass -File "%SP_DIR%Criar atalho na Area de Trabalho.ps1"
    exit /b 0
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%SP_DIR%Criar atalho na Area de Trabalho.ps1"
echo.
pause
endlocal

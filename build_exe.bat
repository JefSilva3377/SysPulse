@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ================================================
echo   SysPulse - build do executavel (PyInstaller)
echo ================================================
echo.

python -c "import PyInstaller" 2>nul || (
    echo [i] PyInstaller nao encontrado. Instalando...
    python -m pip install pyinstaller || goto :fail
)

echo [i] Compilando (onedir)...
python -m PyInstaller --noconfirm --clean SysPulse.spec || goto :fail

echo.
if exist "dist\SysPulse\SysPulse.exe" (
    echo ================================================
    echo   Build concluido!
    echo   Executavel: %~dp0dist\SysPulse\SysPulse.exe
    echo   Distribua a pasta inteira: %~dp0dist\SysPulse\
    echo   ^(o exe pede UAC sozinho - roda como administrador^)
    echo ================================================
) else (
    echo [!] O build terminou mas dist\SysPulse\SysPulse.exe nao foi encontrado.
)
echo.
pause
exit /b 0

:fail
echo.
echo [X] Falha no build. Veja as mensagens acima.
pause
exit /b 1

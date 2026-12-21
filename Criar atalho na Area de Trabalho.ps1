# SysPulse - cria atalhos "SysPulse" e "SysPulse (Admin)" na Área de Trabalho.
# Uso: clique duplo em "Criar atalho na Area de Trabalho.bat" (ou: powershell -ExecutionPolicy Bypass -File <este arquivo>)
$ErrorActionPreference = 'Stop'

$here    = Split-Path -Parent $MyInvocation.MyCommand.Path
$desktop = [Environment]::GetFolderPath('Desktop')
$appPy   = Join-Path $here 'app.py'
$adminBat = Join-Path $here 'SysPulse (Administrador).bat'

if (-not (Test-Path $appPy)) { Write-Host "[SysPulse] app.py não encontrado em $here" -ForegroundColor Red; exit 1 }

# ---- localiza pythonw.exe (sem console); fallback: python.exe
$pyw = $null
$cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
if ($cmd) { $pyw = $cmd.Source }
if (-not $pyw) {
    $cand = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\pythonw.exe" -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending | Select-Object -First 1
    if ($cand) { $pyw = $cand.FullName }
}
if (-not $pyw) {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { $pyw = $cmd.Source }
}
if (-not $pyw) {
    Write-Host "[SysPulse] Python não encontrado. Instale o Python 3.10+ e rode instalar_dependencias.bat" -ForegroundColor Red
    exit 1
}

# ---- ícone: usa um .ico do app se existir, senão o ícone do Gerenciador de Tarefas
$icon = $null
foreach ($c in @((Join-Path $here 'ui\icon.ico'), (Join-Path $here 'icon.ico'), (Join-Path $here 'SysPulse.ico'))) {
    if (Test-Path $c) { $icon = "$c,0"; break }
}
if (-not $icon) { $icon = "$env:SystemRoot\System32\taskmgr.exe,0" }

$wsh = New-Object -ComObject WScript.Shell

# ---- atalho normal
$lnkPath = Join-Path $desktop 'SysPulse.lnk'
$lnk = $wsh.CreateShortcut($lnkPath)
$lnk.TargetPath       = $pyw
$lnk.Arguments        = '"' + $appPy + '"'
$lnk.WorkingDirectory = $here
$lnk.IconLocation     = $icon
$lnk.Description      = 'SysPulse - Monitor e otimizador do sistema'
$lnk.Save()
Write-Host "[OK] $lnkPath" -ForegroundColor Green
Write-Host "     -> $pyw `"$appPy`""

# ---- atalho administrador (o .bat já se eleva via UAC)
if (Test-Path $adminBat) {
    $lnkPath2 = Join-Path $desktop 'SysPulse (Admin).lnk'
    $lnk2 = $wsh.CreateShortcut($lnkPath2)
    $lnk2.TargetPath       = $adminBat
    $lnk2.WorkingDirectory = $here
    $lnk2.IconLocation     = $icon
    $lnk2.Description      = 'SysPulse como administrador (Prefetch, Windows\Temp, serviços, standby list)'
    $lnk2.WindowStyle      = 7   # minimizado: a janela do .bat some na hora
    $lnk2.Save()
    Write-Host "[OK] $lnkPath2" -ForegroundColor Green
} else {
    Write-Host "[aviso] 'SysPulse (Administrador).bat' não encontrado; atalho Admin não criado." -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Atalhos criados na Área de Trabalho." -ForegroundColor Cyan

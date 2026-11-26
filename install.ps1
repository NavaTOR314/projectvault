# Установка Базы (сейф доступов, проекты, ядро оркестраторов). Запуск: powershell -ExecutionPolicy Bypass -File install.ps1
# Повторный запуск безопасен (обновляет то, что уже установлено).
$ErrorActionPreference = 'Stop'
$App = $PSScriptRoot
$Venv = Join-Path $App '.venv'
$Py = Join-Path $Venv 'Scripts\python.exe'
$Pyw = Join-Path $Venv 'Scripts\pythonw.exe'
$Bin = Join-Path $App 'bin'

Write-Host 'База — установка' -ForegroundColor Cyan

# 1. Python-окружение
if (-not (Test-Path $Py)) {
    $sys = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
    if (-not (Test-Path $sys)) { $sys = (Get-Command python -ErrorAction Stop).Source }
    & $sys -m venv $Venv
}
& $Py -m pip install --disable-pip-version-check -q -r (Join-Path $App 'requirements.txt')
Write-Host '  Python-окружение готово'

# 2. Команда vault в PATH пользователя
$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if (-not (($userPath -split ';') -contains $Bin)) {
    $newPath = if ($userPath) { "$userPath;$Bin" } else { $Bin }
    [Environment]::SetEnvironmentVariable('Path', $newPath, 'User')
    Write-Host "  Команда vault добавлена в PATH (заработает в новых окнах терминала)"
} else { Write-Host '  Команда vault уже в PATH' }

# 3. Ярлык на рабочем столе
$desktop = [Environment]::GetFolderPath('Desktop')
$lnk = Join-Path $desktop 'База.lnk'
$old = Join-Path $desktop 'Сейф проектов.lnk'  # прежнее название ярлыка
if (Test-Path $old) { Remove-Item $old }
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($lnk)
$sc.TargetPath = $Pyw
$sc.Arguments = "`"$(Join-Path $App 'vault.py')`" ui"
$sc.WorkingDirectory = $App
$sc.IconLocation = "$env:SystemRoot\System32\imageres.dll,54"
$sc.Description = 'База — проекты, доступы клиентов, ядро оркестраторов'
$sc.Save()
Write-Host "  Ярлык: $lnk"

# 4. Защита в Claude Code
& $Py (Join-Path $App 'setup_claude.py') $Py
Write-Host ''
Write-Host 'Готово. Откройте ярлык «База» на рабочем столе и создайте мастер-пароль.' -ForegroundColor Green

# Corre `deal-radar sync` y guarda la salida en logs\sync.log. Lo invoca el Programador de tareas.
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
# Python escribe UTF-8 y PowerShell lo lee como UTF-8 (si no, los acentos salen rotos en el log).
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
New-Item -ItemType Directory -Force logs | Out-Null
"=== $(Get-Date -Format 's') ===" | Out-File logs\sync.log -Append -Encoding utf8
& "$env:USERPROFILE\.local\bin\uv.exe" run deal-radar sync *>&1 | Out-File logs\sync.log -Append -Encoding utf8
exit $LASTEXITCODE

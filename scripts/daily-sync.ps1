# Corre `deal-radar sync` y guarda la salida en logs\sync.log. Lo invoca el Programador de tareas.
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
New-Item -ItemType Directory -Force logs | Out-Null
"=== $(Get-Date -Format 's') ===" | Out-File logs\sync.log -Append -Encoding utf8
& "$env:USERPROFILE\.local\bin\uv.exe" run deal-radar sync *>&1 | Out-File logs\sync.log -Append -Encoding utf8
exit $LASTEXITCODE

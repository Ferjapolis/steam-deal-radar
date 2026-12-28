# scripts

Utilidades que no son parte del paquete `deal_radar`. Volver al [README principal](../README.md).

| Archivo | Para qué sirve |
|---|---|
| [daily-sync.ps1](daily-sync.ps1) | Corre `deal-radar sync` y agrega la salida a `logs/sync.log`; es lo que ejecuta la tarea programada de Windows. |
| [demo_data.py](demo_data.py) | Crea `demo/` con una base de **datos inventados** (Ana, Beto, Carla y Dani) para probar la web y sacar capturas sin exponer datos reales. |

## Sync diario (Windows)

[daily-sync.ps1](daily-sync.ps1) corre `deal-radar sync` y agrega la salida a `logs/sync.log`. Se registra en el Programador de tareas (todos los días 16:00, justo después de que Steam cambia las ofertas, ~15:00 en Argentina; si la PC estaba apagada corre al encender):

```powershell
$a = New-ScheduledTaskAction -Execute powershell.exe -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PWD\scripts\daily-sync.ps1`"" -WorkingDirectory $PWD
$t = New-ScheduledTaskTrigger -Daily -At 4:00PM
$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName deal-radar-sync -Action $a -Trigger $t -Settings $s
```

Cada corrida suma una foto del precio: con el tiempo es tu propio historial de Steam Argentina. Si ya bajaste SteamCozy con `datasets fetch` (ver [Datasets públicos](../data/README.md#datasets-públicos)), el `sync` también le hace `git pull` y, si trajo corridas nuevas, lo reimporta (~1 minuto); si el clon no está, lo salta (no baja 1,7 GB por su cuenta) y si falla, avisa y sigue. Para quitarla: `Unregister-ScheduledTask deal-radar-sync`.

## Demo con datos inventados

```bash
uv run python scripts/demo_data.py demo    # crea demo/ (git la ignora) con su .env, family.toml y base
cd demo
uv run --project .. deal-radar web         # http://127.0.0.1:9730 con la familia ficticia
```

Las capturas de [docs/](../docs/README.md) salen de ahí. **Nunca saques capturas de tu base real**: el repo es público.

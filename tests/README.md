# tests

Volver al [README principal](../README.md).

```bash
uv run pytest
```

Los tests mockean Steam e ITAD (no hacen red) e incluyen un recorrido completo `sync` → `sync` incremental → `report`.

| Archivo | Qué cubre |
|---|---|
| `test_budget.py` | Gasto por trimestre: pesos a dólares, trimestres vacíos como cero, lectura fijo / variable / irregular y parte en estacionales. |
| `test_backtest.py` | Validación de los perfiles contra lo ya jugado: AUC, cuartos y corte por fecha. |
| `test_analysis.py`, `test_history.py` | El modelo de proyección y la evolución entre syncs. |
| `test_clients_and_e2e.py` | Clientes de Steam e ITAD con `httpx.MockTransport` y el recorrido completo. |
| `test_sync_dedupe.py` | Que el sync no repita consultas de juegos que ya tiene. |
| `test_purchases*.py`, `test_invested.py` | Historial de compras (HTML y planilla), conversión a pesos y lo invertido. |
| `test_fx.py` | Cotización del dólar. |
| `test_dlc.py` | Emparejado de DLC con su juego base. |
| `test_datasets.py` | Importadores de datasets públicos. |
| `test_webapp.py` | Servidor web y acciones de Ajustes. |

Los datos de los tests son inventados (IDs, alias y montos): no pongas ahí un SteamID, alias o compra real.

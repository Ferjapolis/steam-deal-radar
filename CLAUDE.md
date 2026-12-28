# steam-deal-radar: contexto para Claude

Guía para quien (persona o Claude) trabaje en este repo. El detalle de uso está en [README.md](README.md) y en el README de cada carpeta ([data/](data/README.md), [scripts/](scripts/README.md), [src/deal_radar/](src/deal_radar/README.md), [web/](src/deal_radar/web/README.md), [tests/](tests/README.md), [docs/](docs/README.md)); acá va la idea, cómo está armado y lo que conviene saber antes de tocar nada. Idioma del proyecto: **español rioplatense** (código en inglés, textos, mensajes y commits en español).

## La idea

Un grupo familiar comparte juegos de Steam (Préstamo familiar) y quiere **gastar menos y no comprar dos veces lo mismo**. La herramienta cruza, por juego:

- la **wishlist de cada integrante** y su **biblioteca** (con horas jugadas),
- el **historial de precios** y las **ofertas estacionales** de Steam,
- el **historial de compras** de cada persona (gasto real, en USD y en pesos al dólar del día),
- fichas, reseñas, mínimos históricos de otras fuentes y datasets públicos,

y responde preguntas como: *¿conviene comprar ya, esperar a la próxima estacional o es difícil que baje? ¿Alguien del grupo ya lo tiene y se puede prestar? ¿Qué se compró bien y qué no se jugó? ¿Quién aporta y quién aprovecha más?* Todo corre **en local**, sin servidor propio ni cuentas: una base DuckDB, un CLI y una web que se sirve en la misma PC (o en la LAN).

## Cómo está armado

Python 3.12, [uv](https://docs.astral.sh/uv/), DuckDB, httpx, rich, openpyxl. Paquete en `src/deal_radar/`:

| Módulo | Qué hace |
|---|---|
| `cli.py` | Punto de entrada (`deal-radar ...`) y la orquestación: `sync`, `report`, `web`, `pdf`, `purchases`, `invested`, `import-purchases`, `gift`, `datasets`, `calendar`. Aquí se arma el payload de la web (`_build_web`). |
| `db.py` | Esquema DuckDB y la clase `Store` (todas las consultas). Una sola base: `data/deal_radar.duckdb`. |
| `steam.py`, `itad.py`, `cheapshark.py`, `ggdeals.py`, `fx.py` | Clientes de datos: Steam (wishlist, biblioteca, fichas, reseñas, nombres), IsThereAnyDeal (hoy suspendido), CheapShark, GG.deals y cotización del dólar. |
| `analysis.py`, `history.py`, `calendar.py` | El modelo de proyección (veredictos COMPRAR/ESPERAR/DIFÍCIL), la evolución entre syncs y las ofertas estacionales (`data/sales_calendar.csv`). |
| `profiles.py` | Alta de integrantes: resuelve alias/SteamID64 con steamid.io (HTML, sin API; cae a Steam si cambia) y chequea wishlist/biblioteca antes de agregar. |
| `family.py`, `playtime.py`, `achievements.py`, `dlc.py` | Grupo familiar (cobertura por Préstamo familiar, sagas, interés), horas y costo por hora, logros internos y emparejado de DLC con su juego base. |
| `purchases.py`, `purchases_import.py`, `purchases_fx.py`, `invested.py` | Historial de compras (HTML de Steam o planilla `.xlsx`), regalos, conversión a pesos y reporte de lo invertido. |
| `datasets.py` | Importadores de datasets públicos (Hugging Face, Mendeley) a `dataset_catalog` y `dataset_prices`. Cada formato está comentado ahí. |
| `web/index.html`, `web/__init__.py`, `webapp.py` | La web: un único HTML con JS puro y SVG hechos a mano (sin frameworks ni build), el generador de `data.json` y el servidor con las acciones de Ajustes. |
| `report.py`, `pdf.py` | Salidas de texto/CSV y el PDF para compartir. |

Flujo de datos: `sync` baja y guarda todo en DuckDB → `_build_web` calcula el payload → `reports/web/data.json` + `index.html` → el navegador pinta. Cada `sync` suma una "foto" (precios, biblioteca, wishlist), y de esas fotos sale la pestaña Evolución.

## Comandos

```bash
uv sync                                  # entorno + dependencias
uv run pytest -q                         # tests (no hacen red)
uv run deal-radar sync                   # baja wishlist, bibliotecas, fichas, reseñas, precios
uv run deal-radar web --lan --no-open    # web en http://127.0.0.1:9730 (y en la LAN)
uv run deal-radar datasets               # estado de los datasets públicos
```

**Demo y capturas:** `uv run python scripts/demo_data.py demo` crea `demo/` (ignorada por git) con una base de **datos inventados** (Ana, Beto, Carla y Dani) y su `.env`/`family.toml`; `cd demo` y `deal-radar web` la muestra. Las capturas de `docs/screenshots/` salen de ahí (Edge sin interfaz, una por pestaña, ventana de 1560 px). **Nunca sacar capturas de la base real: el repo es público.**

En Windows, si `uv run` no está disponible: `PYTHONPATH=src .venv/Scripts/python.exe -m pytest -q -p no:cacheprovider`. No hay `__main__`: para lanzar la web desde un script, `from deal_radar.cli import main` con `sys.argv`.

## Reglas que no se negocian

- **Nada personal a git.** Es un repo **público**. No van `.env`, `family.toml` (SteamID64 de cada integrante), la base, `data/purchases/` (historial de compras con datos de pago), `reports/`, `logs/` ni `data/datasets/`: están en `.gitignore`. Los tests y `family.example.toml` usan IDs, alias y montos **inventados**; no pongas ahí un SteamID, alias o compra real. Antes de commitear: `git status` y `git diff --cached`.
- **Claves y token:** nunca leer ni imprimir `.env`; para saber si una clave está cargada se usa `Settings.from_env(...)` y se mira un booleano. El código de administrador de `web --lan` se imprime en el log al arrancar: no se copia a chats, commits ni issues.
- **Steam no entrega todo:** no hay API de compras, reembolsos ni DLC por biblioteca. Por eso el historial lo guarda la persona (HTML o `.xlsx`, **fuera del repo**) y los DLC se reconocen por nombre. Si algo no se puede saber, la web lo dice en vez de inventarlo.
- **Solo commitear cuando lo pida el usuario**; los mensajes de commit van en español, con el pie `Co-Authored-By` que corresponda. No se hace `push --force` ni se reescribe historial sin pedirlo.

## Convenciones y trampas conocidas

- **Fuente de precios:** ITAD cerró el registro de apps nuevas (reabre ~1T 2027). Sin `ITAD_API_KEY` el sistema usa fotos de la tienda de Steam + mínimos de GG.deals/CheapShark/Mendeley. Un mínimo histórico es de EE. UU. y se traslada a la tienda local **por proporción**, nunca comparando precios.
- **DuckDB admite un solo escritor:** no se puede abrir la base mientras corre un `sync` o la web. Si algo falla con "database locked", hay un proceso vivo.
- **Límites de Steam:** `appdetails` corta tras ~900 consultas seguidas (por eso las fichas viejas se completan de a 150 por sync) y CheapShark limita a 300 por día. No reintentar en bucle.
- **Final de línea:** el árbol de trabajo está en CRLF (`autocrlf`) y el repo guarda LF. Los scripts que editan archivos normalizan a LF, hacen el reemplazo con `assert` de unicidad y restauran CRLF; con `sed` sobre una sola línea alcanza.
- **La web es un solo archivo.** Para sumar una pestaña: una entrada en `NAV` de `web/index.html` y su dato en `_build_web`. Montos y fechas con el mismo formato en todas (`US$1.234,56`, `$1.234`, `12,5 h`, `07/01/2024`); el integrante elegido se mantiene entre pestañas y cada persona conserva su color. Gráficos: una escala, barras finas, leyenda y tooltip, y paleta validada (ver la skill `dataviz`).
- **Sumar un dataset:** `Source` en `SOURCES`, función `import_<fuente>` que borra y reescribe sus filas, alta en `IMPORTERS`, y un test con un archivo mínimo. Si aporta precios, hay que enchufarlo donde se arman los mínimos (hoy nombrado `mendeley`).
- **Tests:** mockean Steam e ITAD con `httpx.MockTransport`; no hacen red. Todo cambio de lógica lleva su test; hoy son ~120.

## Dónde mirar según la tarea

- *Un veredicto o proyección raro* → `analysis.py` y `cli.py` (`_known_lows`).
- *Algo mal en una pestaña* → `web/index.html` (render) y `_build_web` en `cli.py` (datos).
- *Una compra mal asignada, un regalo o un DLC* → `purchases.py`, `purchases_fx.py`, `dlc.py`.
- *Datos que no cargan tras un `sync`* → `steam.py`, `db.py` y el log de la corrida.

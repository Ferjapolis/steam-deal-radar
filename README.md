# steam-deal-radar

Cruza tu **wishlist de Steam** con el **historial de descuentos** de cada juego y el **calendario de ofertas estacionales**, y te dice para cada título: *comprar ya*, *esperar a tal oferta (y a qué precio)* o *difícil que llegue al descuento que buscás*.

```
uv run deal-radar sync      # baja wishlist + historial (incremental)
uv run deal-radar report    # proyección por juego (+ CSV en reports/)
uv run deal-radar web       # resumen en el navegador (http://127.0.0.1:9730)
uv run deal-radar web --lan # ídem, visible desde otros dispositivos de la red
uv run deal-radar calendar  # próximas ofertas estacionales
uv run deal-radar pdf       # resumen en PDF para compartir (reports/resumen_AAAA-MM-DD.pdf)
uv run deal-radar datasets  # datasets públicos de Steam (ver «Datasets públicos»)
```

## Capturas

Capturas de la web con **datos de demostración inventados** (integrantes, bibliotecas, horas y compras ficticios; solo los títulos y portadas son de juegos reales). Se generan con [scripts/demo_data.py](scripts/demo_data.py): `uv run python scripts/demo_data.py demo` crea la base de mentira y `cd demo && uv run --project .. deal-radar web` la muestra.

**Juegos.** Lo que conviene comprar, con el detalle del juego a la derecha: reseñas, quién lo desea, quién lo tiene y su historial de precios.

![Juegos](docs/screenshots/juegos.png)

**Deseos.** Qué desea el grupo, por género y categoría, y cuánto cuesta la lista hoy descontando lo que ya cubre el Préstamo familiar.

![Deseos](docs/screenshots/deseos.png)

**Biblioteca.** Lo que tiene cada integrante, con quién más lo quiere y cuántas horas se jugaron.

![Biblioteca](docs/screenshots/biblioteca.png)

**Resumen de juego.** Horas jugadas y cómo se reparten entre integrantes.

![Resumen de juego](docs/screenshots/resumen.png)

**Compras.** Gasto por mes en dólares y en pesos al dólar de cada día de compra, ahorro contra el precio de lista y costo por hora.

![Compras](docs/screenshots/compras.png)

**Logros.** Aporte y uso cruzado entre integrantes, convertidos en logros internos.

![Logros](docs/screenshots/logros.png)

**Análisis.** Radar de perfiles, mapa de calor por género, cobertura del grupo, evolución entre syncs y más.

![Análisis](docs/screenshots/analisis.png)

**Ajustes.** Sync manual y automático, integrantes, dólar y claves, todo desde la web.

![Ajustes](docs/screenshots/ajustes.png)

## Setup

Necesitás [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
uv sync                 # crea .venv e instala el proyecto + dependencias de desarrollo
cp .env.example .env    # y completá STEAM_ID64 (e ITAD_API_KEY si tenés una)
```

- **ITAD_API_KEY**: gratis en <https://isthereanydeal.com/apps/my/> (registrás una app).
- **STEAM_ID64**: los 17 dígitos de tu cuenta (<https://steamid.io>).
- La wishlist tiene que ser **pública**: Perfil → Editar perfil → Privacidad → *Detalles del juego: Público*.
- `COUNTRY=AR` → precios de la tienda argentina (Steam cobra en US$, antes de impuestos).

## Sin clave de ITAD (fuente provisional)

El registro de aplicaciones nuevas en IsThereAnyDeal está suspendido (prevén reabrirlo en el primer trimestre de 2027). Si `ITAD_API_KEY` está vacía, `sync` guarda una foto del precio actual de la tienda de Steam (`store.steampowered.com/api/appdetails`, sin clave y sin documentación oficial) y `report` trabaja con esas fotos:

- **COMPRAR** si el descuento actual alcanza `--min-cut` **o** el precio está a ≤ 2% del mínimo histórico (GG.deals si hay clave, si no CheapShark; ver *Reseñas y otras tiendas*). Esos mínimos son de EE. UU. y los precios regionales de Steam son distintos, así que no se comparan precios: el mínimo se traslada a tu tienda con la misma proporción (mínimo ÷ precio de lista de EE. UU.).
- Una estacional cuenta para proyectar solo si corriste `sync` mientras estaba activa, y hacen falta dos.
- Si la última foto tiene más de 2 días, el juego sale como **POCOS DATOS** hasta que vuelvas a correr `sync`.

Cuando tengas la clave, completala en `.env` y corré `sync --full`: `report` pasa a usar el historial de ITAD.

## Uso

```bash
uv run deal-radar sync                # primera vez baja desde HISTORY_SINCE; después solo lo nuevo
uv run deal-radar report              # objetivo por defecto: −50%
uv run deal-radar report --min-cut 75 # más exigente
uv run deal-radar report --only COMPRAR,ESPERAR
uv run deal-radar sync --full         # re-baja todo el historial
```

### Veredictos

| Veredicto | Cuándo |
|---|---|
| **COMPRAR** | Ahora tiene ≥ el descuento objetivo, o está en su mínimo histórico (±2%). |
| **ESPERAR** | En las últimas estacionales llegó al objetivo con frecuencia ≥ 50% → te dice cuál es la próxima, el descuento esperado y el precio estimado. |
| **DIFÍCIL** | Rebaja, pero no tanto (te muestra el descuento típico y la probabilidad de llegar al objetivo en las estacionales conocidas), o directamente no rebaja. |
| **POCOS DATOS** | Juego nuevo o con menos de 2 estacionales en su historial. |
| **SIN DATOS** | IsThereAnyDeal no lo tiene. |

## Fichas de los juegos

`sync` guarda además la ficha de cada juego desde la tienda de Steam (portada, descripción, géneros, categorías, desarrollador, lanzamiento y Metacritic) en la tabla `game_details`. Se pide una sola vez por juego (los que no salieron todavía, en cada `sync`). La web las muestra y permite filtrar por género y categoría.

### DLC

La ficha de un juego trae la lista de sus DLC (`type`, `dlc` y, en un DLC, `fullgame`). `sync` guarda esa lista, pide el nombre en inglés de cada DLC (como los pone el historial de compras) y la web los muestra **bajo su juego base**: en la tarjeta (`DLC: 3 de 12`), en el detalle (quién compró cada uno, cuánto y cuándo) y, en Compras, como filas sangradas debajo del juego. Las fichas guardadas antes de este cambio se completan de a 150 por sync. Los DLC se reconocen en las compras por el nombre (igual, o igual hasta una coma o guion); ante un empate dudoso no se asigna ninguno. La casilla **Ocultar DLC** (Juegos, Biblioteca y la tabla de Compras) los saca de la vista, y el valor por hora de Análisis no los cuenta porque sus horas se juegan en el juego base. Steam no entrega los DLC en las bibliotecas: solo se sabe quién tiene cuáles por el historial de compras.

## Reseñas y otras tiendas

`sync` suma dos fuentes sin clave (si fallan, el sync sigue sin ellas):

- **Reseñas de Steam** (`IStoreBrowseService`): etiqueta, total y % positivo. Se renuevan cada 7 días.
- **GG.deals** (opcional, con `GGDEALS_API_KEY` en `.env`): **mínimo histórico en tiendas oficiales** (sin key shops), 100 juegos por consulta, se renueva cada 7 días. Gratis para uso personal, con crédito a GG.deals en la web. No soporta Argentina: se consulta la región `us` (US$). Si hay clave, su mínimo manda sobre el de CheapShark en el veredicto COMPRAR (usa además el precio de lista de EE. UU. de la tienda de Steam para trasladarlo por proporción).
- **CheapShark**: **mínimo histórico** y precio en otras tiendas (GOG, Humble, etc.), siempre en US$. Se renuevan en cada `sync` (como mucho una vez cada 20 h).

La web las muestra como chips en cada juego: reseñas (en rojo si son < 70% con ≥ 50 reseñas), mínimo histórico (verde si el precio de hoy lo iguala) y "Más barato en X" cuando otra tienda le gana a Steam. Sin clave de ITAD, el mínimo de CheapShark alimenta el veredicto COMPRAR (ver arriba); con clave se usa el historial de ITAD. Las reseñas son solo informativas.

CheapShark limita las consultas, así que se piden de a una por segundo y hasta 300 por día (el total se descuenta entre todos los syncs del día). Los juegos pendientes (o con datos más viejos) van primero, y la lista completa se arma en unos días. Si CheapShark bloquea (HTTP 429) no se reintenta ni se vuelve a consultar por 2 horas.

## Sync diario (Windows)

[scripts/daily-sync.ps1](scripts/daily-sync.ps1) corre `deal-radar sync` y agrega la salida a `logs/sync.log`. Se registra en el Programador de tareas (todos los días 16:00, justo después de que Steam cambia las ofertas, ~15:00 en Argentina; si la PC estaba apagada corre al encender):

```powershell
$a = New-ScheduledTaskAction -Execute powershell.exe -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PWD\scripts\daily-sync.ps1`"" -WorkingDirectory $PWD
$t = New-ScheduledTaskTrigger -Daily -At 4:00PM
$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName deal-radar-sync -Action $a -Trigger $t -Settings $s
```

Cada corrida suma una foto del precio: con el tiempo es tu propio historial de Steam Argentina. Si ya bajaste SteamCozy con `datasets fetch` (ver «Datasets públicos»), el `sync` también le hace `git pull` y, si trajo corridas nuevas, lo reimporta (~1 minuto); si el clon no está, lo salta (no baja 1,7 GB por su cuenta) y si falla, avisa y sigue. Para quitarla: `Unregister-ScheduledTask deal-radar-sync`.

## Historial de compras

Steam no tiene API para compras ni reembolsos, así que el programa lee la página que guardás vos (nunca pide tu usuario, contraseña ni cookies):

1. En Steam: cuenta > *Detalles de la cuenta* > *Ver historial de compras*; tocá *Cargar más transacciones* hasta que estén todas.
2. Guardala como HTML (Ctrl+S, «Página web, completa») **fuera del repo**: tiene datos de pago.
3. `uv run deal-radar purchases ruta\historial.html [--member Fer] [--csv salida.csv]`

Muestra gasto neto (compras − reembolsos) por moneda y por mes, lo más gastado por juego, los reembolsos y, con la biblioteca ya sincronizada, el **costo por hora** de lo que pagaste (los pagados y sin jugar salen primero). Los fondeos de cartera no cuentan como gasto. Entiende español e inglés; si Steam cambia la estructura de la página, avisa que no reconoció nada en vez de inventar números.

Lo gastado en USD también se muestra **en pesos al dólar de cada día de compra** (por defecto el MEP, con `--dolar tarjeta|oficial|contadoconliqui|...`, o `--dolar none` para omitirlo). Usa la serie histórica de [ArgentinaDatos](https://argentinadatos.com/), la copia queda en `data/fx_history_*.json` y los fines de semana y feriados toman la última cotización. Es una estimación: con tarjeta, el banco convierte con su propia cotización al acreditar el consumo.

**En la web:** la pestaña **Compras** usa el historial que cargó el `sync` (`data/purchases/`; si en *Ajustes → Historial de compras* ponés la ruta de un archivo, usa ese). Se elige ver todos juntos o un integrante, y muestra: neto en USD, en ARS y en pesos del momento; una sola lista por mes con el dólar MEP, los US$ y los pesos; el ahorro contra el precio de lista y los tramos de descuento (por integrante y en total); lo más gastado, costo por hora y reembolsos; y al final una tabla con un juego por fila (reseñas, fecha, descuento, ahorro y, por integrante, horas jugadas sobre lo que pagó, con el costo por hora). Los descuentos salen de las columnas de precio del historial; si re-importás el HTML con `import-purchases` se completan. A `data.json` solo llegan totales, sin medio de pago. Ojo: con `web --lan` esos totales los puede ver cualquiera de tu red, igual que el resto de la página.

**Pedidos con varios juegos y regalos:** Steam registra un carrito como una sola fila (un total y un descuento promedio), así que lo cobrado se reparte entre sus juegos según el precio de lista de hoy de cada uno (sin precio, el promedio de los demás); el descuento por juego es el del carrito, una estimación. Tampoco dice a quién se regaló: se deduce de las bibliotecas (si solo un integrante lo tiene, es suyo; si solo lo tiene quien lo compró, se lo quedó y cuenta como compra propia; si no, queda «sin asignar»). Para lo que todavía nadie tiene, anotalo con `deal-radar gift "Resident Evil 4" --to Feli` (`--clear` lo borra). Se guarda en `gifts_to` del JSON y sobrevive a re-importar el historial. Un regalo recibido entra al costo por hora de quien lo juega.

#### Un historial por integrante: `data/purchases/<steamID>.json`

Para cada persona del grupo, pasá su historial (la página de Steam guardada como HTML **o** ese mismo historial pegado en una planilla `.xlsx`; también se lee una planilla ya ordenada con una hoja por moneda, «Compras USD» y «Compras ARS», con las columnas Fecha, Juego / artículo, Tipo, Pago, Precio lista, Descuento y Total) por el importador, y después corré `sync`:

```bash
uv run deal-radar import-purchases ruta\historial.html --member Fer    # o ...\planilla.xlsx --member Feli
uv run deal-radar sync                                              # carga todos los data/purchases/*.json a la base
uv run deal-radar purchases --member Feli                           # sin archivo: usa lo que cargó el sync
uv run deal-radar invested --member Feli
```

- El importador escribe `data/purchases/<steamID>.json` (git lo ignora) con el SteamID del integrante de `family.toml`. **Sin dígitos de tarjeta** (el medio de pago queda como `cartera`, `tarjeta`, `mixto` o `clave`) y sin los nombres de a quién regalaste. Si ya había uno, deja el anterior en `.json.bak`, y frena si el nuevo tiene menos transacciones (seguro faltó «Cargar más transacciones»; `--force` lo reemplaza igual).
- La planilla se lee por los títulos de sus columnas (Fecha, Artículos, Tipo, Precio, Total y, bajo Cartera, Cambio). El «+» que una planilla se come al pegar (`=+$3.16 USD`) se recupera.
- `sync` reemplaza en la base el historial de cada integrante con su archivo (uno ilegible no pisa lo guardado). Los archivos que no se llaman como el SteamID de alguien se ignoran con un aviso.
- **Cada fila es una transacción real**: las repetidas (mismo juego, mismo monto, mismo día) no se descartan.
- También podés pasar el archivo directo (`purchases ruta`, `invested ruta`; HTML, `.xlsx` o `.json`) sin pasar por la base.

Formato del JSON (se puede editar a mano):

```json
{"member": "Feli", "steamid": "7656...", "transactions": [
  {"date": "2026-12-16", "kind": "ingame", "items": ["Counter-Strike 2"], "total": 3.96, "currency": "USD",
   "payment": "cartera", "wallet_change": -3.96},
  {"date": "2026-12-11", "kind": "refund", "items": ["Sifu"], "total": 4.74, "currency": "USD"}
]}
```

`kind`: `purchase`, `gift`, `ingame`, `refund`, `wallet` (canje de crédito: no es gasto), `market` (Mercado de la comunidad: no es gasto en juegos) u `other`. `total` va siempre en positivo; lo que resta es `kind: "refund"`. Opcionales: `type`, `payment`, `wallet_change` (con su signo), `list_price` y `discount_pct`.

### Lo invertido: compras, biblioteca y aporte a la familia

```bash
uv run deal-radar invested ruta\historial.html [--member Fer] [--dolar bolsa]
```

Genera `reports/inversion.html` (autocontenida, se abre con doble clic; git ignora `reports/`) con:

- **Todas las compras que cuentan para las métricas** (compras, regalos enviados, compras en juegos y reembolsos; los fondeos y canjes de crédito de la cartera no son gasto), con buscador y filtro por tipo, **por mes y acumulado**, en US$ y en pesos.
- **Pesos y dólares:** lo cobrado en US$ se pasa a pesos al dólar de cada día (`--dolar`: bolsa/MEP por defecto, tarjeta, oficial, blue...); lo cobrado en pesos se pasa a dólares con la misma cotización. Es una estimación: con tarjeta el banco convierte con su propia cotización.
- **Valor de la biblioteca** de cada integrante a precio de lista de hoy (tienda de Steam de tu país, de la última foto de `sync`; los juegos sin precio no suman) y cuántas veces lo invertido.
- **Aporte a la familia:** regalos enviados y el valor de lo que otros pueden jugar por tu Préstamo familiar (juegos con esa función que ningún otro integrante tiene), más lo repetido entre bibliotecas.

La página no se sirve desde la web (que puede abrirse a la red): contiene datos de pago, no la compartas. El medio de pago no se incluye.

## Grupo familiar

Para cruzar lo que desea cada integrante con lo que el grupo ya tiene:

1. Copiá `family.example.toml` a `family.toml` y completá un `[[member]]` por persona (nombre + SteamID64). Cada perfil debe tener la wishlist y *Detalles del juego* en Público.
2. Sacá una clave gratuita en <https://steamcommunity.com/dev/apikey> y ponela en `.env` como `STEAM_API_KEY` (sirve para todos los integrantes).
3. `uv run deal-radar sync` baja la wishlist y la biblioteca de cada uno; la wishlist conjunta es la que se analiza. Sin `family.toml` se usa solo `STEAM_ID64`.

La web agrega, por juego, **quién lo desea**, **quién ya lo tiene** y **cuánto juega el grupo su saga**, un orden por *interés del grupo*, filtros por integrante y un panel de sagas ("ya juegan X, les faltan Y"). Si un perfil es privado se avisa y se conserva lo guardado antes.

- **Cubierto por Préstamo familiar:** si alguien desea un juego que otro integrante ya tiene, el juego admite *Préstamo familiar* y **no** tiene modo multijugador (cooperativo, JcJ, pantalla compartida), no hace falta comprarlo: se marca como *cubierto*, no suma al costo de la lista y se lista aparte con lo que se ahorra. Con multijugador, o si no admite préstamo, se sigue sugiriendo otra copia. Quien presta no puede jugar a la vez que el prestatario.
- **Interés** = 3 por cada integrante que lo desea + hasta 5 por juegos de su saga que el grupo ya tiene + 2 si suman ≥ 20 h en la saga (1 si ≥ 5 h).
- **Saga** = la franquicia que declara Steam; si falta, el nombre sin número ni subtítulo (`Portal 2` y `Portal: Still Alive` → `portal`). Es una heurística: puede juntar de más o de menos.

## Análisis

La pestaña **Análisis** de la web (antes Historial; `#historial` sigue funcionando) tiene cuatro grupos. En **Compras** y **Deseos** el selector de integrante filtra el análisis; los otros dos miran a todo el grupo.

- **Perfiles:** un **radar** con el perfil de cada integrante (juegos, horas, deseos, aporte, aprovecha y % jugado), un **mapa de calor** de horas, juegos o deseos por género o categoría, el balance **qué se compra y qué se juega por género** (horas por juego, sin jugar y deseo contra lo que se tiene) y la **cobertura del grupo**: juegos en común entre cada par, copias repetidas y cuáles se podían compartir (un jugador y con Préstamo familiar).
- **Compras:** **¿compramos bien?** (lo pagado contra el mínimo histórico, solo para juegos con mínimo conocido), **valor por hora** (dispersión de lo pagado contra lo jugado en cuatro cuadrantes y costo por hora), **calendario de ahorro** (qué parte se compró en ofertas estacionales y con qué descuento) y **gasto en pesos y cotización** (el dólar de cada mes de compra contra el de hoy).
- **Deseos:** **presión de la lista** (costo hoy, a precio mínimo, qué conviene esperar y qué comprar ya, y cómo cambia entre syncs) y **ritmo y destino de los deseos** (agregados por año y por integrante, convertidos en compra y espera mediana).
- **Evolución:** con lo que cada `sync` fue guardando:

- **Qué cambió entre dos fechas:** elegís un sync anterior y lo compara con el último (precios que bajaron o subieron, deseos nuevos o borrados, compras detectadas, horas jugadas).
- **Deseos acumulados** por integrante y del grupo, reconstruidos con la fecha en que Steam dice que se agregó cada juego (no incluye los borrados antes del primer sync).
- **Biblioteca y horas jugadas** por integrante, un punto por sync (hace falta `STEAM_API_KEY`).
- **Deseos que se convirtieron en compra** y **los que más llevan esperando**.
- En cada juego, **Historial de precios** con las ofertas estacionales marcadas.

Cada `sync` suma un punto: cuanto más seguido lo corras, más útil es. Steam no informa cuándo se compró un juego, así que una compra se detecta en el primer sync que la ve.

## Web

`uv run deal-radar web` genera `reports/web/data.json` + `index.html` y los sirve solo en tu máquina (Ctrl+C para salir). Acepta `--min-cut`, `--lookback`, `--port` y `--no-open`. Los datos se calculan al arrancar y se rearman solos al terminar un sync hecho desde la web.

Las pestañas van agrupadas por la pregunta que responden: **Mercado** (Juegos, Deseos: qué conviene comprar), **Lo que tenemos** (Biblioteca, Resumen de juego, Compras: qué hay, cómo se usa y cuánto costó), **Entre nosotros** (Logros: aporte y uso cruzado), **Análisis** (cruces y evolución) y **Sistema** (Ajustes). Todas comparten criterios: el **integrante** elegido en una pestaña se mantiene en las demás (Juegos muestra lo que desea, Deseos sus deseos, Biblioteca y Resumen lo que tiene y juega, Compras lo que gastó); cada persona conserva su color; «en oferta hoy» es cualquier descuento vigente (igual en Deseos y en Biblioteca, mientras que el veredicto COMPRAR es el que alcanza el objetivo); y los montos, horas y fechas se muestran siempre igual (`US$1.234,56`, `$1.234`, `12,5 h`, `07/01/2024`). Sumar una vista nueva es una entrada en `NAV` de `web/index.html`.

La pestaña **Ajustes** reemplaza editar archivos a mano:

- **Sincronización:** botón "Correr sync ahora" con el registro en vivo, y **sync automático una vez al día** (por defecto a las 16:00, configurable). Corre solo mientras la web esté abierta; no repite si ya hubo un sync correcto ese día (incluido el de la tarea programada de arriba) y, si falla, reintenta cada 30 minutos hasta 3 veces. Si necesitás que corra con la web cerrada, usá la tarea programada.
- **Integrantes:** agregar (pegando el link del perfil, el alias o el SteamID64) y quitar. Edita `family.toml` y deja una copia en `family.toml.bak`. Después corré un sync para traer sus datos.
- **Ajustes:** descuento objetivo (se guarda en `data/web_settings.json`).
- **Dólar para pasar a pesos:** Steam cobra en dólares; la web muestra también el equivalente en pesos (tarjetas, detalle y costos de Deseos) con la cotización de [DolarApi.com](https://dolarapi.com/), sin clave, que se renueva cada 6 horas (`data/fx.json`). Por defecto el **dólar MEP** (el de las billeteras), precio de venta; también hay tarjeta, oficial, CCL, blue, mayorista y cripto, o "No convertir". Lo que pagás en pesos depende del medio de pago (por ejemplo, con tarjeta suma percepciones): elegí el que te represente. Es una estimación, no el monto exacto del resumen. El PDF sigue en dólares.
- **Claves de API:** se guardan en `.env` y la web nunca las vuelve a mostrar, solo si están cargadas.

Con `--lan` las acciones que cambian algo piden, desde otro dispositivo, un código de administrador que se imprime en la consola al arrancar (o el que fijes en `WEB_ADMIN_TOKEN`); desde la misma PC no hace falta. Cualquiera en tu red puede igualmente *ver* el resumen.

## Cómo proyecta

Modelo deliberadamente simple y auditable (`src/deal_radar/analysis.py`):

1. Por cada oferta estacional pasada en la que el juego ya existía, toma el **descuento máximo durante la ventana del evento**.
2. **Acierto** = ese descuento alcanzó `--min-cut`.
3. **Probabilidad** para la próxima estacional = aciertos en las últimas `--lookback` (6) estacionales, **ponderadas por recencia** (la más reciente pesa 6, la más vieja 1).
4. **Descuento esperado** = mediana de los últimos 3 descuentos estacionales > 0 (los juegos tienden a rebajar más con el tiempo, así que manda lo reciente).

Además guarda el mínimo histórico, el mejor descuento y los días con descuento en el último año (en el CSV).

## Calendario

`data/sales_calendar.csv` tiene las estacionales desde 2022. Las futuras vienen del calendario oficial de Steamworks (*Upcoming Events*); las que Valve todavía no anunció están marcadas `estimated`. Cuando Valve publique la segunda mitad de 2027, actualizá esas filas (columna `status` → `confirmed`). Las fechas pasadas conviene verificarlas contra <https://steamdb.info/sales/history/>.

Podés agregar festivales temáticos con otro `kind` (por ahora el modelo usa solo `seasonal`).

## Datos

Todo queda en DuckDB (`data/deal_radar.duckdb`), así que podés consultarlo directo:

```sql
-- duckdb data/deal_radar.duckdb
SELECT g.title, h.ts, h.price, h.cut
FROM price_history h JOIN games g USING (itad_id)
WHERE g.on_wishlist ORDER BY g.title, h.ts;
```

Tablas:

| Tabla | Qué guarda |
|---|---|
| `games`, `price_history` | wishlist de `STEAM_ID64` con el mapeo appid → id de ITAD, y los cambios de precio en Steam |
| `members` | integrantes del grupo (SteamID64 y nombre, de `family.toml`) |
| `member_wishlist`, `member_library` | wishlist y biblioteca de cada integrante (horas jugadas, últimas 2 semanas, último uso) |
| `wishlist_events`, `library_log` | cada deseo agregado o quitado y una foto de la biblioteca por sync (alimentan *Evolución*) |
| `sync_runs` | una fila por sync (fecha); de ahí salen el sync diario y las comparaciones entre fechas |
| `app_info` | nombre, franquicia y desarrollador de cada juego |
| `game_details` | ficha de Steam de cada juego (JSON): portada, géneros, categorías, DLC |
| `purchase_history` | transacciones de cada integrante, importadas de `data/purchases/` |
| `external_data` | reseñas, CheapShark, GG.deals y nombres de DLC, por juego y fuente (JSON) |
| `dataset_catalog`, `dataset_prices` | datasets públicos: ficha de cada juego y precios diarios (US$), por fuente |

## Fuentes y límites

- Wishlist: `IWishlistService/GetWishlist/v1` (API pública de Steam).
- Historial: IsThereAnyDeal API (`games/lookup/v1`, `games/history/v2`, tienda Steam = id 61). Si ITAD cambia de versión, se ajusta en `src/deal_radar/itad.py`.
- El historial de ITAD registra **cambios** de precio; un descuento de pocas horas fuera de una estacional puede no aparecer.
- Es una proyección estadística, no una garantía: los publishers cambian de política (y algunos, como Nintendo, casi no rebajan).

## Privacidad y datos personales

El repo está pensado para que **nada personal llegue a git**. Antes de subirlo o compartirlo, revisá:

- **No se versionan** (están en `.gitignore`): `.env` (claves y tu SteamID), `family.toml` y `family.toml.bak` (SteamID64 de cada integrante), `data/*.duckdb` (wishlist, bibliotecas, compras), `data/purchases/` (historial de compras de cada persona), `data/datasets/`, `data/fx.json` y `data/fx_history_*.json`, `data/web_*.json`, `logs/` y `reports/` (PDF, `inversion.html` y `data.json`, que traen montos y nombres).
- **Sí se versionan** solo ejemplos con datos inventados: `.env.example` (sin valores) y `family.example.toml` (IDs `76561190000000001`). Los tests usan IDs y perfiles de mentira; no pongas ahí un SteamID, alias o compra reales.
- **Guardá el HTML del historial de compras fuera del repo**: tiene datos de pago. El importador no guarda dígitos de tarjeta ni a quién regalaste.
- **Antes de un commit**: `git status` y `git diff --cached`. Para comprobar que algo está ignorado: `git check-ignore -v family.toml`.
- **Con `web --lan`** cualquiera en tu red puede *ver* el resumen (totales de compras incluidos); las acciones que cambian algo piden el código de administrador que se imprime al arrancar. No lo pegues en issues, chats ni commits.
- **Identidad de los commits:** git guarda en cada commit el nombre y el correo de `user.name` / `user.email`. Si el repo va a ser público y no querés exponer tu correo, configurá uno `noreply` antes de commitear (`git config user.email ...`); lo ya commiteado conserva el anterior.

## Tests

```bash
uv run pytest
```

Los tests mockean Steam e ITAD (no hacen red) e incluyen un recorrido completo `sync` → `sync` incremental → `report`.

## Datasets públicos

`deal-radar datasets` junta datasets públicos de Steam en una tabla propia de la base (`dataset_catalog`, una fila por juego y fuente), para cruzarlos con lo que ya tiene el proyecto. Los archivos van en `data/datasets/<fuente>/` y no se suben a git. Antes de usar un archivo bajado a mano conviene revisarlo: los `.zip` de Mendeley traen solo `.csv` (sin ejecutables ni rutas raras) y el importador no ejecuta nada de su contenido.

```
uv run deal-radar datasets            # estado: qué fuentes están, cuántos juegos y cuántos de la familia
uv run deal-radar datasets fetch      # baja el catálogo de Hugging Face (~190 MB) y clona o actualiza SteamCozy (~1,7 GB, necesita git)
uv run deal-radar datasets import     # normaliza lo bajado a la tabla
uv run deal-radar datasets show Hades # todo lo que se sabe de un juego, de todas las fuentes
```

### Datasets usados y dónde bajarlos

| Fuente | Qué aporta | Enlace | Descarga |
|---|---|---|---|
| **Steam Games Dataset** (FronkonGames, Hugging Face) | Catálogo de ~124.000 juegos: fecha de salida, precio de lista (US$), dueños estimados, Metacritic, reseñas, horas jugadas, géneros y categorías. Sin historial de precios. | <https://huggingface.co/datasets/FronkonGames/steam-games-dataset> | Automática: `deal-radar datasets fetch` |
| **Steam Games Dataset: player count history, price history and data about games** (Mendeley Data, DOI [10.17632/ycy3sy3vj2.1](https://doi.org/10.17632/ycy3sy3vj2.1), publicado el 17/08/2020) | Precio diario en US$ de 1.512 juegos, del 07/04/2019 al 12/08/2020, y nombre y fecha de salida de cada título. | <https://data.mendeley.com/datasets/ycy3sy3vj2/1> | Manual, desde el navegador (Mendeley bloquea la descarga automática) |

Al buscarlo en Mendeley usá el título completo o el enlace de arriba: «STEAM» también nombra a la educación (ciencia, tecnología, ingeniería, arte y matemática) y salen otros datasets que no tienen que ver.
| **steamcozy-prices** (GitHub, scos-lab; código MIT, precios de la API pública de Steam) | Precio de la tienda de EE. UU. (US$) de ~32.000 juegos, dos veces por día desde el 11/07/2026: incluye las liquidaciones de otoño y el Black Friday de 2026. Es el mínimo «desde que se mide», no el absoluto. | <https://github.com/scos-lab/steamcozy-prices> | Automática: `deal-radar datasets fetch` (`git clone`, y `git pull` para actualizar) |

Otras fuentes conocidas que **no** se importan hoy (las dos primeras son del mismo tipo que las usadas):
- [Steam Store Games (Kaggle, nikdavis)](https://www.kaggle.com/datasets/nikdavis/steam-store-games): ficha de unos 27.000 juegos, sin historial de precios. Kaggle pide iniciar sesión.
- [Steam Games Dataset (Kaggle, fronkongames)](https://www.kaggle.com/datasets/fronkongames/steam-games-dataset): la misma base que ya se baja de Hugging Face.
- [IsThereAnyDeal](https://isthereanydeal.com/): historial de precios completo y por región, pero hoy no hay claves nuevas (ver «Sin clave de ITAD»).
- SteamDB tiene el historial más completo, pero no ofrece API ni descarga masiva y no se consulta.

Los datasets son de terceros y cada uno tiene su propia licencia: revisala en la página de origen antes de redistribuir los archivos o los datos derivados (acá no se suben a git).

### Cómo importar cada fuente

Los archivos van en `data/datasets/<fuente>/` (junto a la base; git la ignora). `datasets import` se puede repetir sin duplicar nada: cada fuente borra sus filas y las vuelve a escribir, y una fuente sin archivo se informa como «sin importar» sin tocar lo ya cargado. El formato exacto que espera cada importador está comentado en [datasets.py](src/deal_radar/datasets.py).

**1. Hugging Face (automática).** Catálogo de FronkonGames de ~124.000 juegos: fecha de salida, precio de lista, dueños estimados, Metacritic, reseñas, horas promedio y géneros.

```bash
uv run deal-radar datasets fetch     # baja games.parquet (~190 MB) a data/datasets/huggingface-fronkon/
uv run deal-radar datasets import
uv run deal-radar datasets           # estado: juegos por fuente y cuántos son de la familia
```

**2. Mendeley (manual).** Precios diarios de 1.512 juegos, de abril de 2019 a agosto de 2020. Mendeley bloquea la descarga automática, así que se baja desde el navegador:

1. Abrí <https://data.mendeley.com/datasets/ycy3sy3vj2/1> y bajá `PriceHistory.zip`; si querés nombre y fecha de salida, también `applicationInformation.csv`. El dataset trae además géneros, tags, idiomas y la cantidad de jugadores por hora (`PlayerCountHistoryPart1.zip` y `Part2`, ~880 MB que descomprimen a más de 6 GB): hoy no se importan y no hace falta bajarlos.
2. Dejalos en `data/datasets/mendeley/`. **No extraigas el zip**: el importador busca ese nombre.
3. `uv run deal-radar datasets import`. Informa cuántos juegos tenían precios.

Cada `.csv` del zip es un juego (el appid es el primer número del nombre del archivo) y necesita las columnas `Date`, `Initialprice` y `Finalprice`; el descuento se recalcula con los precios. El dataset no declara la unidad (en la copia real vienen en dólares, con centavos): si ningún precio tiene decimales se toman como centavos. Las fechas de salida de `applicationInformation.csv` vienen como `21-Dec-17`; también se leen `2018-01-02` y `15-03-2019`. Sus precios entran como una fuente más de mínimos históricos: se usa solo si no hay otro mínimo o si es más bajo que el conocido, y se traslada a tu tienda por proporción como el de GG.deals. `datasets` (estado) cuenta solo el catálogo, así que sin `applicationInformation.csv` esta fuente aparece con 0 juegos aunque los precios sí estén cargados. Cubre pocos títulos y de 2019 a 2020: en la lista de deseos de la familia alcanza a 68 de 621 juegos.

**3. SteamCozy (automática, necesita `git`).** Un repo de GitHub que guarda los precios de Steam dos veces por día (06:17 y 18:17 UTC) en `data/AAAA-MM/AAAA-MM-DD_HHMM.csv`, con `appid,cc,currency,initial,final,discount_pct,is_free` en centavos y, desde el 11/07/2026, ocho regiones (los archivos anteriores son solo de EE. UU. y no traen `cc`). El README del repo dice ~8.000 juegos, pero hoy cada corrida trae ~32.000.

```
uv run deal-radar datasets fetch     # git clone --depth 1 la primera vez (~1,7 GB: 1,5 GB de CSV); después, git pull
uv run deal-radar datasets import    # lee todos los CSV con DuckDB (~1 minuto)
```

Solo se toma la región `us` (US$): un precio por juego y día, el más bajo de las corridas de ese día, sin juegos gratis. Entra como una fuente más de mínimos históricos con la misma regla que Mendeley (se compara la proporción mínimo / lista y se traslada a tu tienda), y en el veredicto aparece como «en Steam EE. UU. (desde 07/2026)». Con tu lista cubre 530 de 621 juegos y en 29 baja el mínimo que daban GG.deals o CheapShark (sin cambiar ningún veredicto). Como es un mínimo «desde que se mide», cuanto más pase el tiempo más se parece al real. Una vez clonado, el `sync` (y por lo tanto el sync diario) lo mantiene al día solo: `git pull` y reimportación si hay corridas nuevas. El repo aclara que el código es MIT y que los números son datos de una API pública.

**4. Otra fuente (por ejemplo Kaggle, que pide iniciar sesión).** Hay que agregar su importador en [datasets.py](src/deal_radar/datasets.py): un `Source` en `SOURCES`, una función `import_<fuente>(store, path)` que borre sus filas, inserte en `dataset_catalog` y/o `dataset_prices` (US$) y devuelva cuántos juegos cargó, su alta en `IMPORTERS` y un test con un archivo mínimo. Si son precios, además hay que enchufarla donde se arman los mínimos históricos (hoy el código nombra a `mendeley` y `steamcozy-prices`). Los pasos están comentados junto a `IMPORTERS`.

**Qué se usa del catálogo en el análisis:** en la ficha de cada juego de la lista de deseos, las horas de juego típicas (mediana de la comunidad, que no se infla con los pocos que juegan cientos de horas), cuánto cuesta cada hora a este precio (verde hasta US$0,50 por hora, rojo desde US$2), los dueños estimados y cuánto hace que salió; en la lista, el orden «menor costo por hora de juego»; y en *Análisis → Deseos*, la tarjeta «Valor por hora» con los 15 mejores y los 10 más caros. Es una referencia de la comunidad, no de tu grupo, y no cambia los veredictos. Sin catálogo importado todo sigue igual.

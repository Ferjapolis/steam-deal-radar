# data

Archivos de entrada y de trabajo. Volver al [README principal](../README.md).

| Ruta | Qué es | ¿Va a git? |
|---|---|---|
| `sales_calendar.csv` | Ofertas estacionales de Steam (ver [Calendario](#calendario)). | Sí |
| `deal_radar.duckdb` | La base de todo (tablas en el [README del paquete](../src/deal_radar/README.md#base-de-datos)). | No |
| `purchases/<steamID>.json` | Historial de compras de cada integrante (ver [Historial de compras](#historial-de-compras)). | No |
| `datasets/<fuente>/` | Archivos bajados de los datasets públicos (ver [Datasets públicos](#datasets-públicos)). | No |
| `fx.json`, `fx_history_*.json` | Caché del dólar de [DolarApi.com](https://dolarapi.com/) y su historial. | No |
| `web_settings.json`, `web_state.json` | Ajustes y estado de la web. | No |

Todo lo que no es el calendario tiene datos personales o es pesado, así que `.gitignore` lo deja afuera.

## Historial de compras

Steam no tiene API para compras ni reembolsos, así que el programa lee la página que guardás vos (nunca pide tu usuario, contraseña ni cookies):

1. En Steam: cuenta > *Detalles de la cuenta* > *Ver historial de compras*; tocá *Cargar más transacciones* hasta que estén todas.
2. Guardala como HTML (Ctrl+S, «Página web, completa») **fuera del repo**: tiene datos de pago.
3. `uv run deal-radar purchases ruta\historial.html [--member Fer] [--csv salida.csv]`

Muestra gasto neto (compras − reembolsos) por moneda y por mes, lo más gastado por juego, los reembolsos y, con la biblioteca ya sincronizada, el **costo por hora** de lo que pagaste (los pagados y sin jugar salen primero). Los fondeos de cartera no cuentan como gasto. Entiende español e inglés; si Steam cambia la estructura de la página, avisa que no reconoció nada en vez de inventar números.

Lo gastado en USD también se muestra **en pesos al dólar de cada día de compra** (por defecto el MEP, con `--dolar tarjeta|oficial|contadoconliqui|...`, o `--dolar none` para omitirlo). Usa la serie histórica de [ArgentinaDatos](https://argentinadatos.com/), la copia queda en `data/fx_history_*.json` y los fines de semana y feriados toman la última cotización. Es una estimación: con tarjeta, el banco convierte con su propia cotización al acreditar el consumo.

**En la web:** la pestaña **Compras** usa el historial que cargó el `sync` (`data/purchases/`). El historial de cada persona se carga también desde la web, en *Ajustes → Integrantes → Cargar historial* (HTML de Steam o `.xlsx`; ver [la web](../src/deal_radar/web/README.md)). Se elige ver todos juntos o un integrante, y muestra: neto en USD, en ARS y en pesos del momento; una sola lista por mes con el dólar MEP, los US$ y los pesos; el ahorro contra el precio de lista y los tramos de descuento (por integrante y en total); lo más gastado, costo por hora y reembolsos; y al final una tabla con un juego por fila (reseñas, fecha, descuento, ahorro y, por integrante, horas jugadas sobre lo que pagó, con el costo por hora). Los descuentos salen de las columnas de precio del historial; si re-importás el HTML con `import-purchases` se completan. A `data.json` solo llegan totales, sin medio de pago. Ojo: con `web --lan` esos totales los puede ver cualquiera de tu red, igual que el resto de la página.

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

## Calendario

`data/sales_calendar.csv` tiene las estacionales desde 2022. Las futuras vienen del calendario oficial de Steamworks (*Upcoming Events*); las que Valve todavía no anunció están marcadas `estimated`. Cuando Valve publique la segunda mitad de 2027, actualizá esas filas (columna `status` → `confirmed`). Las fechas pasadas conviene verificarlas contra <https://steamdb.info/sales/history/>.

`uv run deal-radar calendar --verify` las compara con lo que se ve en los precios de SteamCozy (ver «Datasets públicos»): en una estacional casi todo el catálogo baja a la vez (80 % de los juegos con descuento, contra 8-25 % el resto del año), así que los días por encima del 40 % marcan la ventana real. Cada oferta sale como `ok` (mismas fechas), `en curso` (arrancó bien; el fin se verá cuando termine), `difiere` (muestra las fechas reales), `sin detectar` o `sin datos` (cae antes del 11/07/2026, cuando empieza SteamCozy). También avisa de rebajas que se detectan pero no están en el calendario, y devuelve código 1 si algo no cuadra. Al 27/12/2026 el Otoño 2026 coincide día por día (01/10 al 08/10) y el Invierno 2026 arrancó el 17/12 como dice el calendario. Black Friday no figura: no es una estacional, y en los datos solo duplica los juegos con descuento (de ~11 % a ~25 % el 30/11), sin cambiar el descuento mediano, por eso el calendario y la proyección lo ignoran.

Podés agregar festivales temáticos con otro `kind` (por ahora el modelo usa solo `seasonal`).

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
| **steamcozy-prices** (GitHub, scos-lab; código MIT, precios de la API pública de Steam) | Precio de la tienda de EE. UU. (US$) de ~32.000 juegos, dos veces por día desde el 11/07/2026: incluye las liquidaciones de otoño y el Black Friday de 2026. Es el mínimo «desde que se mide», no el absoluto. | <https://github.com/scos-lab/steamcozy-prices> | Automática: `deal-radar datasets fetch` (`git clone`, y `git fetch` + `reset` para actualizar) |

Otras fuentes conocidas que **no** se importan hoy (las dos primeras son del mismo tipo que las usadas):
- [Steam Store Games (Kaggle, nikdavis)](https://www.kaggle.com/datasets/nikdavis/steam-store-games): ficha de unos 27.000 juegos, sin historial de precios. Kaggle pide iniciar sesión.
- [Steam Games Dataset (Kaggle, fronkongames)](https://www.kaggle.com/datasets/fronkongames/steam-games-dataset): la misma base que ya se baja de Hugging Face.
- [IsThereAnyDeal](https://isthereanydeal.com/): historial de precios completo y por región, pero hoy no hay claves nuevas (ver [Sin clave de ITAD](../README.md#sin-clave-de-itad-fuente-provisional)).
- SteamDB tiene el historial más completo, pero no ofrece API ni descarga masiva y no se consulta.

Los datasets son de terceros y cada uno tiene su propia licencia: revisala en la página de origen antes de redistribuir los archivos o los datos derivados (acá no se suben a git).

### Cómo importar cada fuente

Los archivos van en `data/datasets/<fuente>/` (junto a la base; git la ignora). `datasets import` se puede repetir sin duplicar nada: cada fuente borra sus filas y las vuelve a escribir, y una fuente sin archivo se informa como «sin importar» sin tocar lo ya cargado. El formato exacto que espera cada importador está comentado en [datasets.py](../src/deal_radar/datasets.py).

**1. Hugging Face (automática).** Catálogo de FronkonGames de ~124.000 juegos: fecha de salida, precio de lista, dueños estimados, Metacritic, reseñas, horas promedio y géneros. Se actualiza seguido en origen, así que el `sync` (y el sync diario) lo vuelve a bajar y reimportar **una vez por mes**, contando desde la fecha del archivo bajado. Si nunca lo bajaste con `datasets fetch` lo salta; la descarga va a un archivo `.part` y recién al terminar reemplaza al anterior, así que un corte no lo daña; y si falla, avisa y el sync sigue con el catálogo que ya tenías.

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
uv run deal-radar datasets fetch     # git clone --depth 1 la primera vez (~1,7 GB: 1,5 GB de CSV); después, git fetch + reset
uv run deal-radar datasets import    # lee todos los CSV con DuckDB (~1 minuto)
```

Solo se toma la región `us` (US$): un precio por juego y día, el más bajo de las corridas de ese día, sin juegos gratis. Entra como una fuente más de mínimos históricos con la misma regla que Mendeley (se compara la proporción mínimo / lista y se traslada a tu tienda), y en el veredicto aparece como «en Steam EE. UU. (desde 07/2026)». Con tu lista cubre 530 de 621 juegos y en 29 baja el mínimo que daban GG.deals o CheapShark (sin cambiar ningún veredicto). Como es un mínimo «desde que se mide», cuanto más pase el tiempo más se parece al real. Una vez clonado, el `sync` (y por lo tanto el sync diario) lo mantiene al día solo: `git fetch` + `reset --hard` (el clon es superficial y de solo lectura: un `pull` falla apenas el remoto avanza) y reimportación si hay corridas nuevas. El repo aclara que el código es MIT y que los números son datos de una API pública.

**4. Otra fuente (por ejemplo Kaggle, que pide iniciar sesión).** Hay que agregar su importador en [datasets.py](../src/deal_radar/datasets.py): un `Source` en `SOURCES`, una función `import_<fuente>(store, path)` que borre sus filas, inserte en `dataset_catalog` y/o `dataset_prices` (US$) y devuelva cuántos juegos cargó, su alta en `IMPORTERS` y un test con un archivo mínimo. Si son precios, además hay que enchufarla donde se arman los mínimos históricos (hoy el código nombra a `mendeley` y `steamcozy-prices`). Los pasos están comentados junto a `IMPORTERS`.

**Qué se usa del catálogo en el análisis:** en la ficha de cada juego de la lista de deseos, las horas de juego típicas (mediana de la comunidad, que no se infla con los pocos que juegan cientos de horas), cuánto cuesta cada hora a este precio (verde hasta US$0,50 por hora, rojo desde US$2), los dueños estimados y cuánto hace que salió; en la lista, el orden «menor costo por hora de juego»; y en *Análisis → Deseos*, la tarjeta «Valor por hora» con los 15 mejores y los 10 más caros. Es una referencia de la comunidad, no de tu grupo, y no cambia los veredictos. Sin catálogo importado todo sigue igual.

# deal_radar (paquete)

El código del proyecto. Volver al [README principal](../../README.md). La web tiene su propio [README](web/README.md); los archivos de datos, el calendario y los datasets, el de [data/](../../data/README.md).

## Módulos

| Módulo | Qué hace |
|---|---|
| `cli.py` | Punto de entrada (`deal-radar ...`) y orquestación: `sync`, `report`, `web`, `pdf`, `purchases`, `invested`, `import-purchases`, `gift`, `datasets`, `calendar`. Arma el payload de la web (`_build_web`). |
| `db.py` | Esquema DuckDB y la clase `Store` (todas las consultas). |
| `steam.py`, `itad.py`, `cheapshark.py`, `ggdeals.py`, `fx.py` | Clientes de datos: Steam, IsThereAnyDeal (hoy suspendido), CheapShark, GG.deals y cotización del dólar. |
| `analysis.py`, `history.py`, `calendar.py` | Proyección (COMPRAR/ESPERAR/DIFÍCIL), evolución entre syncs y ofertas estacionales. |
| `profiles.py` | Busca un perfil en steamid.io (con Steam de respaldo) y comprueba que su wishlist y biblioteca se puedan leer, antes de sumarlo al grupo. |
| `family.py`, `playtime.py`, `achievements.py`, `dlc.py` | Grupo familiar, horas y costo por hora, logros internos y DLC. |
| `purchases.py`, `purchases_import.py`, `purchases_fx.py`, `invested.py` | Historial de compras, regalos, pesos y lo invertido. |
| `datasets.py` | Importadores de datasets públicos (Hugging Face, Mendeley, SteamCozy). |
| `deck.py` | Calificación de Valve para Steam Deck de cada juego. |
| `engagement.py` | Avance de cada integrante en los juegos de historia (horas contra lo estimado) y logros de Steam. |
| `recommend.py` | Qué juegos de la lista de deseos le van a cada integrante, según lo que juega y termina (etiquetas de usuario de Steam). |
| `argentina.py` | Impuestos sobre el precio en dólares (dólar oficial + IVA + percepciones) y termómetro del precio regional contra lo que sugiere Valve. |
| `budget.py` | `deal-radar budget`: gasto real por trimestre (en dólares) de cada integrante y del grupo, y si tiende a un monto fijo. |
| `backtest.py` | `deal-radar validate`: mide si esos perfiles aciertan con lo que cada integrante ya jugó. |
| `web/`, `webapp.py` | La web y su servidor. |
| `report.py`, `pdf.py` | Salidas de texto/CSV y el PDF para compartir. |

Flujo: `sync` baja y guarda en DuckDB → `_build_web` calcula el payload → `reports/web/data.json` + `index.html` → el navegador pinta.

## Fichas de los juegos

`sync` guarda además la ficha de cada juego desde la tienda de Steam (portada, descripción, géneros, categorías, desarrollador, lanzamiento y Metacritic) en la tabla `game_details`. Se pide una sola vez por juego (los que no salieron todavía, en cada `sync`). La web las muestra y permite filtrar por género y categoría.

### DLC

La ficha de un juego trae la lista de sus DLC (`type`, `dlc` y, en un DLC, `fullgame`). `sync` guarda esa lista, pide el nombre en inglés de cada DLC (como los pone el historial de compras) y la web los muestra **bajo su juego base**: en la tarjeta (`DLC: 3 de 12`), en el detalle (quién compró cada uno, cuánto y cuándo) y, en Compras, como filas sangradas debajo del juego. Las fichas guardadas antes de este cambio se completan de a 150 por sync. Los DLC se reconocen en las compras por el nombre (igual, o igual hasta una coma o guion); ante un empate dudoso no se asigna ninguno. La casilla **Ocultar DLC** (Juegos, Biblioteca y la tabla de Compras) los saca de la vista, y el valor por hora de Análisis no los cuenta porque sus horas se juegan en el juego base. Steam no entrega los DLC en las bibliotecas: solo se sabe quién tiene cuáles por el historial de compras.

## Reseñas y otras tiendas

`sync` suma estas fuentes sin clave (si fallan, el sync sigue sin ellas):

- **Reseñas de Steam** (`IStoreBrowseService`): etiqueta, total y % positivo. Se renuevan cada 7 días.
- **Steam Deck** (`ajaxgetdeckappcompatibilityreport`, de la tienda, sin documentar): la calificación de Valve de cada juego de la lista de deseos (verificado, jugable, no compatible o sin calificar). Responde de a un juego, así que se piden hasta 300 por sync con una pausa de 0,4 s (la primera vez, la lista completa en dos syncs) y se renuevan cada 30 días. En la web es un chip «Deck: verificado / jugable / no compatible» en la tarjeta; sin calificar no muestra nada. La lista de Juegos tiene además un filtro «Steam Deck» (verificado, verificado o jugable, no compatible o sin calificar) que se combina con los demás.
- **GG.deals** (opcional, con `GGDEALS_API_KEY` en `.env`): **mínimo histórico en tiendas oficiales** (sin key shops), 100 juegos por consulta, se renueva cada 7 días. Gratis para uso personal, con crédito a GG.deals en la web. No soporta Argentina: se consulta la región `us` (US$). Si hay clave, su mínimo manda sobre el de CheapShark en el veredicto COMPRAR (usa además el precio de lista de EE. UU. de la tienda de Steam para trasladarlo por proporción).
- **CheapShark**: **mínimo histórico** y precio en otras tiendas (GOG, Humble, etc.), siempre en US$. Se renuevan en cada `sync` (como mucho una vez cada 20 h).

La web las muestra como chips en cada juego: reseñas (en rojo si son < 70% con ≥ 50 reseñas), mínimo histórico (verde si el precio de hoy lo iguala) y "Más barato en X" cuando otra tienda le gana a Steam. Sin clave de ITAD, el mínimo de CheapShark alimenta el veredicto COMPRAR (ver arriba); con clave se usa el historial de ITAD. Las reseñas son solo informativas.

CheapShark limita las consultas, así que se piden de a una por segundo y hasta 300 por día (el total se descuenta entre todos los syncs del día). Los juegos pendientes (o con datos más viejos) van primero, y la lista completa se arma en unos días. Si CheapShark bloquea (HTTP 429) no se reintenta ni se vuelve a consultar por 2 horas.

## Recomendaciones por perfil

`recommend.py` ordena la lista de deseos para cada integrante según lo que esa persona juega de verdad.

- **Etiquetas de usuario** (`IStoreBrowseService/GetItems` con `include_tag_count`, y los nombres en `IStoreService/GetTagList`; ambos públicos, sin clave): las 20 etiquetas más votadas de cada juego de la lista y de lo que cada integrante jugó (género fino, ambientación, estilo). El `sync` las pide en lotes de 50 y las renueva cada 30 días.
- **Perfil**: cada juego de la biblioteca suma sus etiquetas y su estudio con un peso según el uso: un juego sin tocar no cuenta; uno de historia pesa desde 0,15 hasta 1 (terminado, ver [Avance e interés](#avance-e-interés)); los demás, las horas en escala logarítmica (100 h = máximo). Las etiquetas raras valen más que las comunes (idf).
- **Afinidad** = coseno entre ese perfil y las etiquetas del juego, reescalada a 0–100 % contra el mejor candidato de esa persona. Quedan afuera lo que ya tiene y los DLC. La web muestra los 25 mejores por integrante, por qué (los dos juegos de su biblioteca que más se le parecen y las etiquetas en común) y quién más lo quiere; en la ficha de cada juego, a quiénes les va a gustar (60 % o más).
- No mira el precio: es un orden de gustos. El veredicto de cada juego sigue yendo aparte.
- **Juegos de afuera de las listas**: del catálogo público (Hugging Face) se toman los de pago con 85 % o más de reseñas positivas y 500 o más reseñas que no están en la lista de deseos ni en ninguna biblioteca, y de ellos los 2.500 mejores por cota inferior de Wilson (95 % de 20 reseñas vale menos que 95 % de 20.000). Se les piden las etiquetas al `sync` (unas 50 consultas la primera vez) y se puntúan con el mismo perfil; lo muy popular pierde hasta 15 % de afinidad para que no se llene de éxitos que ya conocen. Cada fila trae reseñas, precio de lista del catálogo (puede estar desactualizado) y el mayor descuento conocido (GG.deals, CheapShark, Mendeley o SteamCozy, comparado por proporción contra el precio de lista). Los 20 mejores por integrante.

### Gasto por trimestre (`deal-radar budget`)

`budget.py` mide cuánto se gasta de verdad por trimestre, para saber si conviene hablar de un presupuesto fijo. Suma compras, regalos y gastos dentro de juegos, menos reembolsos; lo cobrado en pesos se pasa a dólares con la cotización de ese día (`--dolar`, default bolsa), y la carga de la cartera no cuenta. Los trimestres sin compras valen cero (un monto «fijo» se mide también contra los trimestres en que no se compró nada) y el trimestre en curso queda aparte. La **variación** es el desvío ÷ promedio de los últimos 8 trimestres: hasta 0,35 se lee como casi fijo, hasta 0,75 como variable y más como irregular. También dice qué parte de lo gastado cayó dentro de una estacional de Steam.

Con las compras cargadas hasta ahora ningún integrante gasta un monto fijo (variación de 0,67 a 0,81) y el grupo es variable (0,53) con un nivel que sube: unos US$105 por trimestre en los últimos 8, contra US$76 en los 4 anteriores. Solo 16 a 27 % del gasto cae dentro de una estacional.

### Impuestos y precio regional (`argentina.py`)

Dos ideas de la extensión [Steamcito](https://steamcito.com.ar/) (gratuita y de código abierto) aplicadas con datos propios; no se usa su código ni se consulta su sitio al correr.

- **Con tarjeta**, Steam cobra el precio en dólares y la tarjeta lo pasa a pesos al **dólar oficial (venta)** más el **IVA de servicios digitales (21 %)**, que es lo único nacional hoy. Con el oficial de hoy da lo mismo que muestra Steamcito (1 US$ = $2.002,55 con $1.655 de oficial). Según la provincia y la tarjeta se suman **percepciones** (ingresos brutos: 2 % en CABA y Buenos Aires, hasta 5,5 % en otras; sellos: 1,2 % solo con crédito en algunas provincias): se cargan a mano en *Ajustes → Percepciones provinciales* (0 a 20 %, por defecto 0) y se suman al 21 %. Es una aproximación aditiva. Se muestra en cada propuesta del presupuesto, en lo que cada integrante suele gastar y en la ficha de cada juego. Los montos del historial de compras (y por lo tanto el presupuesto en dólares) son lo que cobra Steam, sin impuestos: los de la tarjeta se suman encima.
- **Precio regional**: Valve sugiere a los editores un precio para Argentina a partir del de EE. UU. (tabla de 2025; Valve la revisa cada octubre y hay que actualizarla en `VALVE_AR`). Se compara el precio de **lista** en Argentina con el sugerido para el de lista de EE. UU. (mínimo conocido de GG.deals o CheapShark, o el catálogo público): **muy bueno** si es 25 % o más por debajo, **normal** si está dentro del 25 % y **alto** si es 25 % o más por encima. Con tus 541 juegos comparables: 329 normales, 191 altos (grandes editores que cobran lo mismo que en EE. UU., como Call of Duty o GTA a US$59,99) y 21 muy buenos (como Hades, a US$4,99). Un precio «alto» de lista puede estar en oferta y ser bueno igual; es una pista de quién regionalizó, no un veredicto.

### Presupuesto con rango y qué comprar

`build_plan` (en `budget.py`) arma la tarjeta **Presupuesto y qué comprar** de la web. Como el gasto no es fijo, cada integrante con historial tiene un **rango**: la mediana (lo típico) y los cuartiles (bajo y alto) de sus últimos 8 trimestres, y lo que le queda del trimestre. Si al trimestre en curso le quedan menos de 21 días, se planifica el que viene con nada gastado.

La lista son los juegos en COMPRAR que nadie del grupo tiene ya cubiertos por Préstamo familiar y que le interesan a alguien (lo tiene en su lista, o su afinidad es de 60 % o más). **Prioridad** = 0,5 interés (la mayor afinidad entre los interesados; 0,5 si solo está en una lista) + 0,3 oferta (mitad descuento, mitad cercanía al mínimo histórico) + 0,2 demanda (cuántos lo quieren, hasta 3). **Compra** quien más margen típico le queda entre los interesados con historial, y cada compra se descuenta de su margen. Cada fila dice si **entra** (dentro de lo típico), si entra solo en el **rango alto**, si **supera** lo que suele gastar o si nadie de los interesados tiene **historial**. Quien no tiene compras cargadas no recibe presupuesto. No es un tope: es una referencia de cuánto se suele gastar.

### Pila de pendientes

`build_backlog` (en `recommend.py`) arma, por integrante, lo que ya tiene en la biblioteca y conviene jugar antes de comprar otra cosa: los juegos **sin tocar** (menos de 1 h) y los de historia **a medio terminar** (en pausa o sin terminar, con menos de la mitad de lo estimado; sale de [Avance e interés](#avance-e-interés)). Se ordenan con la mezcla de afinidad y popularidad (cada una en desvíos sobre su propia biblioteca), que fue la que mejor separó lo jugado de lo no jugado en la validación. Cada fila trae la afinidad contra el mejor de la pila, por qué (juegos y etiquetas), reseñas y el precio de lista del catálogo; el encabezado suma cuántos juegos hay sin tocar y su valor a precio de lista. Solo cuenta lo que Steam registra: lo jugado fuera de Steam figura como sin tocar.

### Validación (`deal-radar validate`, y la tarjeta «¿Los perfiles aciertan?» de la web)

`backtest.py` prueba el modelo contra lo ya jugado: a cada juego de la biblioteca se le calcula la afinidad con un perfil armado **sin él**, y se mide con el AUC (probabilidad de que un juego jugado, 5 h o más, puntúe más que uno comprado y sin tocar, menos de 1 h; 0,50 es azar) contra dos criterios que no conocen a la persona: la popularidad (cantidad de reseñas) y la calidad (cota de Wilson). También hay una variante «por fecha» con lo comprado antes y después de un corte, solo para quien tiene historial de compras emparejable con su biblioteca (unos 40 a 90 juegos).

Con los datos del grupo (309 juegos): el perfil acierta (AUC 0,62; el cuarto de la biblioteca con más afinidad se jugó 79 %, el de menos 53 %) pero **la popularidad sola acierta más (0,68)** y sumarlas apenas mejora (0,68). Variantes del peso por horas o sin el estudio quedaron entre 0,62 y 0,64: no hay un ajuste que valga la pena. Por fecha, con muy pocos juegos, el perfil queda cerca del azar (0,44 a 0,60). Lectura: el perfil sirve para ordenar entre opciones parecidas, no para decidir qué comprar; lo popular entre el grupo se juega más. Se vuelve a medir con cada actualización grande del modelo.

## Avance e interés

`engagement.py` mide si cada integrante termina lo que empieza, en los juegos que tienen algo que terminar: los de un jugador sin modo competitivo ni masivo (la ficha de Steam no trae `JcJ` ni «multijugador masivo»). Los demás, como un shooter en línea, se cuentan aparte (cantidad y horas) porque no tienen final.

- **Avance** = horas jugadas ÷ horas que se estima que lleva terminarlo. La estimación es el **promedio de horas de la comunidad** del catálogo público de Hugging Face (no la mediana: contra «historia principal» de HowLongToBeat, en 208 juegos, el promedio quedó ~20 % arriba y la mediana ~50 % abajo). No se usa por debajo de 2 h. Es un orden de magnitud, no una medida exacta.
- **Logros de Steam** (`ISteamUserStats/GetPlayerAchievements`): el `sync` pide los desbloqueados y el total de cada integrante en los juegos que jugó y que, según la ficha, tienen logros. Hasta 250 consultas por sync (la primera vez se completa en dos); se renuevan cada 14 días, o cada día si se jugaron en las últimas dos semanas. Un perfil que no muestra sus estadísticas se avisa y se salta. Se guardan en `member_steam_achievements`.
- **Estado**: *terminado* (horas ≥ 90 % de lo estimado, o ≥ 90 % de los logros con 5 o más), *en curso* (jugado en el último mes o en las últimas dos semanas), *en pausa* (de 1 a 3 meses sin tocarlo) o *sin terminar* (más de 3 meses, o Steam no informa cuándo lo jugó: ese dato falta en la mayoría de los juegos). **Terminan** = terminados ÷ (terminados + sin terminar); lo que sigue en curso o en pausa todavía puede terminarse.

La web lo muestra en *Análisis → Perfiles*. Es una lectura del interés, no un puntaje: un roguelike con 60 h sobre 12 estimadas figura como terminado aunque no tenga fin, y quien juega en otra cuenta o fuera de Steam queda subestimado.

## Cómo proyecta

Modelo deliberadamente simple y auditable ([analysis.py](analysis.py)):

1. Por cada oferta estacional pasada en la que el juego ya existía, toma el **descuento máximo durante la ventana del evento**.
2. **Acierto** = ese descuento alcanzó `--min-cut`.
3. **Probabilidad** para la próxima estacional = aciertos en las últimas `--lookback` (6) estacionales, **ponderadas por recencia** (la más reciente pesa 6, la más vieja 1).
4. **Descuento esperado** = mediana de los últimos 3 descuentos estacionales > 0 (los juegos tienden a rebajar más con el tiempo, así que manda lo reciente).

Además guarda el mínimo histórico, el mejor descuento y los días con descuento en el último año (en el CSV).

## Base de datos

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
| `member_steam_achievements` | logros de Steam desbloqueados y totales de cada integrante en cada juego |
| `external_data` | reseñas, Steam Deck, etiquetas de usuario, CheapShark, GG.deals y nombres de DLC, por juego y fuente (JSON) |
| `dataset_catalog`, `dataset_prices` | datasets públicos: ficha de cada juego y precios diarios (US$), por fuente |

## Fuentes y límites

- Wishlist: `IWishlistService/GetWishlist/v1` (API pública de Steam).
- Historial: IsThereAnyDeal API (`games/lookup/v1`, `games/history/v2`, tienda Steam = id 61). Si ITAD cambia de versión, se ajusta en `src/deal_radar/itad.py`.
- El historial de ITAD registra **cambios** de precio; un descuento de pocas horas fuera de una estacional puede no aparecer.
- Es una proyección estadística, no una garantía: los publishers cambian de política (y algunos, como Nintendo, casi no rebajan).

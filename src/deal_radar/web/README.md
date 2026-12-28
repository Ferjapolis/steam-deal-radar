# web

La interfaz: un único `index.html` con JS puro y SVG hechos a mano (sin frameworks ni build), más el generador de `data.json` y el servidor con las acciones de Ajustes (`../webapp.py`). Volver al [README principal](../../../README.md); capturas en [docs/](../../../docs/README.md).

## Web

`uv run deal-radar web` genera `reports/web/data.json` + `index.html` y los sirve solo en tu máquina (Ctrl+C para salir). Acepta `--min-cut`, `--lookback`, `--port` y `--no-open`. Los datos se calculan al arrancar y se rearman solos al terminar un sync hecho desde la web.

Ajustes tiene dos columnas (60/40): **Integrantes** y **Ajustes** a la izquierda; **Claves de API** y **Sincronización** a la derecha.

Las pestañas van agrupadas por la pregunta que responden: **Mercado** (Juegos, Deseos: qué conviene comprar), **Lo que tenemos** (Biblioteca, Resumen de juego, Compras: qué hay, cómo se usa y cuánto costó), **Entre nosotros** (Logros: aporte y uso cruzado), **Análisis** (cruces y evolución) y **Sistema** (Ajustes). Todas comparten criterios: el **integrante** elegido en una pestaña se mantiene en las demás (Juegos muestra lo que desea, Deseos sus deseos, Biblioteca y Resumen lo que tiene y juega, Compras lo que gastó); cada persona conserva su color; «en oferta hoy» es cualquier descuento vigente (igual en Deseos y en Biblioteca, mientras que el veredicto COMPRAR es el que alcanza el objetivo); y los montos, horas y fechas se muestran siempre igual (`US$1.234,56`, `$1.234`, `12,5 h`, `07/01/2024`). Sumar una vista nueva es una entrada en `NAV` de `web/index.html`.

La pestaña **Ajustes** reemplaza editar archivos a mano:

- **Sincronización:** botón "Correr sync ahora" con el registro en vivo, y **sync automático una vez al día** (por defecto a las 16:00, configurable). Corre solo mientras la web esté abierta; no repite si ya hubo un sync correcto ese día (incluido el de la [tarea programada](../../../scripts/README.md)) y, si falla, reintenta cada 30 minutos hasta 3 veces. Si necesitás que corra con la web cerrada, usá la [tarea programada](../../../scripts/README.md).
- **Integrantes:** agregar y quitar. Se pega el link del perfil, el alias o el SteamID64 y se toca **Buscar**: el perfil se resuelve con [steamid.io](https://steamid.io/lookup/) (si no responde, con Steam) y se muestra su nombre, los últimos 4 dígitos del ID y si su wishlist y su biblioteca se pueden leer (la biblioteca necesita `STEAM_API_KEY`). Recién entonces aparece **Agregar**. Buscar no escribe nada. Cada integrante muestra la fecha de su **última compra** (o «Sin historial») y un botón **Cargar historial** para subir su página de Steam guardada (`.html`) o una planilla (`.xlsx`): el archivo se lee, se guarda como `data/purchases/<steamID>.json` y se carga a la base; el original no se conserva. Si trae menos transacciones que lo ya guardado (un export a medias), pide confirmar antes de reemplazar. No funciona mientras corre un sync. Edita `family.toml` y deja una copia en `family.toml.bak`. Después corré un sync para traer sus datos.
- **Ajustes:** descuento objetivo y «Jugamos en Steam Deck» (se guardan en `data/web_settings.json`; la segunda baja de COMPRAR a ESPERAR los juegos no compatibles con Deck, y cambiarla rearma el resumen).
- **Dólar para pasar a pesos:** Steam cobra en dólares; la web muestra también el equivalente en pesos (tarjetas, detalle y costos de Deseos) con la cotización de [DolarApi.com](https://dolarapi.com/), sin clave, que se renueva cada 6 horas (`data/fx.json`). Por defecto el **dólar MEP** (el de las billeteras), precio de venta; también hay tarjeta, oficial, CCL, blue, mayorista y cripto, o "No convertir". Lo que pagás en pesos depende del medio de pago (por ejemplo, con tarjeta suma percepciones): elegí el que te represente. Es una estimación, no el monto exacto del resumen. El PDF sigue en dólares.
- **Claves de API:** se guardan en `.env` y la web nunca las vuelve a mostrar, solo si están cargadas.

Con `--lan` las acciones que cambian algo piden, desde otro dispositivo, un código de administrador que se imprime en la consola al arrancar (o el que fijes en `WEB_ADMIN_TOKEN`); desde la misma PC no hace falta. Cualquiera en tu red puede igualmente *ver* el resumen.

## Análisis

La pestaña **Análisis** de la web (antes Historial; `#historial` sigue funcionando) tiene cuatro grupos. En **Compras** y **Deseos** el selector de integrante filtra el análisis; los otros dos miran a todo el grupo.

- **Perfiles:** las tarjetas van en dos columnas (una en pantallas angostas) y la de avance en juegos de historia ocupa las dos. Hay una tarjeta de **validación de los perfiles** (si la afinidad separa lo jugado de lo no jugado; se recalcula con cada sync, ver [Validación](../README.md#validación-deal-radar-validate-y-la-tarjeta-los-perfiles-aciertan-de-la-web)), una de **presupuesto y qué comprar** (lo que suele gastar cada integrante por trimestre y qué conviene comprar, y quién, dentro de ese rango; ver [Presupuesto con rango](../README.md#presupuesto-con-rango-y-qué-comprar)), una **pila de pendientes** (lo que ya tiene sin tocar o a medias y más le va a gustar), dos tarjetas de **recomendaciones por integrante**: una con la lista de deseos y otra con **juegos de afuera de las listas** que coinciden con su estilo (afinidad con lo que juega y termina, ver [Recomendaciones por perfil](../README.md#recomendaciones-por-perfil)), una de **avance en juegos de historia** (si cada integrante termina lo que empieza: terminados, en curso, sin terminar y logros de Steam, ver [Avance e interés](../README.md#avance-e-interés)), un **radar** con el perfil de cada integrante (juegos, horas, deseos, aporte, aprovecha y % jugado), un **mapa de calor** de horas, juegos o deseos por género o categoría, el balance **qué se compra y qué se juega por género** (horas por juego, sin jugar y deseo contra lo que se tiene) y la **cobertura del grupo**: juegos en común entre cada par, copias repetidas y cuáles se podían compartir (un jugador y con Préstamo familiar).
- **Compras:** **¿compramos bien?** (lo pagado contra el mínimo histórico, solo para juegos con mínimo conocido), **valor por hora** (dispersión de lo pagado contra lo jugado en cuatro cuadrantes y costo por hora), **calendario de ahorro** (qué parte se compró en ofertas estacionales y con qué descuento) y **gasto en pesos y cotización** (el dólar de cada mes de compra contra el de hoy).
- **Deseos:** **presión de la lista** (costo hoy, a precio mínimo, qué conviene esperar y qué comprar ya, y cómo cambia entre syncs) y **ritmo y destino de los deseos** (agregados por año y por integrante, convertidos en compra y espera mediana).
- **Evolución:** con lo que cada `sync` fue guardando:

- **Qué cambió entre dos fechas:** elegís un sync anterior y lo compara con el último (precios que bajaron o subieron, deseos nuevos o borrados, compras detectadas, horas jugadas).
- **Deseos acumulados** por integrante y del grupo, reconstruidos con la fecha en que Steam dice que se agregó cada juego (no incluye los borrados antes del primer sync).
- **Biblioteca y horas jugadas** por integrante, un punto por sync (hace falta `STEAM_API_KEY`).
- **Deseos que se convirtieron en compra** y **los que más llevan esperando**.
- En cada juego, **Historial de precios** con las ofertas estacionales marcadas.

Cada `sync` suma un punto: cuanto más seguido lo corras, más útil es. Steam no informa cuándo se compró un juego, así que una compra se detecta en el primer sync que la ve.

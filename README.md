# steam-deal-radar

Cruza tu **wishlist de Steam** con el **historial de descuentos** de cada juego y el **calendario de ofertas estacionales**, y te dice para cada título: *comprar ya*, *esperar a tal oferta (y a qué precio)* o *difícil que llegue al descuento que buscás*.

```
uv run deal-radar sync      # baja wishlist + historial (incremental)
uv run deal-radar report    # proyección por juego (+ CSV en reports/)
uv run deal-radar web       # resumen en el navegador (http://127.0.0.1:9730)
uv run deal-radar web --lan # ídem, visible desde otros dispositivos de la red
uv run deal-radar calendar  # próximas ofertas estacionales
uv run deal-radar validate  # ¿los perfiles de las recomendaciones aciertan con lo ya jugado?
uv run deal-radar budget    # gasto por trimestre: ¿se gasta un monto parecido o es irregular?
uv run deal-radar pdf       # resumen en PDF para compartir (reports/resumen_AAAA-MM-DD.pdf)
uv run deal-radar datasets  # datasets públicos de Steam (ver data/README.md)
```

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

- **COMPRAR** si el descuento actual alcanza `--min-cut` **o** el precio está a ≤ 2% del mínimo histórico (GG.deals si hay clave, si no CheapShark; ver [Reseñas y otras tiendas](src/deal_radar/README.md#reseñas-y-otras-tiendas)). Esos mínimos son de EE. UU. y los precios regionales de Steam son distintos, así que no se comparan precios: el mínimo se traslada a tu tienda con la misma proporción (mínimo ÷ precio de lista de EE. UU.).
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

**Steam Deck (opcional).** Si en *Ajustes* marcás «Jugamos en Steam Deck», un juego que Valve califica como no compatible deja de figurar como COMPRAR y pasa a ESPERAR (el motivo empieza con «No compatible con Steam Deck» y conserva el precio y el mínimo). Solo se toca a los COMPRAR; jugable, verificado y sin calificar no cambian nada. Apagado, el veredicto depende solo del precio. Con la lista familiar de hoy mueve 36 de los 372 COMPRAR. Lo leen también `report` y `pdf` (del mismo archivo `data/web_settings.json`).

## Grupo familiar

Para cruzar lo que desea cada integrante con lo que el grupo ya tiene:

1. Copiá `family.example.toml` a `family.toml` y completá un `[[member]]` por persona (nombre + SteamID64). Cada perfil debe tener la wishlist y *Detalles del juego* en Público.
2. Sacá una clave gratuita en <https://steamcommunity.com/dev/apikey> y ponela en `.env` como `STEAM_API_KEY` (sirve para todos los integrantes).
3. `uv run deal-radar sync` baja la wishlist y la biblioteca de cada uno; la wishlist conjunta es la que se analiza. Sin `family.toml` se usa solo `STEAM_ID64`.

La web agrega, por juego, **quién lo desea**, **quién ya lo tiene** y **cuánto juega el grupo su saga**, un orden por *interés del grupo*, filtros por integrante y un panel de sagas ("ya juegan X, les faltan Y"). Si un perfil es privado se avisa y se conserva lo guardado antes.

- **Cubierto por Préstamo familiar:** si alguien desea un juego que otro integrante ya tiene, el juego admite *Préstamo familiar* y **no** tiene modo multijugador (cooperativo, JcJ, pantalla compartida), no hace falta comprarlo: se marca como *cubierto*, no suma al costo de la lista y se lista aparte con lo que se ahorra. Con multijugador, o si no admite préstamo, se sigue sugiriendo otra copia. Quien presta no puede jugar a la vez que el prestatario.
- **Interés** = 3 por cada integrante que lo desea + hasta 5 por juegos de su saga que el grupo ya tiene + 2 si suman ≥ 20 h en la saga (1 si ≥ 5 h).
- **Saga** = la franquicia que declara Steam; si falta, el nombre sin número ni subtítulo (`Portal 2` y `Portal: Still Alive` → `portal`). Es una heurística: puede juntar de más o de menos.

## Web

`uv run deal-radar web` genera y sirve el resumen en tu máquina (`--lan` para verlo desde otros dispositivos de la red). Desde **Ajustes** se corre el sync, se agregan integrantes y se configuran el dólar y las claves, sin editar archivos. El detalle de las pestañas está en [src/deal_radar/web/](src/deal_radar/web/README.md) y las capturas en [docs/](docs/README.md).

## Más documentación

Cada carpeta tiene su propio README con el detalle:

| Carpeta | Qué encontrás |
|---|---|
| [src/deal_radar/](src/deal_radar/README.md) | Módulos, fichas y DLC, reseñas y otras tiendas, cómo proyecta, tablas de la base y fuentes. |
| [src/deal_radar/web/](src/deal_radar/web/README.md) | La web: pestañas, Ajustes, sync diario desde la web, `--lan` y la pestaña Análisis. |
| [data/](data/README.md) | Historial de compras (HTML, planilla y JSON), lo invertido, calendario de ofertas y datasets públicos. |
| [scripts/](scripts/README.md) | Sync diario con el Programador de tareas de Windows y datos de demostración. |
| [tests/](tests/README.md) | Cómo correr los tests y qué cubre cada archivo. |
| [docs/](docs/README.md) | Capturas de la web (con datos inventados). |

Para el contexto de quien trabaja en el repo (idea, reglas y trampas), ver [CLAUDE.md](CLAUDE.md).

## Privacidad y datos personales

El repo está pensado para que **nada personal llegue a git**. Antes de subirlo o compartirlo, revisá:

- **No se versionan** (están en `.gitignore`): `.env` (claves y tu SteamID), `family.toml` y `family.toml.bak` (SteamID64 de cada integrante), `data/*.duckdb` (wishlist, bibliotecas, compras), `data/purchases/` (historial de compras de cada persona), `data/datasets/`, `data/fx.json` y `data/fx_history_*.json`, `data/web_*.json`, `logs/` y `reports/` (PDF, `inversion.html` y `data.json`, que traen montos y nombres).
- **Sí se versionan** solo ejemplos con datos inventados: `.env.example` (sin valores) y `family.example.toml` (IDs `76561190000000001`). Los tests usan IDs y perfiles de mentira; no pongas ahí un SteamID, alias o compra reales.
- **Guardá el HTML del historial de compras fuera del repo**: tiene datos de pago. El importador no guarda dígitos de tarjeta ni a quién regalaste.
- **Antes de un commit**: `git status` y `git diff --cached`. Para comprobar que algo está ignorado: `git check-ignore -v family.toml`.
- **Con `web --lan`** cualquiera en tu red puede *ver* el resumen (totales de compras incluidos); las acciones que cambian algo piden el código de administrador que se imprime al arrancar. No lo pegues en issues, chats ni commits.
- **Identidad de los commits:** git guarda en cada commit el nombre y el correo de `user.name` / `user.email`. Si el repo va a ser público y no querés exponer tu correo, configurá uno `noreply` antes de commitear (`git config user.email ...`); lo ya commiteado conserva el anterior.

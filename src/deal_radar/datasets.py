"""Datasets públicos de Steam unidos en una sola tabla propia (`dataset_catalog`) de la base.

Cada fuente es un archivo bajado a `data/datasets/<fuente>/` y un importador que lo normaliza: una fila por
(appid, fuente) con los datos que se pueden vincular a un juego. Las fuentes se pueden sumar o cambiar más
adelante sin tocar el resto: lo que cambia es el importador. Los archivos no se suben a git.

DATASETS USADOS Y DÓNDE BAJARLOS
    - Hugging Face, FronkonGames (automático, `datasets fetch`; el sync lo renueva una vez por mes):
      https://huggingface.co/datasets/FronkonGames/steam-games-dataset
    - Mendeley Data, «Steam Games Dataset : Player count history, Price history and data about games»
      (DOI 10.17632/ycy3sy3vj2.1; a mano desde el navegador, bloquea las descargas automáticas):
      https://data.mendeley.com/datasets/ycy3sy3vj2/1
      Archivos que se usan: PriceHistory.zip y, opcional, applicationInformation.csv.
    - SteamCozy (automático, `datasets fetch` hace `git clone` y después `git fetch` + `reset`; MIT):
      https://github.com/scos-lab/steamcozy-prices
    Cada dataset es de terceros y tiene su licencia: se consulta en la página de origen.

CÓMO IMPORTAR UN DATASET
    1. Los archivos van en `data/datasets/<fuente>/` (junto a la base; git ignora esa carpeta). Las fuentes
       automáticas las baja `deal-radar datasets fetch`; las manuales (Mendeley bloquea las descargas
       automáticas) se bajan desde el navegador y se dejan en esa carpeta, que se crea a mano si no existe.
    2. `deal-radar datasets import` corre el importador de cada fuente cuyo archivo esté. Se puede repetir
       las veces que haga falta: cada importador borra primero sus propias filas (`WHERE source = ...`) y las
       vuelve a escribir, y una fuente sin archivo se informa como «sin importar» sin tocar lo ya cargado.
    3. `deal-radar datasets` (estado) cuenta juegos por fuente y cuántos son de la familia;
       `deal-radar datasets show <título>` muestra todo lo que se sabe de un juego (`unified`).

DÓNDE QUEDAN LOS DATOS
    - `dataset_catalog`: una fila por (appid, fuente) con ficha del juego (fecha de salida, dueños, horas
      típicas, reseñas...). El análisis la lee con `Store.catalog_for` (horas típicas y costo por hora).
    - `dataset_prices`: una fila por (appid, fuente, día) con precio de lista y cobrado en US$.
      `Store.dataset_lows` saca de ahí el mínimo de cada juego, que entra como una fuente más de mínimos
      históricos (solo cuenta si no hay otro mínimo o si es más bajo).
"""

from __future__ import annotations

import csv
import io
import re
import subprocess
import tempfile
import time
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

from .db import Store

HF_URL = "https://huggingface.co/datasets/FronkonGames/steam-games-dataset/resolve/main/data/train-00000-of-00001.parquet"


@dataclass(frozen=True)
class Source:
    key: str  # carpeta dentro de data/datasets/ y valor de la columna `source`
    title: str
    url: str  # página del dataset
    files: tuple[str, ...]  # lo que se espera encontrar en la carpeta
    auto: bool  # `datasets fetch` lo baja solo
    what: str  # qué aporta


SOURCES: tuple[Source, ...] = (
    Source(
        "huggingface-fronkon", "Steam Games Dataset (FronkonGames, Hugging Face)",
        "https://huggingface.co/datasets/FronkonGames/steam-games-dataset", ("games.parquet",), True,
        "catálogo de ~124.000 juegos: fecha de salida, precio de lista, dueños estimados, Metacritic, reseñas, horas promedio, géneros",
    ),
    Source(
        "mendeley", "Steam Games Dataset: player count, price history (Mendeley Data)",
        "https://data.mendeley.com/datasets/ycy3sy3vj2/1", ("PriceHistory.zip",), False,
        "precios diarios (US$) de abril de 2019 a agosto de 2020 de 1.512 juegos; se baja a mano (Mendeley bloquea las descargas automáticas); "
        "applicationInformation.csv, si está, suma nombre y fecha de salida",
    ),
    Source(
        "steamcozy-prices", "steamcozy-prices (GitHub, scos-lab)",
        "https://github.com/scos-lab/steamcozy-prices", ("watchlist.json",), True,
        "precio de la tienda de EE. UU. (US$) de ~8.000 juegos, dos veces por día desde el 11/07/2026 (liquidaciones de otoño y Black Friday incluidas); "
        "lo baja `datasets fetch` con git (~1,7 GB)",
    ),
)


def datasets_dir(db_path: Path) -> Path:
    return db_path.parent / "datasets"


def fetch_hf(folder: Path, *, force: bool = False) -> Path:
    """Baja el parquet del catálogo de Hugging Face (~190 MB) si no está ya."""
    target = folder / "huggingface-fronkon" / "games.parquet"
    if target.exists() and not force:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".parquet.part")
    with httpx.stream("GET", HF_URL, follow_redirects=True, timeout=120) as response:
        response.raise_for_status()
        with tmp.open("wb") as out:
            for chunk in response.iter_bytes(1 << 20):
                out.write(chunk)
    tmp.replace(target)
    return target


STEAMCOZY_URL = "https://github.com/scos-lab/steamcozy-prices.git"


def fetch_steamcozy(folder: Path) -> Path:
    """Clona (o actualiza con `git fetch` + `reset`) el repo de SteamCozy: un CSV por corrida, dos por día. Necesita git."""
    target = folder / "steamcozy-prices"
    if (target / ".git").exists():
        # El clon es superficial (depth 1): un `pull --ff-only` falla con «Not possible to fast-forward» apenas el
        # remoto avanza, porque el commit local ya no es ancestro del nuevo. Es una copia de solo lectura (nunca se
        # commitea ahí), así que se trae la punta y se la deja igual que el remoto.
        cmds = [["git", "-C", str(target), "fetch", "-q", "--depth", "1", "origin"],
                ["git", "-C", str(target), "reset", "-q", "--hard", "FETCH_HEAD"]]
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        cmds = [["git", "clone", "-q", "--depth", "1", STEAMCOZY_URL, str(target)]]
    try:
        for cmd in cmds:
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=1800)
    except FileNotFoundError as exc:
        raise RuntimeError("Falta git en el PATH") from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError((exc.stderr or str(exc)).strip()[-300:]) from exc
    return target


def _git_head(repo: Path) -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


# --- Verificar el calendario de rebajas con los precios de SteamCozy ----------------------------------------------
# En una rebaja estacional casi todo el catálogo baja a la vez: con ~32.000 juegos, fuera de las rebajas rondan el
# 8-25 % con descuento y durante una estacional pasa del 80 %. Los días por encima del umbral son la ventana real.
# `day` es el más bajo de las dos corridas (06:17 y 18:17 UTC): una rebaja que arranca a las 17:00 UTC se ve ese
# mismo día y una que termina a las 17:00 UTC también, así que las fechas salen inclusivas como las del calendario.
SALE_SHARE_MIN = 40.0  # % de juegos con descuento para considerar que ese día hay una rebaja estacional


def sale_windows(store: Store, *, min_share: float = SALE_SHARE_MIN) -> tuple[list[tuple[date, date, float, float]], tuple[date, date] | None]:
    """Ventanas de rebaja detectadas en SteamCozy: [(desde, hasta, % medio de juegos con descuento, descuento mediano)]
    y el rango de días con datos (None si no hay)."""
    rows = store.con.execute(
        """
        SELECT day, avg((discount_pct > 0)::INT) * 100, median(discount_pct) FILTER (WHERE discount_pct > 0)
        FROM dataset_prices WHERE source = 'steamcozy-prices' AND initial > 0 GROUP BY day ORDER BY day
        """
    ).fetchall()
    if not rows:
        return [], None
    windows: list[list] = []
    for day, share, cut in rows:
        if share < min_share:
            continue
        if windows and (day - windows[-1][1]).days == 1:
            windows[-1][1] = day
            windows[-1][2].append(share)
            windows[-1][3].append(cut or 0)
        else:
            windows.append([day, day, [share], [cut or 0]])
    out = [(w[0], w[1], sum(w[2]) / len(w[2]), sum(w[3]) / len(w[3])) for w in windows]
    return out, (rows[0][0], rows[-1][0])


def check_calendar(events: list, windows: list[tuple[date, date, float, float]], span: tuple[date, date] | None) -> list[tuple[object, str, str]]:
    """Compara cada estacional del calendario con lo detectado: [(evento, estado, detalle)]. Estados: ok, difiere,
    en curso, sin detectar, sin datos (la rebaja cae fuera del período que cubre SteamCozy)."""
    out = []
    for e in events:
        if span is None or e.end < span[0] or e.start > span[1]:
            out.append((e, "sin datos", "fuera del período que cubre SteamCozy"))
            continue
        near = [w for w in windows if w[0] <= e.end + timedelta(days=4) and w[1] >= e.start - timedelta(days=4)]
        if not near:
            if e.start < span[0] or e.end > span[1]:
                out.append((e, "sin datos", "solo una parte cae dentro del período de SteamCozy"))
            else:
                out.append((e, "sin detectar", "no hay un salto de descuentos en esas fechas"))
            continue
        w = near[0]
        d_start, d_end = (w[0] - e.start).days, (w[1] - e.end).days
        ongoing = w[1] == span[1] and e.end > span[1]
        if ongoing:
            detail = f"arrancó el {w[0]:%d/%m} ({'coincide' if d_start == 0 else f'{d_start:+d} días'}); el fin ({e.end:%d/%m}) se verá cuando termine"
            out.append((e, "en curso" if d_start == 0 else "difiere", detail))
        elif d_start == 0 and d_end == 0:
            out.append((e, "ok", f"{w[0]:%d/%m} al {w[1]:%d/%m}, {w[2]:.0f} % de los juegos con descuento (mediana {w[3]:.0f} %)"))
        else:
            out.append((e, "difiere", f"detectada del {w[0]:%d/%m} al {w[1]:%d/%m} (inicio {d_start:+d} días, fin {d_end:+d})"))
    return out


CATALOG_MAX_AGE_DAYS = 30


def refresh_catalog(store: Store, folder: Path, *, max_age_days: int = CATALOG_MAX_AGE_DAYS) -> str | None:
    """Parte del sync diario: una vez por mes vuelve a bajar el catálogo de Hugging Face (~190 MB, lo actualizan seguido)
    y lo reimporta. La edad es la del archivo bajado. Si el catálogo nunca se bajó lo salta (la primera vez es
    `datasets fetch`); si la descarga falla deja el archivo anterior intacto y avisa. Devuelve un texto o None."""
    target = folder / "huggingface-fronkon" / "games.parquet"
    if not target.exists():
        return None
    age = (time.time() - target.stat().st_mtime) / 86400
    if age < max_age_days:
        return None
    try:
        fetch_hf(folder, force=True)  # baja a un .part y recién ahí reemplaza: un corte no pisa el archivo bueno
    except Exception as exc:  # red, disco, HTTP: una fuente opcional no tira abajo el sync
        return f"Catálogo de Hugging Face: no pude actualizarlo ({exc}); sigo con el de hace {age:.0f} días."
    games = import_fronkon(store, target)
    return f"Catálogo de Hugging Face: actualizado (el anterior era de hace {age:.0f} días), {games:,} juegos."


def refresh_steamcozy(store: Store, folder: Path) -> str | None:
    """Parte del sync diario: actualiza el clon de SteamCozy (`git fetch` y `reset --hard`) y, si trajo corridas nuevas (o nunca se
    importó), vuelve a importarlo. No clona por su cuenta (son ~1,7 GB: la primera vez se baja con `datasets fetch`)
    y nunca hace fallar el sync: devuelve un texto de lo que pasó, o None si la fuente no está."""
    repo = folder / "steamcozy-prices"
    if not (repo / ".git").exists():
        return None
    before = _git_head(repo)
    try:
        fetch_steamcozy(folder)
    except (RuntimeError, subprocess.SubprocessError) as exc:
        return f"SteamCozy: no pude actualizarlo ({exc}); sigo con lo que ya estaba importado."
    imported = store.con.execute("SELECT count(*) FROM dataset_prices WHERE source = 'steamcozy-prices'").fetchone()[0]
    if imported and _git_head(repo) == before:
        return "SteamCozy: sin corridas nuevas."
    games = import_steamcozy(store, repo / "watchlist.json")
    return f"SteamCozy: actualizado, {games:,} juegos con precios."


# --- Hugging Face (FronkonGames/steam-games-dataset) ---------------------------------------------------------
# Archivo esperado: data/datasets/huggingface-fronkon/games.parquet (~190 MB; `datasets fetch` lo baja solo).
# Columnas que se leen: appID, name, release_date ("Mar 5, 2021" o "Mar 2021"), price (US$), estimated_owners
# ("20000 - 50000"), peak_ccu, metacritic_score (0 = sin dato), positive, negative, recommendations, achievements,
# average_playtime_forever y median_playtime_forever (en minutos) y las listas genres, categories, developers y
# publishers (se guardan como JSON). Descripciones, imágenes y etiquetas no se importan para no inflar la base.
# Si el dataset cambia el nombre de una columna, el importador falla en DuckDB con el nombre faltante: se ajusta
# en el SELECT de abajo.
def import_fronkon(store: Store, path: Path) -> int:
    """Catálogo de Hugging Face -> `dataset_catalog`. Solo columnas livianas (nada de descripciones ni imágenes)."""
    source = "huggingface-fronkon"
    con = store.con
    con.execute("DELETE FROM dataset_catalog WHERE source = ?", [source])
    con.execute(
        f"""
        INSERT INTO dataset_catalog
        SELECT
            TRY_CAST(appID AS INTEGER), ?, name,
            COALESCE(TRY_STRPTIME(release_date, '%b %d, %Y'), TRY_STRPTIME(release_date, '%b %Y'))::DATE,
            price,
            TRY_CAST(split_part(estimated_owners, ' - ', 1) AS BIGINT),
            TRY_CAST(split_part(estimated_owners, ' - ', 2) AS BIGINT),
            peak_ccu, NULLIF(metacritic_score, 0), positive, negative, recommendations, achievements,
            average_playtime_forever, median_playtime_forever,
            to_json(genres), to_json(categories), to_json(developers), to_json(publishers)
        FROM read_parquet(?)
        WHERE TRY_CAST(appID AS INTEGER) IS NOT NULL
        QUALIFY row_number() OVER (PARTITION BY TRY_CAST(appID AS INTEGER)) = 1
        """,
        [source, str(path).replace("\\", "/")],
    )
    return con.execute("SELECT count(*) FROM dataset_catalog WHERE source = ?", [source]).fetchone()[0]


def _parse_day(text: str) -> date | None:
    """`2019-04-07`, `07-04-2019` o `07/04/2019` (día primero, como los publica el dataset)."""
    text = (text or "").strip()[:10]
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _price_files(path: Path):
    """(appid, texto del csv) de cada archivo de precios: dentro del zip o, si ya se extrajo, en la carpeta."""
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                base = name.rsplit("/", 1)[-1]
                m = re.search(r"\d+", base)
                if base.lower().endswith(".csv") and m:
                    yield int(m.group(0)), z.read(name).decode("utf-8-sig", errors="replace")
        return
    for file in sorted(path.rglob("*.csv")):
        m = re.search(r"\d+", file.stem)
        if m:
            yield int(m.group(0)), file.read_text(encoding="utf-8-sig", errors="replace")


def _price_rows(text: str):
    """(día, precio de lista, precio cobrado) de un csv con las columnas Date, Initialprice, Finalprice, Discount."""
    reader = csv.DictReader(io.StringIO(text))
    names = {(k or "").strip().lower().replace("_", ""): k for k in (reader.fieldnames or [])}
    if not {"date", "initialprice", "finalprice"} <= set(names):
        return
    for row in reader:
        day = _parse_day(row[names["date"]])
        try:
            initial, final = float(row[names["initialprice"]]), float(row[names["finalprice"]])
        except (TypeError, ValueError):
            continue
        if day:
            yield day, initial, final


# --- Mendeley Data (player count, price history) ------------------------------------------------------------
# Descarga manual: https://data.mendeley.com/datasets/ycy3sy3vj2/1 (hay que usar el navegador). Dejar en
# data/datasets/mendeley/:
#   - PriceHistory.zip (obligatorio, sin extraer: el importador busca ese nombre): un .csv por juego, y el appid es
#     el primer número del nombre de cada archivo.
#     Cada .csv debe tener las columnas Date, Initialprice y Finalprice (mayúsculas y guiones bajos no importan);
#     Discount se ignora porque el descuento se recalcula con los dos precios. Las fechas pueden venir como
#     2019-04-07, 07-04-2019 o 07/04/2019 (día primero).
#   - applicationInformation.csv (opcional, al lado del zip): columnas appid, name y releasedate. Suma nombre y
#     fecha de salida en `dataset_catalog`; sin él solo se cargan los precios.
# Unidad de los precios: el dataset no la declara y la API de Steam los da en centavos. Si ningún precio tiene
# decimales se toman como centavos (÷100); si alguno tiene, se toman como dólares. Cubre abril de 2019 a agosto
# de 2020, así que sirve para mínimos de ese período, no para precios de hoy.
# Para verificar: `datasets import` informa cuántos juegos tenían precios. `datasets` (estado) cuenta solo el catálogo,
# así que sin applicationInformation.csv esta fuente aparece con 0 aunque los precios sí se hayan cargado.
def import_mendeley(store: Store, path: Path) -> int:
    """Precios diarios de Mendeley -> `dataset_prices`, y nombre y fecha de salida -> `dataset_catalog` si está
    applicationInformation.csv. El dataset no dice en qué unidad vienen los precios (la API de Steam los da en
    centavos): si ninguno tiene decimales se toman como centavos. El descuento se recalcula con los precios."""
    source = "mendeley"
    fractional = any(
        initial != int(initial) or final != int(final)
        for _, text in _price_files(path) for _, initial, final in _price_rows(text)
    )
    divisor = 1.0 if fractional else 100.0
    apps = set()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "prices.csv"
        with out.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            for appid, text in _price_files(path):
                for day, initial, final in _price_rows(text):
                    initial, final = initial / divisor, final / divisor
                    writer.writerow([appid, source, day.isoformat(), initial, final, round((1 - final / initial) * 100) if initial > 0 else 0])
                    apps.add(appid)
        store.con.execute("DELETE FROM dataset_prices WHERE source = ?", [source])
        store.con.execute(
            "INSERT INTO dataset_prices SELECT * FROM read_csv(?, header=false, "
            "columns={'appid': 'INTEGER', 'source': 'VARCHAR', 'day': 'DATE', 'initial': 'DOUBLE', 'final': 'DOUBLE', 'discount_pct': 'INTEGER'}) "
            "QUALIFY row_number() OVER (PARTITION BY appid, day) = 1",
            [str(out).replace("\\", "/")],
        )
    info = path.parent / "applicationInformation.csv"
    if info.exists():
        store.con.execute("DELETE FROM dataset_catalog WHERE source = ?", [source])
        store.con.execute(
            """
            INSERT INTO dataset_catalog (appid, source, name, release_date)
            SELECT TRY_CAST(appid AS INTEGER), ?, name,
                   COALESCE(TRY_STRPTIME(releasedate, '%Y-%m-%d'), TRY_STRPTIME(releasedate, '%d-%m-%Y'), TRY_STRPTIME(releasedate, '%b %d, %Y'), TRY_STRPTIME(releasedate, '%d-%b-%y'))::DATE
            FROM read_csv(?, header=true, all_varchar=true, ignore_errors=true)
            WHERE TRY_CAST(appid AS INTEGER) IS NOT NULL
            QUALIFY row_number() OVER (PARTITION BY TRY_CAST(appid AS INTEGER)) = 1
            """,
            [source, str(info).replace("\\", "/")],
        )
    return len(apps)


# --- SteamCozy (scos-lab/steamcozy-prices) -------------------------------------------------------------------
# Carpeta esperada: data/datasets/steamcozy-prices/ (clon del repo; `datasets fetch` lo baja y lo actualiza). Trae
# data/<AAAA-MM>/<AAAA-MM-DD_HHMM>.csv con appid,cc,currency,initial,final,discount_pct,is_free: precios en la unidad
# menor de cada moneda (centavos), dos corridas por día y, desde el 11/07/2026, ocho regiones. Los archivos viejos no
# tienen la columna `cc` y son todos de EE. UU. Solo se toma `us` (US$): un precio por juego y día, el más bajo de las
# corridas de ese día. Los juegos gratis (is_free o lista en 0) no entran. Es el mínimo «desde que se mide», no el
# histórico absoluto. Importar lee ~1,5 GB de CSV con DuckDB; tarda un par de minutos.
def import_steamcozy(store: Store, path: Path) -> int:
    source = "steamcozy-prices"
    data = path.parent / "data"
    if not any(data.glob("*/*.csv")):
        return 0
    pattern = str(data).replace("\\", "/") + "/*/*.csv"
    reader = "read_csv(?, header=true, union_by_name=true, filename=true, all_varchar=true, ignore_errors=true)"
    columns = {row[0] for row in store.con.execute(f"DESCRIBE SELECT * FROM {reader}", [pattern]).fetchall()}
    region = "cc" if "cc" in columns else "NULL"  # si todos los archivos son de antes de las regiones, no existe la columna
    store.con.execute("DELETE FROM dataset_prices WHERE source = ?", [source])
    store.con.execute(
        f"""
        INSERT INTO dataset_prices
        SELECT appid, ?, day, initial / 100.0, final / 100.0, discount_pct FROM (
            SELECT TRY_CAST(appid AS INTEGER) AS appid,
                   TRY_CAST(regexp_extract(filename, '(\\d{{4}}-\\d{{2}}-\\d{{2}})_\\d{{4}}\\.csv$', 1) AS DATE) AS day,
                   arg_min(TRY_CAST(initial AS DOUBLE), TRY_CAST(final AS DOUBLE)) AS initial,
                   min(TRY_CAST(final AS DOUBLE)) AS final,
                   arg_min(TRY_CAST(discount_pct AS INTEGER), TRY_CAST(final AS DOUBLE)) AS discount_pct
            FROM {reader}
            WHERE ({region} IS NULL OR {region} = 'us') AND COALESCE(is_free, '0') <> '1' AND TRY_CAST(initial AS DOUBLE) > 0
            GROUP BY 1, 2
        ) WHERE appid IS NOT NULL AND day IS NOT NULL AND final > 0
        """,
        [source, pattern],
    )
    return store.con.execute("SELECT count(DISTINCT appid) FROM dataset_prices WHERE source = ?", [source]).fetchone()[0]


# PARA SUMAR OTRA FUENTE (por ejemplo un dataset de Kaggle, que pide iniciar sesión y se baja a mano):
#   1. Agregar un `Source` a SOURCES (su `key` es la carpeta dentro de data/datasets/ y el valor de `source`).
#   2. Escribir `import_<fuente>(store, path) -> int`: borrar sus filas (`DELETE ... WHERE source = key`), insertar en
#      `dataset_catalog` (columnas que no tenga, en NULL) y/o `dataset_prices` (US$, una fila por appid y día), y
#      devolver cuántos juegos cargó. Tiene que poder repetirse sin duplicar.
#   3. Registrarla acá: {key: ("nombre del archivo esperado", import_<fuente>)}.
#   4. Un catálogo se usa solo en el análisis; un dataset de precios además tiene que enchufarse donde se arman los
#      mínimos históricos (cli.py, en la lista de fuentes de precios de `_known_lows`).
#   5. Agregar un test con un archivo mínimo en tests/test_datasets.py.
IMPORTERS = {
    "huggingface-fronkon": ("games.parquet", import_fronkon),
    "mendeley": ("PriceHistory.zip", import_mendeley),
    "steamcozy-prices": ("watchlist.json", import_steamcozy),
}


def import_all(store: Store, folder: Path) -> dict[str, int | None]:
    """Importa lo que haya bajado. Devuelve fuente -> filas (None = falta el archivo)."""
    done: dict[str, int | None] = {}
    for source in SOURCES:
        entry = IMPORTERS.get(source.key)
        path = folder / source.key / entry[0] if entry else None
        done[source.key] = entry[1](store, path) if entry and path.exists() else None
    return done


def unified(store: Store, appid: int) -> dict:
    """Todo lo que la base sabe de un juego, de todas las fuentes, en un solo diccionario."""
    out: dict = {"appid": appid, "catalog": {}}
    for source, row in store.catalog_rows(appid).items():
        out["catalog"][source] = row
    for source in ("reviews", "cheapshark", "ggdeals"):
        data = store.external(source).get(appid)
        if data:
            out[source] = data[0]
    details = store.details().get(appid)
    if details:
        out["steam"] = {k: details.get(k) for k in ("genres", "categories", "release_date", "coming_soon", "developers", "publishers") if k in details}
    return out

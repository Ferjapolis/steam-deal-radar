"""Datasets públicos de Steam unidos en una sola tabla propia (`dataset_catalog`) de la base.

Cada fuente es un archivo bajado a `data/datasets/<fuente>/` y un importador que lo normaliza: una fila por
(appid, fuente) con los datos que se pueden vincular a un juego. Las fuentes se pueden sumar o cambiar más
adelante sin tocar el resto: lo que cambia es el importador. Los archivos no se suben a git.
"""

from __future__ import annotations

import csv
import io
import re
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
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
        "precios diarios (US$) de abril de 2019 a agosto de 2020 de ~2.000 juegos; se baja a mano (Mendeley bloquea las descargas automáticas); "
        "applicationInformation.csv, si está, suma nombre y fecha de salida",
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
                   COALESCE(TRY_STRPTIME(releasedate, '%Y-%m-%d'), TRY_STRPTIME(releasedate, '%d-%m-%Y'), TRY_STRPTIME(releasedate, '%b %d, %Y'))::DATE
            FROM read_csv(?, header=true, all_varchar=true, ignore_errors=true)
            WHERE TRY_CAST(appid AS INTEGER) IS NOT NULL
            QUALIFY row_number() OVER (PARTITION BY TRY_CAST(appid AS INTEGER)) = 1
            """,
            [source, str(info).replace("\\", "/")],
        )
    return len(apps)


IMPORTERS = {"huggingface-fronkon": ("games.parquet", import_fronkon), "mendeley": ("PriceHistory.zip", import_mendeley)}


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

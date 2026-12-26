"""Datasets públicos de Steam unidos en una sola tabla propia (`dataset_catalog`) de la base.

Cada fuente es un archivo bajado a `data/datasets/<fuente>/` y un importador que lo normaliza: una fila por
(appid, fuente) con los datos que se pueden vincular a un juego. Las fuentes se pueden sumar o cambiar más
adelante sin tocar el resto: lo que cambia es el importador. Los archivos no se suben a git.
"""

from __future__ import annotations

from dataclasses import dataclass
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
        "https://data.mendeley.com/datasets/ycy3sy3vj2/1", ("PriceHistory.zip", "applicationInformation.csv"), False,
        "historial de precios 2019-2020 de ~2.000 juegos (Mendeley bloquea la descarga automática: se baja a mano desde el navegador)",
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


IMPORTERS = {"huggingface-fronkon": ("games.parquet", import_fronkon)}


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

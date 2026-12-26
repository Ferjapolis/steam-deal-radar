from __future__ import annotations

import duckdb

from deal_radar import cli, datasets
from deal_radar.db import Store


def _parquet(path):
    cols = ("appID, name, release_date, estimated_owners, peak_ccu, price, metacritic_score, positive, negative, recommendations, "
            "achievements, average_playtime_forever, median_playtime_forever, genres, categories, developers, publishers")
    empty = "[]::VARCHAR[]"
    con = duckdb.connect()
    con.execute(
        f"""
        COPY (SELECT * FROM (VALUES
            ('355680', 'Overland', 'Sep 19, 2019', '50000 - 100000', 1::BIGINT, 6.99, 69::BIGINT, 384::BIGINT, 136::BIGINT, 473::BIGINT,
             48::BIGINT, 608::BIGINT, 1167::BIGINT, ['Strategy'], ['Single-player'], ['Finji'], ['Finji']),
            ('1', 'Sin fecha', 'Coming soon', '0 - 20000', 0::BIGINT, 0.0, 0::BIGINT, 0::BIGINT, 0::BIGINT, 0::BIGINT,
             0::BIGINT, 0::BIGINT, 0::BIGINT, {empty}, {empty}, {empty}, {empty}),
            ('355680', 'Repetido', 'Sep 19, 2019', '0 - 0', 0::BIGINT, 1.0, 0::BIGINT, 0::BIGINT, 0::BIGINT, 0::BIGINT,
             0::BIGINT, 0::BIGINT, 0::BIGINT, {empty}, {empty}, {empty}, {empty}),
            ('no-es-numero', 'Mal', 'Jan 1, 2000', '0 - 0', 0::BIGINT, 1.0, 0::BIGINT, 0::BIGINT, 0::BIGINT, 0::BIGINT,
             0::BIGINT, 0::BIGINT, 0::BIGINT, {empty}, {empty}, {empty}, {empty})
        ) AS t({cols})) TO '{path.as_posix()}' (FORMAT PARQUET)
        """
    )


def test_import_fronkon_normalizes_and_skips_bad_rows(tmp_path):
    folder = tmp_path / "datasets"
    (folder / "huggingface-fronkon").mkdir(parents=True)
    _parquet(folder / "huggingface-fronkon" / "games.parquet")
    store = Store(tmp_path / "x.duckdb")
    done = datasets.import_all(store, folder)
    assert done == {"huggingface-fronkon": 2, "mendeley": None}  # el repetido y el de appid inválido no entran
    row = store.catalog_rows(355680)["huggingface-fronkon"]
    assert (row["release_date"], row["owners_low"], row["owners_high"], row["metacritic"], row["genres"]) == ("2019-09-19", 50000, 100000, 69, ["Strategy"])
    assert "release_date" not in store.catalog_rows(1)["huggingface-fronkon"]  # «Coming soon» no es una fecha
    assert datasets.import_all(store, folder)["huggingface-fronkon"] == 2  # re-importar reemplaza, no duplica
    store.close()


def test_catalog_rows_and_unified_view(tmp_path):
    store = Store(tmp_path / "x.duckdb")
    store.con.execute(
        "INSERT INTO dataset_catalog (appid, source, name, release_date, price, metacritic, genres) VALUES (355680, 'huggingface-fronkon', 'Overland', DATE '2019-09-19', 6.99, 69, '[\"Strategy\"]')"
    )
    store.save_external(355680, "reviews", {"label": "Muy positivas", "percent": 80})
    info = datasets.unified(store, 355680)
    assert info["catalog"]["huggingface-fronkon"] == {"name": "Overland", "release_date": "2019-09-19", "price": 6.99, "metacritic": 69, "genres": ["Strategy"]}
    assert info["reviews"]["percent"] == 80
    assert store.catalog_counts() == {"huggingface-fronkon": 1}
    store.close()

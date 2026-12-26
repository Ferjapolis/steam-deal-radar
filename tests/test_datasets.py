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


def test_catalog_json_gives_cost_per_hour_from_the_median():
    from datetime import date

    from deal_radar.web import _catalog_json

    row = {"median_playtime_min": 600, "avg_playtime_min": 1200, "owners_low": 50000, "owners_high": 100000, "metacritic": 69,
           "release_date": date(2019, 9, 19), "price": 6.99}
    info = _catalog_json(row, 5.0, date(2026, 9, 19))
    assert info["hours"] == 10.0 and info["hours_avg"] == 20.0 and info["per_hour"] == 0.5  # usa la mediana, no el promedio
    assert info["owners"] == [50000, 100000] and info["age_years"] == 7.0 and info["metacritic"] == 69
    # sin mediana usa el promedio; con menos de una hora típica no hay costo por hora; gratis tampoco
    assert _catalog_json({"avg_playtime_min": 120}, 6.0, date(2026, 1, 1))["per_hour"] == 3.0
    assert _catalog_json({"median_playtime_min": 30, "avg_playtime_min": 40, "metacritic": 80}, 6.0, date(2026, 1, 1))["per_hour"] is None
    assert _catalog_json({"median_playtime_min": 600}, 0.0, date(2026, 1, 1))["per_hour"] is None
    assert _catalog_json(None, 5.0, date(2026, 1, 1)) is None and _catalog_json({}, 5.0, date(2026, 1, 1)) is None
    assert _catalog_json({"release_date": date(2030, 1, 1)}, 5.0, date(2026, 1, 1))["age_years"] is None  # sin lanzar


def test_catalog_for_prefers_one_row_per_game(tmp_path):
    store = Store(tmp_path / "x.duckdb")
    store.con.execute("INSERT INTO dataset_catalog (appid, source, name, price) VALUES (1, 'a-fuente', 'Uno A', 1.0), (1, 'b-fuente', 'Uno B', 2.0), (2, 'a-fuente', 'Dos', 3.0)")
    got = store.catalog_for([1, 2, 3])
    assert set(got) == {1, 2} and got[1]["name"] == "Uno A"  # gana la primera fuente por nombre
    assert store.catalog_for([]) == {}
    store.close()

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
    assert done == {"huggingface-fronkon": 2, "mendeley": None, "steamcozy-prices": None}  # el repetido y el de appid inválido no entran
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


def _price_zip(path, cents: bool):
    import zipfile

    scale = 100 if cents else 1
    def fmt(v):
        return str(int(round(v * scale))) if cents else f"{v:.2f}"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("PriceHistory/100.csv", "Date,Initialprice,Finalprice,Discount\n"
                   f"2019-04-07,{fmt(20)},{fmt(20)},0\n2019-04-08,{fmt(20)},{fmt(10)},50\n2019-04-09,{fmt(20)},{fmt(5)},75\n2019-04-09,{fmt(20)},{fmt(5)},75\n")
        z.writestr("PriceHistory/200.csv", "Date,Initialprice,Finalprice,Discount\n10-05-2020,10.00,10.00,0\n11-05-2020,10.00,6.00,40\n".replace("10.00", fmt(10)).replace("6.00", fmt(6)))
        z.writestr("PriceHistory/400.csv", f"Date,Initialprice,Finalprice,Discount\n2019-05-01,{fmt(9.99)},{fmt(9.99)},0\n")  # con centavos: así se distingue dólares de centavos
        z.writestr("PriceHistory/leeme.txt", "no es un csv")
        z.writestr("PriceHistory/300.csv", "otra,cosa\n1,2\n")  # columnas que no son las del dataset: se ignora


def test_import_mendeley_prices_in_dollars_or_cents(tmp_path):
    for cents in (False, True):
        folder = tmp_path / ("c" if cents else "d") / "datasets"
        (folder / "mendeley").mkdir(parents=True)
        _price_zip(folder / "mendeley" / "PriceHistory.zip", cents)
        (folder / "mendeley" / "applicationInformation.csv").write_text(
            "appid,type,name,releasedate,freetoplay\n100,game,Uno,2018-01-02,0\n200,game,Dos,15-03-2019,0\n400,game,Cuatro,21-Dec-17,0\n", encoding="utf-8")
        store = Store(tmp_path / ("c" if cents else "d") / "x.duckdb")
        assert datasets.import_all(store, folder)["mendeley"] == 3  # los juegos con precios: 100, 200 y 400
        lows = store.dataset_lows("mendeley")
        assert set(lows) == {100, 200, 400}
        low, day, regular = lows[100]
        assert (low, day.isoformat(), regular) == (5.0, "2019-04-09", 20.0)  # el día repetido cuenta una vez
        assert lows[200][0] == 6.0 and lows[200][1].isoformat() == "2020-05-11"  # fecha día-mes-año
        n = store.con.execute("SELECT count(*), max(discount_pct) FROM dataset_prices WHERE appid = 100").fetchone()
        assert n == (3, 75)
        assert store.catalog_rows(200)["mendeley"]["release_date"] == "2019-03-15" and store.dataset_appids("mendeley") == {100, 200, 400}
        assert store.catalog_rows(400)["mendeley"]["release_date"] == "2017-12-21"  # formato real del dataset: 21-Dec-17
        store.close()


def test_known_lows_use_mendeley_only_when_it_is_lower_or_alone(tmp_path):
    from datetime import date

    store = Store(tmp_path / "x.duckdb")
    store.con.execute(
        "INSERT INTO dataset_prices VALUES (1, 'mendeley', DATE '2020-01-01', 20, 3, 85), (2, 'mendeley', DATE '2020-01-01', 20, 9, 55), (3, 'mendeley', DATE '2020-01-01', 20, 9, 55), (4, 'mendeley', DATE '2020-01-01', 29.99, 7.49, 75)"
    )
    store.save_external(2, "ggdeals", {"retail_low": 5.0, "us_regular": 20.0})  # más barato que el de Mendeley: gana GG.deals
    store.save_external(3, "ggdeals", {"retail_low": 12.0, "us_regular": 20.0})  # Mendeley vio algo más bajo: gana Mendeley
    store.save_external(4, "ggdeals", {"retail_low": 7.96, "us_regular": 39.99})  # más caro en dólares pero con más descuento (80 % contra 75 %)
    lows = cli._known_lows(store)
    assert lows[1] == (3.0, date(2020, 1, 1), "Mendeley (2019-2020)", 20.0)  # sin otra fuente
    assert lows[2][0] == 5.0 and lows[2][2] == "GG.deals"
    assert lows[3][0] == 9.0 and lows[3][2].startswith("Mendeley")
    assert lows[4] == (7.96, None, "GG.deals", 39.99)  # se compara la proporción, no los dólares: Mendeley no lo pisa
    store.close()


def test_import_steamcozy_takes_us_prices_and_lowest_run_of_the_day(tmp_path):
    root = tmp_path / "datasets" / "steamcozy-prices"
    (root / "data" / "2026-07").mkdir(parents=True)
    (root / "watchlist.json").write_text("[]", encoding="utf-8")
    # archivo viejo: sin columna cc (todo EE. UU.)
    (root / "data" / "2026-07" / "2026-07-11_0631.csv").write_text(
        "appid,currency,initial,final,discount_pct,is_free\n400,USD,999,999,0,0\n620,USD,999,499,50,0\n730,USD,0,0,0,1\n", encoding="utf-8")
    # dos corridas del mismo día, con regiones: se queda la más barata de EE. UU. y se ignora Alemania
    header = "appid,cc,currency,initial,final,discount_pct,is_free\n"
    (root / "data" / "2026-07" / "2026-07-12_0617.csv").write_text(header + "620,us,USD,999,499,50,0\n620,de,EUR,899,100,89,0\n", encoding="utf-8")
    (root / "data" / "2026-07" / "2026-07-12_1817.csv").write_text(header + "620,us,USD,999,199,80,0\n", encoding="utf-8")
    store = Store(tmp_path / "x.duckdb")
    assert datasets.import_all(store, tmp_path / "datasets")["steamcozy-prices"] == 2  # 400 y 620; el gratis (730) no entra
    assert store.con.execute("SELECT count(*) FROM dataset_prices WHERE appid = 620").fetchone()[0] == 2  # dos días
    low, day, regular = store.dataset_lows("steamcozy-prices")[620]
    assert (low, day.isoformat(), regular) == (1.99, "2026-07-12", 9.99)  # centavos a dólares; la corrida más barata del día
    n = store.con.execute("SELECT discount_pct FROM dataset_prices WHERE appid = 620 AND day = DATE '2026-07-12'").fetchone()[0]
    assert n == 80
    assert datasets.import_all(store, tmp_path / "datasets")["steamcozy-prices"] == 2  # se puede repetir sin duplicar
    assert store.con.execute("SELECT count(*) FROM dataset_prices WHERE source = 'steamcozy-prices'").fetchone()[0] == 3
    store.close()


def test_known_lows_use_steamcozy_label(tmp_path):
    store = Store(tmp_path / "x.duckdb")
    store.con.execute("INSERT INTO dataset_prices VALUES (1, 'steamcozy-prices', DATE '2026-12-20', 20, 5, 75)")
    assert cli._known_lows(store)[1][2] == "SteamCozy (desde 07/2026)"
    store.close()


def test_refresh_steamcozy_skips_without_clone_and_imports_once(tmp_path, monkeypatch):
    folder = tmp_path / "datasets"
    store = Store(tmp_path / "x.duckdb")
    assert datasets.refresh_steamcozy(store, folder) is None  # sin clon no hace nada (ni baja 1,7 GB)
    root = folder / "steamcozy-prices"
    (root / "data" / "2026-07").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "watchlist.json").write_text("[]", encoding="utf-8")
    (root / "data" / "2026-07" / "2026-07-11_0631.csv").write_text("appid,currency,initial,final,discount_pct,is_free\n620,USD,999,499,50,0\n", encoding="utf-8")
    head = {"value": "aaa"}
    monkeypatch.setattr(datasets, "_git_head", lambda repo: head["value"])
    monkeypatch.setattr(datasets, "fetch_steamcozy", lambda folder: root)
    assert "1 juegos" in datasets.refresh_steamcozy(store, folder)  # nunca se había importado
    assert datasets.refresh_steamcozy(store, folder) == "SteamCozy: sin corridas nuevas."
    head_changes = iter(["aaa", "bbb"])
    monkeypatch.setattr(datasets, "_git_head", lambda repo: next(head_changes))
    assert "actualizado" in datasets.refresh_steamcozy(store, folder)  # el pull trajo cambios

    def boom(folder):
        raise RuntimeError("sin red")

    monkeypatch.setattr(datasets, "_git_head", lambda repo: "ccc")
    monkeypatch.setattr(datasets, "fetch_steamcozy", boom)
    assert "no pude actualizarlo (sin red)" in datasets.refresh_steamcozy(store, folder)  # no rompe el sync
    store.close()


def test_refresh_catalog_only_when_the_file_is_a_month_old(tmp_path, monkeypatch):
    import os
    import time

    folder = tmp_path / "datasets"
    store = Store(tmp_path / "x.duckdb")
    assert datasets.refresh_catalog(store, folder) is None  # nunca se bajó: la primera vez es `datasets fetch`
    target = folder / "huggingface-fronkon" / "games.parquet"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(datasets, "fetch_hf", lambda f, force=False: calls.append(force) or target)
    monkeypatch.setattr(datasets, "import_fronkon", lambda s, p: 1234)
    assert datasets.refresh_catalog(store, folder) is None and not calls  # de hoy: no baja nada
    old = time.time() - 40 * 86400
    os.utime(target, (old, old))
    message = datasets.refresh_catalog(store, folder)
    assert calls == [True] and "1,234 juegos" in message and "40 días" in message

    def boom(f, force=False):
        raise OSError("sin red")

    monkeypatch.setattr(datasets, "fetch_hf", boom)
    assert "no pude actualizarlo (sin red)" in datasets.refresh_catalog(store, folder)  # no rompe el sync
    store.close()


def test_sale_windows_and_calendar_check(tmp_path):
    from datetime import date, timedelta

    from deal_radar.models import SaleEvent

    store = Store(tmp_path / "x.duckdb")
    first = date(2026, 10, 1)
    rows = []
    for i in range(30):  # 30 días, 10 juegos; del 3 al 5 y desde el 28 (en curso al terminar los datos) casi todo con descuento
        day = first + timedelta(days=i)
        on_sale = i in (2, 3, 4) or i >= 27
        for appid in range(1, 11):
            rows.append((appid, "steamcozy-prices", day, 20.0, 10.0 if on_sale else 20.0, 50 if on_sale else 0))
    store.con.executemany("INSERT INTO dataset_prices VALUES (?, ?, ?, ?, ?, ?)", rows)
    windows, span = datasets.sale_windows(store)
    assert span == (date(2026, 10, 1), date(2026, 10, 30))
    assert [(w[0].isoformat(), w[1].isoformat()) for w in windows] == [("2026-10-03", "2026-10-05"), ("2026-10-28", "2026-10-30")]
    assert windows[0][2] == 100.0 and windows[0][3] == 50.0  # % con descuento y descuento mediano

    def event(start, end):
        return SaleEvent("Sale", "seasonal", date.fromisoformat(start), date.fromisoformat(end), "confirmed")

    result = {(e.start.isoformat(), e.end.isoformat()): state for e, state, _ in datasets.check_calendar(
        [event("2026-10-03", "2026-10-05"), event("2026-10-04", "2026-10-08"), event("2026-10-15", "2026-10-18"),
         event("2026-10-28", "2026-11-04"), event("2026-06-25", "2026-07-09")], windows, span)}
    assert result == {
        ("2026-10-03", "2026-10-05"): "ok",
        ("2026-10-04", "2026-10-08"): "difiere",  # la real fue del 3 al 5
        ("2026-10-15", "2026-10-18"): "sin detectar",  # hay datos y no hubo salto
        ("2026-10-28", "2026-11-04"): "en curso",  # arrancó bien; falta ver el fin
        ("2026-06-25", "2026-07-09"): "sin datos",  # antes de que empiece SteamCozy
    }
    assert datasets.sale_windows(Store(tmp_path / "y.duckdb"))[1] is None
    store.close()


def test_fetch_steamcozy_keeps_up_with_a_remote_that_moves_on(tmp_path, monkeypatch):
    """Con el clon superficial, `git pull --ff-only` fallaba en cuanto el remoto sumaba un commit (log del 28/12/2026)."""
    import shutil
    import subprocess

    if shutil.which("git") is None:
        import pytest

        pytest.skip("falta git")
    origin = tmp_path / "origin"
    origin.mkdir()

    def git(*args, cwd=origin):
        subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    (origin / "watchlist.json").write_text("1")
    git("add", "-A"); git("commit", "-q", "-m", "uno")
    monkeypatch.setattr(datasets, "STEAMCOZY_URL", origin.resolve().as_uri())
    folder = tmp_path / "datasets"
    repo = datasets.fetch_steamcozy(folder)
    assert (repo / "watchlist.json").read_text() == "1"
    for n in ("2", "3"):  # el remoto avanza dos veces: cada actualización tiene que seguirlo
        (origin / "watchlist.json").write_text(n)
        git("commit", "-q", "-am", f"corrida {n}")
        datasets.fetch_steamcozy(folder)
        assert (repo / "watchlist.json").read_text() == n
        assert datasets._git_head(repo) == subprocess.run(["git", "-C", str(origin), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()

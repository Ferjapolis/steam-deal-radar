from __future__ import annotations

import json
from datetime import date, datetime, timezone

import httpx
import pytest
from rich.console import Console

from deal_radar import cli
from deal_radar.analysis import Verdict, analyze_game
from deal_radar.db import Store, snapshot_key
from deal_radar.itad import ItadClient, parse_ts
from deal_radar.models import PricePoint, WishlistItem
from deal_radar.steam import WishlistUnavailable, fetch_wishlist

from conftest import ROOT, seasonal_pattern


def itad_history_payload(points):
    return [
        {
            "timestamp": p.ts.strftime("%Y-%m-%dT%H:%M:%S+00:00"),
            "shop": {"id": 61, "name": "Steam"},
            "deal": {
                "price": {"amount": p.price, "amountInt": int(p.price * 100), "currency": "USD"},
                "regular": {"amount": p.regular, "amountInt": int(p.regular * 100), "currency": "USD"},
                "cut": p.cut,
            },
        }
        for p in reversed(points)  # la API devuelve lo más nuevo primero
    ]


def external_response(request: httpx.Request) -> httpx.Response | None:
    """Reseñas de Steam, Steam Deck y CheapShark simuladas (juego 100 conocido, el resto no)."""
    url = request.url
    if url.path.endswith("ajaxgetdeckappcompatibilityreport"):  # Steam Deck: el juego 100 es verificado, el resto sin calificar
        return httpx.Response(200, json={"success": 1, "results": {"resolved_category": 3 if url.params["nAppID"] == "100" else 0}})
    if url.path.endswith("GetTagList/v1/"):  # nombres de las etiquetas de usuario
        return httpx.Response(200, json={"response": {"tags": [{"tagid": 1, "name": "Metroidvania"}, {"tagid": 2, "name": "Mundo abierto"}]}})
    if url.path.endswith("GetItems/v1/") and "include_tag_count" in url.params["input_json"]:
        ids = [i["appid"] for i in json.loads(url.params["input_json"])["ids"]]
        return httpx.Response(200, json={"response": {"store_items": [
            {"appid": a, "success": 1, "tags": [{"tagid": 1, "weight": 900}, {"tagid": 2, "weight": 300}] if a == 100 else []}
            for a in ids]}})
    if url.path.endswith("GetItems/v1/") and "include_reviews" in url.params["input_json"]:
        ids = [i["appid"] for i in json.loads(url.params["input_json"])["ids"]]
        return httpx.Response(200, json={"response": {"store_items": [
            {"appid": a, "success": 1, "reviews": {"summary_filtered": {
                "review_count": 1000, "percent_positive": 80, "review_score_label": "Muy positivas"}}}
            if a == 100 else {"appid": a, "success": 1, "reviews": {}}
            for a in ids]}})
    if url.host == "www.cheapshark.com":
        if url.path.endswith("/stores"):
            return httpx.Response(200, json=[
                {"storeID": "1", "storeName": "Steam", "isActive": 1},
                {"storeID": "7", "storeName": "GOG", "isActive": 1},
                {"storeID": "9", "storeName": "Cerrada", "isActive": 0}])
        if "steamAppID" in url.params:
            return httpx.Response(200, json=[{"gameID": "555"}] if url.params["steamAppID"] == "100" else [])
        assert url.params["id"] == "555"
        return httpx.Response(200, json={
            "cheapestPriceEver": {"price": "2.50", "date": 1700000000},
            "deals": [
                {"storeID": "1", "price": "4.00", "retailPrice": "10.00", "savings": "60.0", "dealID": "a"},
                {"storeID": "7", "price": "3.00", "retailPrice": "10.00", "savings": "70.0", "dealID": "b"},
                {"storeID": "9", "price": "1.00", "retailPrice": "10.00", "savings": "90.0", "dealID": "c"}]})
    return None


def make_router(calendar, calls):
    histories = {
        "id-fiel": seasonal_pattern(calendar, 30.0, 60, until=datetime(2026, 12, 1).date()),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        url = request.url
        if (extra := external_response(request)) is not None:
            return extra
        if url.host == "store.steampowered.com":
            return httpx.Response(200, json={url.params["appids"]: {"success": False}})
        if url.path.endswith("GetItems/v1/"):
            return httpx.Response(200, json={"response": {"store_items": []}})
        if url.host == "api.steampowered.com":
            return httpx.Response(200, json={"response": {"items": [
                {"appid": 100, "priority": 1, "date_added": 1700000000},
                {"appid": 200, "priority": 2, "date_added": 1700000500},
            ]}})
        if url.path == "/games/lookup/v1":
            appid = int(url.params["appid"])
            if appid == 100:
                return httpx.Response(200, json={"found": True, "game": {"id": "id-fiel", "slug": "fiel", "title": "Juego Fiel"}})
            return httpx.Response(200, json={"found": False})
        if url.path == "/games/history/v2":
            assert url.params["shops"] == "61"
            assert url.params["country"] == "AR"
            return httpx.Response(200, json=itad_history_payload(histories.get(url.params["id"], [])))
        return httpx.Response(404)

    return handler


def test_parse_ts_normalizes_to_utc():
    assert parse_ts("2024-03-14T18:00:00+01:00") == datetime(2024, 3, 14, 17, 0)
    assert parse_ts("2024-03-14T17:00:00Z") == datetime(2024, 3, 14, 17, 0)


def test_wishlist_private_raises():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"response": {}})))
    with pytest.raises(WishlistUnavailable):
        fetch_wishlist(client, "123")


def test_retry_on_429():
    responses = iter([httpx.Response(429, headers={"Retry-After": "1"}), httpx.Response(200, json={"found": False})])
    client = httpx.Client(transport=httpx.MockTransport(lambda r: next(responses)))
    assert ItadClient("k", client).lookup_steam_app(1) is None


def test_history_skips_null_deals():
    payload = [
        {"timestamp": "2024-01-02T00:00:00Z", "shop": {"id": 61}, "deal": None},
        {"timestamp": "2024-01-01T00:00:00Z", "shop": {"id": 61},
         "deal": {"price": {"amount": 5, "currency": "USD"}, "regular": {"amount": 10, "currency": "USD"}, "cut": 50}},
    ]
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=payload)))
    pts = ItadClient("k", client).steam_price_history("g", "AR", "2018-01-01T00:00:00Z")
    assert len(pts) == 1 and pts[0].cut == 50


def test_end_to_end_sync_and_report(tmp_path, monkeypatch, calendar, capsys):
    calls = []
    transport = httpx.MockTransport(make_router(calendar, calls))
    monkeypatch.setattr(cli, "make_client", lambda: httpx.Client(transport=transport))
    monkeypatch.setattr(cli, "console", Console(width=250, force_terminal=False))
    monkeypatch.chdir(tmp_path)
    env = tmp_path / ".env"
    env.write_text(
        "ITAD_API_KEY=test\nSTEAM_ID64=76561190000000000\nCOUNTRY=AR\n"
        f"DB_PATH={tmp_path / 'radar.duckdb'}\nCALENDAR_PATH={ROOT / 'data' / 'sales_calendar.csv'}\n"
    )
    for key in ("ITAD_API_KEY", "STEAM_ID64", "COUNTRY", "DB_PATH", "CALENDAR_PATH", "HISTORY_SINCE"):
        monkeypatch.delenv(key, raising=False)

    assert cli.main(["--env", str(env), "sync"]) == 0
    store = Store(tmp_path / "radar.duckdb")
    games = store.wishlist_games()
    assert [g.appid for g in games] == [100, 200]
    assert games[0].title == "Juego Fiel" and games[1].itad_id is None
    n_points = len(store.history("id-fiel"))
    assert n_points > 10
    store.close()

    # segundo sync: incremental, sin duplicados ni nuevos lookups
    calls.clear()
    assert cli.main(["--env", str(env), "sync"]) == 0
    assert not any(c.url.path == "/games/lookup/v1" for c in calls)
    store = Store(tmp_path / "radar.duckdb")
    assert len(store.history("id-fiel")) == n_points
    store.close()

    csv_path = tmp_path / "out.csv"
    assert cli.main(["--env", str(env), "report", "--today", "2026-12-10", "--csv", str(csv_path)]) == 0
    out = capsys.readouterr().out
    assert "Juego Fiel" in out and "ESPERAR" in out
    rows = csv_path.read_text(encoding="utf-8").splitlines()
    assert len(rows) == 3
    assert "Winter Sale 2026" in rows[1]


def snapshot(ts: datetime, cut: int) -> PricePoint:
    return PricePoint(ts=ts, price=10 * (1 - cut / 100), regular=10, cut=cut)


def analyze_snapshots(calendar, points, today):
    return analyze_game(
        appid=1, title="x", priority=1, points=points, events=calendar, today=today, snapshots=True
    )


def test_snapshots_only_count_events_observed(calendar):
    # una foto en la Winter Sale 2025 no dice nada de las estacionales siguientes
    points = [snapshot(datetime(2025, 12, 20, 20), 80), snapshot(datetime(2026, 12, 10, 12), 0)]
    report = analyze_snapshots(calendar, points, date(2026, 12, 10))
    assert [cut for _, cut in report.seasonal_cuts] == [80]
    assert report.verdict == Verdict.FEW_DATA


def test_snapshots_buy_without_historical_low_and_expire(calendar):
    points = [snapshot(datetime(2026, 12, 20, 20), 20)]
    today = date(2026, 12, 21)
    assert analyze_snapshots(calendar, points, today).verdict == Verdict.FEW_DATA

    points = [snapshot(datetime(2026, 12, 20, 20), 75)]
    report = analyze_snapshots(calendar, points, today)
    assert report.verdict == Verdict.BUY and report.low_price is None
    assert "mínimo" not in report.reason

    stale = analyze_snapshots(calendar, points, date(2027, 2, 1))
    assert stale.verdict == Verdict.FEW_DATA and "corré sync" in stale.reason


def test_sync_and_report_without_itad_key(tmp_path, monkeypatch, capsys):
    def handler(request: httpx.Request) -> httpx.Response:
        url = request.url
        if (extra := external_response(request)) is not None:
            return extra
        if url.path.endswith("GetItems/v1/"):
            return httpx.Response(200, json={"response": {"store_items": []}})
        if url.host == "api.steampowered.com":
            return httpx.Response(200, json={"response": {"items": [{"appid": 100}, {"appid": 200}]}})
        assert url.host == "store.steampowered.com"
        assert url.params["cc"] == "AR"
        if url.params["filters"].startswith("basic"):
            return httpx.Response(200, json={url.params["appids"]: {"success": True, "data": {
                "name": f"Juego {url.params['appids']}",
                "short_description": "Un &quot;clásico&quot;",
                "genres": [{"description": "Acción"}],
            }}})
        price = {"currency": "USD", "initial": 1000, "final": 250, "discount_percent": 75}
        return httpx.Response(200, json={
            "100": {"success": True, "data": {"price_overview": price}},
            "200": {"success": True, "data": []},  # gratis
        })

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(cli, "make_client", lambda: httpx.Client(transport=transport))
    monkeypatch.setattr(cli, "console", Console(width=250, force_terminal=False))
    monkeypatch.chdir(tmp_path)
    env = tmp_path / ".env"
    env.write_text(
        "ITAD_API_KEY=\nSTEAM_ID64=76561190000000000\nCOUNTRY=AR\n"
        f"DB_PATH={tmp_path / 'radar.duckdb'}\nCALENDAR_PATH={ROOT / 'data' / 'sales_calendar.csv'}\n"
    )
    for key in ("ITAD_API_KEY", "STEAM_ID64", "COUNTRY", "DB_PATH", "CALENDAR_PATH", "HISTORY_SINCE"):
        monkeypatch.delenv(key, raising=False)

    assert cli.main(["--env", str(env), "sync"]) == 0
    store = Store(tmp_path / "radar.duckdb")
    [point] = store.history(snapshot_key(100))
    assert (point.price, point.regular, point.cut) == (2.5, 10.0, 75)
    assert store.history(snapshot_key(200)) == []
    assert store.appids_pending_lookup() == [100, 200]  # ITAD los buscará cuando haya clave
    store.close()

    assert cli.main(["--env", str(env), "report", "--no-csv"]) == 0
    out = capsys.readouterr().out
    assert "Juego 100" in out and "COMPRAR" in out and "Fuente provisional" in out

    served = []
    monkeypatch.setattr(cli, "serve_app", lambda app, port, open_browser=True: served.append(app.out_dir))
    assert cli.main(["--env", str(env), "web", "--no-open"]) == 0
    assert (served[0] / "index.html").exists()
    data = json.loads((served[0] / "data.json").read_text(encoding="utf-8"))
    assert data["summary"] == {"COMPRAR": 1, "SIN DATOS": 1} and data["notice"] is None
    assert data["games"][0]["title"] == "Juego 100"
    details = data["games"][0]["details"]
    assert details["description"] == 'Un "clásico"' and details["genres"] == ["Acción"]

    game = data["games"][0]
    assert game["reviews"] == {"label": "Muy positivas", "total": 1000, "percent": 80}
    assert game["shops"]["lowest_ever"] == 2.5 and game["shops"]["best_other"]["store"] == "GOG"
    assert game["shops"]["cheaper_than_steam"] is False  # hoy Steam cuesta US$2.50 < US$3.00
    assert data["games"][1]["reviews"] is None and data["games"][1]["shops"] is None

    # un segundo sync enseguida no vuelve a pedir reseñas (7 días) ni precios (20 h)
    calls = []
    inner = transport.handler
    monkeypatch.setattr(transport, "handler", lambda r: (calls.append(r), inner(r))[1])
    assert cli.main(["--env", str(env), "sync"]) == 0
    assert not any("include_reviews" in r.url.params.get("input_json", "") for r in calls)
    assert not any(r.url.host == "www.cheapshark.com" for r in calls)
    assert any(r.url.host.endswith("steampowered.com") for r in calls)  # el sync sí corrió (trae las wishlists)
    assert not any("price_overview" in r.url.params.get("filters", "") for r in calls)  # precios consultados hace menos de 12 h
    assert not any(r.url.host == "store.steampowered.com" and "appdetails" in r.url.path for r in calls)  # ni fichas ni precios repetidos


def test_external_sources_survive_failures(tmp_path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if "include_reviews" in request.url.params.get("input_json", "") or request.url.host == "www.cheapshark.com":
            return httpx.Response(503)
        return httpx.Response(200, json={})

    store = Store(tmp_path / "x.duckdb")
    store.replace_wishlist([WishlistItem(1, None, None)])
    client = httpx.Client(transport=httpx.MockTransport(handler))
    cli._sync_external(store, client, "AR", datetime(2026, 1, 1))  # no debe levantar
    assert store.external("reviews") == {} and store.external("cheapshark") == {}
    store.close()


# --- grupo familiar -----------------------------------------------------------

from deal_radar.config import Settings, load_members
from deal_radar.family import build_family, saga_key
from deal_radar.models import AppInfo


def test_saga_key_groups_sequels_and_subtitles():
    assert saga_key("Portal 2") == saga_key("Portal: Still Alive") == saga_key("PORTAL™") == "portal"
    assert saga_key("Dark Souls III") == saga_key("Dark Souls: Remastered") == "dark souls"
    assert saga_key("Cat Cafe Manager") != saga_key("Cult of the Lamb")


def test_build_family_scores_wishlist_against_owned_sagas():
    members = {"1": "Fer", "2": "Ana"}
    family = build_family(
        members=members,
        wishlists={"1": {20}, "2": {20, 30}},
        libraries={"1": {10: ("Portal", 600), 30: ("Solo", 0)}, "2": {10: ("Portal", 1200)}},
        infos={20: AppInfo("Portal 2", franchise="Portal")},
        titles={30: "Solo"},
    )
    portal2 = family.games[20]
    assert portal2.wanted_by == ["Ana", "Fer"] and portal2.owned_by == []
    assert portal2.saga == "Portal" and portal2.saga_owned == ["Portal"]
    assert portal2.saga_hours == 30.0
    assert portal2.score == 3 * 2 + 1 + 2
    assert family.games[30].owned_by == ["Fer"] and family.games[30].score == 3  # lo quiere Ana; sin saga
    [saga] = family.sagas
    assert saga.name == "Portal" and saga.players == {"Ana": 20.0, "Fer": 10.0}
    assert saga.wishlist == [(20, "Portal 2")]


def test_load_members_validates(tmp_path):
    ok = tmp_path / "family.toml"
    ok.write_text('[[member]]\nname = "Ana"\nsteamid = "76561190000000002"\n', encoding="utf-8")
    assert [m.name for m in load_members(ok)] == ["Ana"]
    bad = tmp_path / "bad.toml"
    bad.write_text('[[member]]\nname = "Ana"\nsteamid = "123"\n', encoding="utf-8")
    with pytest.raises(SystemExit):
        load_members(bad)


def test_family_sync_and_web(tmp_path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        url = request.url
        if (extra := external_response(request)) is not None:
            return extra
        if url.host == "store.steampowered.com":
            return httpx.Response(200, json={url.params["appids"]: {"success": False}})
        path = url.path
        if path.endswith("GetWishlist/v1/"):
            items = {"76561190000000001": [{"appid": 20}], "76561190000000002": [{"appid": 20}, {"appid": 30}]}
            return httpx.Response(200, json={"response": {"items": items[url.params["steamid"]]}})
        if path.endswith("GetOwnedGames/v1/"):
            assert url.params["key"] == "clave"
            if url.params["steamid"].endswith("2"):  # perfil con la biblioteca oculta
                return httpx.Response(200, json={"response": {}})
            return httpx.Response(200, json={"response": {"games": [
                {"appid": 10, "name": "Portal", "playtime_forever": 300},
            ]}})
        assert path.endswith("GetItems/v1/")
        ids = [i["appid"] for i in json.loads(url.params["input_json"])["ids"]]
        names = {10: ("Portal", None), 20: ("Portal 2", "Portal"), 30: ("Otro", None)}
        return httpx.Response(200, json={"response": {"store_items": [
            {"appid": a, "name": names[a][0], "success": 1,
             "basic_info": {"franchises": [{"name": names[a][1]}] if names[a][1] else []}}
            for a in ids if a in names
        ]}})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(cli, "make_client", lambda: httpx.Client(transport=transport))
    monkeypatch.setattr(cli, "console", Console(width=250, force_terminal=False))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "family.toml").write_text(
        '[[member]]\nname = "Fer"\nsteamid = "76561190000000001"\n'
        '[[member]]\nname = "Ana"\nsteamid = "76561190000000002"\n',
        encoding="utf-8",
    )
    env = tmp_path / ".env"
    env.write_text(
        "ITAD_API_KEY=\nSTEAM_API_KEY=clave\nCOUNTRY=AR\n"
        f"FAMILY_PATH={tmp_path / 'family.toml'}\nDB_PATH={tmp_path / 'radar.duckdb'}\n"
        f"CALENDAR_PATH={ROOT / 'data' / 'sales_calendar.csv'}\n"
    )
    for key in ("ITAD_API_KEY", "STEAM_ID64", "STEAM_API_KEY", "COUNTRY", "DB_PATH", "CALENDAR_PATH", "FAMILY_PATH"):
        monkeypatch.delenv(key, raising=False)

    # historial de compras transcripto (data/purchases/<steamID>.json): el sync lo carga a la base
    (tmp_path / "purchases").mkdir()
    (tmp_path / "purchases" / "76561190000000001.json").write_text(json.dumps({"transactions": [
        {"date": "2025-02-15", "kind": "ingame", "items": ["Capsula"], "total": 0.25, "currency": "USD"},
        {"date": "2025-02-15", "kind": "ingame", "items": ["Capsula"], "total": 0.25, "currency": "USD"},
    ]}), encoding="utf-8")
    assert cli.main(["--env", str(env), "sync"]) == 0
    store = Store(tmp_path / "radar.duckdb")
    assert sorted(g.appid for g in store.wishlist_games()) == [20, 30]  # wishlist conjunta
    assert [t.total for t in store.purchases("76561190000000001")] == [0.25, 0.25]  # las repetidas no se pierden
    assert store.purchases("76561190000000002") == []
    assert set(store.member_libraries()) == {"76561190000000001"}  # la de Ana está oculta
    assert store.app_infos()[20].franchise == "Portal"
    store.close()

    served = []
    monkeypatch.setattr(cli, "serve_app", lambda app, port, open_browser=True: served.append(app.out_dir))
    assert cli.main(["--env", str(env), "web", "--no-open"]) == 0
    data = json.loads((served[0] / "data.json").read_text(encoding="utf-8"))
    assert data["family"]["members"] == ["Ana", "Fer"] and data["family"]["has_library"]
    assert data["no_library"] == ["Ana"]  # su perfil es privado: la web avisa que no hay biblioteca
    game = next(g for g in data["games"] if g["appid"] == 20)["family"]
    assert game["wanted_by"] == ["Ana", "Fer"] and game["saga"] == "Portal" and game["saga_owned"] == ["Portal"]

    history = data["history"]
    assert history["wishlist"]["series"].keys() == {"Ana", "Fer"}
    assert history["library"]["has"] and len(history["library"]["dates"]) == 1
    assert len(history["run_dates"]) == 1 and "20" in history["prices"] or history["prices"] == {}


def test_settings_without_family_file_uses_steam_id(tmp_path, monkeypatch):
    for key in ("STEAM_ID64", "FAMILY_PATH"):
        monkeypatch.delenv(key, raising=False)
    env = tmp_path / ".env"
    env.write_text("STEAM_ID64=76561190000000009\nFAMILY_PATH=" + str(tmp_path / "no.toml") + "\n")
    settings = Settings.from_env(env)
    assert [(m.name, m.steamid) for m in settings.members()] == [("Yo", "76561190000000009")]


def test_cheapshark_unknown_game_is_not_an_error():
    from deal_radar.cheapshark import lookup_game

    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404, json=[])))
    assert lookup_game(client, 730) is None


def test_cheapshark_sync_is_capped_and_resumes(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "CHEAPSHARK_CALLS_PER_DAY", 1 + 2 * 3)  # /stores + 3 juegos nuevos
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/stores"):
            return httpx.Response(200, json=[])
        if "steamAppID" in request.url.params:
            return httpx.Response(200, json=[{"gameID": request.url.params["steamAppID"]}])
        return httpx.Response(200, json={"cheapestPriceEver": {}, "deals": []})

    store = Store(tmp_path / "x.duckdb")
    store.replace_wishlist([WishlistItem(a, None, None) for a in range(1, 6)])
    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(cli.http_mod, "_sleep", lambda s: None)
    monkeypatch.setattr(cli, "fetch_reviews", lambda *a: {})
    cli._sync_external(store, client, "AR", datetime(2026, 1, 1))
    assert len(store.external("cheapshark")) == 3
    cli._sync_external(store, client, "AR", datetime(2026, 1, 1, 1))  # mismo día: el presupuesto ya se gastó
    assert len(store.external("cheapshark")) == 3
    cli._sync_external(store, client, "AR", datetime(2026, 1, 2))  # día nuevo: los 2 que faltan
    assert len(store.external("cheapshark")) == 5
    store.close()


def test_cheapshark_429_blocks_without_retrying_and_waits(tmp_path, monkeypatch):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(429, json={"message": "blocked"})

    store = Store(tmp_path / "x.duckdb")
    store.replace_wishlist([WishlistItem(a, None, None) for a in range(1, 4)])
    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(cli.http_mod, "_sleep", lambda s: None)
    monkeypatch.setattr(cli, "fetch_reviews", lambda *a: {})
    monkeypatch.setattr(cli, "fetch_deck", lambda *a: {"category": 0})
    monkeypatch.setattr(cli, "fetch_tags", lambda *a: {})
    monkeypatch.setattr(cli, "fetch_tag_names", lambda *a: {})
    cli._sync_external(store, client, "AR", datetime(2026, 1, 1, 10))
    assert len(calls) == 1  # un solo intento, sin reintentos
    cli._sync_external(store, client, "AR", datetime(2026, 1, 1, 11))  # dentro de la espera: ni se consulta
    assert len(calls) == 1
    cli._sync_external(store, client, "AR", datetime(2026, 1, 1, 13))  # pasó la espera: vuelve a probar
    assert len(calls) == 2
    assert store.external("cheapshark") == {}
    store.close()


# --- GG.deals ---------------------------------------------------------------------

def ggdeals_handler(request: httpx.Request) -> httpx.Response:
    assert request.url.host == "api.gg.deals" and request.url.params["region"] == "us"
    if request.url.params["key"] != "buena":
        return httpx.Response(400, json={"success": False, "data": {"message": "You need to confirm your email address."}})
    ids = request.url.params["ids"].split(",")
    assert len(ids) <= 100
    known = {"1": {"title": "Uno", "url": "https://gg.deals/game/uno/", "prices": {
        "currentRetail": "5.00", "currentKeyshops": None, "historicalRetail": "2.50",
        "historicalKeyshops": "1.00", "currency": "USD"}}}
    return httpx.Response(200, json={"success": True, "data": {i: known.get(i) for i in ids}})


def test_ggdeals_parses_and_batches():
    from deal_radar.ggdeals import fetch_prices as gg_prices

    client = httpx.Client(transport=httpx.MockTransport(ggdeals_handler))
    found = gg_prices(client, "buena", [1, 2] + list(range(10, 230)))  # 3 lotes
    assert found == {1: {"retail_low": 2.5, "keyshop_low": 1.0, "retail_now": 5.0,
                         "currency": "USD", "url": "https://gg.deals/game/uno/"}}


def test_ggdeals_sync_stores_and_wins_over_cheapshark(tmp_path):
    store = Store(tmp_path / "x.duckdb")
    store.replace_wishlist([WishlistItem(1, None, None), WishlistItem(2, None, None)])
    deals = [{"store": "Steam", "is_steam": True, "price": 5.0, "retail": 10.0, "cut": 50, "deal_id": "x"}]
    store.save_external(1, "cheapshark", {"game_id": "9", "lowest_ever": 0.5, "lowest_ever_at": None, "deals": deals})
    store.save_external(2, "cheapshark", {"game_id": "8", "lowest_ever": 3.0, "lowest_ever_at": None, "deals": deals})
    def handler(request):
        if request.url.host == "store.steampowered.com":
            assert request.url.params["cc"] == "US"
            return httpx.Response(200, json={"1": {"success": True, "data": {"price_overview": {
                "currency": "USD", "initial": 1000, "final": 500, "discount_percent": 50}}}})
        return ggdeals_handler(request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cli._sync_ggdeals(store, client, "buena", [1, 2], datetime(2026, 1, 1))
    assert store.external("ggdeals")[2][0] == {}  # GG.deals no lo conoce: se guarda vacío
    lows = cli._known_lows(store)
    assert lows[1] == (2.5, None, "GG.deals", 10.0)  # manda GG.deals, con la lista de EE. UU.
    assert lows[2] == (3.0, None, "CheapShark", 10.0)  # sin dato de GG.deals: CheapShark (lista de sus ofertas)
    # dentro de los 7 días no vuelve a consultar
    cli._sync_ggdeals(store, httpx.Client(transport=httpx.MockTransport(lambda r: 1 / 0)), "buena", [1, 2], datetime(2026, 1, 3))
    store.close()


def test_ggdeals_saves_each_batch_and_keeps_them_when_a_later_one_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=250, force_terminal=False))
    store = Store(tmp_path / "x.duckdb")
    calls = []

    def handler(request):
        if request.url.host == "store.steampowered.com":
            return httpx.Response(200, json={})
        calls.append(request.url.params["ids"])
        if len(calls) == 2:
            return httpx.Response(200, json={"success": False, "data": {"message": "rate limit"}})
        return ggdeals_handler(request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    appids = [1] + list(range(1000, 1230))  # 231 juegos = 3 lotes
    cli._sync_ggdeals(store, client, "buena", appids, datetime(2026, 1, 1))
    saved = store.external("ggdeals")
    assert len(calls) == 2 and len(saved) == 100  # el lote 1 quedó guardado; el 2 (rechazado) y el 3, no
    assert 1 in saved and all(a not in saved for a in appids[100:])
    store.close()


def test_ggdeals_200_without_result_is_not_cached_as_unknown(tmp_path, monkeypatch):
    import pytest
    from deal_radar.ggdeals import GGDealsError, fetch_batch

    monkeypatch.setattr(cli, "console", Console(width=250, force_terminal=False))
    for body in ({"success": False, "data": {"message": "rate limit"}}, {"success": True, "data": None}, []):
        client = httpx.Client(transport=httpx.MockTransport(lambda r, b=body: httpx.Response(200, json=b)))
        with pytest.raises(GGDealsError):
            fetch_batch(client, "buena", [1])
        store = Store(tmp_path / f"{abs(hash(str(body)))}.duckdb")
        cli._sync_ggdeals(store, client, "buena", [1, 2], datetime(2026, 1, 1))
        assert store.external("ggdeals") == {}
        store.close()


def test_known_lows_keep_cheapshark_date_only_for_the_same_minimum(tmp_path):
    store = Store(tmp_path / "x.duckdb")
    deals = [{"store": "Steam", "is_steam": True, "price": 5.0, "retail": 10.0, "cut": 50, "deal_id": "x"}]
    at = int(datetime(2023, 5, 1, tzinfo=timezone.utc).timestamp())
    store.save_external(1, "cheapshark", {"game_id": "9", "lowest_ever": 2.5, "lowest_ever_at": at, "deals": deals})
    store.save_external(2, "cheapshark", {"game_id": "8", "lowest_ever": 1.0, "lowest_ever_at": at, "deals": deals})
    for appid in (1, 2):
        store.save_external(appid, "ggdeals", {"retail_low": 2.5, "us_regular": 10.0})
    lows = cli._known_lows(store)
    assert lows[1] == (2.5, date(2023, 5, 1), "GG.deals", 10.0)  # es el mismo mínimo: conserva la fecha
    assert lows[2] == (2.5, None, "GG.deals", 10.0)  # CheapShark tiene otro (con key shops): sin fecha
    store.close()


def test_ggdeals_bad_key_does_not_break_sync(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=250, force_terminal=False))
    store = Store(tmp_path / "x.duckdb")
    client = httpx.Client(transport=httpx.MockTransport(ggdeals_handler))
    cli._sync_ggdeals(store, client, "mala", [1], datetime(2026, 1, 1))  # no debe levantar
    assert store.external("ggdeals") == {}
    store.close()

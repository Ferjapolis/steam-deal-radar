"""Recomendaciones de la lista de deseos según el perfil de cada integrante (datos inventados)."""

from datetime import datetime

import httpx

from deal_radar.recommend import build_recommendations
from deal_radar.steam import fetch_tag_names, fetch_tags

METROIDVANIA, SHOOTER, COZY = 1, 2, 3
STORY = {"categories": ["Un jugador"], "genres": ["Aventura"], "developers": ["Estudio A"]}
VERSUS = {"categories": ["JcJ"], "genres": ["Acción"], "developers": ["Estudio B"]}


def _build(rows, **over):
    args = dict(
        members={"s1": "Ana", "s2": "Beto"},
        rows=rows,
        wishlists={"s1": {30}, "s2": {30, 31}},
        tags={
            10: [[METROIDVANIA, 900]], 11: [[METROIDVANIA, 800]], 12: [[SHOOTER, 900]],
            30: [[METROIDVANIA, 700]], 31: [[SHOOTER, 700]], 32: [[COZY, 700]],
        },
        tag_names={METROIDVANIA: "Metroidvania", SHOOTER: "Shooter", COZY: "Acogedor"},
        details={10: STORY, 11: STORY, 12: VERSUS, 30: STORY, 31: VERSUS, 32: STORY},
        catalog={10: {"avg_playtime": 10}, 11: {"avg_playtime": 10}},
        titles={10: "Hollow A", 11: "Hollow B", 12: "Arena", 30: "Nuevo Metroidvania", 31: "Nuevo Shooter", 32: "Granja"},
        wishlist_games={30: {"verdict": "COMPRAR"}, 31: {"verdict": "ESPERAR"}, 32: {"verdict": "COMPRAR"}},
    )
    args.update(over)
    return build_recommendations(**args)


def test_each_member_gets_games_close_to_what_they_play():
    rows = [("s1", 10, "Hollow A", 900, 0, None), ("s1", 11, "Hollow B", 600, 0, None), ("s2", 12, "Arena", 3000, 0, None)]
    out = _build(rows)["members"]
    assert out["Ana"][0]["title"] == "Nuevo Metroidvania" and out["Ana"][0]["fit"] == 100
    assert out["Beto"][0]["title"] == "Nuevo Shooter"
    assert set(out["Ana"][0]["because"]["games"]) == {"Hollow A", "Hollow B"}
    assert out["Ana"][0]["because"]["tags"] == ["Metroidvania"]
    assert out["Ana"][0]["verdict"] == "COMPRAR"


def test_untouched_and_owned_games_do_not_shape_the_profile_or_show_up():
    rows = [("s1", 10, "Hollow A", 900, 0, None), ("s1", 12, "Arena", 0, 0, None), ("s1", 30, "Nuevo Metroidvania", 60, 0, None)]
    out = _build(rows)["members"]["Ana"]
    assert all(g["appid"] != 30 for g in out)  # ya lo tiene
    assert all(g["appid"] != 31 for g in out)  # el shooter nunca lo abrió: no hay afinidad
    assert out[0]["wanted_by"] == []  # nadie lo tiene en la lista una vez comprado... no figura


def test_wanted_by_and_fit_per_game():
    rows = [("s1", 10, "Hollow A", 900, 0, None), ("s2", 12, "Arena", 3000, 0, None)]
    result = _build(rows, wishlists={"s1": {31}, "s2": {31}})
    row = next(g for g in result["members"]["Beto"] if g["appid"] == 31)
    assert row["wanted_by"] == ["Ana", "Beto"]
    assert [f["member"] for f in result["fit"][31]] == ["Beto"]  # a Ana (metroidvania) no le toca


def test_dlc_and_games_without_tags_are_skipped_and_no_profile_means_no_entry():
    rows = [("s1", 10, "Hollow A", 900, 0, None)]
    out = _build(rows, dlc={30}, tags={10: [[METROIDVANIA, 900]], 30: [[METROIDVANIA, 900]]})
    assert out["members"] == {}  # el único candidato es un DLC
    assert _build([])["members"] == {}


def test_story_game_weight_grows_with_progress():
    rows_a = [("s1", 10, "Hollow A", 60, 0, None), ("s1", 12, "Arena", 600, 0, None)]  # casi no avanzó en el metroidvania
    rows_b = [("s1", 10, "Hollow A", 900, 0, None), ("s1", 12, "Arena", 600, 0, None)]  # lo terminó (15 h de 10)
    fit_a = {g["appid"]: g["fit"] for g in _build(rows_a)["members"]["Ana"]}
    fit_b = {g["appid"]: g["fit"] for g in _build(rows_b)["members"]["Ana"]}
    assert fit_a[30] < fit_b[30]


def test_fetch_tags_and_names_parse_steam_answers():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("GetTagList/v1/"):
            return httpx.Response(200, json={"response": {"tags": [{"tagid": 1, "name": "Metroidvania"}, {"tagid": 9}]}})
        return httpx.Response(200, json={"response": {"store_items": [
            {"appid": 5, "success": 1, "tags": [{"tagid": 1, "weight": 10}, {"tagid": 2, "weight": 3}]},
            {"appid": 6, "success": 1},
            {"appid": 7, "success": 2, "tags": [{"tagid": 1, "weight": 10}]},
        ]}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert fetch_tags(client, [5, 6, 7], "AR") == {5: [[1, 10], [2, 3]]}
        assert fetch_tag_names(client) == {1: "Metroidvania"}


def test_discovery_pool_keeps_the_best_reviewed_outside_the_lists():
    from datetime import date
    from deal_radar.recommend import discovery_pool, wilson

    def game(appid, positive, negative):
        return {"appid": appid, "name": f"J{appid}", "price": 5.0, "release_date": date(2020, 1, 1), "positive": positive, "negative": negative, "developers": []}

    catalog = [game(1, 950, 50), game(2, 19, 1), game(3, 9500, 500), game(4, 900, 100)]
    pool = discovery_pool(catalog, exclude={3}, size=2)
    assert list(pool) == [1, 4]  # el 3 ya está en una lista; 2 tiene pocas reseñas y pierde contra el 1 y el 4
    assert pool[1]["percent"] == 95 and pool[1]["reviews"] == 1000 and pool[1]["year"] == 2020
    assert wilson(19, 1) < wilson(950, 50)


def test_discoveries_follow_each_profile_and_penalise_the_very_popular():
    rows = [("s1", 10, "Hollow A", 900, 0, None), ("s2", 12, "Arena", 3000, 0, None)]
    pool = {
        40: {"title": "Metroidvania chico", "price": 8.0, "year": 2022, "reviews": 600, "percent": 95, "developers": []},
        41: {"title": "Metroidvania famoso", "price": 20.0, "year": 2018, "reviews": 60000, "percent": 97, "developers": []},
        42: {"title": "Otro shooter", "price": 10.0, "year": 2020, "reviews": 900, "percent": 90, "developers": []},
    }
    tags = {10: [[METROIDVANIA, 900]], 12: [[SHOOTER, 900]], 40: [[METROIDVANIA, 800]], 41: [[METROIDVANIA, 800]], 42: [[SHOOTER, 800]]}
    base = dict(
        members={"s1": "Ana", "s2": "Beto"}, rows=rows, wishlists={}, tags=tags, tag_names={METROIDVANIA: "Metroidvania", SHOOTER: "Shooter"},
        details={10: STORY, 12: VERSUS}, catalog={10: {"avg_playtime": 10}}, titles={10: "Hollow A", 12: "Arena"}, wishlist_games={},
    )
    from deal_radar.recommend import build_recommendations
    out = build_recommendations(**base, pool=pool, lows={40: (2.0, None, "SteamCozy", 8.0)})["discover"]
    assert [g["appid"] for g in out["Ana"]] == [40, 41]  # el famoso pierde un poco aunque tenga las mismas etiquetas
    assert out["Ana"][0]["fit"] == 100 and out["Ana"][1]["fit"] < 100
    assert out["Ana"][0]["max_cut"] == 75 and out["Ana"][1]["max_cut"] is None
    assert [g["appid"] for g in out["Beto"]] == [42]
    assert out["Ana"][0]["because"]["games"] == ["Hollow A"]


def test_backlog_orders_untouched_and_paused_games_by_taste():
    from deal_radar.recommend import build_backlog

    rows = [
        ("s1", 10, "Hollow A", 900, 0, None), ("s1", 11, "Hollow B", 600, 0, None),  # lo que Ana juega: metroidvania
        ("s1", 30, "Sin tocar M", 0, 0, None),  # metroidvania sin tocar
        ("s1", 31, "Sin tocar S", 10, 0, None),  # shooter sin tocar (10 min)
        ("s1", 32, "A medias", 120, 0, None),  # metroidvania de historia con poco avance
    ]
    tags = {10: [[METROIDVANIA, 900]], 11: [[METROIDVANIA, 800]], 30: [[METROIDVANIA, 700]], 31: [[SHOOTER, 700]], 32: [[METROIDVANIA, 700]]}
    catalog = {a: {"positive": 900, "negative": 100, "avg_playtime": 600, "price": 10.0} for a in tags}
    engagement = {"members": {"Ana": {"games": [{"appid": 32, "status": "en pausa", "progress": 0.2, "hours": 2.0, "estimate": 10.0}]}}}
    out = build_backlog(
        members={"s1": "Ana"}, rows=rows, tags=tags, tag_names={METROIDVANIA: "Metroidvania", SHOOTER: "Shooter"},
        details={a: STORY for a in tags}, catalog=catalog, titles={}, engagement=engagement,
    )["Ana"]
    assert out["untouched"] == 2 and out["untouched_value"] == 20.0 and out["resume"] == 1
    kinds = {i["appid"]: i["kind"] for i in out["items"]}
    assert kinds == {30: "new", 31: "new", 32: "resume"}  # lo que ya está en curso (10 y 11) no es pendiente
    assert [i["appid"] for i in out["items"]][-1] == 31  # el shooter queda último: no se parece a lo que juega
    resumed = next(i for i in out["items"] if i["appid"] == 32)
    assert resumed["progress"] == 0.2 and resumed["because"]["tags"] == ["Metroidvania"]

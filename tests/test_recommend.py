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

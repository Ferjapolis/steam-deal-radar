"""Prueba del modelo de recomendaciones contra lo ya jugado (datos inventados)."""

from datetime import date

from deal_radar.backtest import auc, run_backtest

STORY = {"categories": ["Un jugador"], "genres": ["Aventura"], "developers": []}


def test_auc_counts_wins_and_ties():
    assert auc([3, 4], [1, 2]) == 1.0
    assert auc([1, 2], [3, 4]) == 0.0
    assert auc([1, 1], [1, 1]) == 0.5
    assert auc([], [1]) is None


def _world(extra_unplayed_tag=2):
    """Ana juega todo lo del tag 1 y no toca lo del tag 2: el perfil tiene que separarlos."""
    rows, tags, details, catalog = [], {}, {}, {}
    for i in range(1, 9):  # 8 de metroidvania, jugados
        rows.append(("s1", i, f"A{i}", 1200, 0, None)); tags[i] = [[1, 900]]
    for i in range(11, 19):  # 8 de simulador, sin tocar
        rows.append(("s1", i, f"B{i}", 0, 0, None)); tags[i] = [[extra_unplayed_tag, 900]]
    for appid in tags:
        details[appid] = STORY
        catalog[appid] = {"positive": 900 + appid, "negative": 100, "avg_playtime": 600}
    return rows, tags, details, catalog


def test_profile_separates_played_from_untouched():
    rows, tags, details, catalog = _world()
    out = run_backtest(members={"s1": "Ana"}, rows=rows, tags=tags, details=details, catalog=catalog)
    ana = out["members"]["Ana"]
    assert (ana["played"], ana["unplayed"]) == (8, 8)
    assert ana["auc_profile"] == 1.0  # lo del tag 1 siempre puntúa más que lo del tag 2
    assert ana["top_quartile_played"] == 1.0 and ana["bottom_quartile_played"] == 0.0
    assert out["all"]["auc_profile"] == 1.0


def test_members_with_too_few_games_are_left_out():
    rows, tags, details, catalog = _world()
    out = run_backtest(members={"s1": "Ana"}, rows=rows[:6], tags=tags, details=details, catalog=catalog)
    assert out["members"] == {} and out["all"] is None


def test_by_date_uses_only_what_was_bought_before_the_cut():
    rows, tags, details, catalog = _world()
    later = {5, 6, 7, 8, 15, 16, 17, 18}  # lo último en comprarse
    acquired = {"s1": {a: date(2025, 6, 1) if a in later else date(2024, 1, 1) for a in tags}}
    out = run_backtest(members={"s1": "Ana"}, rows=rows, tags=tags, details=details, catalog=catalog, acquired=acquired)
    dated = out["members"]["Ana"]["by_date"]
    assert dated["cut"] == "2025-06-01" and dated["played"] + dated["unplayed"] == 8
    assert dated["auc_profile"] == 1.0


def test_validation_waits_for_steam_tags(tmp_path):
    from deal_radar import cli
    from deal_radar.db import Store

    store = Store(tmp_path / "x.duckdb")
    assert cli._validation(store) is None  # sin etiquetas (todavía no hubo un sync con ellas) no hay nada que medir
    store.close()

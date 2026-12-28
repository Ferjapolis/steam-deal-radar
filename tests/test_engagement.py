from __future__ import annotations

from datetime import date, datetime, timedelta

import httpx

from deal_radar import cli, engagement, steam
from deal_radar.config import Settings
from deal_radar.db import Store

TODAY = date(2026, 12, 28)


def test_game_kind_separates_story_from_endless_games():
    story = {"categories": ["Un jugador", "Logros de Steam"], "genres": ["Aventura"]}
    coop = {"categories": ["Un jugador", "Cooperativo en línea"], "genres": ["Acción"]}  # un jugador y coop: sigue teniendo final
    pvp = {"categories": ["Un jugador", "JcJ en línea"], "genres": ["Acción"]}  # como Counter-Strike
    mmo = {"categories": ["Multijugador"], "genres": ["Multijugador masivo", "Rol"]}
    english = {"categories": ["Single-player", "Online PvP"], "genres": ["Action"]}
    assert [engagement.game_kind(d) for d in (story, coop, pvp, mmo, english, {"categories": ["Multijugador"]}, None)] == [
        "story", "story", "versus", "versus", "versus", "other", "other"]


def test_estimate_uses_the_community_average_and_ignores_short_or_missing():
    assert engagement.estimate_hours({"avg_playtime_min": 600, "median_playtime_min": 120}) == 10.0  # promedio, no mediana
    assert engagement.estimate_hours({"avg_playtime_min": 90}) is None  # menos de 2 h no dice nada
    assert engagement.estimate_hours({}) is None and engagement.estimate_hours(None) is None


def test_status_by_hours_achievements_and_recency():
    def status(hours, last=None, unlocked=None, total=None, minutes_2w=0):
        return engagement.status_of(hours=hours, estimate=10, unlocked=unlocked, total=total, last_played=last, minutes_2w=minutes_2w, today=TODAY)

    assert status(9) == "terminado"  # 90 % de lo estimado
    assert status(3, unlocked=19, total=20) == "terminado"  # los logros dicen que lo completó
    assert status(3, unlocked=2, total=3) == "sin terminar"  # con menos de 5 logros no se mide avance
    assert status(3, last=datetime(2026, 12, 20)) == "en curso"
    assert status(3, minutes_2w=40) == "en curso"  # jugado en las últimas dos semanas aunque no haya fecha
    assert status(3, last=datetime(2026, 11, 1)) == "en pausa"
    assert status(3, last=datetime(2026, 6, 1)) == "sin terminar"
    assert status(3) == "sin terminar"  # Steam no informa cuándo lo jugó por última vez


def test_build_engagement_counts_story_games_and_keeps_versus_apart():
    members = {"s1": "Fer"}
    details = {1: {"categories": ["Un jugador"]}, 2: {"categories": ["Un jugador"]}, 3: {"categories": ["Un jugador"]},
               4: {"categories": ["Un jugador", "JcJ"]}, 5: {"categories": ["Un jugador"]}}
    catalog = {a: {"avg_playtime_min": 600} for a in (1, 2, 3, 4)} | {5: {"avg_playtime_min": 30}}  # el 5 no tiene estimado
    rows = [("s1", 1, "A", 660, 0, None), ("s1", 2, "B", 120, 0, datetime(2026, 12, 25)), ("s1", 3, "C", 0, 0, None),
            ("s1", 4, "D", 3000, 0, None), ("s1", 5, "E", 600, 0, None)]
    out = engagement.build_engagement(members=members, rows=rows, details=details, catalog=catalog, achievements={("s1", 1): (40, 40), ("s1", 2): (5, 50)},
                                      titles={1: "Aventura A"}, today=TODAY)
    s = out["members"]["Fer"]["summary"]
    assert (s["story"], s["terminado"], s["en curso"], s["sin terminar"], s["untouched"]) == (2, 1, 1, 0, 1)
    assert (s["versus_games"], s["versus_hours"]) == (1, 50.0)  # el competitivo no cuenta como historia
    assert s["finish_rate"] == 1.0 and s["achievements_avg"] == 0.55  # (40/40 + 5/50) / 2
    assert [g["title"] for g in out["members"]["Fer"]["games"]] == ["Aventura A", "B"]  # por horas, primero el más jugado
    assert out["has_achievements"] is True


def test_fetch_player_achievements_handles_no_stats_and_private_profiles():
    def handler(request):
        appid = int(request.url.params["appid"])
        if appid == 1:
            return httpx.Response(200, json={"playerstats": {"achievements": [{"apiname": "a", "achieved": 1}, {"apiname": "b", "achieved": 0}, {"apiname": "c", "achieved": 1}]}})
        if appid == 2:
            return httpx.Response(200, json={"playerstats": {"success": True}})  # sin logros
        if appid == 3:
            return httpx.Response(400, json={"playerstats": {"error": "Requested app has no stats", "success": False}})
        if appid == 4:
            return httpx.Response(403)
        return httpx.Response(429)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        assert [steam.fetch_player_achievements(http, "k", "s1", a) for a in (1, 2, 3, 4)] == [(2, 3), (0, 0), (0, 0), None]
        try:
            steam.fetch_player_achievements(http, "k", "s1", 5)
        except httpx.HTTPStatusError:
            pass
        else:
            raise AssertionError("un 429 tiene que propagarse")


def test_sync_achievements_asks_only_played_games_with_achievements(tmp_path, monkeypatch):
    store = Store(tmp_path / "x.duckdb")
    now = datetime(2026, 12, 28, 12, 0)
    store.sync_members([("s1", "Fer"), ("s2", "Feli")])
    store.con.execute("INSERT INTO member_library VALUES ('s1', 1, 'A', 300, 0, NULL), ('s1', 2, 'B', 0, 0, NULL), ('s1', 3, 'C', 90, 0, NULL), ('s2', 1, 'A', 60, 0, NULL)")
    store.con.execute(
        "INSERT INTO game_details (appid, details, fetched_at) VALUES "
        "(1, '{\"categories\": [\"Logros de Steam\"]}', ?), (2, '{\"categories\": [\"Logros de Steam\"]}', ?), (3, '{\"categories\": [\"Un jugador\"]}', ?)",
        [now, now, now])
    asked = []

    def handler(request):
        asked.append((request.url.params["steamid"], int(request.url.params["appid"])))
        return httpx.Response(200, json={"playerstats": {"achievements": [{"achieved": 1}, {"achieved": 0}]}})

    settings = Settings(None, "s1", "KEY", None, tmp_path / "family.toml", "AR", "2018-01-01T00:00:00Z", tmp_path / "x.duckdb", tmp_path / "c.csv")
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        cli._sync_achievements(store, http, settings, now)
        assert sorted(asked) == [("s1", 1), ("s2", 1)]  # no el sin horas (2) ni el que no tiene logros (3)
        assert store.steam_achievements()[("s1", 1)][:2] == (1, 2)
        asked.clear()
        cli._sync_achievements(store, http, settings, now + timedelta(days=2))  # recién pedidos: no se repite
        assert asked == []
        cli._sync_achievements(store, http, settings, now + timedelta(days=15))  # pasaron 14 días
        assert len(asked) == 2
    store.close()

from __future__ import annotations

from datetime import datetime, timedelta

import httpx

from deal_radar import cli, deck
from deal_radar.db import Store


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_deck_reads_resolved_category():
    def handler(request):
        appid = int(request.url.params["nAppID"])
        if appid == 1:
            return httpx.Response(200, json={"success": 1, "results": {"appid": 1, "resolved_category": 3}})
        if appid == 2:
            return httpx.Response(200, json={"success": 1, "results": {"appid": 2, "resolved_category": 1}})
        if appid == 3:  # juego que Steam no califica
            return httpx.Response(200, json={"success": 1, "results": {"appid": 3, "resolved_category": 0}})
        return httpx.Response(200, json={"success": 2})  # juego que Steam no conoce

    with _client(handler) as http:
        assert [deck.fetch_deck(http, a) for a in (1, 2, 3, 4)] == [{"category": 3}, {"category": 1}, {"category": 0}, {"category": 0}]


def test_sync_deck_asks_only_what_is_old_or_missing_and_keeps_going_after_a_cut(tmp_path):
    store = Store(tmp_path / "x.duckdb")
    now = datetime(2026, 12, 28, 12, 0)
    store.con.execute("INSERT INTO games (appid, on_wishlist, title) VALUES (10, TRUE, 'A'), (20, TRUE, 'B'), (30, TRUE, 'C')")
    store.save_external(10, "deck", {"category": 2}, now - timedelta(days=3))  # reciente: no se vuelve a pedir
    store.save_external(20, "deck", {"category": 1}, now - timedelta(days=45))  # viejo: se renueva
    asked = []

    def handler(request):
        asked.append(int(request.url.params["nAppID"]))
        return httpx.Response(200, json={"success": 1, "results": {"resolved_category": 3}})

    with _client(handler) as http:
        cli._sync_deck(store, http, now)
    assert sorted(asked) == [20, 30]
    saved = {a: d["category"] for a, (d, _) in store.external("deck").items()}
    assert saved == {10: 2, 20: 3, 30: 3}

    def cut(request):
        return httpx.Response(403)

    store.save_external(20, "deck", {"category": 3}, now - timedelta(days=60))
    with _client(cut) as http:
        cli._sync_deck(store, http, now)  # Steam corta: no rompe y deja lo que ya había
    assert store.external("deck")[20][0] == {"category": 3}
    store.close()


def test_apply_deck_only_demotes_buy_verdicts_of_unsupported_games():
    from deal_radar.analysis import GameReport, Verdict, apply_deck

    def report(verdict):
        return GameReport(appid=1, title="X", priority=None, verdict=verdict, reason="−75% ahora (US$5,00)")

    buy = report(Verdict.BUY)
    assert apply_deck(buy, 1) and buy.verdict == Verdict.WAIT and "No compatible con Steam Deck" in buy.reason and "−75% ahora" in buy.reason
    for category in (None, 0, 2, 3):  # jugable, verificado y sin calificar no tocan nada
        untouched = report(Verdict.BUY)
        assert not apply_deck(untouched, category) and untouched.verdict == Verdict.BUY
    wait = report(Verdict.UNLIKELY)  # solo se tocan los COMPRAR
    assert not apply_deck(wait, 1) and wait.verdict == Verdict.UNLIKELY


def test_build_reports_demotes_unsupported_only_when_the_group_uses_deck(tmp_path, monkeypatch):
    import argparse
    import json
    from datetime import date

    from deal_radar.analysis import GameReport, Verdict
    from deal_radar.config import Settings

    store = Store(tmp_path / "x.duckdb")
    store.con.execute("INSERT INTO games (appid, on_wishlist, title) VALUES (1, TRUE, 'A'), (2, TRUE, 'B')")
    store.save_external(1, "deck", {"category": 1}, datetime(2026, 12, 1))
    store.save_external(2, "deck", {"category": 3}, datetime(2026, 12, 1))
    store.close()
    monkeypatch.setattr(cli, "analyze_game", lambda **kw: GameReport(appid=kw["appid"], title=kw["title"], priority=None, verdict=Verdict.BUY, reason="barato"))
    settings = Settings(None, None, None, None, tmp_path / "family.toml", "AR", "2018-01-01T00:00:00Z", tmp_path / "x.duckdb", tmp_path / "cal.csv")
    (tmp_path / "cal.csv").write_text("name,kind,start_date,end_date,status\n", encoding="utf-8")
    args = argparse.Namespace(min_cut=50, lookback=6)

    def verdicts():
        return {r.appid: r.verdict for r in cli._build_reports(settings, args, date(2026, 12, 28))}

    assert verdicts() == {1: Verdict.BUY, 2: Verdict.BUY}  # sin el ajuste todo igual
    (tmp_path / "web_settings.json").write_text(json.dumps({"uses_deck": True}), encoding="utf-8")
    assert verdicts() == {1: Verdict.WAIT, 2: Verdict.BUY}  # con el ajuste, solo el no compatible baja
    args.uses_deck = False  # lo que traiga el comando manda sobre el archivo
    assert verdicts() == {1: Verdict.BUY, 2: Verdict.BUY}

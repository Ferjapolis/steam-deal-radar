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

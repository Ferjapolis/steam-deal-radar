from __future__ import annotations

import json
from datetime import date, datetime

import httpx
import pytest
from rich.console import Console

from deal_radar import cli
from deal_radar.analysis import Verdict, analyze_game
from deal_radar.db import Store, snapshot_key
from deal_radar.itad import ItadClient, parse_ts
from deal_radar.models import PricePoint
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


def make_router(calendar, calls):
    histories = {
        "id-fiel": seasonal_pattern(calendar, 30.0, 60, until=datetime(2026, 12, 1).date()),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        url = request.url
        if url.host == "store.steampowered.com":
            return httpx.Response(200, json={url.params["appids"]: {"success": False}})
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
    monkeypatch.setattr(cli, "serve", lambda directory, port, open_browser: served.append(directory))
    assert cli.main(["--env", str(env), "web", "--no-open"]) == 0
    assert (served[0] / "index.html").exists()
    data = json.loads((served[0] / "data.json").read_text(encoding="utf-8"))
    assert data["summary"] == {"COMPRAR": 1, "SIN DATOS": 1} and data["notice"]
    assert data["games"][0]["title"] == "Juego 100"
    details = data["games"][0]["details"]
    assert details["description"] == 'Un "clásico"' and details["genres"] == ["Acción"]

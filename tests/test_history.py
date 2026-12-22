from __future__ import annotations

from datetime import date, datetime

from deal_radar.db import Store, snapshot_key
from deal_radar.history import build_history
from deal_radar.models import OwnedGame, PricePoint, SaleEvent, WishlistItem


def point(day: str, price: float, cut: int) -> PricePoint:
    return PricePoint(ts=datetime.fromisoformat(day + "T18:00:00"), price=price, regular=10.0, cut=cut)


def test_store_logs_wishlist_events_and_library_changes(tmp_path):
    store = Store(tmp_path / "h.duckdb")
    t1, t2, t3 = datetime(2026, 1, 1), datetime(2026, 2, 1), datetime(2026, 3, 1)
    store.replace_member_wishlist("1", [WishlistItem(10, 1, datetime(2025, 5, 5)), WishlistItem(20, 2, None)], t1)
    store.replace_member_wishlist("1", [WishlistItem(20, 2, None), WishlistItem(30, 1, datetime(2026, 1, 20))], t2)
    events = sorted((a, k, ts) for _, a, k, ts in store.wishlist_events())
    assert events == [
        (10, "added", datetime(2025, 5, 5)), (10, "removed", t2),
        (20, "added", t1), (30, "added", datetime(2026, 1, 20)),
    ]

    store.replace_member_library("1", [OwnedGame(10, "A", 60)], t1)
    store.replace_member_library("1", [OwnedGame(10, "A", 60), OwnedGame(20, "B", 0)], t2)  # B: compra nueva
    store.replace_member_library("1", [OwnedGame(10, "A", 180), OwnedGame(20, "B", 0)], t3)  # A: más horas
    log = sorted((a, ts, m, b) for _, a, ts, m, b in store.library_log())
    assert log == [(10, t1, 60, True), (10, t3, 180, False), (20, t2, 0, False)]
    store.close()


def test_build_history_curves_conversions_and_comparison():
    days = [date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)]
    history = build_history(
        today=date(2026, 3, 1),
        run_days=days,
        prices={10: [point("2026-01-01", 10.0, 0), point("2026-02-01", 10.0, 0), point("2026-03-01", 4.0, 60)]},
        titles={10: "Juego A", 20: "Juego B", 30: "Juego C"},
        members={"1": "Fer", "2": "Ana"},
        wishlist_events=[
            ("1", 10, "added", datetime(2025, 12, 1)),
            ("1", 20, "added", datetime(2026, 1, 10)),
            ("2", 20, "added", datetime(2026, 2, 10)),
            ("1", 20, "removed", datetime(2026, 2, 20)),  # lo compró
            ("2", 30, "added", datetime(2026, 2, 25)),
        ],
        library_log=[
            ("1", 99, datetime(2026, 1, 1), 120, True),
            ("1", 20, datetime(2026, 2, 20), 0, False),
            ("1", 99, datetime(2026, 3, 1), 360, True),
        ],
        seasonal=[SaleEvent("Spring Sale", "seasonal", date(2026, 3, 1), date(2026, 3, 8), "confirmed")],
    )

    assert history["wishlist"]["dates"] == ["2025-12-31", "2026-01-31", "2026-02-28", "2026-03-01"]
    assert history["wishlist"]["series"]["Fer"] == [1, 2, 1, 1]
    assert history["wishlist"]["total"] == [1, 2, 3, 3]

    # el precio solo guarda cambios, y el último punto llega hasta el último sync
    assert history["prices"]["10"] == [["2026-01-01", 10.0, 0], ["2026-03-01", 4.0, 60]]

    assert history["library"]["series"]["Fer"] == {"games": [1, 1, 2], "hours": [2.0, 2.0, 6.0]}
    assert history["library"]["series"]["Ana"]["games"] == [None, None, None]  # sin biblioteca registrada
    [conversion] = history["conversions"]
    assert (conversion["title"], conversion["member"], conversion["days"]) == ("Juego B", "Fer", 41)

    assert [w["title"] for w in history["waiting"]][0] == "Juego A"

    jan = history["compare"]["2026-01-01"]
    assert [c["title"] for c in jan["price_drops"]] == ["Juego A"] and jan["price_drops"][0]["pct"] == -60
    assert jan["wishlist_added"] == ["Juego B", "Juego C"] and jan["wishlist_removed"] == []
    assert jan["acquired"] == [{"member": "Fer", "title": "Juego B"}]
    assert jan["hours"] == {"Fer": 4.0}
    assert "2026-03-01" not in history["compare"]


def test_playtime_summary():
    from deal_radar.models import AppInfo
    from deal_radar.playtime import build_playtime

    members = {"1": "Fer", "2": "Ana"}
    days = [date(2026, 1, 1), date(2026, 2, 1)]
    rows = [
        ("1", 10, "Portal", 600, 60, datetime(2026, 1, 20)),
        ("2", 10, "Portal", 300, 0, None),
        ("1", 20, "Portal 2", 0, 0, None),
        ("2", 30, "Otro", 120, 0, None),
    ]
    log = [
        ("1", 10, datetime(2026, 1, 1), 500, True),
        ("1", 10, datetime(2026, 2, 1), 600, False),
        ("2", 30, datetime(2026, 2, 1), 120, True),  # Ana aparece recién en el último sync
    ]
    out = build_playtime(
        members=members, rows=rows, infos={20: AppInfo("Portal 2", franchise="Portal")},
        titles={}, library_log=log, run_days=days,
    )
    assert out["per_member"]["Fer"] == {"games": 2, "hours": 10.0, "unplayed": 1, "hours_2w": 1.0, "last_played": "2026-01-20"}
    assert out["games"][0]["title"] == "Portal" and out["games"][0]["hours"] == {"Fer": 10.0, "Ana": 5.0}
    assert [g["title"] for g in out["unplayed"]] == ["Portal 2"] and out["unplayed_total"] == 1
    [saga] = [s for s in out["sagas"] if s["name"] == "Portal"]
    assert saga["hours"] == 15.0 and saga["players"] == {"Fer": 10.0, "Ana": 5.0}
    # Ana no tiene registro previo: el período solo cuenta lo que jugó Fer
    assert out["period"]["2026-01-01"]["per_member"] == {"Fer": 1.7}

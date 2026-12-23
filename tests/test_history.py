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


def test_print_html_escapes_and_covers_sections():
    from deal_radar.pdf import build_print_html

    def game(title, verdict, cut, wanted, owned=()):
        return {
            "appid": 1, "title": title, "verdict": verdict, "current_price": 5.0, "regular": 10.0, "current_cut": cut,
            "details": {"genres": ["Acción"], "categories": ["Un jugador"], "developers": ["Valve"]},
            "family": {"wanted_by": wanted, "owned_by": list(owned), "owned_hours": {}, "saga": None, "score": 3},
        }

    data = {
        "generated_on": "22/12/2026", "source": "tienda de Steam", "min_cut": 50,
        "family": {"members": ["Ana", "Fer"]},
        "games": [game("<script>x</script>", "COMPRAR", 50, ["Ana", "Fer"], ["Fer"]), game("Otro", "ESPERAR", 0, ["Ana"])],
        "playtime": {"has": True, "members": ["Ana", "Fer"],
                     "per_member": {"Ana": {"games": 2, "hours": 10.0, "unplayed": 1, "hours_2w": 1.0},
                                    "Fer": {"games": 0, "hours": 0, "unplayed": 0, "hours_2w": 0}},
                     "games": [{"title": "Portal", "hours": {"Ana": 10.0}}], "sagas": []},
    }
    html = build_print_html(data)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "Para comprar hoy" in html and "Lo que juegan" in html and "biblioteca oculta" in html
    assert "Otro" not in html.split("Para comprar hoy")[1].split("Deseados por más")[0]  # solo lo que está en oferta


def test_coverage_by_family_sharing():
    from deal_radar.family import COVERED, MULTIPLAYER, NO_SHARING, build_family, coverage

    single = ["Un jugador", "Pr\u00e9stamo\u00a0familiar", "Logros de Steam"]
    assert coverage(single, ["Niko"]) == COVERED
    assert coverage(single + ["Cooperativo en l\u00ednea"], ["Niko"]) == MULTIPLAYER
    assert coverage(["Un jugador"], ["Niko"]) == NO_SHARING  # sin Pr\u00e9stamo familiar
    assert coverage(single, []) is None and coverage(None, ["Niko"]) is None

    members = {"1": "Fer", "2": "Niko"}
    family = build_family(
        members=members,
        wishlists={"1": {10, 20, 30}, "2": {30}},
        libraries={"2": {10: ("Solo", 60), 20: ("Coop", 60), 30: ("Compartido", 0)}},
        infos={},
        titles={10: "Solo", 20: "Coop", 30: "Compartido"},
        details={10: {"categories": single}, 20: {"categories": single + ["Cooperativo"]}, 30: {"categories": single}},
    )
    assert family.games[10].coverage == COVERED
    assert family.games[20].coverage == MULTIPLAYER
    assert family.games[30].coverage == COVERED  # Fer lo desea y Niko lo tiene; Niko ya no necesita comprarlo


def test_library_entries_share_the_wishlist_card_shape():
    from deal_radar.models import PricePoint
    from deal_radar.web import _library_json

    playtime = {"library": [
        {"appid": 1, "title": "Portal", "owners": ["Fer"], "hours": {"Fer": 3.0}},
        {"appid": 2, "title": "Sin ficha", "owners": ["Ana"], "hours": {}},
    ]}
    details = {1: {"name": "Portal", "genres": ["Puzzle"], "categories": ["Un jugador"], "image": "https://x/h.jpg"}}
    prices = {2: PricePoint(ts=datetime(2026, 1, 1), price=5.0, regular=10.0, cut=50)}
    out = _library_json(playtime, details, {}, {}, None, prices, [])
    portal, bare = out
    assert portal["details"]["genres"] == ["Puzzle"] and portal["family"]["owned_hours"] == {"Fer": 3.0}
    assert portal["hours_total"] == 3.0 and not portal["wished"]
    assert bare["details"] is None and bare["current_cut"] == 50 and bare["current_price"] == 5.0
    assert "library" not in playtime  # no se duplica en el resumen de juego


def test_achievements_cross_use_and_badges():
    from deal_radar.achievements import build_achievements

    single = ["Un jugador", "Préstamo familiar"]
    multi = single + ["Cooperativo"]
    # Rico tiene 6 juegos caros (uno multijugador), Rata tiene 5 baratos y desea dos juegos de Rico
    rico = {i: (f"R{i}", 60 * i) for i in range(1, 6)} | {6: ("Coop", 0)}
    rata = {100 + i: (f"T{i}", 0) for i in range(5)}
    out = build_achievements(
        members={"1": "Tío", "2": "Rata", "3": "Oculto"},
        libraries={"1": rico, "2": rata, "3": {}},
        wishlists={"2": {1, 2, 6}, "1": set()},
        details={1: {"categories": single}, 2: {"categories": single}, 6: {"categories": multi}},
        prices={**{i: 50.0 for i in range(1, 6)}, 6: 40.0, **{100 + i: 5.0 for i in range(5)}},
        titles={1: "Uno", 2: "Dos"},
    )
    rows = out["rows"]
    assert rows["Rata"]["borrows"] == 2 and rows["Rata"]["borrows_value"] == 100.0  # el coop no cuenta
    assert rows["Tío"]["provides"] == 2 and rows["Tío"]["benefits"] == {"Rata": 2}
    assert rows["Tío"]["balance"] == 100.0 and rows["Rata"]["balance"] == -100.0
    assert not rows["Oculto"]["competes"]
    winners = {b["id"]: b["winner"] for b in out["badges"]}
    assert winners["rico"] == "Tío" and winners["rata"] == "Rata" and winners["mecenas"] == "Tío"
    assert {"icon": "🐀", "title": "El Rata"} in rows["Rata"]["badges"]
    assert build_achievements(members={"1": "A"}, libraries={}, wishlists={}, details={}, prices={}) is None


def test_purchase_badges_use_each_members_history():
    from datetime import date

    from deal_radar.achievements import build_achievements
    from deal_radar.purchases import Transaction

    def tx(day, kind, discount=None):
        return Transaction(day, "", ("X",), kind, kind, 5.0, "USD", None, None, None, discount)

    lib = {i: (f"J{i}", 60) for i in range(6)}
    santa = [tx(date(2020, 1, d), "gift") for d in (1, 2, 3)] + [tx(date(2021, 5, d), "purchase", 80) for d in range(1, 6)] + [tx(date(2022, 1, 1), "refund"), tx(date(2022, 1, 2), "ingame")]
    grinch = [tx(date(2024, 2, 2), "gift"), tx(date(2024, 2, 2), "purchase", 20), tx(date(2024, 2, 2), "purchase", 20)]
    out = build_achievements(
        members={"1": "Noel", "2": "Grinch", "3": "SinHistorial"},
        libraries={"1": lib, "2": lib, "3": lib},
        wishlists={}, details={}, prices={},
        purchases={"1": santa, "2": grinch},
        gifts_given={"Noel": 2, "Grinch": 1},  # 1 de los 3 regalos de Noel se lo quedó él
    )
    winners = {b["id"]: b["winners"] for b in out["badges"]}
    assert winners["papanoel"] == ["Noel"] and winners["arrepentido"] == ["Noel"] and winners["ballena"] == ["Noel"]
    assert winners["cazaofertas"] == ["Noel"]  # Grinch tiene solo 2 compras con descuento: no llega al mínimo
    assert winners["veterano"] == ["Noel"] and winners["compulsivo"] == ["Grinch"]  # 3 en un día
    assert out["purchases_members"] == ["Noel", "Grinch"]
    assert out["rows"]["Noel"]["gifts"] == 2 and out["rows"]["SinHistorial"]["gifts"] is None
    assert all("SinHistorial" not in b["winners"] for b in out["badges"] if b["id"] in winners and b["id"] in ("papanoel", "ballena"))

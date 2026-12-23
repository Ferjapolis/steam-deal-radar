from datetime import date, datetime, timezone

from deal_radar.fx import load_history, parse_series, rate_on
from deal_radar.purchases import Transaction
from deal_radar.purchases_fx import to_pesos


def tx(day, kind, total, currency="USD", items=("Juego",)):
    return Transaction(day, "", items, kind, "", total, currency, "", None)


SERIES = {date(2024, 3, 15): 1000.0, date(2024, 3, 18): 1100.0}


def test_parse_series_ignores_bad_rows():
    payload = [{"fecha": "2024-03-15", "venta": 1031.3}, {"fecha": "x", "venta": 5}, {"fecha": "2024-03-16", "venta": 0}, {}]
    assert parse_series(payload) == {date(2024, 3, 15): 1031.3}
    assert parse_series({"no": "lista"}) == {}


def test_rate_on_carries_last_quote_over_weekend_but_not_too_far():
    assert rate_on(SERIES, date(2024, 3, 15)) == 1000.0
    assert rate_on(SERIES, date(2024, 3, 17)) == 1000.0  # domingo
    assert rate_on(SERIES, date(2024, 3, 14)) is None  # antes de la serie
    assert rate_on(SERIES, date(2024, 4, 30)) is None  # demasiado lejos


def test_to_pesos_uses_each_day_rate_and_subtracts_refunds():
    txs = [tx(date(2024, 3, 15), "purchase", 10.0), tx(date(2024, 3, 18), "refund", 5.0), tx(date(2024, 3, 18), "purchase", 2.0, "ARS"), tx(date(2020, 1, 1), "purchase", 9.0)]
    p = to_pesos(txs, SERIES)
    assert p.ars_spent == 10_000 and p.ars_refunded == 5_500 and p.net == 4_500
    assert p.converted == 2 and p.skipped == 1
    assert p.by_month == {"2024-03": 4_500}
    assert p.average_rate == 900.0


def test_load_history_caches_and_falls_back_to_stale(tmp_path):
    now = datetime(2026, 12, 23, tzinfo=timezone.utc).replace(tzinfo=None)
    calls = []

    class Client:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    import deal_radar.fx as fx
    orig = fx.request_json
    fx.request_json = lambda *a, **k: calls.append(1) or [{"fecha": "2024-03-15", "venta": 1000}]
    try:
        assert load_history("bolsa", tmp_path, now, Client) == {date(2024, 3, 15): 1000.0}
        load_history("bolsa", tmp_path, now, Client)
        assert len(calls) == 1  # segunda vez sale de la copia
        def boom(*a, **k): raise RuntimeError("sin red")
        fx.request_json = boom
        later = datetime(2026, 12, 30)
        assert load_history("bolsa", tmp_path, later, Client) == {date(2024, 3, 15): 1000.0}  # copia vieja
        assert load_history("nada", tmp_path, now, Client) == {}
    finally:
        fx.request_json = orig


def test_web_payload_has_only_aggregates():
    from deal_radar.purchases import summarize
    from deal_radar.purchases_fx import web_payload

    txs = [tx(date(2024, 3, 15), "purchase", 10.0, items=("Juego A",)), tx(date(2024, 3, 18), "refund", 4.0, items=("Juego A",))]
    payload = web_payload(txs, summarize(txs), SERIES, "Dólar MEP", {"Juego A": 120})
    usd = payload["currencies"][0]
    assert usd["net"] == 6.0 and usd["top_games"] == [("Juego A", 6.0)] and usd["cost_per_hour"][0]["hours"] == 2.0
    assert payload["pesos"]["net"] == 10 * 1000 - 4 * 1100 and payload["pesos"]["label"] == "Dólar MEP"
    assert payload["refunds"][0]["amount"] == 4.0
    assert "payment" not in str(payload).lower()
    assert web_payload(txs, summarize(txs), None, None, {})["pesos"] is None


def _tx(day, kind, items, total, currency="USD", list_price=None, pct=None):
    from deal_radar.purchases import Transaction

    return Transaction(day, "", tuple(items), kind, kind, total, currency, "cartera", None, list_price, pct)


def test_monthly_unifies_dollars_rate_and_pesos():
    from deal_radar.purchases_fx import monthly

    series = {date(2026, 1, 1): 1000.0, date(2026, 1, 10): 1200.0}
    rows = monthly([
        _tx(date(2026, 1, 2), "purchase", ["A"], 10.0),
        _tx(date(2026, 1, 12), "purchase", ["B"], 10.0),
        _tx(date(2026, 1, 13), "refund", ["B"], 5.0),
        _tx(date(2026, 1, 20), "purchase", ["C"], 500.0, "ARS"),
        _tx(date(2026, 1, 21), "wallet", ["Crédito"], 50.0),  # no es gasto
    ], series)
    assert len(rows) == 1
    jan = rows[0]
    assert jan["usd"] == 15.0 and jan["rate"] == (10 * 1000 + 5 * 1200) / 15
    assert jan["pesos"] == 10 * 1000 + 5 * 1200 + 500 and not jan["pesos_partial"]
    assert monthly([_tx(date(2026, 1, 2), "purchase", ["A"], 10.0)], None)[0]["pesos"] is None  # sin cotización


def test_savings_by_tier_and_currency():
    from deal_radar.purchases_fx import savings

    s = savings([
        _tx(date(2026, 1, 2), "purchase", ["A"], 5.0, list_price=20.0, pct=75),
        _tx(date(2026, 1, 3), "gift", ["B"], 10.0, list_price=20.0, pct=50),
        _tx(date(2026, 1, 4), "purchase", ["C"], 8.0),
        _tx(date(2026, 1, 5), "refund", ["A"], 5.0, list_price=20.0, pct=75),  # no suma ahorro
    ], {date(2026, 1, 1): 1000.0})
    usd = s["currencies"][0]
    assert (usd["count"], usd["discounted"], usd["saved"], round(usd["pct"], 3)) == (3, 2, 25.0, round(25 / 40, 3))
    assert [(t["label"], t["count"]) for t in s["tiers"] if t["count"]] == [("Sin descuento", 1), ("50–74 %", 1), ("75 % o más", 1)]
    assert s["pesos"] == 25000.0


def test_games_table_links_titles_hours_and_payer():
    from deal_radar.purchases_fx import games_table

    tx = {"Fer": [_tx(date(2026, 1, 2), "purchase", ["Hades™"], 5.0, list_price=20.0, pct=75),
                  _tx(date(2026, 1, 3), "gift", ["Regalo"], 3.0)],
          "Ana": [_tx(date(2026, 2, 1), "purchase", ["Dos Juegos A", "Dos Juegos B"], 10.0), _tx(date(2026, 2, 2), "refund", ["Dos Juegos B"], 5.0)]}
    libs = {"Fer": {7: ("Hades", 150)}, "Ana": {7: ("Hades", 60)}}
    from deal_radar.purchases_fx import attribute_gifts, title_index

    gifts = attribute_gifts(tx, libs, title_index(libs, {}))
    rows = {r["title"]: r for r in games_table(tx, libs, {}, {7: {"label": "Muy positivas", "percent": 98}}, gifts)}
    hades = rows["Hades™"]
    assert hades["appid"] == 7 and hades["reviews"]["percent"] == 98 and hades["owners"] == 2
    assert hades["members"]["Fer"]["hours"] == 2.5 and hades["members"]["Fer"]["paid"] == 5.0 and hades["members"]["Fer"]["saved"] == 15.0
    assert hades["members"]["Ana"]["paid"] is None and hades["members"]["Ana"]["hours"] == 1.0  # lo juega pero no lo pagó
    assert rows["Regalo"]["members"]["Fer"]["out"][0]["to"] is None and rows["Regalo"]["appid"] is None  # nadie lo tiene: sin asignar
    assert rows["Dos Juegos B"]["members"]["Ana"]["paid"] is None  # reembolsado entero
    assert rows["Dos Juegos A"]["members"]["Ana"]["paid"] == 5.0  # el pedido se reparte entre sus juegos


def test_html_row_discount_is_parsed():
    from deal_radar.purchases import parse_discount

    assert parse_discount("-69% $65.77 USD $20.06 USD", "USD") == (65.77, 69)
    assert parse_discount("$20.00 USD", "USD") == (None, None)
    assert parse_discount("-74% ARS$ 1.815,00 ARS$ 471,90", "USD") == (None, 74)  # otra moneda: sin precio de lista


def test_split_shares_weights_cart_by_list_price():
    from deal_radar.purchases import split_shares

    t = _tx(date(2026, 1, 1), "gift", ["Caro", "Barato", "Sin precio"], 20.0)
    assert split_shares(t, None) == [1 / 3] * 3
    shares = split_shares(t, {"caro": 30.0, "barato": 10.0})  # el que no tiene precio recibe el promedio (20)
    assert [round(x, 3) for x in shares] == [0.5, 0.167, 0.333] and abs(sum(shares) - 1) < 1e-9
    assert split_shares(t, {"otro": 5.0}) == [1 / 3] * 3  # ningún precio conocido: partes iguales


def test_gifts_are_attributed_from_libraries_and_manual_notes():
    from deal_radar.purchases_fx import attribute_gifts, gift_view, title_index
    from deal_radar.purchases import summarize

    libs = {"Fer": {1: ("Se lo quedó", 600), 3: ("Dos lo tienen", 60)}, "Feli": {2: ("Para Feli", 120), 3: ("Dos lo tienen", 0)},
            "Ana": {3: ("Dos lo tienen", 0)}}
    tx = {"Fer": [_tx(date(2026, 1, 1), "gift", ["Se lo quedó", "Para Feli", "Dos lo tienen", "Todavía nadie"], 40.0, list_price=80.0, pct=50)]}
    index = title_index(libs, {})
    by_title = {r["title"]: r for r in attribute_gifts(tx, libs, index)}
    assert (by_title["Se lo quedó"]["status"], by_title["Se lo quedó"]["to"]) == ("self", "Fer")
    assert (by_title["Para Feli"]["status"], by_title["Para Feli"]["to"]) == ("member", "Feli")
    assert by_title["Dos lo tienen"]["status"] == "unknown"  # lo tienen dos más: no se sabe a quién
    assert by_title["Todavía nadie"]["status"] == "unknown"
    manual = {r["title"]: r for r in attribute_gifts(tx, libs, index, {"Fer": {"Todavía nadie": "Feli"}})}
    assert (manual["Todavía nadie"]["status"], manual["Todavía nadie"]["to"], manual["Todavía nadie"]["manual"]) == ("member", "Feli", True)
    rows = attribute_gifts(tx, libs, index, {"Fer": {"Todavía nadie": "Feli"}})
    feli = gift_view(rows, "Feli")["totals"]["USD"]
    fer = gift_view(rows, "Fer")["totals"]["USD"]
    assert feli["received"] > 0 and feli["given"] == 0 and fer["given"] == feli["received"] and fer["kept"] == 10.0
    kept = {r["key"] for r in rows if r["status"] == "self"}
    cs = summarize(tx["Fer"], None, kept).by_currency["USD"]
    assert cs.by_game == {"Se lo quedó": 10.0} and cs.gifts == 40.0 and cs.gifts_kept == 10.0  # los que regaló no son «lo gastado en juegos propios»


def test_gift_recipient_is_saved_in_the_json_and_survives_reimport(tmp_path):
    import json

    from deal_radar.purchases_import import read_gifts_to, set_gift_recipient, write_doc

    doc = {"member": "Fer", "steamid": "1", "transactions": [
        {"date": "2026-01-01", "kind": "gift", "items": ["Resident Evil 4 Gold Edition", "Otro"], "total": 5.0, "currency": "USD"}]}
    write_doc(tmp_path, "1", doc)
    assert set_gift_recipient(tmp_path, "1", "resident evil", "Feli") == ["Resident Evil 4 Gold Edition"]
    assert read_gifts_to(tmp_path, "1") == {"Resident Evil 4 Gold Edition": "Feli"}
    write_doc(tmp_path, "1", doc)  # re-importar el historial no pierde lo anotado
    assert read_gifts_to(tmp_path, "1") == {"Resident Evil 4 Gold Edition": "Feli"}
    assert json.loads((tmp_path / "1.json").read_text(encoding="utf-8"))["transactions"] == doc["transactions"]
    assert set_gift_recipient(tmp_path, "1", "no existe", "Feli") == []
    set_gift_recipient(tmp_path, "1", "resident evil", None)
    assert read_gifts_to(tmp_path, "1") == {}


def test_cart_with_the_same_game_twice_splits_between_me_and_a_recipient():
    from deal_radar.purchases import summarize
    from deal_radar.purchases_fx import attribute_gifts, games_table, gift_view, title_index

    items = ["Shadows of Doubt", "The Ascent", "The Last Stand: Aftermath", "The Ascent"]
    tx = {"Fer": [_tx(date(2026, 10, 5), "gift", items, 12.71, list_price=54.96, pct=77)]}
    libs = {"Fer": {3: ("The Ascent", 300)}, "Feli": {1: ("Shadows of Doubt", 60)},
            "Niko": {2: ("The Last Stand: Aftermath", 0), 3: ("The Ascent", 120)}}
    rows = attribute_gifts(tx, libs, title_index(libs, {}))
    got = sorted((r["title"], r["to"], r["status"]) for r in rows)
    assert got == [("Shadows of Doubt", "Feli", "member"), ("The Ascent", "Fer", "self"), ("The Ascent", "Niko", "member"),
                   ("The Last Stand: Aftermath", "Niko", "member")]
    assert abs(sum(r["paid"] for r in rows) - 12.71) < 1e-9
    # el total del integrante: una copia propia (cuenta como compra suya) y las otras tres regaladas
    from collections import Counter

    kept = Counter(r["key"] for r in rows if r["status"] == "self")
    cs = summarize(tx["Fer"], None, kept).by_currency["USD"]
    assert list(cs.by_game) == ["The Ascent"] and abs(cs.by_game["The Ascent"] - 12.71 / 4) < 1e-9 and abs(cs.gifts_kept - 12.71 / 4) < 1e-9
    fer = gift_view(rows, "Fer")["totals"]["USD"]
    assert abs(fer["kept"] - 12.71 / 4) < 1e-9 and abs(fer["given"] - 3 * 12.71 / 4) < 1e-9
    table = {r["title"]: r for r in games_table(tx, libs, {}, {}, rows)}
    ascent = table["The Ascent"]["members"]
    assert abs(ascent["Fer"]["paid"] - 12.71 / 4) < 1e-9 and [o["to"] for o in ascent["Fer"]["out"]] == ["Niko"]
    assert ascent["Niko"]["gift_from"] == "Fer" and ascent["Niko"]["paid"] is None  # quien recibe no paga


def test_duplicate_copies_never_guess_when_there_are_more_candidates_than_copies():
    from deal_radar.purchases_fx import attribute_gifts, title_index

    libs = {"Fer": {}, "Feli": {7: ("Juego", 0)}, "Niko": {7: ("Juego", 0)}}
    tx = {"Fer": [_tx(date(2026, 1, 1), "gift", ["Juego"], 5.0)]}
    assert [r["status"] for r in attribute_gifts(tx, libs, title_index(libs, {}))] == ["unknown"]  # dos lo tienen, una copia
    tx = {"Fer": [_tx(date(2026, 1, 1), "gift", ["Juego", "Juego"], 10.0)]}
    assert sorted(r["to"] for r in attribute_gifts(tx, libs, title_index(libs, {}))) == ["Feli", "Niko"]  # dos copias, dos dueños
    notes = attribute_gifts(tx, libs, title_index(libs, {}), {"Fer": {"Juego": ["Niko", "Fer"]}})
    assert [(r["to"], r["status"]) for r in notes] == [("Niko", "member"), ("Fer", "self")]


def test_gift_note_with_one_recipient_per_copy(tmp_path):
    from deal_radar.purchases_import import read_gifts_to, set_gift_recipient, write_doc

    write_doc(tmp_path, "1", {"member": "Fer", "steamid": "1", "transactions": [
        {"date": "2026-01-01", "kind": "gift", "items": ["The Ascent", "The Ascent"], "total": 5.0, "currency": "USD"}]})
    set_gift_recipient(tmp_path, "1", "ascent", ["Niko", "Fer"])
    assert read_gifts_to(tmp_path, "1") == {"The Ascent": ["Niko", "Fer"]}

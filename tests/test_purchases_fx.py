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

"""Gasto por trimestre (datos inventados)."""

from datetime import date

from deal_radar.budget import build_budget, describe, label, quarter_of, spend_by_quarter, spend_in_sales, verdict
from deal_radar.models import SaleEvent
from deal_radar.purchases import Transaction


def tx(day, total, kind="purchase", currency="USD"):
    return Transaction(day, day.isoformat(), ("Juego",), kind, kind, total, currency)


def test_quarter_labels():
    assert label(quarter_of(date(2025, 1, 1))) == "2025-T1"
    assert label(quarter_of(date(2025, 12, 31))) == "2025-T4"
    assert quarter_of(date(2026, 1, 1)) - quarter_of(date(2025, 12, 31)) == 1


def test_net_spend_converts_pesos_counts_refunds_and_skips_unrated_days():
    rates = {date(2025, 2, 1): 1000.0}
    spent, skipped = spend_by_quarter(
        [
            tx(date(2025, 1, 10), 20.0),
            tx(date(2025, 2, 1), 50000.0, currency="ARS"),  # = US$50 al dólar de ese día
            tx(date(2025, 3, 1), 5.0, kind="refund"),
            tx(date(2025, 3, 2), 9000.0, currency="ARS"),  # sin cotización: no se cuenta
            tx(date(2025, 3, 3), 99.0, kind="wallet"),  # cargar la cartera no es gasto
        ],
        rates.get,
    )
    assert spent == {quarter_of(date(2025, 1, 1)): 65.0} and skipped == 1


def test_quarters_without_purchases_count_as_zero_and_the_current_one_stays_apart():
    spent = {quarter_of(date(2024, 1, 1)): 100.0, quarter_of(date(2025, 1, 1)): 100.0, quarter_of(date(2025, 10, 1)): 40.0}
    info = describe(spent, today=date(2025, 11, 15))  # 2025-T4 todavía no terminó
    assert [s["quarter"] for s in info["series"]] == ["2024-T1", "2024-T2", "2024-T3", "2024-T4", "2025-T1", "2025-T2", "2025-T3"]
    assert [s["usd"] for s in info["series"]] == [100.0, 0, 0, 0, 100.0, 0, 0]
    assert info["current"] == {"quarter": "2025-T4", "usd": 40.0}
    assert info["zero_quarters"] == 5 and info["all"]["mean"] == round(200 / 7, 2)


def test_steady_spending_is_almost_fixed_and_spikes_are_irregular():
    steady = {quarter_of(date(2023, 1, 1)) + i: 50.0 + (i % 2) * 5 for i in range(8)}
    assert describe(steady, today=date(2025, 1, 15))["verdict"] == "casi fijo"
    spiky = {quarter_of(date(2023, 1, 1)) + i: v for i, v in enumerate([0, 0, 200, 0, 5, 0, 0, 150])}
    assert describe(spiky, today=date(2025, 1, 15))["verdict"] == "irregular"
    assert verdict(None) == "sin datos" and describe({}, date(2025, 1, 1)) is None


def test_too_few_quarters_are_not_judged():
    info = describe({quarter_of(date(2025, 1, 1)): 10.0}, today=date(2025, 7, 1))
    assert info["enough"] is False and info["series"][0]["quarter"] == "2025-T1"


def test_share_of_spending_inside_seasonal_sales():
    events = [SaleEvent("Summer", "seasonal", date(2025, 6, 26), date(2025, 7, 10), "confirmed"), SaleEvent("Rebajas", "other", date(2025, 3, 1), date(2025, 3, 5), "confirmed")]
    txs = [tx(date(2025, 6, 30), 30.0), tx(date(2025, 3, 2), 10.0), tx(date(2025, 8, 1), 10.0), tx(date(2025, 7, 1), 10.0, kind="refund")]
    out = spend_in_sales(txs, events, lambda d: None)
    assert out["inside"] == 30.0 and out["outside"] == 20.0 and out["share_inside"] == 0.6 and out["events_with_purchases"] == 1


def test_group_sums_members_by_quarter():
    a = [tx(date(2024, 1, 5), 10.0), tx(date(2025, 1, 5), 10.0)]
    b = [tx(date(2024, 1, 6), 30.0), tx(date(2024, 10, 6), 30.0), tx(date(2025, 4, 6), 30.0)]
    out = build_budget({"Ana": a, "Beto": b}, lambda d: None, date(2025, 8, 1))
    group = {s["quarter"]: s["usd"] for s in out["group"]["series"]}
    assert group["2024-T1"] == 40.0 and group["2024-T4"] == 30.0 and group["2025-T1"] == 10.0 and group["2025-T2"] == 30.0
    assert set(out["members"]) == {"Ana", "Beto"}


def _report(appid, price, cut=50, low=None, title=None, verdict="COMPRAR"):
    from types import SimpleNamespace
    return SimpleNamespace(appid=appid, title=title or f"J{appid}", verdict=verdict, current_price=price, regular=price * 2, current_cut=cut, low_price=low)


def _history(per_quarter: float, quarters: int = 8, start=date(2023, 1, 1)):
    """Compras de `per_quarter` dólares en cada uno de `quarters` trimestres desde `start`."""
    q0 = quarter_of(start)
    return [tx(date((q0 + i) // 4, (q0 + i) % 4 * 3 + 2, 10), per_quarter) for i in range(quarters)]


def test_budget_range_uses_median_and_quartiles_of_the_last_eight():
    from deal_radar.budget import budget_range

    series = [{"usd": v} for v in [500, 10, 20, 30, 40, 50, 60, 70, 80]]  # el 500 queda afuera: son los últimos 8
    assert budget_range(series) == {"low": 27.5, "typical": 45.0, "high": 62.5, "quarters": 8}
    assert budget_range([{"usd": 1}] * 3) is None


def test_plan_picks_the_buyer_with_most_room_and_discounts_each_purchase():
    from types import SimpleNamespace
    from deal_radar.budget import build_plan, plan_quarter

    today = date(2025, 2, 10)  # le quedan 50 días al trimestre
    budget = build_budget({"Ana": _history(100.0), "Beto": _history(40.0)}, lambda d: None, today)
    fam = lambda wanted, coverage=None: SimpleNamespace(wanted_by=wanted, coverage=coverage)
    plan = build_plan(
        budget,
        [_report(1, 60.0, low=60.0), _report(2, 50.0), _report(3, 30.0), _report(4, 5.0, verdict="ESPERAR"), _report(5, 10.0)],
        {1: fam(["Ana", "Beto"]), 2: fam(["Ana", "Beto"]), 3: fam(["Beto"]), 4: fam(["Ana"]), 5: fam(["Ana"], "covered")},
        {1: [{"member": "Ana", "fit": 90}], 2: [{"member": "Beto", "fit": 70}]},
        today,
    )
    assert plan["quarter"] == "2025-T1" and plan["days_left"] > 21
    assert plan["budgets"]["Ana"]["typical"] == 100.0 and plan["budgets"]["Beto"]["typical"] == 40.0
    items = {i["appid"]: i for i in plan["items"]}
    assert set(items) == {1, 2, 3}  # el 4 no está en COMPRAR y el 5 ya lo tiene cubierto otro
    assert items[1]["buyer"] == "Ana" and items[1]["status"] == "entra" and items[1]["at_low"] is True
    assert items[1]["left_after"] == 40.0  # se descontó de su margen
    assert items[2]["buyer"] == "Beto" and items[2]["status"] == "supera"  # Ana quedó con 40; Beto tiene 40 y el juego sale 50
    assert items[3]["buyer"] == "Beto" and items[3]["status"] == "entra"
    assert [i["appid"] for i in plan["items"]][0] == 1  # prioridad: afinidad alta, en su mínimo


def test_plan_moves_to_next_quarter_when_few_days_are_left_and_flags_members_without_history():
    from types import SimpleNamespace
    from deal_radar.budget import build_plan

    today = date(2025, 3, 25)
    assert plan_quarter_label(today) == "2025-T2"
    budget = build_budget({"Ana": _history(100.0) + [tx(date(2025, 3, 20), 30.0)]}, lambda d: None, today)
    plan = build_plan(budget, [_report(1, 20.0)], {1: SimpleNamespace(wanted_by=["Ana", "Kevin"], coverage=None)}, {}, today)
    assert plan["quarter"] == "2025-T2" and plan["days_left"] is None
    assert plan["budgets"]["Ana"]["spent"] == 0.0 and plan["without_history"] == ["Kevin"]
    assert build_plan(build_budget({}, lambda d: None, today), [], {}, {}, today) is None


def plan_quarter_label(today):
    from deal_radar.budget import plan_quarter
    return label(plan_quarter(today)[0])

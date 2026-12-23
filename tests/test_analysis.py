from datetime import date, datetime

from deal_radar.analysis import (
    Verdict,
    analyze_game,
    days_discounted,
    max_cut_during,
    sort_reports,
    state_at,
)
from deal_radar.models import SaleEvent

from conftest import seasonal_pattern, series

TODAY = date(2026, 12, 10)  # antes de la Winter Sale 2026


def test_state_at_and_max_cut():
    pts = series(20, [("2024-01-01", 0), ("2024-03-14", 50), ("2024-03-18", 70), ("2024-03-22", 0)])
    assert state_at(pts, datetime(2023, 12, 31)) is None
    assert state_at(pts, datetime(2024, 3, 15)).cut == 50
    ev = SaleEvent("Spring", "seasonal", date(2024, 3, 14), date(2024, 3, 21), "confirmed")
    assert max_cut_during(pts, ev) == 70


def test_max_cut_none_before_release():
    pts = series(20, [("2025-01-01", 0)])
    ev = SaleEvent("Old", "seasonal", date(2024, 3, 14), date(2024, 3, 21), "confirmed")
    assert max_cut_during(pts, ev) is None


def test_discount_carried_from_before_window():
    # descuento que empezó antes del evento y sigue durante
    pts = series(20, [("2024-03-01", 40), ("2024-04-01", 0)])
    ev = SaleEvent("Spring", "seasonal", date(2024, 3, 14), date(2024, 3, 21), "confirmed")
    assert max_cut_during(pts, ev) == 40


def test_days_discounted():
    pts = series(10, [("2026-01-01", 0), ("2026-02-01", 50), ("2026-02-11", 0)])
    assert days_discounted(pts, datetime(2026, 1, 1), datetime(2026, 12, 1)) == 10


def test_reliable_seasonal_discount_waits_for_next_sale(calendar):
    pts = seasonal_pattern(calendar, 30.0, 60, until=TODAY)
    r = analyze_game(appid=1, title="Fiel", priority=1, points=pts, events=calendar, today=TODAY)
    assert r.verdict == Verdict.WAIT
    assert r.typical_cut == 60
    assert r.hit_rate == 1.0
    assert r.forecast.event.name == "Winter Sale 2026"
    assert r.forecast.expected_price == 12.0
    assert "Winter Sale 2026" in r.reason


def test_currently_on_sale_above_target_is_buy(calendar):
    pts = seasonal_pattern(calendar, 30.0, 60, until=TODAY) + series(30.0, [("2026-12-17", 75)])
    r = analyze_game(appid=2, title="Ya", priority=None, points=pts, events=calendar, today=date(2026, 12, 21))
    assert r.verdict == Verdict.BUY
    assert r.current_cut == 75
    assert "mínimo histórico" in r.reason


def test_at_historical_low_below_target_is_buy(calendar):
    pts = seasonal_pattern(calendar, 30.0, 30, until=TODAY) + series(30.0, [("2026-12-17", 30)])
    r = analyze_game(
        appid=3, title="Low", priority=None, points=pts, events=calendar, today=date(2026, 12, 21), min_cut=50
    )
    assert r.verdict == Verdict.BUY
    assert "en su mínimo histórico" in r.reason


def test_shallow_discounts_are_unlikely(calendar):
    pts = seasonal_pattern(calendar, 60.0, 20, until=TODAY)
    r = analyze_game(appid=4, title="Nintendo-like", priority=None, points=pts, events=calendar, today=TODAY)
    assert r.verdict == Verdict.UNLIKELY
    assert r.typical_cut == 20
    assert r.hit_rate == 0.0


def test_never_discounted(calendar):
    pts = series(70.0, [("2023-01-10", 0)])
    r = analyze_game(appid=5, title="Nunca", priority=None, points=pts, events=calendar, today=TODAY)
    assert r.verdict == Verdict.UNLIKELY
    assert "No tuvo descuento" in r.reason


def test_new_game_few_data(calendar):
    pts = series(40.0, [("2026-09-01", 0), ("2026-10-01", 20), ("2026-10-09", 0)])
    r = analyze_game(appid=6, title="Nuevo", priority=None, points=pts, events=calendar, today=TODAY)
    assert r.verdict == Verdict.FEW_DATA


def test_recency_weighting(calendar):
    # viejo: sin descuento; últimos 2 eventos: −60%. Con 6 eventos y pesos 1..6 -> (5+6)/21
    pts = seasonal_pattern(calendar, 30.0, 0, until=date(2026, 3, 1))
    pts += series(30.0, [("2026-03-19", 60), ("2026-03-27", 0), ("2026-06-25", 60), ("2026-07-10", 0)])
    # Autumn 2026 sin descuento -> últimos: ..., Spring(60), Summer(60), Autumn(0)
    r = analyze_game(appid=7, title="Reciente", priority=None, points=pts, events=calendar, today=TODAY)
    assert abs(r.hit_rate - (4 + 5) / 21) < 1e-9


def test_no_history():
    r = analyze_game(appid=8, title="X", priority=None, points=[], events=[], today=TODAY)
    assert r.verdict == Verdict.NO_DATA


def test_sort_puts_buy_first(calendar):
    buy = analyze_game(
        appid=1, title="b", priority=None,
        points=seasonal_pattern(calendar, 30, 60, until=TODAY) + series(30, [("2026-12-17", 80)]),
        events=calendar, today=date(2026, 12, 21),
    )
    wait = analyze_game(
        appid=2, title="a", priority=None,
        points=seasonal_pattern(calendar, 30, 60, until=TODAY), events=calendar, today=TODAY,
    )
    assert [r.verdict for r in sort_reports([wait, buy])] == [Verdict.BUY, Verdict.WAIT]


def test_snapshots_use_external_lowest_ever(calendar):
    from deal_radar.models import PricePoint
    now = datetime(2026, 12, 10, 12)
    snap = lambda price: [PricePoint(ts=now, price=price, regular=20.0, cut=round(100 - price * 5))]
    low = (6.0, date(2024, 12, 1))
    kw = dict(appid=1, title="X", priority=None, events=calendar, today=TODAY, min_cut=50, snapshots=True,
              known_regular=20.0)

    # −30% (US$14): lejos del mínimo y del objetivo
    far = analyze_game(points=snap(14.0), known_low=low, **kw)
    assert far.verdict != Verdict.BUY and far.low_price == 6.0 and far.low_source == "CheapShark"
    # −70% (US$6): iguala el mínimo
    hit = analyze_game(points=snap(6.0), known_low=low, **kw)
    assert hit.verdict == Verdict.BUY and "mínimo histórico en cualquier tienda" in hit.reason
    # sin mínimo conocido y bajo el objetivo: no compra
    assert analyze_game(points=snap(13.0), **kw).verdict != Verdict.BUY
    # a menos de 2% del mínimo (US$6.10): compra; sin descuento, nunca
    near = analyze_game(points=snap(6.1), known_low=low, **kw)
    assert near.verdict == Verdict.BUY
    full = [PricePoint(ts=now, price=5.0, regular=5.0, cut=0)]
    assert analyze_game(points=full, known_low=(5.0, None), **kw).verdict != Verdict.BUY


def test_known_low_source_label_for_ggdeals(calendar):
    from deal_radar.models import PricePoint
    now = datetime(2026, 12, 10, 12)
    pts = [PricePoint(ts=now, price=6.0, regular=20.0, cut=70)]
    r = analyze_game(appid=1, title="X", priority=None, points=pts, events=calendar, today=TODAY,
                     snapshots=True, known_low=(6.0, None), known_low_source="GG.deals", known_regular=20.0)
    assert r.verdict == Verdict.BUY and "mínimo histórico en tiendas oficiales" in r.reason


def test_known_low_is_translated_by_proportion_not_price(calendar):
    from deal_radar.models import PricePoint
    # Precio regional: lista local US$8 contra US$20 en EE. UU.; el mínimo de EE. UU. (US$12) fue −40%.
    # En Argentina −40% son US$4.80: a −20% (US$6.40) todavía no es el mínimo, aunque ya cueste menos que US$12.
    now = datetime(2026, 12, 10, 12)
    kw = dict(appid=1, title="X", priority=None, events=calendar, today=TODAY, min_cut=50, snapshots=True,
              known_low=(12.0, None), known_regular=20.0)
    at_20 = analyze_game(points=[PricePoint(ts=now, price=6.4, regular=8.0, cut=20)], **kw)
    assert at_20.verdict != Verdict.BUY and at_20.low_price == 4.8
    at_40 = analyze_game(points=[PricePoint(ts=now, price=4.8, regular=8.0, cut=40)], **kw)
    assert at_40.verdict == Verdict.BUY
    # sin precio de lista de EE. UU. no se puede trasladar: no hay mínimo
    kw.pop("known_regular")
    assert analyze_game(points=[PricePoint(ts=now, price=4.8, regular=8.0, cut=40)], **kw).low_price is None

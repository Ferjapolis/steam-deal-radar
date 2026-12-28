"""Impuestos y precio regional para comprar en Steam desde Argentina (datos inventados)."""

from deal_radar.argentina import regional, suggested_ar, tax_factor, tax_payload, with_pesos

FX = {"rates": {"oficial": {"label": "Dólar oficial", "sell": 1000.0, "at": "2026-12-28T19:05:00.000Z"}, "bolsa": {"sell": 1200.0, "at": ""}}}


def test_tax_payload_adds_vat_and_provincial_percepciones_to_the_official_dollar():
    assert tax_payload(FX)["rate"] == 1210.0 and tax_payload(FX)["factor"] == 1.21
    with_extra = tax_payload(FX, 3.2)
    assert with_extra["rate"] == 1242.0 and with_extra["extra"] == 3.2 and with_extra["official"] == 1000.0
    assert tax_factor(500) == 1.41  # las percepciones se acotan a 20 %: un error de tipeo no dispara los pesos
    assert tax_factor(-5) == 1.21
    assert tax_payload(None) is None and tax_payload({"rates": {"bolsa": {"sell": 1200.0}}}) is None


def test_plan_gets_pesos_with_taxes_for_each_proposal_and_each_typical_budget():
    plan = {"items": [{"price": 2.0}, {"price": 10.0}], "budgets": {"Ana": {"typical": 20.0}}}
    out = with_pesos(plan, tax_payload(FX))
    assert [i["ars"] for i in out["items"]] == [2420, 12100] and out["budgets"]["Ana"]["typical_ars"] == 24200
    assert out["tax"]["rate"] == 1210.0
    assert with_pesos(plan, None) is plan and with_pesos(None, tax_payload(FX)) is None


def test_suggested_price_follows_valves_table_and_interpolates_between_steps():
    assert suggested_ar(9.99) == 5.79 and suggested_ar(59.99) == 26.99
    assert round(suggested_ar(9.49), 2) == 5.39  # entre 8,99 (4,99) y 9,99 (5,79)
    assert round(suggested_ar(0.5), 2) == round(0.89 * 0.5 / 0.99, 2)  # por debajo de la tabla: por proporción
    assert round(suggested_ar(299.99), 2) == round(92.99 * 299.99 / 199.99, 2)
    assert suggested_ar(0) is None and suggested_ar(None) is None


def test_regional_thermometer_labels():
    assert regional(59.99, 59.99)["label"] == "alto"  # el editor cobra lo mismo que en EE. UU.: más del doble de lo sugerido
    assert regional(24.99, 4.99)["label"] == "muy bueno" and regional(24.99, 4.99)["ratio"] == 0.4
    assert regional(9.99, 5.79)["label"] == "normal" and regional(9.99, 5.79)["ratio"] == 1.0
    assert regional(9.99, 7.24)["label"] == "alto" and regional(9.99, 4.34)["label"] == "muy bueno"  # el borde del 25 %
    assert regional(None, 5.0) is None and regional(9.99, None) is None

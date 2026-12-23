from __future__ import annotations

import json
from datetime import datetime, timedelta

import httpx

from deal_radar.fx import MAX_AGE, fx_payload, get_rates, parse_rates

PAYLOAD = [
    {"moneda": "USD", "casa": "oficial", "compra": 1605, "venta": 1655, "fechaActualizacion": "2026-12-23T11:05:00.000Z"},
    {"moneda": "USD", "casa": "bolsa", "compra": 1665.3, "venta": 1667.2, "fechaActualizacion": "2026-12-23T14:05:00.000Z"},
    {"moneda": "USD", "casa": "tarjeta", "compra": 2086.5, "venta": 2151.5, "fechaActualizacion": "2026-12-23T11:05:00.000Z"},
    {"moneda": "EUR", "casa": "oficial", "compra": 1, "venta": 2},  # otra moneda
    {"moneda": "USD", "casa": "inventada", "venta": 5},  # casa desconocida
    {"moneda": "USD", "casa": "blue", "venta": "no es un número"},
    {"moneda": "USD", "casa": "cripto", "venta": 0},
    "basura",
]


def test_parse_rates_keeps_only_valid_dollar_quotes():
    rates = parse_rates(PAYLOAD)
    assert set(rates) == {"oficial", "bolsa", "tarjeta"}
    assert rates["bolsa"] == {"buy": 1665.3, "sell": 1667.2, "at": "2026-12-23T14:05:00.000Z"}
    assert parse_rates({"error": "x"}) == {} and parse_rates(None) == {}


def test_get_rates_downloads_caches_and_falls_back_to_the_stale_copy(tmp_path):
    cache = tmp_path / "data" / "fx.json"
    calls = []

    def factory(status=200):
        def handler(request):
            calls.append(str(request.url))
            return httpx.Response(status, json=PAYLOAD)
        return lambda: httpx.Client(transport=httpx.MockTransport(handler))

    now = datetime(2026, 12, 23, 12, 0)
    rates, at = get_rates(cache, now, factory())
    assert rates["bolsa"]["sell"] == 1667.2 and at == now and calls == ["https://dolarapi.com/v1/dolares"]
    assert json.loads(cache.read_text(encoding="utf-8"))["fetched_at"] == "2026-12-23T12:00:00"

    # dentro de las 6 horas no vuelve a consultar
    assert get_rates(cache, now + timedelta(hours=5), factory())[0] == rates and len(calls) == 1
    # pasado el plazo consulta; si falla, usa la copia vieja en vez de perder las cotizaciones
    later = now + MAX_AGE + timedelta(minutes=1)
    stale, stale_at = get_rates(cache, later, factory(status=500))
    assert stale == rates and stale_at == now

    boom = lambda: httpx.Client(transport=httpx.MockTransport(lambda r: 1 / 0))  # sin red ni caché
    assert get_rates(tmp_path / "otro.json", now, boom) == ({}, None)


def test_fx_payload_picks_the_chosen_quote_or_none():
    rates = parse_rates(PAYLOAD)
    at = datetime(2026, 12, 23, 12, 0)
    default = fx_payload(rates, None, at)
    assert default["kind"] == "bolsa" and default["rate"] == 1667.2 and default["label"] == "Dólar MEP"
    assert fx_payload(rates, "tarjeta", at)["rate"] == 2151.5
    assert fx_payload(rates, "cripto", at)["kind"] == "bolsa"  # sin dato de esa cotización: vuelve al MEP
    off = fx_payload(rates, "none", at)
    assert off["rate"] is None and off["kind"] is None and set(off["rates"]) == {"oficial", "bolsa", "tarjeta"}  # sigue pudiendo elegirse
    assert fx_payload({}, "bolsa", None) is None

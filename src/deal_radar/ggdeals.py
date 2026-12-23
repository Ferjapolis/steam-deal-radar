"""GG.deals (https://gg.deals/api/): mínimo histórico en tiendas oficiales, con clave gratuita.

Solo para uso personal y sin fines comerciales; hay que dar crédito a GG.deals donde se
muestren sus datos. No soporta Argentina, así que se consulta la región `us` (US$).
Acepta hasta 100 juegos por consulta.
"""

from __future__ import annotations

import httpx

from .http import request_json

URL = "https://api.gg.deals/v1/prices/by-steam-app-id/"
BATCH = 100
REGION = "us"


class GGDealsError(httpx.HTTPError):
    """GG.deals respondió 200 pero no con un resultado (por ejemplo `success: false`)."""


def fetch_batch(client: httpx.Client, api_key: str, batch: list[int]) -> dict[int, dict]:
    """Una consulta (hasta 100 juegos). Levanta GGDealsError si la respuesta no es un resultado,
    para no confundir un rechazo con 'GG.deals no conoce estos juegos'."""
    data = request_json(
        client,
        "GET",
        URL,
        params={"ids": ",".join(map(str, batch)), "key": api_key, "region": REGION},
        max_retries=2,
    )
    payload = data.get("data") if isinstance(data, dict) else None
    if not isinstance(data, dict) or data.get("success") is False or not isinstance(payload, dict):
        message = payload.get("message") if isinstance(payload, dict) else None
        raise GGDealsError(str(message or "respuesta inesperada"))
    result: dict[int, dict] = {}
    for appid, game in payload.items():
        prices = (game or {}).get("prices") or {}
        retail_low = _money(prices.get("historicalRetail"))
        if retail_low is None:
            continue
        result[int(appid)] = {
            "retail_low": retail_low,
            "keyshop_low": _money(prices.get("historicalKeyshops")),
            "retail_now": _money(prices.get("currentRetail")),
            "currency": prices.get("currency", "USD"),
            "url": game.get("url"),
        }
    return result


def fetch_prices(client: httpx.Client, api_key: str, appids: list[int]) -> dict[int, dict]:
    """appid -> {retail_low, keyshop_low, retail_now, url, currency}. Los juegos que
    GG.deals no conoce (o sin precio) no aparecen."""
    result: dict[int, dict] = {}
    for i in range(0, len(appids), BATCH):
        result.update(fetch_batch(client, api_key, appids[i : i + BATCH]))
    return result


def _money(value: object) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None

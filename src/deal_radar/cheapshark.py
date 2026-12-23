"""CheapShark (https://apidocs.cheapshark.com): precios en otras tiendas y mínimo histórico, sin clave.

Sin reintentos: ante un 429 (bloqueo por exceso de consultas) insistir lo alarga.

Todo viene en US$. Steam en Argentina también cobra en US$ (antes de impuestos),
así que los precios son comparables.
"""

from __future__ import annotations

import httpx

from .http import request_json

API = "https://www.cheapshark.com/api/1.0"
STEAM_STORE_ID = "1"


def fetch_stores(client: httpx.Client) -> dict[str, str]:
    """storeID -> nombre, solo tiendas activas."""
    data = request_json(client, "GET", f"{API}/stores", max_retries=0)
    return {s["storeID"]: s["storeName"] for s in data if s.get("isActive")}


def lookup_game(client: httpx.Client, appid: int) -> str | None:
    """gameID de CheapShark para un appid de Steam; None si no lo conoce."""
    try:
        data = request_json(client, "GET", f"{API}/games", params={"steamAppID": appid}, max_retries=0)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:  # juego que CheapShark no conoce
            return None
        raise
    return str(data[0]["gameID"]) if data else None


def fetch_game(client: httpx.Client, game_id: str, stores: dict[str, str]) -> dict:
    """Mínimo histórico y mejores ofertas actuales (una por tienda, la más barata primero)."""
    data = request_json(client, "GET", f"{API}/games", params={"id": game_id}, max_retries=0)
    cheapest = data.get("cheapestPriceEver") or {}
    deals = []
    for d in data.get("deals") or []:
        store_id = str(d.get("storeID"))
        if store_id not in stores:
            continue
        deals.append(
            {
                "store": stores[store_id],
                "is_steam": store_id == STEAM_STORE_ID,
                "price": float(d["price"]),
                "retail": float(d["retailPrice"]),
                "cut": round(float(d.get("savings") or 0)),
                "deal_id": d.get("dealID"),
            }
        )
    deals.sort(key=lambda d: d["price"])
    return {
        "game_id": game_id,
        "lowest_ever": float(cheapest["price"]) if cheapest.get("price") else None,
        "lowest_ever_at": cheapest.get("date"),  # timestamp UNIX
        "deals": deals,
    }

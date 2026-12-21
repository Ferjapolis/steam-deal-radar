from __future__ import annotations

from datetime import datetime, timezone
from html import unescape

import httpx

from .http import request_json
from .models import PricePoint, WishlistItem

WISHLIST_URL = "https://api.steampowered.com/IWishlistService/GetWishlist/v1/"
# Endpoint de la tienda, sin clave y sin documentación oficial.
APPDETAILS_URL = "https://store.steampowered.com/api/appdetails"
PRICE_BATCH = 100


class WishlistUnavailable(RuntimeError):
    pass


def fetch_wishlist(client: httpx.Client, steam_id64: str) -> list[WishlistItem]:
    """Devuelve los appids de la wishlist pública de un usuario."""
    data = request_json(client, "GET", WISHLIST_URL, params={"steamid": steam_id64})
    items = (data.get("response") or {}).get("items") or []
    if not items:
        raise WishlistUnavailable(
            "La wishlist volvió vacía. Revisá que STEAM_ID64 sea correcto y que "
            "'Detalles del juego' esté en Público en la privacidad del perfil."
        )
    result = []
    for item in items:
        added = item.get("date_added")
        result.append(
            WishlistItem(
                appid=int(item["appid"]),
                priority=item.get("priority"),
                added_at=datetime.fromtimestamp(added, tz=timezone.utc).replace(tzinfo=None)
                if added
                else None,
            )
        )
    return result


def fetch_prices(client: httpx.Client, appids: list[int], country: str) -> dict[int, PricePoint]:
    """Foto del precio actual de cada juego. Omite los que no tienen precio
    (gratis, sin lanzar o no disponibles en el país)."""
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    prices: dict[int, PricePoint] = {}
    for i in range(0, len(appids), PRICE_BATCH):
        batch = appids[i : i + PRICE_BATCH]
        data = request_json(
            client,
            "GET",
            APPDETAILS_URL,
            params={"appids": ",".join(map(str, batch)), "cc": country, "filters": "price_overview"},
        )
        for appid in batch:
            details = _details(data, appid)
            overview = details.get("price_overview")
            if not overview:
                continue
            prices[appid] = PricePoint(
                ts=now,
                price=overview["final"] / 100,
                regular=overview["initial"] / 100,
                cut=int(overview.get("discount_percent") or 0),
                currency=overview.get("currency", "USD"),
            )
    return prices


def fetch_details(client: httpx.Client, appid: int, country: str) -> dict:
    """Ficha del juego para mostrar; `{}` si la tienda no la publica en tu país."""
    data = request_json(
        client,
        "GET",
        APPDETAILS_URL,
        params={
            "appids": appid,
            "cc": country,
            "l": "spanish",
            "filters": "basic,genres,categories,release_date,developers,metacritic",
        },
    )
    raw = _details(data, appid)
    if not raw:
        return {}
    release = raw.get("release_date") or {}
    return {
        "name": raw.get("name"),
        "description": unescape(raw.get("short_description") or ""),
        "image": raw.get("header_image"),
        "genres": [g["description"] for g in raw.get("genres") or []],
        "categories": [c["description"] for c in raw.get("categories") or []],
        "developers": raw.get("developers") or [],
        "release_date": release.get("date") or "",
        "coming_soon": bool(release.get("coming_soon")),
        "metacritic": (raw.get("metacritic") or {}).get("score"),
        "is_free": bool(raw.get("is_free")),
    }


def _details(data: object, appid: int) -> dict:
    """`data` del juego; Steam manda `[]` cuando no hay nada que mostrar."""
    entry = (data or {}).get(str(appid)) or {}
    details = entry.get("data") if entry.get("success") else None
    return details if isinstance(details, dict) else {}

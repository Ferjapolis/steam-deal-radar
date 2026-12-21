from __future__ import annotations

from datetime import datetime, timezone

import httpx

from .http import request_json
from .models import WishlistItem

WISHLIST_URL = "https://api.steampowered.com/IWishlistService/GetWishlist/v1/"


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

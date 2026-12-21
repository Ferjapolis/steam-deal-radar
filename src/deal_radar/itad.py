"""Cliente mínimo de la API v2 de IsThereAnyDeal (https://docs.isthereanydeal.com)."""

from __future__ import annotations

from datetime import datetime, timezone

import httpx

from .http import request_json
from .models import ItadGame, PricePoint

BASE_URL = "https://api.isthereanydeal.com"
STEAM_SHOP_ID = 61


def parse_ts(value: str) -> datetime:
    """ISO-8601 con offset -> UTC naive."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


class ItadClient:
    def __init__(self, api_key: str, client: httpx.Client):
        self._key = api_key
        self._client = client

    def lookup_steam_app(self, appid: int) -> ItadGame | None:
        data = request_json(
            self._client,
            "GET",
            f"{BASE_URL}/games/lookup/v1",
            params={"key": self._key, "appid": appid},
        )
        if not data.get("found"):
            return None
        game = data["game"]
        return ItadGame(id=game["id"], title=game.get("title") or f"app {appid}", slug=game.get("slug"))

    def steam_price_history(self, game_id: str, country: str, since: str) -> list[PricePoint]:
        """Historial de cambios de precio en Steam, ordenado por fecha ascendente."""
        data = request_json(
            self._client,
            "GET",
            f"{BASE_URL}/games/history/v2",
            params={
                "key": self._key,
                "id": game_id,
                "country": country,
                "shops": STEAM_SHOP_ID,
                "since": since,
            },
        )
        points: list[PricePoint] = []
        for entry in data or []:
            deal = entry.get("deal")
            if not deal:  # el juego dejó de estar a la venta en ese momento
                continue
            price = deal["price"]
            regular = deal.get("regular") or price
            points.append(
                PricePoint(
                    ts=parse_ts(entry["timestamp"]),
                    price=float(price["amount"]),
                    regular=float(regular["amount"]),
                    cut=int(deal.get("cut") or 0),
                    currency=price.get("currency", "USD"),
                )
            )
        points.sort(key=lambda p: p.ts)
        return points

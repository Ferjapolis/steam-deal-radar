"""Compatibilidad con Steam Deck de cada juego, del informe público de la tienda (sin clave).

Valve califica cada juego: verificado, jugable, no compatible o sin calificar. El endpoint
`ajaxgetdeckappcompatibilityreport` no está documentado y responde de a un juego por vez, así que el sync
lo pide con una pausa y de a tandas (ver `_sync_deck` en cli.py). Cambia poco: se renueva cada 30 días.
"""

from __future__ import annotations

import httpx

from .http import request_json

DECK_URL = "https://store.steampowered.com/saleaction/ajaxgetdeckappcompatibilityreport"

# `resolved_category` de Valve -> nombre. 0 = sin calificar (todavía nadie lo revisó).
LABELS = {0: "sin calificar", 1: "no compatible", 2: "jugable", 3: "verificado"}


def fetch_deck(client: httpx.Client, appid: int) -> dict:
    """{"category": 0-3} del juego. Un juego que Steam no conoce o responde sin éxito queda como 0."""
    data = request_json(client, "GET", DECK_URL, params={"nAppID": appid})
    results = (data or {}).get("results") or {}
    category = results.get("resolved_category") if (data or {}).get("success") == 1 else 0
    return {"category": category if category in LABELS else 0}

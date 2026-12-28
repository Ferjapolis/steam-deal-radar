from __future__ import annotations

from datetime import datetime, timezone
from html import unescape

import httpx

from .http import request_json
import json

from .models import AppInfo, OwnedGame, PricePoint, WishlistItem

WISHLIST_URL = "https://api.steampowered.com/IWishlistService/GetWishlist/v1/"
# Endpoint de la tienda, sin clave y sin documentación oficial.
APPDETAILS_URL = "https://store.steampowered.com/api/appdetails"
PRICE_BATCH = 100
OWNED_URL = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/"
BROWSE_URL = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
INFO_BATCH = 50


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
        "type": raw.get("type"),  # game | dlc | demo | ...
        "dlc": [int(a) for a in raw.get("dlc") or []],  # sus DLC (solo ids; los nombres se piden aparte)
        "fullgame": _full_game(raw.get("fullgame")),  # el juego base, si esto es un DLC
    }


def _full_game(full: object) -> dict | None:
    if isinstance(full, dict) and str(full.get("appid", "")).isdigit():
        return {"appid": int(full["appid"]), "name": full.get("name")}
    return None


def _details(data: object, appid: int) -> dict:
    """`data` del juego; Steam manda `[]` cuando no hay nada que mostrar."""
    entry = (data or {}).get(str(appid)) or {}
    details = entry.get("data") if entry.get("success") else None
    return details if isinstance(details, dict) else {}


ACHIEVEMENTS_URL = "https://api.steampowered.com/ISteamUserStats/GetPlayerAchievements/v1/"


def fetch_player_achievements(client: httpx.Client, api_key: str, steamid: str, appid: int) -> tuple[int, int] | None:
    """(desbloqueados, total) de los logros de Steam de un usuario en un juego; (0, 0) si el juego no tiene;
    None si el perfil no deja ver sus estadísticas. Cualquier otro error HTTP se propaga (se reintenta en otro sync)."""
    response = client.get(ACHIEVEMENTS_URL, params={"key": api_key, "steamid": steamid, "appid": appid})
    if response.status_code == 400:  # «Requested app has no stats»
        return (0, 0)
    if response.status_code == 403:
        return None
    response.raise_for_status()
    achievements = (response.json().get("playerstats") or {}).get("achievements") or []
    return (sum(1 for a in achievements if a.get("achieved")), len(achievements))


def fetch_owned_games(client: httpx.Client, api_key: str, steamid: str) -> list[OwnedGame] | None:
    """Biblioteca de un usuario; None si su perfil no muestra los detalles de juego."""
    data = request_json(
        client,
        "GET",
        OWNED_URL,
        params={
            "key": api_key,
            "steamid": steamid,
            "include_appinfo": 1,
            "include_played_free_games": 1,
        },
    )
    games = (data.get("response") or {}).get("games")
    if games is None:
        return None
    return [
        OwnedGame(
            int(g["appid"]),
            g.get("name"),
            int(g.get("playtime_forever") or 0),
            int(g.get("playtime_2weeks") or 0),
            datetime.fromtimestamp(g["rtime_last_played"], tz=timezone.utc).replace(tzinfo=None)
            if g.get("rtime_last_played")
            else None,
        )
        for g in games
    ]


def fetch_app_info(client: httpx.Client, appids: list[int], country: str) -> dict[int, AppInfo]:
    """Nombre, franquicia y desarrollador (sin clave). Los appids que la tienda no conoce no aparecen."""
    result: dict[int, AppInfo] = {}
    for i in range(0, len(appids), INFO_BATCH):
        batch = appids[i : i + INFO_BATCH]
        payload = {
            "ids": [{"appid": a} for a in batch],
            "context": {"language": "spanish", "country_code": country},
            "data_request": {"include_basic_info": True},
        }
        data = request_json(client, "GET", BROWSE_URL, params={"input_json": json.dumps(payload)})
        for item in (data.get("response") or {}).get("store_items") or []:
            if not item.get("name") or item.get("success") not in (1, None):
                continue
            basic = item.get("basic_info") or {}
            franchises = basic.get("franchises") or []
            developers = basic.get("developers") or []
            result[int(item["appid"])] = AppInfo(
                name=item["name"],
                franchise=franchises[0].get("name") if franchises else None,
                developer=developers[0].get("name") if developers else None,
            )
    return result


def fetch_names(client: httpx.Client, appids: list[int], country: str, language: str = "english") -> dict[int, str]:
    """Nombre de cada app (un lote, sin clave). El historial de compras de Steam usa los nombres en inglés."""
    payload = {
        "ids": [{"appid": a} for a in appids],
        "context": {"language": language, "country_code": country},
        "data_request": {"include_basic_info": True},
    }
    data = request_json(client, "GET", BROWSE_URL, params={"input_json": json.dumps(payload)})
    return {
        int(item["appid"]): item["name"]
        for item in (data.get("response") or {}).get("store_items") or []
        if item.get("name") and item.get("success") in (1, None)
    }


def fetch_reviews(client: httpx.Client, appids: list[int], country: str) -> dict[int, dict]:
    """Resumen de reseñas de la tienda (sin clave): etiqueta, total y % positivo.
    Solo aparecen los juegos que tienen reseñas."""
    result: dict[int, dict] = {}
    for i in range(0, len(appids), INFO_BATCH):
        batch = appids[i : i + INFO_BATCH]
        payload = {
            "ids": [{"appid": a} for a in batch],
            "context": {"language": "spanish", "country_code": country},
            "data_request": {"include_reviews": True},
        }
        data = request_json(client, "GET", BROWSE_URL, params={"input_json": json.dumps(payload)})
        for item in (data.get("response") or {}).get("store_items") or []:
            summary = (item.get("reviews") or {}).get("summary_filtered") or {}
            if item.get("success") not in (1, None) or not summary.get("review_count"):
                continue
            result[int(item["appid"])] = {
                "label": summary.get("review_score_label"),
                "total": int(summary["review_count"]),
                "percent": int(summary.get("percent_positive") or 0),
            }
    return result


TAG_LIST_URL = "https://api.steampowered.com/IStoreService/GetTagList/v1/"
TAGS_PER_APP = 20  # las etiquetas más votadas por los usuarios; el resto es ruido


def fetch_tags(client: httpx.Client, appids: list[int], country: str) -> dict[int, list[list[int]]]:
    """Etiquetas de usuario de la tienda (sin clave): [[tagid, peso], ...] ordenadas por votos.
    Solo aparecen los juegos que tienen etiquetas."""
    result: dict[int, list[list[int]]] = {}
    for i in range(0, len(appids), INFO_BATCH):
        batch = appids[i : i + INFO_BATCH]
        payload = {
            "ids": [{"appid": a} for a in batch],
            "context": {"language": "spanish", "country_code": country},
            "data_request": {"include_tag_count": TAGS_PER_APP},
        }
        data = request_json(client, "GET", BROWSE_URL, params={"input_json": json.dumps(payload)})
        for item in (data.get("response") or {}).get("store_items") or []:
            tags = [[int(t["tagid"]), int(t.get("weight") or 0)] for t in item.get("tags") or [] if t.get("tagid")]
            if item.get("success") in (1, None) and tags:
                result[int(item["appid"])] = tags
    return result


def fetch_tag_names(client: httpx.Client, language: str = "spanish") -> dict[int, str]:
    """Nombre de cada etiqueta (id → «Metroidvania», «Mundo abierto»...)."""
    data = request_json(client, "GET", TAG_LIST_URL, params={"language": language})
    return {int(t["tagid"]): t["name"] for t in (data.get("response") or {}).get("tags") or [] if t.get("name")}

"""Buscar y validar un perfil de Steam antes de sumarlo al grupo familiar.

Primero se resuelve el alias o SteamID64 con <https://steamid.io/lookup/> (su página HTML, no tiene API:
si cambia el formato o no responde, se cae al método de Steam de siempre). Después se comprueba con
Steam si la wishlist y la biblioteca del perfil se pueden leer, que es lo que necesita el `sync`.
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from deal_radar.steam import WishlistUnavailable, fetch_owned_games, fetch_wishlist

STEAMID_IO = "https://steamid.io/lookup/"

_ID64_ROW = re.compile(r"steamID64</dt>\s*<dd[^>]*>.*?lookup/(\d{17})", re.S)
_ID64_ATTR = re.compile(r'data-steamid64="(\d{17})"')
_STEAMID = re.compile(r"steamID</dt>\s*<dd[^>]*>.*?(STEAM_[0-5]:[01]:\d+)", re.S)
_NAME = re.compile(r'title="add (.+?) to your Steam friends"')
_INTERPRETED = re.compile(r"interpreted as <code>(\w+)</code>")


@dataclass
class Profile:
    steamid64: str
    name: str | None
    source: str  # steamid.io | steam
    interpreted: str | None = None  # cómo entendió steamid.io lo que se le pasó: customURL, steamID64...


def parse_steamid_io(page: str) -> Profile | None:
    """Datos del resultado de steamid.io, o None si la página no trae un perfil."""
    found = _ID64_ROW.search(page) or _ID64_ATTR.search(page)
    if not found:
        return None
    name = _NAME.search(page)
    kind = _INTERPRETED.search(page)
    return Profile(
        found.group(1),
        html.unescape(name.group(1)).strip() if name else None,
        "steamid.io",
        kind.group(1) if kind else None,
    )


def lookup_steamid_io(http: httpx.Client, kind: str, value: str) -> Profile | None:
    """None si steamid.io no conoce el perfil. Los errores de red salen como httpx.HTTPError."""
    response = http.get(STEAMID_IO + quote(value, safe=""))
    if response.status_code in (404, 500):  # para un alias que no existe responde 500
        return None
    response.raise_for_status()
    profile = parse_steamid_io(response.text)
    # un alias solo numérico o con forma de otro ID podría leerse como otra cosa: se exige la lectura que corresponde
    expected = "steamID64" if kind == "id" else "customURL"
    if profile is not None and profile.interpreted not in (None, expected):
        return None
    return profile


def lookup_steam(http: httpx.Client, kind: str, value: str, api_key: str | None) -> Profile | None:
    """El método propio de Steam: ResolveVanityURL (con clave) y el XML público del perfil (sin clave)."""
    steamid = value if kind == "id" else None
    if kind == "vanity" and api_key:
        response = http.get(
            "https://api.steampowered.com/ISteamUser/ResolveVanityURL/v1/",
            params={"key": api_key, "vanityurl": value},
        )
        response.raise_for_status()
        found = response.json().get("response", {})
        if found.get("success") == 1 and re.fullmatch(r"\d{17}", str(found.get("steamid", ""))):
            steamid = str(found["steamid"])
    url = f"https://steamcommunity.com/profiles/{steamid}" if steamid else f"https://steamcommunity.com/id/{value}"
    response = http.get(url, params={"xml": 1})
    response.raise_for_status()
    root = ET.fromstring(response.text)
    found_id = (root.findtext("steamID64") or "").strip()
    if not re.fullmatch(r"\d{17}", found_id):
        return None
    return Profile(found_id, (root.findtext("steamID") or "").strip() or None, "steam")


def find_profile(http: httpx.Client, kind: str, value: str, api_key: str | None) -> Profile:
    """steamid.io primero y, si no responde o no entiende la página, Steam. LookupError si no existe."""
    try:
        if (profile := lookup_steamid_io(http, kind, value)) is not None:
            return profile
    except httpx.HTTPError:
        pass
    try:
        profile = lookup_steam(http, kind, value, api_key)
    except (httpx.HTTPError, ET.ParseError, ValueError):
        raise LookupError("No pude consultar Steam para resolver ese perfil; probá con el SteamID64.") from None
    if profile is None:
        raise LookupError("Steam no encontró ese perfil (revisá el alias o que el perfil sea público).")
    return profile


def check_profile(http: httpx.Client, steamid64: str, api_key: str | None) -> dict:
    """Qué se puede leer de ese perfil. ok: True / False / None (no se pudo comprobar)."""
    checks: dict[str, dict] = {}
    try:
        checks["wishlist"] = {"ok": True, "count": len(fetch_wishlist(http, steamid64))}
    except WishlistUnavailable:
        checks["wishlist"] = {"ok": False, "detail": "vacía o privada"}
    except httpx.HTTPError:
        checks["wishlist"] = {"ok": None, "detail": "no se pudo comprobar"}
    if not api_key:
        checks["library"] = {"ok": None, "detail": "falta STEAM_API_KEY para comprobarla"}
    else:
        try:
            games = fetch_owned_games(http, api_key, steamid64)
            checks["library"] = (
                {"ok": True, "count": len(games)} if games is not None else {"ok": False, "detail": "privada"}
            )
        except httpx.HTTPError:  # el mensaje de httpx lleva la URL, y la URL lleva la clave
            checks["library"] = {"ok": None, "detail": "no se pudo comprobar"}
    return checks

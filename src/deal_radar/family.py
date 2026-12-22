"""Análisis del grupo familiar: quién quiere qué, qué ya tiene alguien y qué sagas se juegan.

Puntaje de interés de un juego en la wishlist (simple y explícito):

    3 × integrantes que lo desean
  + hasta 5 por juegos de su saga que el grupo ya tiene (1 por juego)
  + 2 si el grupo suma ≥ 20 h en esa saga (1 si suma ≥ 5 h)

Cobertura por Préstamo familiar: un deseo no hace falta comprarlo si otro integrante ya
tiene el juego, el juego admite "Préstamo familiar" y no tiene modo multijugador (con
multijugador se juega a la vez y cada uno necesita su copia).

Una "saga" es la franquicia que declara Steam; si el juego no la trae se usa el
nombre sin número ni subtítulo ("Portal 2" y "Portal: Still Alive" -> "portal").
Es una heurística: puede juntar de más o de menos.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .models import AppInfo

_SUBTITLE = re.compile(r"\s(?:-|–|—)\s|:")
_EDITION = re.compile(
    r"\b(remastered|remake|definitive edition|complete edition|enhanced edition|"
    r"deluxe edition|anniversary edition|game of the year edition|goty|director'?s cut)\b"
)
_MULTIPLAYER = re.compile(r"multijugador|cooperativ|coop\.|jcj|pantalla partida|pantalla \(com\)partida")
COVERED, MULTIPLAYER, NO_SHARING = "covered", "multiplayer", "no_sharing"
_TRAILING_NUMBER = re.compile(r"(\s+(?:[ivx]{1,4}|\d{1,4}))+$")


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("\u00a0", " "))
    return text.encode("ascii", "ignore").decode().lower()


def coverage(categories: list[str] | None, owned_by_others: list[str]) -> str | None:
    """None = nadie más lo tiene (o faltan datos); si no, COVERED / MULTIPLAYER / NO_SHARING."""
    if not owned_by_others or not categories:
        return None
    folded = [_fold(c) for c in categories]
    if "prestamo familiar" not in folded:
        return NO_SHARING
    if any(_MULTIPLAYER.search(c) for c in folded):
        return MULTIPLAYER
    return COVERED


def saga_key(name: str) -> str:
    text = re.sub(r"[™®©]", "", name)  # antes de normalizar: NFKD convierte ™ en "TM"
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    text = _SUBTITLE.split(text)[0]
    text = _EDITION.sub("", text)
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    text = _TRAILING_NUMBER.sub("", f" {text} ".strip())
    return " ".join(text.split())


@dataclass
class FamilyGame:
    wanted_by: list[str] = field(default_factory=list)
    owned_by: list[str] = field(default_factory=list)
    saga: str | None = None
    saga_owned: list[str] = field(default_factory=list)
    saga_hours: float = 0.0
    score: int = 0
    coverage: str | None = None  # ver `coverage()`


@dataclass
class Saga:
    name: str
    owned: list[str]
    hours: float
    players: dict[str, float]
    wishlist: list[tuple[int, str]]
    wanted_by: list[str]


@dataclass
class FamilyInsights:
    members: list[str]
    has_library: bool
    games: dict[int, FamilyGame]
    sagas: list[Saga]


def build_family(
    *,
    members: dict[str, str],  # steamid -> nombre
    wishlists: dict[str, set[int]],
    libraries: dict[str, dict[int, tuple[str | None, int]]],  # steamid -> appid -> (nombre, minutos)
    infos: dict[int, AppInfo],
    titles: dict[int, str],
    details: dict[int, dict] | None = None,
) -> FamilyInsights:
    def name_of(appid: int) -> str | None:
        info = infos.get(appid)
        if info and info.name:
            return info.name
        if appid in titles:
            return titles[appid]
        for lib in libraries.values():
            if appid in lib and lib[appid][0]:
                return lib[appid][0]
        return None

    def key_of(appid: int) -> str | None:
        info = infos.get(appid)
        base = (info.franchise if info and info.franchise else None) or name_of(appid)
        return saga_key(base) or None if base else None

    # saga -> datos de lo que el grupo ya tiene
    owned_in_saga: dict[str, dict[int, dict[str, float]]] = {}  # key -> appid -> {miembro: horas}
    display: dict[str, str] = {}
    for steamid, lib in libraries.items():
        who = members.get(steamid, steamid)
        for appid, (_, minutes) in lib.items():
            key = key_of(appid)
            if not key:
                continue
            owned_in_saga.setdefault(key, {}).setdefault(appid, {})[who] = minutes / 60
            _remember_display(display, key, appid, infos, name_of)

    wishlisted: dict[int, list[str]] = {}
    for steamid, appids in wishlists.items():
        for appid in appids:
            wishlisted.setdefault(appid, []).append(members.get(steamid, steamid))

    owners: dict[int, list[str]] = {}
    for steamid, lib in libraries.items():
        for appid in lib:
            owners.setdefault(appid, []).append(members.get(steamid, steamid))

    games: dict[int, FamilyGame] = {}
    sagas: dict[str, Saga] = {}
    for appid, wanted_by in wishlisted.items():
        key = key_of(appid)
        _remember_display(display, key, appid, infos, name_of) if key else None
        owned = {a: h for a, h in (owned_in_saga.get(key) or {}).items() if a != appid}
        hours = sum(sum(per.values()) for per in owned.values())
        game = FamilyGame(
            wanted_by=sorted(wanted_by),
            owned_by=sorted(owners.get(appid, [])),
            saga=display.get(key) if key else None,
            saga_owned=sorted(filter(None, (name_of(a) for a in owned))),
            saga_hours=round(hours, 1),
        )
        game.score = (
            3 * len(game.wanted_by)
            + min(len(owned), 5)
            + (2 if hours >= 20 else 1 if hours >= 5 else 0)
        )
        # solo importa si alguien que lo desea todavía no lo tiene
        needers = [w for w in wanted_by if w not in game.owned_by]
        game.coverage = coverage(
            (details or {}).get(appid, {}).get("categories"), game.owned_by if needers else []
        )
        games[appid] = game

        if key and owned:
            saga = sagas.get(key)
            if saga is None:
                players: dict[str, float] = {}
                for per in owned_in_saga[key].values():
                    for who, h in per.items():
                        players[who] = players.get(who, 0) + h
                saga = sagas[key] = Saga(
                    name=display[key],
                    owned=sorted(filter(None, (name_of(a) for a in owned_in_saga[key]))),
                    hours=round(sum(players.values()), 1),
                    players={w: round(h, 1) for w, h in sorted(players.items(), key=lambda x: -x[1]) if h >= 0.1},
                    wishlist=[],
                    wanted_by=[],
                )
            saga.wishlist.append((appid, name_of(appid) or f"app {appid}"))
            saga.wanted_by = sorted(set(saga.wanted_by) | set(wanted_by))

    return FamilyInsights(
        members=list(members.values()),
        has_library=any(libraries.values()),
        games=games,
        sagas=sorted(sagas.values(), key=lambda s: (-s.hours, s.name.lower())),
    )


def _remember_display(display, key, appid, infos, name_of) -> None:
    info = infos.get(appid)
    if info and info.franchise:
        display[key] = info.franchise
    elif key not in display:
        # sin franchise: el nombre más corto de la saga (suele ser el primer juego)
        name = name_of(appid)
        if name:
            display[key] = name.split(":")[0].strip()

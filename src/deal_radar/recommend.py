"""Recomendaciones de la lista de deseos según el perfil de cada integrante.

El perfil sale de lo que la persona juega de verdad: cada juego de su biblioteca pesa según cuánto
lo usó (un juego sin tocar no cuenta; uno de historia terminado pesa al máximo; en los demás, las
horas en escala logarítmica) y aporta sus etiquetas de usuario de Steam y su desarrollador. La
afinidad de un juego de la lista es el coseno entre ese perfil y las etiquetas del juego, con las
etiquetas raras más valiosas que las comunes (idf)."""

from __future__ import annotations

import math
from collections import Counter

from .engagement import estimate_hours, game_kind

TOP_PER_MEMBER = 25
MIN_WEIGHT = 0.05  # un juego que casi no se tocó no define gustos
STORY_FLOOR = 0.15  # peso mínimo de un juego de historia que se empezó
DEV_BONUS = 0.35  # sumar al vector las etiquetas «dev:<estudio>» pesa menos que un género
FIT_MIN = 60  # desde acá un juego se muestra como «le va a gustar a…» en su ficha
BECAUSE_GAMES = 2
BECAUSE_TAGS = 3


def _vector(tags: list[list[int]] | None, developers: list[str] | None, idf: dict) -> dict[str, float]:
    """Etiquetas de un juego como vector disperso: peso de votos × rareza; el desarrollador, aparte."""
    vec: dict[str, float] = {}
    top = (tags or [])[:20]
    biggest = max((w for _, w in top), default=0) or 1
    for tagid, weight in top:
        key = f"t{tagid}"
        vec[key] = (weight / biggest) * idf.get(key, 1.0)
    for dev in developers or []:
        vec[f"d:{dev}"] = DEV_BONUS * idf.get(f"d:{dev}", 1.0)
    return vec


def _game_weight(minutes: int, estimate: float | None, kind: str) -> float:
    if not minutes:
        return 0.0
    hours = minutes / 60
    if kind == "story" and estimate:
        return STORY_FLOOR + (1 - STORY_FLOOR) * min(hours / estimate, 1.0)
    return min(math.log1p(hours) / math.log1p(100), 1.0)  # 100 h o más = máximo


def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
    dot = sum(v * b.get(k, 0.0) for k, v in a.items())
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def build_recommendations(
    *,
    members: dict[str, str],  # steamid -> nombre
    rows: list[tuple],  # steamid, appid, nombre, min, min 2 sem, último (member_playtime)
    wishlists: dict[str, set[int]],
    tags: dict[int, list[list[int]]],
    tag_names: dict[int, str],
    details: dict[int, dict],
    catalog: dict[int, dict],
    titles: dict[int, str],
    wishlist_games: dict[int, dict],  # appid -> {"verdict", "price", ...} lo que la web ya sabe de cada juego
    dlc: set[int] | frozenset[int] = frozenset(),
    top: int = TOP_PER_MEMBER,
) -> dict:
    """{integrante: [{appid, title, fit, because: {games, tags}, wanted_by, verdict}]} y `fit` de cada juego."""
    titles = {**{r[1]: r[2] for r in rows if r[2]}, **titles}  # los juegos de la biblioteca que no están en la lista traen su nombre en la fila
    universe = set(wishlist_games) | {r[1] for r in rows if r[3]}
    docs = len([a for a in universe if tags.get(a)]) or 1
    freq: Counter = Counter()
    for appid in universe:
        keys = {f"t{t}" for t, _ in (tags.get(appid) or [])[:20]} | {f"d:{d}" for d in (details.get(appid) or {}).get("developers") or []}
        freq.update(keys)
    idf = {k: math.log((1 + docs) / (1 + n)) + 1.0 for k, n in freq.items()}

    def vec(appid: int) -> dict[str, float]:
        return _vector(tags.get(appid), (details.get(appid) or {}).get("developers"), idf)

    owned: dict[str, set[int]] = {}
    for steamid, appid, *_ in rows:
        owned.setdefault(steamid, set()).add(appid)

    wanted: dict[int, list[str]] = {}
    for steamid, appids in wishlists.items():
        for appid in appids:
            wanted.setdefault(appid, []).append(members.get(steamid, steamid))

    candidates = {a: vec(a) for a in wishlist_games if a not in dlc and tags.get(a)}
    out: dict[str, list[dict]] = {}
    fit: dict[int, list[dict]] = {}
    for steamid, who in members.items():
        profile: dict[str, float] = {}
        contrib: list[tuple[float, int, dict]] = []
        for sid, appid, name, minutes, *_ in rows:
            if sid != steamid or not tags.get(appid):
                continue
            kind = game_kind(details.get(appid))
            weight = _game_weight(minutes, estimate_hours(catalog.get(appid)), kind)
            if weight < MIN_WEIGHT:
                continue
            v = vec(appid)
            for k, x in v.items():
                profile[k] = profile.get(k, 0.0) + weight * x
            contrib.append((weight, appid, v))
        if not contrib:
            continue
        scored = []
        for appid, v in candidates.items():
            if appid in owned.get(steamid, set()):
                continue
            score = _cosine(profile, v)
            if score > 0:
                scored.append((score, appid, v))
        if not scored:
            continue
        scored.sort(key=lambda s: -s[0])
        best = scored[0][0] or 1.0
        rows_out = []
        for rank, (score, appid, v) in enumerate(scored):
            percent = round(100 * score / best)
            if rank < top:
                by_game = sorted(((w * _cosine(cv, v), a) for w, a, cv in contrib), reverse=True)[:BECAUSE_GAMES]
                shared = sorted(((profile.get(k, 0.0) * x, k) for k, x in v.items() if k.startswith("t") and k in profile), reverse=True)[:BECAUSE_TAGS]
                rows_out.append({
                    "appid": appid,
                    "title": titles.get(appid) or (details.get(appid) or {}).get("name") or f"app {appid}",
                    "fit": percent,
                    "because": {
                        "games": [titles.get(a) or f"app {a}" for s, a in by_game if s > 0],
                        "tags": [tag_names.get(int(k[1:]), k) for _, k in shared],
                    },
                    "wanted_by": sorted(wanted.get(appid, [])),
                    "verdict": (wishlist_games.get(appid) or {}).get("verdict"),
                })
            if percent >= FIT_MIN:
                fit.setdefault(appid, []).append({"member": who, "fit": percent})
        out[who] = rows_out
    return {
        "members": out,
        "fit": {a: sorted(v, key=lambda x: -x["fit"])[:3] for a, v in fit.items()},
    }

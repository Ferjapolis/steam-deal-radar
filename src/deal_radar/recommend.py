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
TOP_DISCOVER = 20
POOL_SIZE = 2500  # candidatos de afuera de las listas que se analizan (cada uno cuesta etiquetas a pedir a Steam)
MIN_REVIEWS = 500
MIN_RATIO = 0.85
POPULAR_PENALTY = 0.15  # lo muy popular pierde hasta este % de afinidad, para que no se llene de éxitos conocidos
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


def make_idf(appids, tags: dict[int, list[list[int]]], developers_of) -> dict[str, float]:
    """Rareza de cada etiqueta y de cada estudio entre los juegos que se comparan: lo raro dice más del gusto."""
    appids = list(appids)
    docs = len([a for a in appids if tags.get(a)]) or 1
    freq: Counter = Counter()
    for appid in appids:
        freq.update({f"t{t}" for t, _ in (tags.get(appid) or [])[:20]} | {f"d:{d}" for d in developers_of(appid) or []})
    return {k: math.log((1 + docs) / (1 + n)) + 1.0 for k, n in freq.items()}


def wilson(positive: int, negative: int, z: float = 1.96) -> float:
    """Cota inferior del % de reseñas positivas: 95 % de 20 reseñas vale menos que 95 % de 20.000."""
    n = positive + negative
    if not n:
        return 0.0
    p = positive / n
    return (p + z * z / (2 * n) - z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)) / (1 + z * z / n)


def discovery_pool(catalog: list[dict], exclude: set[int], size: int = POOL_SIZE) -> dict[int, dict]:
    """Los mejor reseñados del catálogo que no están en ninguna lista del grupo."""
    ranked = sorted((g for g in catalog if g["appid"] not in exclude), key=lambda g: -wilson(g["positive"], g["negative"]))[:size]
    return {
        g["appid"]: {
            "title": g["name"], "price": g["price"], "year": g["release_date"].year if g.get("release_date") else None,
            "reviews": g["positive"] + g["negative"], "percent": round(100 * g["positive"] / (g["positive"] + g["negative"])),
            "developers": g.get("developers") or [],
        }
        for g in ranked
    }


def _low_of(appid: int, lows: dict[int, tuple] | None) -> dict:
    """Cuánto llegó a bajar según el mínimo conocido (proporción contra su precio de lista, que es lo comparable)."""
    known = (lows or {}).get(appid)
    if not known or not known[3]:
        return {"max_cut": None, "low_source": None}
    return {"max_cut": max(0, round(100 * (1 - known[0] / known[3]))), "low_source": known[2]}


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
    pool: dict[int, dict] | None = None,  # discovery_pool(): juegos de afuera de las listas, con sus datos
    lows: dict[int, tuple] | None = None,  # appid -> (mínimo, día, fuente, precio de lista), para decir cuánto bajó
    top: int = TOP_PER_MEMBER,
    top_discover: int = TOP_DISCOVER,
) -> dict:
    """{integrante: [{appid, title, fit, because: {games, tags}, wanted_by, verdict}]} y `fit` de cada juego."""
    titles = {**{r[1]: r[2] for r in rows if r[2]}, **titles}  # los juegos de la biblioteca que no están en la lista traen su nombre en la fila
    pool = pool or {}
    universe = set(wishlist_games) | {r[1] for r in rows if r[3]} | set(pool)
    idf = make_idf(universe, tags, lambda a: (details.get(a) or {}).get("developers") or (pool.get(a) or {}).get("developers") or [])

    def vec(appid: int) -> dict[str, float]:
        devs = (details.get(appid) or {}).get("developers") or (pool.get(appid) or {}).get("developers")
        return _vector(tags.get(appid), devs, idf)

    owned: dict[str, set[int]] = {}
    for steamid, appid, *_ in rows:
        owned.setdefault(steamid, set()).add(appid)

    wanted: dict[int, list[str]] = {}
    for steamid, appids in wishlists.items():
        for appid in appids:
            wanted.setdefault(appid, []).append(members.get(steamid, steamid))

    def because(profile: dict, contrib: list, v: dict) -> dict:
        by_game = sorted(((w * _cosine(cv, v), a) for w, a, cv in contrib), reverse=True)[:BECAUSE_GAMES]
        shared = sorted(((profile.get(k, 0.0) * x, k) for k, x in v.items() if k.startswith("t") and k in profile), reverse=True)[:BECAUSE_TAGS]
        return {
            "games": [titles.get(a) or f"app {a}" for s, a in by_game if s > 0],
            "tags": [tag_names.get(int(k[1:]), k) for _, k in shared],
        }

    candidates = {a: vec(a) for a in wishlist_games if a not in dlc and tags.get(a)}
    discover_candidates = {a: vec(a) for a in pool if a not in dlc and tags.get(a)}
    out: dict[str, list[dict]] = {}
    found: dict[str, list[dict]] = {}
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
        scored.sort(key=lambda s: -s[0])
        best = scored[0][0] if scored else 1.0
        rows_out = []
        for rank, (score, appid, v) in enumerate(scored):
            percent = round(100 * score / best)
            if rank < top:
                rows_out.append({
                    "appid": appid,
                    "title": titles.get(appid) or (details.get(appid) or {}).get("name") or f"app {appid}",
                    "fit": percent,
                    "because": because(profile, contrib, v),
                    "wanted_by": sorted(wanted.get(appid, [])),
                    "verdict": (wishlist_games.get(appid) or {}).get("verdict"),
                })
            if percent >= FIT_MIN:
                fit.setdefault(appid, []).append({"member": who, "fit": percent})
        if rows_out:
            out[who] = rows_out
        # juegos de afuera de las listas: lo mismo, con un descuento a lo muy popular
        picks = []
        for appid, v in discover_candidates.items():
            score = _cosine(profile, v)
            if score > 0:
                popularity = min(max(math.log10(max(pool[appid]["reviews"], 1) / MIN_REVIEWS) / 2, 0.0), 1.0)
                picks.append((score * (1 - POPULAR_PENALTY * popularity), appid, v))
        picks.sort(key=lambda s: -s[0])
        if picks:
            best = picks[0][0] or 1.0
            found[who] = [
                {**{k: pool[appid][k] for k in ("title", "price", "year", "reviews", "percent")}, "appid": appid,
                 "fit": round(100 * score / best), "because": because(profile, contrib, v), **_low_of(appid, lows)}
                for score, appid, v in picks[:top_discover]
            ]
    return {
        "members": out,
        "discover": found,
        "fit": {a: sorted(v, key=lambda x: -x["fit"])[:3] for a, v in fit.items()},
    }


# --- pila de pendientes ------------------------------------------------------

BACKLOG_UNTOUCHED = 60  # minutos: menos de 1 h = comprado y sin tocar
BACKLOG_RESUME_BELOW = 0.5  # un juego de historia con menos de la mitad de lo estimado, en pausa o sin terminar, se puede retomar
TOP_BACKLOG = 15


def _zscores(values: list[float]) -> list[float]:
    if not values:
        return []
    mean = sum(values) / len(values)
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / len(values)) or 1.0
    return [(v - mean) / sd for v in values]


def build_backlog(
    *,
    members: dict[str, str],
    rows: list[tuple],  # steamid, appid, nombre, min, min 2 sem, último (member_playtime)
    tags: dict[int, list[list[int]]],
    tag_names: dict[int, str],
    details: dict[int, dict],
    catalog: dict[int, dict],
    titles: dict[int, str],
    engagement: dict | None = None,
    top: int = TOP_BACKLOG,
) -> dict:
    """Lo que cada integrante ya tiene y todavía no jugó (o dejó a medias), ordenado por lo que más le va a gustar.

    Orden: perfil + popularidad (cada uno en desvíos sobre el promedio de esa biblioteca), la mezcla que mejor
    separó lo jugado de lo no jugado en `deal-radar validate`. Los puntos de afinidad son contra el mejor de la pila."""
    titles = {**{r[1]: r[2] for r in rows if r[2]}, **titles}
    appids = {r[1] for r in rows}
    idf = make_idf(appids, tags, lambda a: (details.get(a) or {}).get("developers") or [])

    def vec(appid: int) -> dict[str, float]:
        return _vector(tags.get(appid), (details.get(appid) or {}).get("developers"), idf)

    def reviews_of(appid: int) -> int:
        c = catalog.get(appid) or {}
        return (c.get("positive") or 0) + (c.get("negative") or 0)

    resumable: dict[str, dict[int, dict]] = {}
    for who, m in ((engagement or {}).get("members") or {}).items():
        resumable[who] = {
            g["appid"]: g for g in m.get("games", [])
            if g["status"] in ("en pausa", "sin terminar") and g["progress"] < BACKLOG_RESUME_BELOW
        }

    out: dict[str, dict] = {}
    for steamid, who in members.items():
        games = [(a, m) for sid, a, _n, m, *_ in rows if sid == steamid]
        scored_games = [(a, m) for a, m in games if tags.get(a)]
        if not scored_games:
            continue
        vectors = {a: vec(a) for a, _ in scored_games}
        weights = {a: _game_weight(m, estimate_hours(catalog.get(a)), game_kind(details.get(a))) for a, m in scored_games}
        profile: dict[str, float] = {}
        for a, _ in scored_games:
            for k, x in vectors[a].items():
                profile[k] = profile.get(k, 0.0) + weights[a] * x
        contrib = [(weights[a], a, vectors[a]) for a, _ in scored_games if weights[a] >= MIN_WEIGHT]
        if not contrib:
            continue

        untouched = [a for a, m in games if m < BACKLOG_UNTOUCHED]
        pile: list[dict] = []
        for a, m in scored_games:
            if m < BACKLOG_UNTOUCHED:
                state = {"kind": "new"}
            elif a in resumable.get(who, {}):
                g = resumable[who][a]
                state = {"kind": "resume", "hours": g["hours"], "progress": g["progress"], "estimate": g["estimate"]}
            else:
                continue
            rest = dict(profile)  # el perfil sin este juego
            for k, x in vectors[a].items():
                rest[k] = rest.get(k, 0.0) - weights[a] * x
            rest = {k: v for k, v in rest.items() if v > 1e-9}
            cosine = _cosine(rest, vectors[a])
            pile.append({"appid": a, "cosine": cosine, "reviews": reviews_of(a), "vec": vectors[a], "rest": rest, **state})
        if not pile:
            continue

        # popularidad y afinidad en desvíos sobre toda la biblioteca de la persona (no solo la pila)
        library_cos, library_pop = [], []
        for a, m in scored_games:
            rest = {k: profile.get(k, 0.0) - weights[a] * vectors[a].get(k, 0.0) for k in profile}
            library_cos.append(_cosine({k: v for k, v in rest.items() if v > 1e-9}, vectors[a]))
            library_pop.append(math.log1p(reviews_of(a)))
        mean_c, mean_p = sum(library_cos) / len(library_cos), sum(library_pop) / len(library_pop)
        sd_c = math.sqrt(sum((v - mean_c) ** 2 for v in library_cos) / len(library_cos)) or 1.0
        sd_p = math.sqrt(sum((v - mean_p) ** 2 for v in library_pop) / len(library_pop)) or 1.0
        for item in pile:
            item["blend"] = (item["cosine"] - mean_c) / sd_c + (math.log1p(item["reviews"]) - mean_p) / sd_p
        pile.sort(key=lambda i: -i["blend"])
        best = max(i["cosine"] for i in pile) or 1.0

        items = []
        for i in pile[:top]:
            c = catalog.get(i["appid"]) or {}
            shared = sorted(((i["rest"].get(k, 0.0) * x, k) for k, x in i["vec"].items() if k.startswith("t") and k in i["rest"]), reverse=True)[:BECAUSE_TAGS]
            by_game = sorted(((w * _cosine(cv, i["vec"]), a) for w, a, cv in contrib if a != i["appid"]), reverse=True)[:BECAUSE_GAMES]
            item = {
                "appid": i["appid"], "title": titles.get(i["appid"]) or f"app {i['appid']}", "kind": i["kind"],
                "fit": round(100 * i["cosine"] / best), "reviews": i["reviews"] or None, "price": c.get("price") or None,
                "because": {"games": [titles.get(a) or f"app {a}" for s, a in by_game if s > 0], "tags": [tag_names.get(int(k[1:]), k) for _, k in shared]},
            }
            if i["kind"] == "resume":
                item.update(hours=i["hours"], progress=i["progress"], estimate=i["estimate"])
            items.append(item)
        out[who] = {
            "untouched": len(untouched),
            "untouched_value": round(sum((catalog.get(a) or {}).get("price") or 0 for a in untouched), 2),
            "resume": sum(1 for i in pile if i["kind"] == "resume"),
            "items": items,
        }
    return out

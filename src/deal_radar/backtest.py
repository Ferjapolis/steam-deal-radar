"""¿Los perfiles aciertan? Prueba del modelo de `recommend.py` contra lo que cada integrante ya jugó.

Para cada juego de la biblioteca de una persona se arma su perfil con **todos los demás** (sin ese
juego) y se mide la afinidad con él. Si el modelo sirve, los juegos que la persona terminó jugando
(5 h o más) tienen más afinidad que los que compró y no tocó (menos de 1 h). Se resume con el AUC:
la probabilidad de que un juego jugado tenga más afinidad que uno sin jugar (0,5 = azar, 1 = perfecto).
Se compara contra dos criterios que no conocen a la persona: lo popular y lo bien reseñado.

La variante «por fecha» arma el perfil solo con lo que la persona había comprado antes del corte
(la mitad más antigua de las compras que se pueden emparejar con la biblioteca) y evalúa lo que
compró después: es la pregunta real de una recomendación, pero hay pocos juegos."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date

from .engagement import estimate_hours, game_kind
from .recommend import _cosine, _game_weight, _vector, make_idf, wilson

PLAYED_MIN = 300  # minutos: 5 h o más = lo jugó
UNPLAYED_MAX = 60  # menos de 1 h = lo compró y no lo tocó
MIN_PER_CLASS = 5
MIN_PER_CLASS_DATED = 3
MIN_DATED = 8


def auc(scores_pos: list[float], scores_neg: list[float]) -> float | None:
    """Probabilidad de que un positivo puntúe más que un negativo (los empates cuentan la mitad)."""
    if not scores_pos or not scores_neg:
        return None
    wins = sum((p > n) + 0.5 * (p == n) for p in scores_pos for n in scores_neg)
    return wins / (len(scores_pos) * len(scores_neg))


def _quartiles(items: list[tuple[float, bool]]) -> tuple[float, float] | None:
    """% que jugó entre el cuarto con más afinidad y el cuarto con menos."""
    if len(items) < 8:
        return None
    ordered = sorted(items, key=lambda x: -x[0])
    k = len(ordered) // 4
    top, bottom = ordered[:k], ordered[-k:]
    return sum(p for _, p in top) / k, sum(p for _, p in bottom) / k


def _z(values: list[float]) -> list[float]:
    mean = sum(values) / len(values)
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / len(values)) or 1.0
    return [(v - mean) / sd for v in values]


def _with_blend(samples: list[dict]) -> list[dict]:
    """Suma de perfil y popularidad (cada una en desvíos sobre el promedio de esa persona)."""
    if len(samples) < 2 or "blend" in samples[0]:
        return samples
    zs = zip(_z([s["profile"] for s in samples]), _z([s["popularity"] for s in samples]))
    return [{**s, "blend": a + b} for s, (a, b) in zip(samples, zs)]


def _evaluate(samples: list[dict], key: str) -> tuple[float | None, tuple | None]:
    pos = [s[key] for s in samples if s["played"]]
    neg = [s[key] for s in samples if not s["played"]]
    return auc(pos, neg), _quartiles([(s[key], s["played"]) for s in samples])


def run_backtest(
    *,
    members: dict[str, str],
    rows: list[tuple],  # steamid, appid, nombre, min, ... (member_playtime)
    tags: dict[int, list[list[int]]],
    details: dict[int, dict],
    catalog: dict[int, dict],
    acquired: dict[str, dict[int, date]] | None = None,  # steamid -> appid -> día de compra (solo lo emparejado)
) -> dict:
    appids = {r[1] for r in rows}
    idf = make_idf(appids, tags, lambda a: (details.get(a) or {}).get("developers") or [])

    def vec(appid: int) -> dict[str, float]:
        return _vector(tags.get(appid), (details.get(appid) or {}).get("developers"), idf)

    by_member: dict[str, list[tuple[int, int]]] = defaultdict(list)  # steamid -> (appid, minutos)
    for steamid, appid, _name, minutes, *_ in rows:
        if steamid in members and tags.get(appid):
            by_member[steamid].append((appid, minutes))

    def weight_of(appid: int, minutes: int) -> float:
        return _game_weight(minutes, estimate_hours(catalog.get(appid)), game_kind(details.get(appid)))

    def popularity(appid: int) -> float | None:
        c = catalog.get(appid) or {}
        n = (c.get("positive") or 0) + (c.get("negative") or 0)
        return math.log1p(n) if n else None

    def quality(appid: int) -> float | None:
        c = catalog.get(appid) or {}
        return wilson(c.get("positive") or 0, c.get("negative") or 0) if (c.get("positive") or 0) + (c.get("negative") or 0) else None

    def labelled(appid: int, minutes: int) -> bool | None:
        return True if minutes >= PLAYED_MIN else False if minutes < UNPLAYED_MAX else None

    def sample(appid: int, minutes: int, score: float) -> dict | None:
        played, pop, qual = labelled(appid, minutes), popularity(appid), quality(appid)
        if played is None or pop is None or qual is None:
            return None  # sin dato de reseñas no se puede comparar contra los dos criterios
        return {"appid": appid, "played": played, "profile": score, "popularity": pop, "quality": qual}

    out: dict[str, dict] = {}
    pooled_loo: list[dict] = []
    for steamid, games in by_member.items():
        who = members[steamid]
        profile: dict[str, float] = defaultdict(float)
        vectors = {appid: vec(appid) for appid, _ in games}
        weights = {appid: weight_of(appid, minutes) for appid, minutes in games}
        for appid, _ in games:
            for k, x in vectors[appid].items():
                profile[k] += weights[appid] * x
        loo: list[dict] = []
        for appid, minutes in games:
            rest = dict(profile)  # el perfil sin este juego
            for k, x in vectors[appid].items():
                rest[k] -= weights[appid] * x
            s = sample(appid, minutes, _cosine({k: v for k, v in rest.items() if v > 1e-9}, vectors[appid]))
            if s:
                loo.append(s)
        entry = _summary(loo)
        if entry:
            out[who] = entry
            pooled_loo.extend(_with_blend(loo))
        dated = _dated(steamid, games, (acquired or {}).get(steamid, {}), vec, weights, sample)
        if dated and who in out:
            out[who]["by_date"] = dated
    return {"members": out, "all": _summary(pooled_loo)}


def _summary(samples: list[dict]) -> dict | None:
    played, unplayed = sum(s["played"] for s in samples), sum(not s["played"] for s in samples)
    if played < MIN_PER_CLASS or unplayed < MIN_PER_CLASS:
        return None
    result = {"played": played, "unplayed": unplayed}
    samples = _with_blend(samples)
    for key in ("profile", "popularity", "quality", "blend"):
        a, q = _evaluate(samples, key)
        result[f"auc_{key}"] = round(a, 3) if a is not None else None
        if key == "profile" and q:
            result["top_quartile_played"], result["bottom_quartile_played"] = round(q[0], 2), round(q[1], 2)
    return result


def _dated(steamid, games, when: dict[int, date], vec, weights, sample) -> dict | None:
    """Perfil con lo comprado antes del corte y evaluación sobre lo comprado después."""
    known = sorted(((when[a], a, m) for a, m in games if a in when), key=lambda x: x[0])
    if len(known) < MIN_DATED * 2:
        return None
    cut = known[len(known) // 2][0]
    profile: dict[str, float] = defaultdict(float)
    for day, appid, _ in known:
        if day < cut:
            for k, x in vec(appid).items():
                profile[k] += weights[appid] * x
    later = []
    for day, appid, minutes in known:
        if day >= cut:
            s = sample(appid, minutes, _cosine(profile, vec(appid)))
            if s:
                later.append(s)
    played, unplayed = sum(s["played"] for s in later), sum(not s["played"] for s in later)
    if len(later) < MIN_DATED or played < MIN_PER_CLASS_DATED or unplayed < MIN_PER_CLASS_DATED:
        return None
    result = _summary_loose(later)
    result["cut"] = cut.isoformat()
    return result


def _summary_loose(samples: list[dict]) -> dict:
    played, unplayed = sum(s["played"] for s in samples), sum(not s["played"] for s in samples)
    result = {"played": played, "unplayed": unplayed}
    samples = _with_blend(samples)
    for key in ("profile", "popularity", "quality", "blend"):
        a, _ = _evaluate(samples, key)
        result[f"auc_{key}"] = round(a, 3) if a is not None else None
    return result

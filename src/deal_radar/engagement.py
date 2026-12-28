"""Avance en cada juego: horas jugadas contra lo que se estima que lleva terminarlo, y logros de Steam.

Sirve para leer el interés de cada integrante: alguien que termina lo que empieza no es lo mismo que alguien que
junta juegos sin tocarlos. Solo tiene sentido en juegos de historia o de avance (un jugador); en los competitivos
o masivos («sin final», como Counter-Strike) no hay nada que terminar y se cuentan aparte.

El tiempo estimado sale del **promedio de horas de la comunidad** del catálogo público de Hugging Face. En una
muestra de 208 juegos contra «historia principal» de HowLongToBeat, ese promedio quedó ~20 % por encima y la
mediana ~50 % por debajo (la mediana la achican los que abandonan enseguida), así que se usa el promedio. Es una
referencia, no una medida: el estado es una lectura gruesa, no un puntaje exacto.
"""

from __future__ import annotations

from datetime import date, datetime

SINGLE = ("un jugador", "single-player")
VERSUS = ("jcj", "pvp", "multijugador masivo", "massively multiplayer")  # categorías y géneros de la ficha de Steam

MIN_ESTIMATE_H = 2.0  # por debajo de esto el promedio de la comunidad no dice nada sobre «terminarlo»
FINISHED_AT = 0.9  # horas / estimado, o logros desbloqueados / total
MIN_ACHIEVEMENTS = 5  # un juego con menos logros no sirve para medir avance
RECENT_DAYS = 30  # jugado en el último mes (o en las últimas dos semanas) = «en curso»
PAUSED_DAYS = 90  # entre 30 y 90 días sin tocarlo = «en pausa»; más que eso, «sin terminar»
STATUSES = ("terminado", "en curso", "en pausa", "sin terminar")
# Steam informa el último día jugado solo de una parte de los juegos: si falta y no se jugó en las últimas dos semanas
# no se puede saber si es una pausa o un abandono, y queda como «sin terminar».


def game_kind(details: dict | None) -> str:
    """`story` (un jugador y sin modo competitivo ni masivo), `versus` (JcJ o masivo: no tiene final) u `other`."""
    names = [str(n).lower().replace("\xa0", " ") for n in [*(details or {}).get("categories", []), *(details or {}).get("genres", [])]]
    if any(v in n for n in names for v in VERSUS):
        return "versus"
    if any(s in n for n in names for s in SINGLE):
        return "story"
    return "other"


def estimate_hours(catalog: dict | None) -> float | None:
    """Horas que se estima que lleva terminar el juego, o None si no hay dato confiable."""
    minutes = (catalog or {}).get("avg_playtime_min")
    hours = minutes / 60 if minutes else None
    return round(hours, 1) if hours and hours >= MIN_ESTIMATE_H else None


def status_of(*, hours: float, estimate: float, unlocked: int | None, total: int | None, last_played: datetime | None, minutes_2w: int = 0, today: date) -> str:
    progress = hours / estimate
    by_achievements = bool(total and total >= MIN_ACHIEVEMENTS and unlocked is not None and unlocked / total >= FINISHED_AT)
    if progress >= FINISHED_AT or by_achievements:
        return "terminado"
    days = (today - last_played.date()).days if last_played else None
    if minutes_2w or (days is not None and days <= RECENT_DAYS):
        return "en curso"
    if days is not None and days <= PAUSED_DAYS:
        return "en pausa"
    return "sin terminar"


def build_engagement(
    *,
    members: dict[str, str],  # steamid -> nombre
    rows: list[tuple[str, int, str | None, int, int, datetime | None]],  # steamid, appid, nombre, min, min 2 sem, último
    details: dict[int, dict],
    catalog: dict[int, dict],
    achievements: dict[tuple[str, int], tuple[int, int]],  # (steamid, appid) -> (desbloqueados, total)
    titles: dict[int, str],
    today: date,
) -> dict:
    out: dict[str, dict] = {}
    for steamid, appid, name, minutes, minutes_2w, last in rows:
        who = members.get(steamid)
        if who is None:
            continue
        m = out.setdefault(who, {"summary": {"story": 0, "untouched": 0, "versus_games": 0, "versus_hours": 0.0, **{s: 0 for s in STATUSES}}, "games": []})
        kind = game_kind(details.get(appid))
        hours = round(minutes / 60, 1)
        if kind == "versus":
            if minutes:
                m["summary"]["versus_games"] += 1
                m["summary"]["versus_hours"] = round(m["summary"]["versus_hours"] + hours, 1)
            continue
        estimate = estimate_hours(catalog.get(appid))
        if kind != "story" or estimate is None:
            continue
        if not minutes:
            m["summary"]["untouched"] += 1
            continue
        unlocked, total = achievements.get((steamid, appid), (None, None))
        status = status_of(hours=hours, estimate=estimate, unlocked=unlocked, total=total, last_played=last, minutes_2w=minutes_2w, today=today)
        m["summary"]["story"] += 1
        m["summary"][status] += 1
        m["games"].append({
            "appid": appid, "title": titles.get(appid) or name or f"app {appid}", "hours": hours, "estimate": estimate,
            "progress": round(hours / estimate, 2), "achievements": [unlocked, total] if total else None,
            "status": status, "last_played": last.date().isoformat() if last else None,
        })
    for m in out.values():
        s = m["summary"]
        done = s["terminado"] + s["sin terminar"]  # lo que sigue en curso o en pausa todavía puede terminarse
        s["finish_rate"] = round(s["terminado"] / done, 2) if done else None
        pcts = [g["achievements"][0] / g["achievements"][1] for g in m["games"] if g["achievements"] and g["achievements"][1] >= MIN_ACHIEVEMENTS]
        s["achievements_avg"] = round(sum(pcts) / len(pcts), 2) if pcts else None
        m["games"].sort(key=lambda g: -g["hours"])
    return {"members": out, "has_achievements": any(g["achievements"] for m in out.values() for g in m["games"])}

"""Resumen de juego: horas por integrante, juegos más jugados, sin jugar, sagas y períodos.

Sale de `GetOwnedGames` (horas totales, últimas dos semanas y último día jugado) y,
para períodos, de las diferencias entre syncs (`library_log`). No es el Replay oficial
de Steam: los períodos solo existen desde el primer sync con la clave de API.
"""

from __future__ import annotations

from datetime import date, datetime

from .family import saga_key
from .history import _replay_library
from .models import AppInfo

TOP_GAMES = 400
TOP_PERIOD = 15
TOP_SAGAS = 15
MAX_UNPLAYED = 300


def _hours(minutes: int) -> float:
    return round(minutes / 60, 1)


def build_playtime(
    *,
    members: dict[str, str],  # steamid -> nombre
    rows: list[tuple[str, int, str | None, int, int, datetime | None]],  # steamid, appid, nombre, min, min 2 sem, último
    infos: dict[int, AppInfo],
    titles: dict[int, str],
    library_log: list[tuple[str, int, datetime, int, bool]],
    run_days: list[date],
) -> dict:
    names = sorted(members.values())
    who = lambda steamid: members.get(steamid, steamid)  # noqa: E731

    def title(appid: int, fallback: str | None) -> str:
        info = infos.get(appid)
        return (info.name if info and info.name else None) or titles.get(appid) or fallback or f"app {appid}"

    games: dict[int, dict] = {}
    per_member = {n: {"games": 0, "hours": 0, "unplayed": 0, "hours_2w": 0, "last_played": None} for n in names}
    for steamid, appid, name, minutes, minutes_2w, last in rows:
        n = who(steamid)
        stats = per_member.setdefault(n, {"games": 0, "hours": 0, "unplayed": 0, "hours_2w": 0, "last_played": None})
        stats["games"] += 1
        stats["hours"] += minutes
        stats["hours_2w"] += minutes_2w
        stats["unplayed"] += minutes == 0
        if last and (stats["last_played"] is None or last > stats["last_played"]):
            stats["last_played"] = last
        game = games.setdefault(
            appid, {"appid": appid, "title": title(appid, name), "hours": {}, "hours_2w": {}, "last_played": {}, "owners": []}
        )
        game["owners"].append(n)
        if minutes:
            game["hours"][n] = _hours(minutes)
        if minutes_2w:
            game["hours_2w"][n] = _hours(minutes_2w)
        if last:
            game["last_played"][n] = last.date().isoformat()

    for stats in per_member.values():
        stats["hours"] = _hours(stats["hours"])
        stats["hours_2w"] = _hours(stats["hours_2w"])
        stats["last_played"] = stats["last_played"].date().isoformat() if stats["last_played"] else None

    played = sorted((g for g in games.values() if g["hours"]), key=lambda g: -sum(g["hours"].values()))
    unplayed = sorted((g for g in games.values() if not g["hours"]), key=lambda g: g["title"].lower())

    # sagas: horas totales por franquicia (o nombre sin número ni subtítulo)
    sagas: dict[str, dict] = {}
    for appid, game in games.items():
        info = infos.get(appid)
        key = saga_key((info.franchise if info and info.franchise else None) or game["title"])
        if not key:
            continue
        saga = sagas.setdefault(key, {"name": (info.franchise if info and info.franchise else None) or game["title"].split(":")[0].strip(), "games": [], "hours": 0.0, "players": {}})
        if info and info.franchise:
            saga["name"] = info.franchise
        saga["games"].append(game["title"])
        for n, h in game["hours"].items():
            saga["hours"] += h
            saga["players"][n] = round(saga["players"].get(n, 0) + h, 1)
    top_sagas = [
        {**s, "hours": round(s["hours"], 1), "games": sorted(s["games"])}
        for s in sorted(sagas.values(), key=lambda s: -s["hours"])
        if s["hours"] > 0
    ][:TOP_SAGAS]

    # períodos: diferencia de horas entre un sync y el último
    period: dict[str, dict] = {}
    days = sorted(set(run_days))
    if len(days) > 1 and library_log:
        log_of = {n: [(a, ts, m, b) for s, a, ts, m, b in library_log if who(s) == n] for n in names}
        states = {n: _replay_library(log_of[n], days) for n in names}
        # antes del primer registro de un integrante no hay con qué comparar
        first = {n: min((ts.date() for _, ts, _, _ in log_of[n]), default=None) for n in names}
        for i, day in enumerate(days[:-1]):
            per_game: dict[int, dict[str, float]] = {}
            totals: dict[str, float] = {}
            for n in names:
                if first[n] is None or day < first[n]:
                    continue
                before, after = states[n][i], states[n][-1]
                for appid, minutes in after.items():
                    delta = minutes - before.get(appid, 0)
                    if delta > 0:
                        per_game.setdefault(appid, {})[n] = _hours(delta)
                        totals[n] = totals.get(n, 0) + delta
            top = sorted(per_game.items(), key=lambda kv: -sum(kv[1].values()))[:TOP_PERIOD]
            if not per_game:
                continue
            period[day.isoformat()] = {
                "per_member": {n: _hours(m) for n, m in totals.items()},
                "top": [
                    {"appid": a, "title": games[a]["title"] if a in games else title(a, None), "by": by}
                    for a, by in top
                ],
            }

    return {
        "has": bool(rows),
        "owned_total": len(games),
        "members": names,
        "per_member": per_member,
        "games": played[:TOP_GAMES],
        "library": sorted(
            (
                {"appid": g["appid"], "title": g["title"], "owners": sorted(g["owners"]), "hours": g["hours"]}
                for g in games.values()
            ),
            key=lambda g: g["title"].lower(),
        ),
        "unplayed": [{"appid": g["appid"], "title": g["title"], "owners": g["owners"]} for g in unplayed[:MAX_UNPLAYED]],
        "unplayed_total": len(unplayed),
        "sagas": top_sagas,
        "period": period,
        "run_dates": [d.isoformat() for d in days],
    }

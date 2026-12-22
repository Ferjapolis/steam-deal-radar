"""Historia: precios por juego, evolución de wishlist y biblioteca, y comparación entre dos fechas.

Todo sale de lo que `sync` fue guardando (fotos de precio, eventos de wishlist y
cambios de biblioteca), así que la historia empieza en el primer sync, salvo la
wishlist, que se reconstruye con la fecha en que Steam dice que se agregó cada juego.
Limitaciones: Steam no informa cuándo se compró un juego (se detecta en el primer
sync que lo ve) ni qué deseos se borraron antes del primer sync.
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import date, datetime, timedelta

from .models import PricePoint, SaleEvent

TOP_CHANGES = 30


def _month_ends(start: date, end: date) -> list[date]:
    days: list[date] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        nxt = date(year + (month == 12), month % 12 + 1, 1)
        days.append(min(nxt - timedelta(days=1), end))
        year, month = nxt.year, nxt.month
    return days


def _replay_wishlist(events: list[tuple[int, str, datetime]], days: list[date]) -> list[set[int]]:
    """Estado de una wishlist al final de cada día (events: appid, kind, ts)."""
    ordered = sorted(events, key=lambda e: e[2])
    state: set[int] = set()
    out, i = [], 0
    for day in days:
        while i < len(ordered) and ordered[i][2].date() <= day:
            appid, kind, _ = ordered[i]
            (state.add if kind == "added" else state.discard)(appid)
            i += 1
        out.append(set(state))
    return out


def _replay_library(log: list[tuple[int, datetime, int, bool]], days: list[date]) -> list[dict[int, int]]:
    """Minutos jugados por appid al final de cada día (log: appid, ts, minutos, baseline)."""
    ordered = sorted(log, key=lambda r: r[1])
    state: dict[int, int] = {}
    out, i = [], 0
    for day in days:
        while i < len(ordered) and ordered[i][1].date() <= day:
            state[ordered[i][0]] = ordered[i][2]
            i += 1
        out.append(dict(state))
    return out


def _price_at(series: list[PricePoint], day: date) -> PricePoint | None:
    idx = bisect_right([p.ts.date() for p in series], day)
    return series[idx - 1] if idx else None


def _compact_prices(series: list[PricePoint]) -> list[list]:
    """Un punto por cambio de (precio, descuento), más el último visto para que la línea llegue hasta hoy."""
    out: list[list] = []
    for p in sorted(series, key=lambda p: p.ts):
        row = [p.ts.date().isoformat(), p.price, p.cut]
        if out and out[-1][1:] == row[1:]:
            continue  # sin cambio
        out.append(row)
    last = max(series, key=lambda p: p.ts) if series else None
    if last and out[-1][0] != last.ts.date().isoformat():
        out.append([last.ts.date().isoformat(), last.price, last.cut])
    return out


def build_history(
    *,
    today: date,
    run_days: list[date],
    prices: dict[int, list[PricePoint]],
    titles: dict[int, str],
    members: dict[str, str],  # steamid -> nombre
    wishlist_events: list[tuple[str, int, str, datetime]],  # steamid, appid, kind, ts
    library_log: list[tuple[str, int, datetime, int, bool]],  # steamid, appid, ts, minutos, baseline
    seasonal: list[SaleEvent],
) -> dict:
    title = lambda appid: titles.get(appid) or f"app {appid}"  # noqa: E731
    names = sorted(members.values())
    by_name = {members[s]: s for s in members}
    days = sorted(set(run_days))

    # ---- wishlist de cada integrante
    events_of = {n: [(a, k, ts) for s, a, k, ts in wishlist_events if s == by_name[n]] for n in names}
    first_event = min((ts.date() for ev in events_of.values() for _, _, ts in ev), default=None)
    month_days = _month_ends(first_event, today) if first_event else []
    wl_month = {n: _replay_wishlist(events_of[n], month_days) for n in names}
    wishlist = {
        "dates": [d.isoformat() for d in month_days],
        "series": {n: [len(s) for s in wl_month[n]] for n in names},
        "total": [len(set().union(*(wl_month[n][i] for n in names))) for i in range(len(month_days))],
    }

    wl_runs = {n: _replay_wishlist(events_of[n], days) for n in names}
    wl_now = {n: _replay_wishlist(events_of[n], [today])[0] for n in names}

    waiting = []
    added_on: dict[int, date] = {}
    for n in names:
        for appid, kind, ts in sorted(events_of[n], key=lambda e: e[2]):
            if kind == "added" and appid in wl_now[n]:
                added_on[appid] = min(added_on.get(appid, ts.date()), ts.date())
    for appid, since in sorted(added_on.items(), key=lambda x: x[1])[:10]:
        waiting.append(
            {
                "appid": appid,
                "title": title(appid),
                "since": since.isoformat(),
                "days": (today - since).days,
                "wanted_by": [n for n in names if appid in wl_now[n]],
            }
        )

    # ---- biblioteca de cada integrante
    log_of = {n: [(a, ts, m, b) for s, a, ts, m, b in library_log if s == by_name[n]] for n in names}
    lib_runs = {n: _replay_library(log_of[n], days) for n in names}
    # antes del primer registro de un integrante no se sabe qué tenía: sin dato, no cero
    first_log = {n: min((ts.date() for _, ts, _, _ in log_of[n]), default=None) for n in names}
    known = lambda n, day: first_log[n] is not None and day >= first_log[n]  # noqa: E731
    library = {
        "has": bool(library_log),
        "dates": [d.isoformat() for d in days],
        "series": {
            n: {
                "games": [len(s) if known(n, d) else None for s, d in zip(lib_runs[n], days)],
                "hours": [round(sum(s.values()) / 60, 1) if known(n, d) else None for s, d in zip(lib_runs[n], days)],
            }
            for n in names
        },
    }

    # compras detectadas (primer registro de un juego que no es de la línea base)
    acquired: list[tuple[str, int, date, int]] = []  # miembro, appid, día, minutos al verlo
    for n in names:
        seen: set[int] = set()
        for appid, ts, minutes, baseline in sorted(log_of[n], key=lambda r: r[1]):
            if appid in seen:
                continue
            seen.add(appid)
            if not baseline:
                acquired.append((n, appid, ts.date(), minutes))

    conversions = []
    for n, appid, bought, _ in acquired:
        wished = [ts.date() for a, k, ts in events_of[n] if a == appid and k == "added"]
        if wished and min(wished) <= bought:
            conversions.append(
                {
                    "appid": appid,
                    "title": title(appid),
                    "member": n,
                    "wished_on": min(wished).isoformat(),
                    "acquired_on": bought.isoformat(),
                    "days": (bought - min(wished)).days,
                }
            )
    conversions.sort(key=lambda c: c["acquired_on"], reverse=True)

    # ---- comparación contra el último sync
    compare: dict[str, dict] = {}
    if len(days) > 1:
        last = len(days) - 1
        union = lambda sets: set().union(*sets)  # noqa: E731
        wl_last = union(wl_runs[n][last] for n in names)
        for i, day in enumerate(days[:-1]):
            changes = []
            for appid, series in prices.items():
                a, b = _price_at(series, day), _price_at(series, days[last])
                if a and b and (a.price, a.cut) != (b.price, b.cut):
                    changes.append(
                        {
                            "appid": appid, "title": title(appid),
                            "from": a.price, "to": b.price, "cut_from": a.cut, "cut_to": b.cut,
                            "pct": round((b.price - a.price) / a.price * 100) if a.price else 0,
                        }
                    )
            drops = sorted((c for c in changes if c["to"] < c["from"]), key=lambda c: c["pct"])
            rises = sorted((c for c in changes if c["to"] > c["from"]), key=lambda c: -c["pct"])
            wl_then = union(wl_runs[n][i] for n in names)
            hours = {
                n: round((sum(lib_runs[n][last].values()) - sum(lib_runs[n][i].values())) / 60, 1)
                for n in names
                if known(n, day)
            }
            compare[day.isoformat()] = {
                "price_drops": drops[:TOP_CHANGES],
                "price_rises": rises[:TOP_CHANGES],
                "wishlist_added": sorted(title(a) for a in wl_last - wl_then),
                "wishlist_removed": sorted(title(a) for a in wl_then - wl_last),
                "acquired": [
                    {"member": n, "title": title(a)} for n, a, d, _ in acquired if day < d <= days[last]
                ],
                "hours": {n: h for n, h in hours.items() if h},
            }

    return {
        "today": today.isoformat(),
        "run_dates": [d.isoformat() for d in days],
        "events": [
            {"name": e.name, "start": e.start.isoformat(), "end": e.end.isoformat(), "estimated": e.is_estimated}
            for e in seasonal
        ],
        "prices": {str(a): _compact_prices(s) for a, s in prices.items() if s},
        "wishlist": wishlist,
        "library": library,
        "conversions": conversions,
        "waiting": waiting,
        "compare": compare,
    }

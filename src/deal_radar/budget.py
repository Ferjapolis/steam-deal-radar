"""¿Se gasta un monto parecido cada trimestre? Gasto real por trimestre, en dólares, de cada integrante y del grupo.

Sale del historial de compras (compras, regalos y gastos dentro de juegos, menos reembolsos). Lo cobrado en
pesos se pasa a dólares con la cotización de ese día. Los trimestres sin compras cuentan como cero
(entre la primera compra y hoy): un monto «fijo» se mide contra lo que pasó de verdad, no solo contra
los meses en que se compró. El trimestre en curso queda aparte porque todavía no terminó."""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date
from typing import Callable

KINDS = ("purchase", "gift", "refund", "ingame")
STABLE_CV = 0.35  # coeficiente de variación (desvío ÷ media) hasta el que se considera un monto casi fijo
VARIABLE_CV = 0.75  # hasta acá, variable pero con un orden de magnitud; más, irregular


def quarter_of(day: date) -> int:
    return day.year * 4 + (day.month - 1) // 3


def label(q: int) -> str:
    return f"{q // 4}-T{q % 4 + 1}"


def spend_by_quarter(transactions: list, rate_on: Callable[[date], float | None]) -> tuple[dict[int, float], int]:
    """Dólares netos por trimestre y cuántas compras en pesos quedaron sin cotización (no se cuentan)."""
    out: dict[int, float] = defaultdict(float)
    skipped = 0
    for t in transactions:
        if t.kind not in KINDS or t.total is None or t.day is None:
            continue
        amount = abs(t.total) * (-1 if t.kind == "refund" else 1)
        if t.currency == "ARS":
            rate = rate_on(t.day)
            if not rate:
                skipped += 1
                continue
            amount /= rate
        elif t.currency != "USD":
            continue
        out[quarter_of(t.day)] += amount
    return dict(out), skipped


def verdict(cv: float | None) -> str:
    if cv is None:
        return "sin datos"
    return "casi fijo" if cv <= STABLE_CV else "variable" if cv <= VARIABLE_CV else "irregular"


def describe(spent: dict[int, float], today: date) -> dict | None:
    """Serie completa, estadísticas y tendencia de un integrante (o del grupo)."""
    if not spent:
        return None
    current = quarter_of(today)
    first = min(spent)
    done = list(range(first, current))  # los trimestres que ya terminaron (si el último es el actual, queda afuera)
    values = [spent.get(q, 0.0) for q in done]
    series = [{"quarter": label(q), "usd": round(spent.get(q, 0.0), 2)} for q in done]
    partial = {"quarter": label(current), "usd": round(spent.get(current, 0.0), 2)}
    if len(values) < 4:
        return {"series": series, "current": partial, "enough": False}

    def stats(window: list[float]) -> dict:
        mean = statistics.fmean(window)
        sd = statistics.pstdev(window)
        return {
            "mean": round(mean, 2), "median": round(statistics.median(window), 2),
            "stdev": round(sd, 2), "cv": round(sd / mean, 2) if mean else None, "quarters": len(window),
        }

    recent = values[-8:]
    previous = values[-8:-4] if len(values) >= 8 else values[:-4]
    last4 = values[-4:]
    by_quarter: dict[int, list[float]] = defaultdict(list)  # Q1..Q4 del año, para ver si hay estacionalidad
    for q, v in zip(done, values):
        by_quarter[q % 4 + 1].append(v)
    return {
        "enough": True,
        "series": series,
        "current": partial,
        "all": stats(values),
        "recent": stats(recent),  # los últimos 8 trimestres: lo que más se parece a hoy
        "verdict": verdict(stats(recent)["cv"]),
        "last4_mean": round(statistics.fmean(last4), 2),
        "previous4_mean": round(statistics.fmean(previous), 2) if previous else None,
        "zero_quarters": sum(1 for v in values if v <= 0.5),
        "by_calendar_quarter": {f"T{k}": round(statistics.fmean(v), 2) for k, v in sorted(by_quarter.items())},
    }


def spend_in_sales(transactions: list, events: list, rate_on: Callable[[date], float | None]) -> dict:
    """Cuánto de lo gastado cayó dentro de una estacional de Steam (de su primer al último día)."""
    windows = [(e.start, e.end) for e in events if e.kind == "seasonal"]
    inside = outside = 0.0
    per_event: dict[tuple[date, date], float] = defaultdict(float)
    for t in transactions:
        if t.kind not in ("purchase", "gift", "ingame") or t.total is None or t.day is None:
            continue
        amount = abs(t.total)
        if t.currency == "ARS":
            rate = rate_on(t.day)
            if not rate:
                continue
            amount /= rate
        elif t.currency != "USD":
            continue
        hit = next((w for w in windows if w[0] <= t.day <= w[1]), None)
        if hit:
            inside += amount
            per_event[hit] += amount
        else:
            outside += amount
    total = inside + outside
    return {
        "inside": round(inside, 2), "outside": round(outside, 2),
        "share_inside": round(inside / total, 3) if total else None,
        "events_with_purchases": len(per_event),
    }


def build_budget(
    transactions_by_member: dict[str, list], rate_on: Callable[[date], float | None], today: date, events: list | None = None
) -> dict:
    members: dict[str, dict] = {}
    group: dict[int, float] = defaultdict(float)
    sales: dict[str, dict] = {}
    for who, transactions in transactions_by_member.items():
        spent, skipped = spend_by_quarter(transactions, rate_on)
        info = describe(spent, today)
        if info is None:
            continue
        info["skipped"] = skipped
        members[who] = info
        for q, v in spent.items():
            group[q] += v
        if events:
            sales[who] = spend_in_sales(transactions, events, rate_on)
    return {
        "members": members,
        "group": describe(dict(group), today),
        "in_sales": sales,
        "all_sales": spend_in_sales([t for ts in transactions_by_member.values() for t in ts], events, rate_on) if events else None,
    }


# --- presupuesto con rango y propuestas ----------------------------------------------------

RECENT_QUARTERS = 8
MIN_DAYS_LEFT = 21  # con menos días que esto, se planifica el trimestre que viene
FIT_MIN = 60  # afinidad (de recommend.py) desde la que se considera que a alguien le interesa un juego
W_INTEREST, W_DEAL, W_DEMAND = 0.5, 0.3, 0.2


def budget_range(series: list[dict]) -> dict | None:
    """Lo que se suele gastar por trimestre: mediana (típico) y cuartiles (rango) de los últimos 8 trimestres."""
    values = [s["usd"] for s in series][-RECENT_QUARTERS:]
    if len(values) < 4:
        return None
    q1, median, q3 = statistics.quantiles(values, n=4, method="inclusive")
    return {"low": round(q1, 2), "typical": round(median, 2), "high": round(q3, 2), "quarters": len(values)}


def plan_quarter(today: date) -> tuple[int, int]:
    """(trimestre a planificar, días que le quedan al actual): el que viene si al actual le quedan pocos días."""
    current = quarter_of(today)
    following = current + 1
    days_left = (date(following // 4, following % 4 * 3 + 1, 1) - today).days
    return (current if days_left >= MIN_DAYS_LEFT else current + 1), days_left


def build_plan(
    budget: dict, reports: list, family_games: dict, fits: dict, today: date, *, top: int = 25
) -> dict | None:
    """Qué comprar y quién, dentro de lo que se suele gastar.

    - **Presupuesto** de cada integrante con historial: típico (mediana), rango (cuartiles) y lo que falta del trimestre
      que se planifica (si al actual le quedan menos de 21 días, el que viene, sin nada gastado).
    - **Interesados** en un juego: quienes lo tienen en su lista y a quienes les calza (afinidad de `fits`, 60 % o más).
    - **Prioridad** = 0,5 interés (la mayor afinidad entre los interesados) + 0,3 oferta (descuento y cercanía al mínimo)
      + 0,2 demanda (cuántos lo quieren). Sin afinidad calculada, estar en una lista vale 0,5.
    - **Quién compra**: de los interesados con historial, el que más margen típico le queda (después de lo ya asignado).
    - **Entra**: dentro del margen típico, dentro del rango alto, o supera lo que suele gastar."""
    quarter, days_left = plan_quarter(today)
    current = quarter_of(today)
    budgets: dict[str, dict] = {}
    for who, info in budget["members"].items():
        rng = budget_range(info["series"]) if info.get("enough") else None
        if not rng:
            continue
        spent = 0.0 if quarter != current else info["current"]["usd"]
        budgets[who] = {**rng, "spent": round(spent, 2), "left_typical": round(max(rng["typical"] - spent, 0), 2), "left_high": round(max(rng["high"] - spent, 0), 2)}
    if not budgets:
        return None
    group_info = budget.get("group")
    group_range = budget_range(group_info["series"]) if group_info and group_info.get("enough") else None
    candidates = []
    for r in reports:
        if r.verdict != "COMPRAR" or not r.current_price:
            continue
        fam = family_games.get(r.appid)
        if fam and fam.coverage == "covered":
            continue  # alguien del grupo ya lo tiene y se presta
        wanted = list(fam.wanted_by) if fam else []
        liked = {f["member"]: f["fit"] for f in fits.get(r.appid, [])}
        interested = sorted(set(wanted) | {m for m, f in liked.items() if f >= FIT_MIN})
        if not interested:
            continue
        interest = max([liked.get(m, 50) for m in interested]) / 100
        low_ratio = min(r.low_price / r.current_price, 1.0) if r.low_price else 0.5
        deal = 0.5 * min(r.current_cut / 75, 1.0) + 0.5 * low_ratio
        demand = min(len(wanted) / 3, 1.0)
        priority = W_INTEREST * interest + W_DEAL * deal + W_DEMAND * demand
        candidates.append((priority, r, interested, wanted, liked, fam))
    candidates.sort(key=lambda c: -c[0])

    left = {who: b["left_typical"] for who, b in budgets.items()}
    left_high = {who: b["left_high"] for who, b in budgets.items()}
    items = []
    for priority, r, interested, wanted, liked, fam in candidates[:top]:
        eligible = [m for m in interested if m in budgets]
        buyer = max(eligible, key=lambda m: (left[m], liked.get(m, 0))) if eligible else None
        price = r.current_price
        if buyer is None:
            status = "sin historial"
        elif price <= left[buyer]:
            status = "entra"
        elif price <= left_high[buyer]:
            status = "rango alto"
        else:
            status = "supera"
        if buyer and status in ("entra", "rango alto"):
            left[buyer] = max(left[buyer] - price, 0)
            left_high[buyer] = max(left_high[buyer] - price, 0)
        items.append({
            "appid": r.appid, "title": r.title, "price": round(price, 2), "regular": r.regular, "cut": r.current_cut,
            "at_low": bool(r.low_price and r.current_price <= r.low_price * 1.02), "priority": round(priority, 2),
            "buyer": buyer, "interested": interested, "wanted_by": wanted,
            "fit": max((liked[m] for m in interested if m in liked), default=None),
            "coverage": fam.coverage if fam else None, "status": status,
            "left_after": round(left[buyer], 2) if buyer else None,
        })
    return {
        "quarter": label(quarter), "days_left": days_left if quarter == current else None, "current_quarter": label(current),
        "budgets": budgets, "group": group_range, "items": items,
        "without_history": sorted({m for it in items for m in it["interested"]} - set(budgets)),
    }

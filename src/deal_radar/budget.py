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

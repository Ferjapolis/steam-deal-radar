"""Cuánto invertiste en Steam: compras (las que cuentan para las métricas históricas), valor de la
biblioteca y aporte a la familia, en dólares y en pesos.

- Compras: las del historial de Steam (`purchases.parse_history`): compras, regalos que enviaste, compras
  en juegos y reembolsos. Los fondeos y canjes de crédito de la cartera no cuentan: la plata se cuenta
  cuando se gasta, no cuando se carga.
- Pesos y dólares: lo cobrado en USD se pasa a pesos al dólar de cada día, y lo cobrado en ARS (Steam
  cobraba en pesos antes) se pasa a dólares con la misma cotización del día. Es una estimación: con
  tarjeta, el banco convierte con su propia cotización al acreditar el consumo.
- Biblioteca: precio de lista de hoy en la tienda de Steam de tu país (en US$), pasado a pesos al
  dólar de hoy. No es lo que pagaste ni lo que valdría revendida: es el costo de volver a comprarla.
- Aporte a la familia: lo que enviaste de regalo y el valor de lo que otros pueden jugar gracias a tu
  Préstamo familiar (juegos con esa función que ningún otro integrante tiene).
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from .family import _fold
from .fx import rate_on

PAGE = Path(__file__).with_name("web") / "invested.html"
COUNTED = ("purchase", "gift", "refund", "ingame")  # lo mismo que cuenta `purchases.summarize`


def _usd_ars(t, series: dict[date, float]) -> tuple[float, float] | None:
    """(USD, ARS) de una transacción, sin signo; None si no hay cotización para su fecha o la moneda es otra."""
    if t.total is None or t.day is None or t.currency not in ("USD", "ARS"):
        return None
    rate = rate_on(series, t.day)
    if rate is None:
        return None
    amount = abs(t.total)
    return (amount, amount * rate) if t.currency == "USD" else (amount / rate, amount)


def shares_loans(categories: list[str] | None) -> bool:
    return any(_fold(c) == "prestamo familiar" for c in categories or [])


def build_investment(
    *,
    transactions: list,
    series: dict[date, float],
    rate_now: float | None,
    libraries: dict[str, dict[int, tuple[str | None, int]]],
    members: dict[str, str],
    prices: dict[int, float],
    details: dict[int, dict],
    me: str,
    fx_label: str,
    today: date,
) -> dict:
    rows, skipped = [], 0
    totals = {"usd_spent": 0.0, "usd_refunded": 0.0, "ars_spent": 0.0, "ars_refunded": 0.0, "usd_gifts": 0.0, "ars_gifts": 0.0}
    monthly: dict[str, list[float]] = {}
    for t in sorted((t for t in transactions if t.kind in COUNTED), key=lambda t: (t.day or date.min)):
        pair = _usd_ars(t, series)
        if pair is None:
            skipped += 1
            continue
        usd, ars = pair
        sign = -1 if t.kind == "refund" else 1
        key = "refunded" if t.kind == "refund" else "spent"
        totals[f"usd_{key}"] += usd
        totals[f"ars_{key}"] += ars
        if t.kind == "gift":
            totals["usd_gifts"] += usd
            totals["ars_gifts"] += ars
        month = monthly.setdefault(f"{t.day:%Y-%m}", [0.0, 0.0])
        month[0] += sign * usd
        month[1] += sign * ars
        rows.append({
            "date": t.day.isoformat(), "kind": t.kind, "items": list(t.items) or ["(sin nombre)"],
            "usd": round(sign * usd, 2), "ars": round(sign * ars), "currency": t.currency,
        })  # sin medio de pago ni tarjeta: no hace falta para nada de esto

    owners: dict[int, list[str]] = {}
    for steamid, lib in libraries.items():
        for appid in lib:
            owners.setdefault(appid, []).append(steamid)

    def value(appids) -> float:
        return sum(prices.get(a, 0.0) for a in appids)

    by_member = []
    for steamid, lib in libraries.items():
        priced = [a for a in lib if a in prices]
        lent = [a for a in lib if shares_loans(details.get(a, {}).get("categories")) and owners[a] == [steamid]]
        by_member.append({
            "name": members.get(steamid, steamid),
            "games": len(lib),
            "priced": len(priced),
            "value_usd": round(value(lib), 2),
            "lent_games": len(lent),
            "lent_usd": round(value(lent), 2),
            "known_sharing": sum(a in details for a in lib),
            "duplicated_usd": round(value(a for a in lib if len(owners[a]) > 1), 2),
        })
    me_id = next((s for s, n in members.items() if n.lower() == me.lower()), None)
    mine = next((m for m in by_member if m["name"].lower() == me.lower()), None)
    family_games = list(owners)
    ars = lambda usd: round(usd * rate_now) if rate_now else None  # noqa: E731

    for m in by_member:
        m["value_ars"], m["lent_ars"] = ars(m["value_usd"]), ars(m["lent_usd"])
    usd_net = totals["usd_spent"] - totals["usd_refunded"]
    ars_net = totals["ars_spent"] - totals["ars_refunded"]
    return {
        "generated_on": f"{today:%d/%m/%Y}",
        "me": mine["name"] if mine else me,
        "fx": {"label": fx_label, "rate_now": rate_now},
        "totals": {k: round(v, 2) for k, v in totals.items()} | {"usd_net": round(usd_net, 2), "ars_net": round(ars_net)},
        "monthly": [{"month": m, "usd": round(v[0], 2), "ars": round(v[1])} for m, v in sorted(monthly.items())],
        "rows": rows[::-1],  # lo más nuevo primero
        "skipped": skipped,
        "library": {
            "me": mine,
            "family_usd": round(value(family_games), 2),
            "family_ars": ars(value(family_games)),
            "family_games": len(family_games),
            "members": sorted(by_member, key=lambda m: -m["value_usd"]),
            "has_me": me_id is not None,
            "ratio": round(mine["value_usd"] / usd_net, 2) if mine and usd_net > 0 else None,
        },
    }


def render_page(data: dict) -> str:
    """HTML autocontenido (los datos viajan dentro): se abre con doble clic, sin servidor."""
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return PAGE.read_text(encoding="utf-8").replace("__DATA__", blob)

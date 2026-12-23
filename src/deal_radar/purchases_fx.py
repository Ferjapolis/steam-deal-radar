"""Compras de Steam en pesos, al dólar del día de cada compra (por defecto el MEP).

Un dólar de 2022 no es un dólar de hoy: convertir cada compra con la cotización de su fecha da lo que
costó de verdad en pesos de ese momento. Es una estimación: si pagaste con tarjeta, el banco convierte
con su propia cotización al acreditar el consumo, que puede diferir de la del día de la compra.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .fx import rate_on

KINDS = ("purchase", "gift", "refund", "ingame")  # lo mismo que cuenta `summarize`


@dataclass
class PesoSummary:
    usd_spent: float = 0.0
    usd_refunded: float = 0.0
    ars_spent: float = 0.0
    ars_refunded: float = 0.0
    by_month: dict[str, float] = field(default_factory=dict)  # neto en pesos
    converted: int = 0
    skipped: int = 0  # sin cotización para esa fecha
    first: date | None = None
    last: date | None = None

    @property
    def net(self) -> float:
        return self.ars_spent - self.ars_refunded

    @property
    def average_rate(self) -> float | None:
        usd = self.usd_spent - self.usd_refunded
        return self.net / usd if usd > 0 else None


def to_pesos(transactions: list, series: dict[date, float]) -> PesoSummary:
    """Pasa a pesos las transacciones en USD con el dólar de su fecha. `transactions` son las de
    `purchases.parse_history` (day, kind, total, currency)."""
    out = PesoSummary()
    for t in transactions:
        if t.kind not in KINDS or t.currency != "USD" or t.total is None or t.day is None:
            continue
        rate = rate_on(series, t.day)
        if rate is None:
            out.skipped += 1
            continue
        usd = abs(t.total)
        ars = usd * rate
        sign = -1 if t.kind == "refund" else 1
        if t.kind == "refund":
            out.usd_refunded += usd
            out.ars_refunded += ars
        else:
            out.usd_spent += usd
            out.ars_spent += ars
        month = f"{t.day:%Y-%m}"
        out.by_month[month] = out.by_month.get(month, 0.0) + sign * ars
        out.converted += 1
        out.first = min(out.first, t.day) if out.first else t.day
        out.last = max(out.last, t.day) if out.last else t.day
    return out


def monthly(transactions: list, series: dict[date, float] | None) -> list[dict]:
    """Una fila por mes con lo gastado (neto de reembolsos): dólares cobrados, dólar promedio de las compras
    de ese mes y pesos del momento (lo cobrado en USD al dólar de cada día + lo cobrado en pesos)."""
    rows: dict[str, dict] = {}
    for t in transactions:
        if t.kind not in KINDS or t.total is None or t.day is None or t.currency not in ("USD", "ARS"):
            continue
        row = rows.setdefault(f"{t.day:%Y-%m}", {"usd": 0.0, "ars": 0.0, "usd_pesos": 0.0, "usd_converted": 0.0, "unconverted": 0})
        amount = abs(t.total) * (-1 if t.kind == "refund" else 1)
        if t.currency == "ARS":
            row["ars"] += amount
            continue
        row["usd"] += amount
        rate = rate_on(series, t.day) if series else None
        if rate is None:
            row["unconverted"] += 1
        else:
            row["usd_pesos"] += amount * rate
            row["usd_converted"] += amount
    out = []
    for month, r in sorted(rows.items()):
        complete = r["unconverted"] == 0
        out.append({
            "month": month, "usd": r["usd"],
            "rate": r["usd_pesos"] / r["usd_converted"] if r["usd_converted"] > 0 else None,
            "pesos": r["usd_pesos"] + r["ars"] if complete or r["ars"] else None,
            "pesos_partial": not complete and bool(r["usd_converted"] or r["ars"]),
        })
    return out


TIERS = (("Sin descuento", 0, 0), ("1–24 %", 1, 24), ("25–49 %", 25, 49), ("50–74 %", 50, 74), ("75 % o más", 75, 100))


def savings(transactions: list, series: dict[date, float] | None) -> dict:
    """Ahorro contra el precio de lista (compras y regalos con descuento; los reembolsos no se descuentan),
    por moneda y por tramo de descuento. Las filas sin descuento informado cuentan como «Sin descuento»."""
    per: dict[str, dict] = {}
    counts = [0] * len(TIERS)
    saved_pesos = 0.0
    has_pesos = False
    for t in transactions:
        if t.kind not in ("purchase", "gift", "ingame") or t.total is None or t.currency is None or t.day is None:
            continue
        pct = t.discount_pct or 0
        tier = next(i for i, (_, lo, hi) in enumerate(TIERS) if lo <= pct <= hi)
        counts[tier] += 1
        c = per.setdefault(t.currency, {"currency": t.currency, "count": 0, "discounted": 0, "paid": 0.0, "paid_discounted": 0.0,
                                        "list_discounted": 0.0, "saved": 0.0,
                                        "tiers": [{"label": n, "count": 0, "paid": 0.0, "saved": 0.0} for n, _, _ in TIERS]})
        paid = abs(t.total)
        saved = max(0.0, t.list_price - paid) if t.list_price else 0.0
        c["count"] += 1
        c["paid"] += paid
        row = c["tiers"][tier]
        row["count"] += 1
        row["paid"] += paid
        row["saved"] += saved
        if saved:
            c["discounted"] += 1
            c["paid_discounted"] += paid
            c["list_discounted"] += t.list_price
            c["saved"] += saved
            rate = 1.0 if t.currency == "ARS" else (rate_on(series, t.day) if series and t.currency == "USD" else None)
            if rate is not None:
                saved_pesos += saved * rate
                has_pesos = True
    for c in per.values():
        c["pct"] = c["saved"] / c["list_discounted"] if c["list_discounted"] else 0.0
    return {
        "currencies": sorted(per.values(), key=lambda c: -c["count"]),
        "tiers": [{"label": n, "count": counts[i]} for i, (n, _, _) in enumerate(TIERS)],
        "pesos": saved_pesos if has_pesos else None,
    }


def games_table(
    per_member: dict[str, list],
    libraries: dict[str, dict[int, tuple[str | None, int]]],
    titles: dict[int, str],
    reviews: dict[int, dict],
) -> list[dict]:
    """Una fila por juego que alguien compró, con todo lo que se puede vincular al título: reseñas, quién lo
    pagó (y cuánto, a qué precio de lista y con qué descuento) y las horas que jugó cada integrante.
    `per_member` = integrante → transacciones; `libraries` = integrante → {appid: (nombre, minutos)}."""
    from .purchases import normalize_title

    index: dict[str, int] = {}
    for lib in libraries.values():
        for appid, (name, _) in lib.items():
            if name:
                index.setdefault(normalize_title(name), appid)
    for appid, name in titles.items():
        index.setdefault(normalize_title(name), appid)

    rows: dict[str, dict] = {}
    for member, transactions in per_member.items():
        for t in transactions:
            if t.kind not in ("purchase", "gift", "ingame", "refund") or t.total is None or t.currency is None or not t.items:
                continue
            sign = -1 if t.kind == "refund" else 1
            for name in t.items:
                key = normalize_title(name)
                row = rows.setdefault(key, {"title": name, "appid": index.get(key), "members": {}})
                m = row["members"].setdefault(member, {"paid": 0.0, "currency": t.currency, "list": 0.0, "discount": None,
                                                       "day": None, "gift": False, "refunded": False, "hours": None})
                if m["currency"] != t.currency:
                    continue  # otra moneda para el mismo juego: se queda con la primera
                m["paid"] += sign * abs(t.total) / len(t.items)
                if t.kind == "refund":
                    m["refunded"] = True
                    continue
                m["gift"] = m["gift"] or t.kind == "gift"
                if t.list_price:
                    m["list"] += t.list_price / len(t.items)
                    m["discount"] = max(m["discount"] or 0, t.discount_pct or 0)
                if t.day and (m["day"] is None or t.day < m["day"]):
                    m["day"] = t.day
    out = []
    for row in rows.values():
        appid = row["appid"]
        for member, lib in libraries.items():
            if appid is not None and appid in lib:
                row["members"].setdefault(member, {"paid": None, "currency": None, "list": 0.0, "discount": None, "day": None,
                                                   "gift": False, "refunded": False, "hours": None})["hours"] = lib[appid][1] / 60
        for m in row["members"].values():
            if m["paid"] is not None and m["paid"] <= 0.005 and m["refunded"]:
                m["paid"] = None  # compra reembolsada entera: no se pagó
            m["day"] = m["day"].isoformat() if m["day"] else None
            m["saved"] = max(0.0, m["list"] - m["paid"]) if m["list"] and m["paid"] else 0.0
        review = reviews.get(appid) or {}
        out.append({"title": row["title"], "appid": appid,
                    "reviews": {"label": review.get("label"), "percent": review.get("percent")} if review.get("label") else None,
                    "owners": sum(1 for lib in libraries.values() if appid in lib), "members": row["members"]})
    out.sort(key=lambda r: max((m["day"] or "" for m in r["members"].values()), default=""), reverse=True)
    return out


def web_payload(transactions: list, summary, series: dict[date, float] | None, label: str | None, library: dict[str, int]) -> dict:
    """Resumen de compras para la web: solo agregados (nada de medios de pago ni de la cuenta).
    `summary` = purchases.summarize(transactions); `series` = cotización diaria (None = sin pesos)."""
    from .purchases import hours_per_money

    currencies = []
    for cs in summary.by_currency.values():
        currencies.append({
            "currency": cs.currency, "spent": cs.spent, "refunded": cs.refunded, "net": cs.spent - cs.refunded,
            "gifts": cs.gifts, "topups": cs.topups,
            "by_month": sorted(cs.by_month.items()),
            "top_games": sorted(cs.by_game.items(), key=lambda kv: -kv[1])[:15],
            "cost_per_hour": [{"title": n, "paid": paid, "hours": h, "per_hour": ph} for n, paid, h, ph in hours_per_money(cs, library)],
        })
    pesos = None
    if series and any(t.currency == "USD" for t in transactions):
        p = to_pesos(transactions, series)
        if p.converted:
            pesos = {
                "label": label, "spent": p.ars_spent, "refunded": p.ars_refunded, "net": p.net,
                "usd_net": p.usd_spent - p.usd_refunded, "average_rate": p.average_rate,
                "by_month": sorted(p.by_month.items()), "skipped": p.skipped,
            }
    return {
        "count": summary.count,
        "first": summary.first.isoformat() if summary.first else None,
        "last": summary.last.isoformat() if summary.last else None,
        "currencies": currencies,
        "pesos": pesos,
        "months": monthly(transactions, series),
        "savings": savings(transactions, series),
        "refunds": [{"day": t.day.isoformat() if t.day else None, "title": ", ".join(t.items) or "(sin nombre)", "amount": abs(t.total or 0), "currency": t.currency} for t in summary.refunds],
    }

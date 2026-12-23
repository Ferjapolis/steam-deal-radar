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
        "refunds": [{"day": t.day.isoformat() if t.day else None, "title": ", ".join(t.items) or "(sin nombre)", "amount": abs(t.total or 0), "currency": t.currency} for t in summary.refunds],
    }

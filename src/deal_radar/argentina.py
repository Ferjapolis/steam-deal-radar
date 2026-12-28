"""Lo que cambia al comprar en Steam desde Argentina: impuestos sobre el precio en dólares y si el precio regional es razonable.

Estas dos ideas las popularizó la extensión Steamcito (https://steamcito.com.ar/, gratuita y de código abierto).
Acá no se usa su código ni se consulta su sitio al correr: se aplican las mismas reglas con datos propios.

- **Impuestos**: pagando con tarjeta, Steam cobra el precio en dólares y la tarjeta lo pasa a pesos al dólar oficial más
  el IVA de servicios digitales (21 %, RG AFIP 4240/2018). Según la provincia y la tarjeta se suman percepciones
  (ingresos brutos 2 a 5,5 %; sellos 1,2 % en crédito): se cargan a mano en Ajustes.
- **Precio regional**: Valve sugiere a los editores un precio para Argentina a partir del de EE. UU. (tabla de abajo, la de
  2025 que publica Steamcito; Valve la revisa cada octubre). Un editor puede ignorarla y los grandes suelen cobrar mucho más.
"""

from __future__ import annotations

IVA_PCT = 21.0
MAX_EXTRA_PCT = 20.0

# Precio en EE. UU. -> precio sugerido por Valve para Argentina (US$), tabla de 2025.
VALVE_AR = [
    (0.99, 0.89), (1.99, 1.49), (2.99, 1.99), (3.99, 2.49), (4.99, 2.99), (5.99, 3.59), (6.99, 3.99), (7.99, 4.49),
    (8.99, 4.99), (9.99, 5.79), (10.99, 6.29), (11.99, 6.59), (12.99, 7.29), (13.99, 7.79), (14.99, 7.99), (15.99, 8.49),
    (16.99, 8.99), (17.99, 9.29), (18.99, 9.89), (19.99, 10.49), (24.99, 12.49), (29.99, 14.99), (34.99, 17.99),
    (39.99, 18.99), (44.99, 20.99), (49.99, 22.99), (54.99, 25.99), (59.99, 26.99), (64.99, 29.99), (69.99, 32.99),
    (74.99, 34.99), (79.99, 36.99), (84.99, 38.99), (89.99, 41.99), (99.99, 45.99), (119.99, 55.99), (129.99, 59.99),
    (149.99, 69.99), (199.99, 92.99),
]
VERY_GOOD_BELOW = 0.75  # precio cargado 25 % o más por debajo de lo sugerido
HIGH_FROM = 1.25  # 25 % o más por encima


def tax_factor(extra_pct: float = 0.0) -> float:
    return 1 + (IVA_PCT + max(0.0, min(extra_pct, MAX_EXTRA_PCT))) / 100


def tax_payload(fx: dict | None, extra_pct: float = 0.0) -> dict | None:
    """Pesos por dólar pagando con tarjeta: dólar oficial (venta) × (1 + IVA + percepciones). None sin cotización oficial."""
    official = ((fx or {}).get("rates") or {}).get("oficial")
    if not official or not official.get("sell"):
        return None
    factor = tax_factor(extra_pct)
    return {
        "iva": IVA_PCT, "extra": round(max(0.0, min(extra_pct, MAX_EXTRA_PCT)), 2), "factor": round(factor, 4),
        "official": official["sell"], "rate": round(official["sell"] * factor, 2), "updated": official.get("at"),
    }


def with_pesos(plan: dict | None, tax: dict | None) -> dict | None:
    """Suma al plan de compras el costo en pesos con impuestos de cada propuesta y del gasto típico de cada integrante."""
    if not plan or not tax:
        return plan
    for item in plan["items"]:
        item["ars"] = round(item["price"] * tax["rate"])
    for budget in plan["budgets"].values():
        budget["typical_ars"] = round(budget["typical"] * tax["rate"])
    return {**plan, "tax": tax}


def suggested_ar(us_price: float) -> float | None:
    """Precio que Valve sugiere para Argentina. Entre dos escalones se interpola; fuera de la tabla, por proporción."""
    if us_price is None or us_price <= 0:
        return None
    first, last = VALVE_AR[0], VALVE_AR[-1]
    if us_price <= first[0]:
        return first[1] * us_price / first[0]
    if us_price >= last[0]:
        return last[1] * us_price / last[0]
    for (lo_us, lo_ar), (hi_us, hi_ar) in zip(VALVE_AR, VALVE_AR[1:]):
        if lo_us <= us_price <= hi_us:
            return lo_ar + (hi_ar - lo_ar) * (us_price - lo_us) / (hi_us - lo_us)
    return None


def regional(us_price: float | None, ar_price: float | None) -> dict | None:
    """Precio de lista en Argentina contra lo que Valve sugiere para ese precio de EE. UU. (ambos de lista, sin oferta)."""
    suggested = suggested_ar(us_price) if us_price else None
    if not suggested or not ar_price or ar_price <= 0:
        return None
    ratio = ar_price / suggested
    label = "muy bueno" if ratio <= VERY_GOOD_BELOW else "alto" if ratio >= HIGH_FROM else "normal"
    return {"us": round(us_price, 2), "ar": round(ar_price, 2), "suggested": round(suggested, 2), "ratio": round(ratio, 2), "label": label}

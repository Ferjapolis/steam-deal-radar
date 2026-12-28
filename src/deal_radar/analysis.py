"""Cruce historial x calendario y proyección de la próxima buena oferta.

Modelo (simple a propósito, fácil de auditar):

1. Para cada oferta estacional pasada en la que el juego ya existía, se toma el
   descuento máximo que tuvo durante la ventana del evento.
2. "Acierto" = ese descuento alcanzó el umbral objetivo (`min_cut`).
3. Probabilidad de acierto en la próxima estacional = proporción de aciertos en
   las últimas `lookback` estacionales, ponderada para que pesen más las recientes.
4. Descuento esperado = mediana de los últimos 3 descuentos estacionales > 0
   (los descuentos tienden a profundizarse con la antigüedad del juego, así que
   se prioriza lo reciente).
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from statistics import median

from .models import PricePoint, SaleEvent

SEASONAL = "seasonal"
NEAR_LOW_TOLERANCE = 1.02  # precio actual dentro del 2% del mínimo histórico
SNAPSHOT_MAX_AGE_DAYS = 2  # una foto más vieja ya no vale como "precio actual"
STEAM_SALE_START = timedelta(hours=18)  # UTC; las ofertas cambian ~10 h del Pacífico
STEAM_SALE_END = timedelta(hours=17)


class Verdict:
    BUY = "COMPRAR"
    WAIT = "ESPERAR"
    UNLIKELY = "DIFÍCIL"
    NO_DATA = "SIN DATOS"
    FEW_DATA = "POCOS DATOS"


VERDICT_ORDER = {
    Verdict.BUY: 0,
    Verdict.WAIT: 1,
    Verdict.UNLIKELY: 2,
    Verdict.FEW_DATA: 3,
    Verdict.NO_DATA: 4,
}


@dataclass
class Forecast:
    event: SaleEvent
    probability: float
    expected_cut: int | None
    expected_price: float | None
    probability_any_known: float  # P(al menos un acierto en las estacionales conocidas)
    known_events: int


@dataclass
class GameReport:
    appid: int
    title: str
    priority: int | None
    currency: str = "USD"
    regular: float | None = None
    current_price: float | None = None
    current_cut: int = 0
    low_price: float | None = None
    low_date: date | None = None
    low_source: str | None = None  # None = historial de Steam; "CheapShark" (cualquier tienda) o "GG.deals" (tiendas oficiales)
    seasonal_cuts: list[tuple[SaleEvent, int]] = field(default_factory=list)
    hit_rate: float | None = None
    typical_cut: int | None = None
    best_cut: int = 0
    days_discounted_365: int | None = 0
    forecast: Forecast | None = None
    verdict: str = Verdict.NO_DATA
    reason: str = ""


# --- utilidades sobre la serie de precios ---------------------------------


def _start_of(d: date) -> datetime:
    return datetime.combine(d, time.min)


def _end_of(d: date) -> datetime:
    return datetime.combine(d, time.max)


def state_at(points: list[PricePoint], moment: datetime) -> PricePoint | None:
    """Precio vigente en `moment` (último cambio con ts <= moment)."""
    idx = bisect_right([p.ts for p in points], moment)
    return points[idx - 1] if idx else None


def max_cut_during(points: list[PricePoint], event: SaleEvent) -> int | None:
    """Descuento máximo durante el evento; None si el juego todavía no existía."""
    start, end = _start_of(event.start), _end_of(event.end)
    if not points or points[0].ts > end:
        return None
    cuts = []
    at_start = state_at(points, start)
    if at_start:
        cuts.append(at_start.cut)
    cuts.extend(p.cut for p in points if start < p.ts <= end)
    return max(cuts) if cuts else None


def max_cut_observed(points: list[PricePoint], event: SaleEvent) -> int | None:
    """Como `max_cut_during`, pero para fotos sueltas: solo cuenta las tomadas
    durante el evento, porque una foto no dice nada sobre los días siguientes."""
    start = _start_of(event.start) + STEAM_SALE_START
    end = _start_of(event.end) + STEAM_SALE_END
    return max((p.cut for p in points if start <= p.ts <= end), default=None)


def days_discounted(points: list[PricePoint], since: datetime, until: datetime) -> int:
    """Días (aprox.) con algún descuento > 0 en el rango."""
    if not points or until <= since:
        return 0
    total = timedelta(0)
    for i, p in enumerate(points):
        seg_start = max(p.ts, since)
        seg_end = min(points[i + 1].ts if i + 1 < len(points) else until, until)
        if p.cut > 0 and seg_end > seg_start:
            total += seg_end - seg_start
    return round(total.total_seconds() / 86400)


def _weighted_rate(hits: list[bool]) -> float:
    """Proporción ponderada linealmente: el evento más reciente pesa n, el más viejo 1."""
    weights = range(1, len(hits) + 1)
    return sum(w for w, h in zip(weights, hits) if h) / sum(weights)


# --- análisis por juego ---------------------------------------------------


def analyze_game(
    *,
    appid: int,
    title: str,
    priority: int | None,
    points: list[PricePoint],
    events: list[SaleEvent],
    today: date,
    min_cut: int = 50,
    lookback: int = 6,
    snapshots: bool = False,
    known_low: tuple[float, date | None] | None = None,
    known_low_source: str = "CheapShark",
    known_regular: float | None = None,
) -> GameReport:
    """Con `snapshots=True`, `points` son fotos del precio y no un historial de cambios.
    `known_low` = (precio, fecha) del mínimo histórico de una fuente externa en EE. UU. y
    `known_regular` = precio de lista de EE. UU. Los precios regionales de Steam son distintos,
    así que no se comparan precios: el mínimo se traslada a la tienda local con la misma
    proporción (mínimo / lista). Solo se usa con fotos, que por sí solas no permiten saber el mínimo."""
    report = GameReport(appid=appid, title=title, priority=priority)
    if not points:
        report.reason = (
            "Sin precio guardado: gratis, sin lanzar, no disponible en tu país o falta correr sync."
            if snapshots
            else "IsThereAnyDeal no tiene historial de Steam para este juego."
        )
        return report

    now = _end_of(today)
    current = points[-1] if snapshots else state_at(points, now) or points[-1]
    report.currency = current.currency
    report.regular = current.regular
    report.current_price = current.price
    report.current_cut = current.cut

    report.best_cut = max(p.cut for p in points)
    if snapshots:
        # Con fotos sueltas no se puede saber el mínimo ni cuántos días estuvo rebajado.
        report.days_discounted_365 = None
        if known_low and known_regular and current.regular:
            report.low_price = round(current.regular * known_low[0] / known_regular, 2)
            report.low_date = known_low[1]
            report.low_source = known_low_source
    else:
        low = min(points, key=lambda p: (p.price, p.ts))
        report.low_price, report.low_date = low.price, low.ts.date()
        report.days_discounted_365 = days_discounted(points, now - timedelta(days=365), now)

    seasonal = [e for e in events if e.kind == SEASONAL]
    past = [e for e in seasonal if e.end < today]
    for event in past:
        cut = (max_cut_observed if snapshots else max_cut_during)(points, event)
        if cut is not None:
            report.seasonal_cuts.append((event, cut))

    recent = report.seasonal_cuts[-lookback:]
    positive = [c for _, c in report.seasonal_cuts if c > 0]
    if positive:
        report.typical_cut = round(median(positive[-3:]))
    if recent:
        report.hit_rate = _weighted_rate([c >= min_cut for _, c in recent])

    future = [e for e in seasonal if e.start > today]
    if future and report.hit_rate is not None:
        nxt = future[0]
        p = report.hit_rate
        expected_price = (
            round(current.regular * (1 - report.typical_cut / 100), 2)
            if report.typical_cut is not None and current.regular
            else None
        )
        report.forecast = Forecast(
            event=nxt,
            probability=p,
            expected_cut=report.typical_cut,
            expected_price=expected_price,
            probability_any_known=1 - (1 - p) ** len(future),
            known_events=len(future),
        )

    age = (today - points[-1].ts.date()).days
    if snapshots and age > SNAPSHOT_MAX_AGE_DAYS:
        report.verdict = Verdict.FEW_DATA
        report.reason = f"Último precio visto el {points[-1].ts:%d/%m/%Y}: corré sync."
        return report

    _decide(report, min_cut=min_cut, observations=len(recent))
    return report


def _decide(r: GameReport, *, min_cut: int, observations: int) -> None:
    money = _money(r.currency)
    at_low = (
        r.current_cut > 0
        and r.low_price is not None
        and r.current_price is not None
        and r.current_price <= r.low_price * NEAR_LOW_TOLERANCE
    )

    if r.current_cut >= min_cut or at_low:
        bits = [f"−{r.current_cut}% ahora ({money(r.current_price)})"]
        if r.low_price is not None:
            where = ""
            if r.low_source:
                where = {"GG.deals": " en tiendas oficiales"}.get(r.low_source) or (
                    " en Steam EE. UU. (2019-2020)" if r.low_source.startswith("Mendeley") else " en Steam EE. UU. (desde 07/2026)" if r.low_source.startswith("SteamCozy") else " en cualquier tienda")
            bits.append(
                f"en su mínimo histórico{where}" if at_low else f"mínimo histórico{where} {money(r.low_price)}"
            )
        r.verdict, r.reason = Verdict.BUY, ", ".join(bits)
        return

    if observations < 2:
        r.verdict = Verdict.FEW_DATA
        r.reason = f"Solo {observations} oferta(s) estacional(es) con datos; mejor pico: −{r.best_cut}%."
        return

    f = r.forecast
    if f is None:
        r.verdict = Verdict.FEW_DATA
        r.reason = "No hay ofertas estacionales futuras en el calendario."
        return

    when = f"{f.event.name} ({f.event.start:%d/%m/%Y}{', fecha estimada' if f.event.is_estimated else ''})"
    if f.probability >= 0.5:
        r.verdict = Verdict.WAIT
        r.reason = (
            f"{when}: {f.probability:.0%} de llegar a −{min_cut}%; "
            f"esperado −{f.expected_cut}% ≈ {money(f.expected_price)}"
        )
    elif r.typical_cut and r.typical_cut > 0:
        r.verdict = Verdict.UNLIKELY
        r.reason = (
            f"Suele bajar a −{r.typical_cut}% en estacionales (pico −{r.best_cut}%); "
            f"{f.probability_any_known:.0%} de llegar a −{min_cut}% en las próximas {f.known_events}."
        )
    else:
        r.verdict = Verdict.UNLIKELY
        r.reason = "No tuvo descuento en las últimas ofertas estacionales."


DECK_UNSUPPORTED = 1  # `resolved_category` de Valve: 1 no compatible, 2 jugable, 3 verificado, 0 sin calificar


def apply_deck(r: GameReport, category: int | None) -> bool:
    """Si el grupo juega en Steam Deck, un juego que Valve califica como no compatible deja de figurar como COMPRAR
    (pasa a ESPERAR, con el motivo original a la vista): un buen precio no compensa un juego que no corre en la
    consola. Solo toca los COMPRAR; el resto del veredicto sigue siendo cuestión de precio. Devuelve si cambió algo."""
    if category != DECK_UNSUPPORTED or r.verdict != Verdict.BUY:
        return False
    r.verdict = Verdict.WAIT
    r.reason = f"No compatible con Steam Deck (Valve), aunque el precio acompaña: {r.reason}"
    return True


def _money(currency: str):
    symbol = "US$" if currency == "USD" else f"{currency} "

    def fmt(value: float | None) -> str:
        return "—" if value is None else f"{symbol}{value:,.2f}"

    return fmt


def sort_reports(reports: list[GameReport]) -> list[GameReport]:
    def key(r: GameReport):
        when = r.forecast.event.start if (r.verdict == Verdict.WAIT and r.forecast) else date.max
        return (VERDICT_ORDER.get(r.verdict, 9), when, -(r.hit_rate or 0), r.title.lower())

    return sorted(reports, key=key)

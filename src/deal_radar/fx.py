"""Cotización del dólar en Argentina (DolarApi.com, sin clave) para traducir los precios a pesos.

Steam cobra en dólares; lo que se paga en pesos depende del medio de pago, así que se guardan
varias cotizaciones y la web usa la que se elija: por defecto el dólar MEP (el de las billeteras).
Se usa el precio de *venta*, que es el que paga quien compra dólares. DolarApi: https://dolarapi.com/
"""

from __future__ import annotations

import json
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .http import request_json

URL = "https://dolarapi.com/v1/dolares"
LABELS = {
    "bolsa": "Dólar MEP",
    "tarjeta": "Dólar tarjeta",
    "oficial": "Dólar oficial",
    "contadoconliqui": "Dólar CCL",
    "blue": "Dólar blue",
    "mayorista": "Dólar mayorista",
    "cripto": "Dólar cripto",
}
KINDS = tuple(LABELS)
DEFAULT_KIND = "bolsa"
NONE = "none"  # no convertir
MAX_AGE = timedelta(hours=6)


def parse_rates(payload: object) -> dict[str, dict]:
    """casa -> {buy, sell, at}. Descarta lo que no sea una cotización en dólares con precio válido."""
    rates: dict[str, dict] = {}
    if not isinstance(payload, list):
        return rates
    for item in payload:
        if not isinstance(item, dict) or item.get("casa") not in LABELS or item.get("moneda", "USD") != "USD":
            continue
        try:
            sell = float(item["venta"])
            buy = float(item.get("compra") or sell)
        except (KeyError, TypeError, ValueError):
            continue
        if sell > 0:
            rates[item["casa"]] = {"buy": buy, "sell": sell, "at": str(item.get("fechaActualizacion") or "")}
    return rates


def _load(cache: Path) -> tuple[dict, datetime] | None:
    try:
        raw = json.loads(cache.read_text(encoding="utf-8"))
        rates = {
            k: {"buy": float(v["buy"]), "sell": float(v["sell"]), "at": str(v.get("at", ""))}
            for k, v in raw["rates"].items()
            if k in LABELS and float(v["sell"]) > 0
        }
        return rates, datetime.fromisoformat(raw["fetched_at"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def get_rates(cache: Path, now: datetime, client_factory: Callable) -> tuple[dict[str, dict], datetime | None]:
    """Cotizaciones del caché si tienen menos de 6 horas; si no, las baja de nuevo. Si no hay red usa
    lo último guardado (aunque esté viejo) y, sin nada, devuelve vacío: los precios quedan en dólares."""
    cached = _load(cache)
    if cached and now - cached[1] < MAX_AGE:
        return cached
    try:
        with client_factory() as http:
            rates = parse_rates(request_json(http, "GET", URL, max_retries=1))
    except Exception:  # sin red, o la API cambió: no es motivo para que falle el resumen
        rates = {}
    if rates:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"fetched_at": now.isoformat(timespec="seconds"), "rates": rates}, indent=2), encoding="utf-8")
        except OSError:
            pass
        return rates, now
    return cached if cached else ({}, None)


def fx_payload(rates: dict[str, dict], kind: str | None, fetched_at: datetime | None) -> dict | None:
    """Lo que viaja en data.json: todas las cotizaciones y cuál se usa (`rate` None si no se convierte)."""
    if not rates:
        return None
    chosen = None if kind == NONE else (kind if kind in rates else (DEFAULT_KIND if DEFAULT_KIND in rates else next(iter(rates))))
    return {
        "kind": chosen,
        "label": LABELS[chosen] if chosen else None,
        "rate": rates[chosen]["sell"] if chosen else None,
        "updated": rates[chosen]["at"] if chosen else None,
        "fetched_at": fetched_at.isoformat(timespec="seconds") if fetched_at else None,
        "rates": {k: {"label": LABELS[k], "sell": v["sell"], "at": v["at"]} for k, v in rates.items()},
    }


# --- cotización de un día pasado (ArgentinaDatos, la misma gente de DolarApi) ---------------------

HISTORY_URL = "https://api.argentinadatos.com/v1/cotizaciones/dolares/{casa}"
HISTORY_MAX_AGE = timedelta(hours=24)
MAX_GAP_DAYS = 7  # fin de semana largo y feriados: se usa el último día con cotización


def parse_series(payload: object) -> dict[date, float]:
    """fecha -> precio de venta. Ignora filas sin fecha o con precio inválido."""
    series: dict[date, float] = {}
    if not isinstance(payload, list):
        return series
    for item in payload:
        try:
            sell = float(item["venta"])
            day = date.fromisoformat(str(item["fecha"])[:10])
        except (KeyError, TypeError, ValueError):
            continue
        if sell > 0:
            series[day] = sell
    return series


def load_history(kind: str, cache_dir: Path, now: datetime, client_factory: Callable) -> dict[date, float]:
    """Serie diaria de una cotización, con copia local de un día. Vacía si no hay red ni copia."""
    if kind not in LABELS:
        return {}
    path = cache_dir / f"fx_history_{kind}.json"
    cached: dict[date, float] = {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        cached = {date.fromisoformat(k): float(v) for k, v in raw["series"].items()}
        if now - datetime.fromisoformat(raw["fetched_at"]) < HISTORY_MAX_AGE:
            return cached
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    try:
        with client_factory() as http:
            series = parse_series(request_json(http, "GET", HISTORY_URL.format(casa=kind), max_retries=1))
    except Exception:  # sin red: se sigue con la copia vieja
        return cached
    if not series:
        return cached
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"fetched_at": now.isoformat(timespec="seconds"), "series": {d.isoformat(): v for d, v in series.items()}}), encoding="utf-8")
    except OSError:
        pass
    return series


def rate_on(series: dict[date, float], day: date) -> float | None:
    """Cotización de `day`; si ese día no hubo (fin de semana, feriado) la del último día anterior,
    hasta 7 días atrás. None si la serie no llega a esa fecha."""
    days = sorted(series)
    i = bisect_right(days, day)
    if i == 0 or (day - days[i - 1]).days > MAX_GAP_DAYS:
        return None
    return series[days[i - 1]]


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)

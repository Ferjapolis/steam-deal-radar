"""Historial de compras de Steam, leído de la página guardada (Detalles de la cuenta >
Ver historial de compras). Steam no tiene API para esto, así que todo corre local sobre un
HTML que guardás vos: el programa nunca pide ni toca tu sesión.

El parser es tolerante (español e inglés) pero depende de la estructura de la página
(`tr.wallet_table_row` con celdas `wht_date`, `wht_items`, `wht_type`, `wht_total`...).
Si Steam la cambia, `parse_history` devuelve una lista vacía en vez de inventar datos.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

MONTHS = {
    "ene": 1, "jan": 1, "feb": 2, "mar": 3, "abr": 4, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "ago": 8, "aug": 8, "sep": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12, "dec": 12,
}

# Encabezado del tipo de transacción (lo que va antes del medio de pago, que Steam escribe en la
# misma celda: «Compra Visa **10», «Compra Cartera», «Reembolso $0.49 USD ...»). El orden importa:
# los más largos primero.
HEADS = [
    (("compra como regalo", "gift purchase", "purchase as gift", "purchase as a gift"), "gift"),
    (("compra en un juego", "compra en el juego", "in-game purchase", "in game purchase"), "ingame"),
    (("reembolso", "refund"), "refund"),
    (("conversion", "currency conversion"), "wallet"),
    (("mercado", "market"), "market"),
    (("fondos", "wallet funds", "wallet credit", "credito de la cartera"), "wallet"),
    (("compra", "purchase", "adquisicion"), "purchase"),
]
# Canje de crédito para la cartera (llega como «Compra Clave de producto» de «$20.00 USD de crédito
# de la Cartera comprados»): es un fondeo, no un gasto en juegos.
TOPUP = re.compile(r"cr[eé]dito de la cartera|wallet (credit|funds)", re.IGNORECASE)


@dataclass(frozen=True)
class Transaction:
    day: date | None
    raw_date: str
    items: tuple[str, ...]
    kind: str  # purchase | refund | gift | market | wallet | ingame | other
    raw_type: str
    total: float | None  # None = sin monto (p. ej. "Gratis" o texto no reconocido)
    currency: str | None
    payment: str | None = None  # medio de pago, sin dígitos de tarjeta (ver `payment_kind`)
    wallet_change: float | None = None
    list_price: float | None = None  # precio de lista en US$ cuando la fila trae descuento
    discount_pct: int | None = None


# --- lectura del HTML ----------------------------------------------------------


class _Rows(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, list[tuple[str, bool]]]] = []
        self._row: dict[str, list[tuple[str, bool]]] | None = None
        self._cell: str | None = None
        self._payment_depth: list[int] = []
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = ((dict(attrs).get("class")) or "").split()
        if tag == "tr" and "wallet_table_row" in classes:
            self._row = {}
        elif self._row is not None and tag == "td":
            cell = next((c for c in classes if c.startswith("wht_")), None)
            self._cell = cell
            if cell is not None:
                self._row.setdefault(cell, [("", False)])
                self._row[cell].append(("", False))  # separador de línea
        elif self._cell is not None and self._row is not None:
            if tag in ("br", "div", "p"):
                self._row[self._cell].append(("", False))
            if tag == "div" and any("payment" in c for c in classes):
                self._payment_depth.append(self._depth)
            if tag == "div":
                self._depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row, self._cell, self._payment_depth, self._depth = None, None, [], 0
        elif tag == "td":
            self._cell = None
            self._payment_depth, self._depth = [], 0
        elif tag == "div" and self._cell is not None:
            self._depth -= 1
            if self._payment_depth and self._payment_depth[-1] == self._depth:
                self._payment_depth.pop()
                self._row[self._cell].append(("", False))

    def handle_data(self, data: str) -> None:
        if self._row is None or self._cell is None or not data.strip():
            return
        lines = self._row[self._cell]
        text, _ = lines[-1]
        lines[-1] = ((text + " " + data.strip()).strip(), bool(self._payment_depth))


AMOUNT_TOKEN = re.compile(r"(?:[A-Za-z]{2,3})?\$\s*\d[\d.,]*(?:\s*[A-Z]{3})?")


def parse_discount(text: str, currency: str | None) -> tuple[float | None, int | None]:
    """Celda de precio base con descuento («-69% $65.77 USD $20.06 USD»): (precio de lista, % de descuento).
    El precio de lista solo se toma si está en la misma moneda que lo cobrado."""
    pct = re.search(r"-\s*(\d{1,3})\s*%", text)
    if not pct:
        return None, None
    amounts = AMOUNT_TOKEN.findall(text[pct.end():])
    list_currency, list_price = parse_amount(amounts[0]) if amounts else (None, None)
    if list_price is None or (currency and list_currency and list_currency != currency):
        return None, int(pct.group(1))
    return list_price, int(pct.group(1))


def parse_history(html: str) -> list[Transaction]:
    parser = _Rows()
    parser.feed(html)
    result = []
    for row in parser.rows:
        cells = {k: [(t, p) for t, p in v if t] for k, v in row.items()}
        raw_date = " ".join(t for t, _ in cells.get("wht_date", []))
        raw_type = " ".join(t for t, _ in cells.get("wht_type", []))
        items = tuple(t for t, p in cells.get("wht_items", []) if not p)
        payment = next((t for t, p in cells.get("wht_items", []) if p), None)
        currency, total = parse_amount(" ".join(t for t, _ in cells.get("wht_total", [])))
        _, change = parse_amount(" ".join(t for t, _ in cells.get("wht_change", [])))
        head, from_type = split_type(raw_type)
        list_price, discount = parse_discount(" ".join(t for t, _ in cells.get("wht_base_price", [])), currency)
        result.append(
            Transaction(parse_date(raw_date), raw_date, items, classify(raw_type, items), head,
                        total, currency, next((x for x in (payment, from_type) if payment_kind(x)), payment or from_type), change,
                        list_price, discount)
        )
    return result


KINDS = ("purchase", "gift", "ingame", "refund", "wallet", "market", "other")


def load_json(text: str) -> tuple[list[Transaction], str | None]:
    """Historial transcripto a mano (por ejemplo desde una planilla): un JSON
    `{"member": "Feli", "transactions": [{"date": "2026-12-16", "kind": "purchase", "items": [...],
    "total": 3.96, "currency": "USD", ...}]}`. `total` va siempre en positivo: lo que lo vuelve resta es
    `kind: "refund"`. Cada fila es una transacción real: no se descartan repetidas, aunque tengan el mismo
    monto el mismo día. Devuelve (transacciones, integrante o None)."""
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"El JSON no es válido: {exc}") from exc
    rows = doc.get("transactions") if isinstance(doc, dict) else doc
    if not isinstance(rows, list):
        raise ValueError("Falta la lista «transactions».")
    result = []
    for i, r in enumerate(rows, 1):
        where = f"transacción {i}"
        try:
            day = date.fromisoformat(r["date"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"{where}: «date» tiene que ser AAAA-MM-DD.") from None
        if r.get("kind") not in KINDS:
            raise ValueError(f"{where}: «kind» tiene que ser uno de {', '.join(KINDS)}.")
        total = r.get("total")
        if total is not None and not isinstance(total, (int, float)):
            raise ValueError(f"{where}: «total» tiene que ser un número (positivo) o null.")
        items = r.get("items") or []
        if not isinstance(items, list) or not all(isinstance(x, str) for x in items):
            raise ValueError(f"{where}: «items» tiene que ser una lista de textos.")
        result.append(
            Transaction(day, r["date"], tuple(items), r["kind"], r.get("type") or r["kind"],
                        None if total is None else float(total), r.get("currency"), r.get("payment"),
                        r.get("wallet_change"), r.get("list_price"), r.get("discount_pct"))
        )
    member = doc.get("member") if isinstance(doc, dict) else None
    return result, member if isinstance(member, str) else None


def read_history(path: Path) -> tuple[list[Transaction], str | None]:
    """El historial de un archivo: la página HTML guardada de Steam, una planilla `.xlsx` o un `.json` transcripto."""
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from .purchases_import import from_xlsx

        return from_xlsx(path), None
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".json":
        return load_json(text)
    return parse_history(text), None


def classify(raw_type: str, items: tuple[str, ...] = ()) -> str:
    if any(TOPUP.search(i) for i in items):
        return "wallet"
    text = " ".join(_plain(raw_type).split())
    for heads, kind in HEADS:
        if any(text.startswith(h) for h in heads):
            return kind
    if re.search(r"\b(mercado|market)\b", text):  # «7 transacciones del Mercado»: empieza con un número
        return "market"
    return "other"


def payment_kind(text: str | None) -> str | None:
    """Medio de pago sin datos de la tarjeta: cartera, tarjeta, mixto (las dos), clave o None.
    «Visa **10» pasa a «tarjeta»: los dígitos no se guardan en ningún lado."""
    plain = _plain(text or "")
    if plain in ("cartera", "tarjeta", "mixto", "clave"):  # ya categorizado: idempotente
        return plain
    wallet = bool(re.search(r"cartera|wallet", plain))
    card = bool(re.search(r"visa|master ?card|\bmc\b|amex|american express|tarjeta|credit card|debit|paypal", plain))
    if wallet and card:
        return "mixto"
    if wallet:
        return "cartera"
    if card:
        return "tarjeta"
    return "clave" if re.search(r"clave|product key|key", plain) else None


def split_type(raw_type: str) -> tuple[str, str | None]:
    """«Compra Visa **10» -> («Compra», «Visa **10»). El medio de pago es lo que sigue al encabezado."""
    text = " ".join(raw_type.split())
    plain = _plain(text)
    for heads, _ in HEADS:
        for h in sorted(heads, key=len, reverse=True):
            if plain.startswith(h):
                return text[: len(h)], text[len(h):].strip() or None
    return text, None


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


def parse_date(text: str) -> date | None:
    """`17 dic. 2025`, `17 Dec, 2025` o `Dec 17, 2025`."""
    m = re.search(r"(\d{1,2})\s+([A-Za-zñÑ]+)\.?,?\s+(\d{4})", text) or None
    if m:
        day, month, year = m.group(1), m.group(2), m.group(3)
    else:
        m = re.search(r"([A-Za-zñÑ]+)\.?\s+(\d{1,2}),?\s+(\d{4})", text)
        if not m:
            return None
        month, day, year = m.group(1), m.group(2), m.group(3)
    number = MONTHS.get(_plain(month)[:3])
    try:
        return date(int(year), number, int(day)) if number else None
    except ValueError:
        return None


def parse_amount(text: str) -> tuple[str | None, float | None]:
    """`ARS$ 12.345,67`, `$12.34 USD`, `-US$ 5,00`; (None, None) si no hay número."""
    m = re.search(r"-?\s*\d[\d.,\s]*", text)
    if not m:
        return None, None
    number = m.group(0).replace(" ", "").replace("\u00a0", "")
    negative = number.startswith("-") or text.strip().startswith("-") or text.strip().startswith("−")
    digits = number.lstrip("-").rstrip(".,")
    if "," in digits and "." in digits:
        decimal = "," if digits.rfind(",") > digits.rfind(".") else "."
    elif "," in digits or "." in digits:
        sep = "," if "," in digits else "."
        decimal = sep if len(digits) - digits.rfind(sep) - 1 in (1, 2) and digits.count(sep) == 1 else None
    else:
        decimal = None
    for sep in ".,":
        if sep != decimal:
            digits = digits.replace(sep, "")
    if decimal:
        digits = digits.replace(decimal, ".")
    letters = re.findall(r"[A-Za-z]{2,4}", text.replace(m.group(0), " "))
    currency = (letters[0] if letters else None) or ("USD" if "$" in text else None)
    if currency and currency.upper() in ("US", "USD"):
        currency = "USD"
    try:
        value = float(digits)
    except ValueError:
        return None, None
    return currency, -value if negative else value


# --- resumen -------------------------------------------------------------------


@dataclass
class CurrencySummary:
    currency: str
    spent: float = 0.0  # compras y regalos
    refunded: float = 0.0
    by_month: dict[str, float] = field(default_factory=dict)  # neto (compras − reembolsos)
    by_game: dict[str, float] = field(default_factory=dict)  # neto por juego (con los regalos que te quedaste, sin los que diste)
    gifts: float = 0.0  # parte de `spent` que fueron regalos (incluye los que te quedaste)
    gifts_kept: float = 0.0  # parte de `gifts` que fue para vos mismo
    topups: float = 0.0  # crédito cargado en la cartera (no es gasto: se gasta al comprar)


@dataclass
class HistorySummary:
    count: int
    first: date | None
    last: date | None
    by_currency: dict[str, CurrencySummary]
    refunds: list[Transaction]
    kinds: dict[str, int]
    unrecognized: list[Transaction]  # sin fecha o sin monto en filas de compra/reembolso


def TOPUP_ITEM(t: Transaction) -> bool:
    return any(TOPUP.search(i) for i in t.items)


def split_shares(t: Transaction, weights: dict[str, float] | None = None) -> list[float]:
    """Cómo se reparte lo cobrado de un pedido entre sus juegos (suman 1). El historial de Steam solo trae el
    total y el descuento promedio del carrito, así que se reparte según el precio de lista de cada juego
    (`weights`: título normalizado -> precio). A los que no tienen precio se les da el promedio de los demás;
    sin ningún precio, partes iguales."""
    names = t.items or ("(sin nombre)",)
    known = [weights.get(normalize_title(n)) for n in names] if weights else []
    known = [w if w and w > 0 else None for w in known]
    if not known or all(w is None for w in known):
        return [1 / len(names)] * len(names)
    mean = sum(w for w in known if w) / sum(1 for w in known if w)
    filled = [w or mean for w in known]
    total = sum(filled)
    return [w / total for w in filled]


def summarize(
    transactions: list[Transaction], weights: dict[str, float] | None = None, kept: dict[str, int] | set[str] | None = None
) -> HistorySummary:
    """`weights` reparte los pedidos con varios juegos por precio de lista (ver `split_shares`); `kept` =
    título normalizado -> cuántas copias de regalo se quedó el comprador (un set vale «todas»): cuentan como
    compras suyas en el detalle por juego. Si compró el mismo juego dos veces en un carrito, solo se cuentan las que se quedó."""
    left = {k: 10**6 for k in kept} if isinstance(kept, (set, frozenset)) else dict(kept or {})
    by_currency: dict[str, CurrencySummary] = {}
    refunds, unrecognized = [], []
    kinds: dict[str, int] = defaultdict(int)
    for t in transactions:
        kinds[t.kind] += 1
        if t.kind == "wallet" and t.total is not None and t.currency and t.day and TOPUP_ITEM(t):
            by_currency.setdefault(t.currency, CurrencySummary(t.currency)).topups += abs(t.total)
            continue
        if t.kind not in ("purchase", "gift", "refund", "ingame"):
            continue
        if t.total is None or t.currency is None or t.day is None:
            if t.total is not None or t.kind == "refund":
                unrecognized.append(t)
            continue
        cs = by_currency.setdefault(t.currency, CurrencySummary(t.currency))
        amount = abs(t.total)
        sign = -1 if t.kind == "refund" else 1
        month = f"{t.day:%Y-%m}"
        cs.by_month[month] = cs.by_month.get(month, 0.0) + sign * amount
        if t.kind == "refund":
            cs.refunded += amount
            refunds.append(t)
        else:
            cs.spent += amount
        gift = t.kind == "gift"
        if gift:
            cs.gifts += amount
        for name, share in zip(t.items or ("(sin nombre)",), split_shares(t, weights)):
            if gift:
                key = normalize_title(name)
                if left.get(key, 0) <= 0:
                    continue
                left[key] -= 1
                cs.gifts_kept += amount * share
            cs.by_game[name] = cs.by_game.get(name, 0.0) + sign * amount * share
    days = [t.day for t in transactions if t.day]
    return HistorySummary(
        count=len(transactions),
        first=min(days, default=None),
        last=max(days, default=None),
        by_currency=by_currency,
        refunds=refunds,
        kinds=dict(kinds),
        unrecognized=unrecognized,
    )


def normalize_title(name: str) -> str:
    text = _plain(name)
    text = re.sub(r"[™®©:'’\-–—_!?.,]", " ", text)
    return " ".join(text.split())


def hours_per_money(
    summary: CurrencySummary, library: dict[str, int], *, top: int = 15
) -> list[tuple[str, float, float, float | None]]:
    """(juego, neto pagado, horas, costo por hora) de lo comprado que aparece en la biblioteca.
    `library` = nombre → minutos jugados. Sin horas no hay costo por hora (None)."""
    minutes = {normalize_title(n): m for n, m in library.items()}
    rows = []
    for name, paid in summary.by_game.items():
        if paid <= 0 or normalize_title(name) not in minutes:
            continue
        hours = minutes[normalize_title(name)] / 60
        rows.append((name, paid, hours, paid / hours if hours >= 0.1 else None))
    rows.sort(key=lambda r: (r[3] is not None, -(r[3] or 0), -r[1]))  # sin jugar primero, luego lo más caro por hora
    return rows[:top]

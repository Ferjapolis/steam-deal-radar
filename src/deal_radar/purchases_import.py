"""Historial de compras de Steam -> JSON en `data/purchases/<steamID>.json`, que el sync carga a la base.

Entradas: la página del historial guardada como HTML, o ese mismo historial pegado en una planilla
(`.xlsx`). El JSON que sale no lleva dígitos de tarjeta ni nombres de a quién le regalaste algo: solo el
medio de pago como categoría (cartera, tarjeta, mixto, clave).
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from .purchases import (
    Transaction,
    _plain,
    classify,
    parse_amount,
    parse_date,
    payment_kind,
)

# Líneas de la celda «Artículos» que no son juegos: la marca del reembolso, a quién se regaló, etc.
NOT_AN_ITEM = re.compile(r"^(reembolso|refund|regalo enviado a\b.*|gift sent to\b.*|guardado en el inventario.*)$", re.IGNORECASE)

COLUMNS = {
    "fecha": "date", "date": "date",
    "articulos": "items", "items": "items",
    "tipo": "type", "type": "type",
    "precio": "price", "price": "price",
    "total": "total",
    "cambio": "change", "change": "change",
}


def _lines(value: object) -> list[str]:
    return [l.strip() for l in str(value if value is not None else "").split("\n") if l.strip()]


def _signed(text: object) -> float | None:
    """Cambio de la cartera con su signo. Al pegar en una planilla el «+» se vuelve «=» («=+$3.16 USD»,
    «=$4.74 USD»): es un +."""
    value = str(text if text is not None else "").strip()
    if not value:
        return None
    negative = value.startswith(("-", "−"))
    _, amount = parse_amount(value.lstrip("=+-−"))
    return None if amount is None else (-abs(amount) if negative else abs(amount))


def clean(t: Transaction) -> Transaction:
    """Lo que se guarda de una transacción: sin marcas ni destinatarios en los artículos y con el medio
    de pago como categoría (nunca los dígitos de la tarjeta)."""
    items = tuple(i for i in t.items if not NOT_AN_ITEM.match(i)) or ("(sin nombre)",)
    return replace(t, items=items, payment=payment_kind(t.payment))


def from_xlsx(path: Path) -> list[Transaction]:
    """Lee la planilla con las columnas de la página de Steam (Fecha, Artículos, Tipo, Precio, Total y,
    bajo «Cartera», Cambio). Las columnas se buscan por su título, en español o en inglés."""
    from openpyxl import load_workbook

    ws = load_workbook(path, data_only=False).active
    header_row, cols = None, {}
    for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 12)):
        found = {COLUMNS[_plain(str(c.value)).strip()]: c.column - 1 for c in row if c.value and _plain(str(c.value)).strip() in COLUMNS}
        if "date" in found and "items" in found:
            header_row, cols = row[0].row, found
            break
    if header_row is None:
        raise ValueError("No encuentro la fila de títulos (Fecha, Artículos, Tipo, Precio, Total...) en la planilla.")
    for row in ws.iter_rows(min_row=header_row + 1, max_row=header_row + 1):  # «Cambio» va bajo «Cartera»
        for c in row:
            if c.value and COLUMNS.get(_plain(str(c.value)).strip()) == "change":
                cols["change"] = c.column - 1
    missing = [k for k in ("type", "total") if k not in cols]
    if missing:
        raise ValueError(f"A la planilla le faltan las columnas: {', '.join(missing)}.")

    result = []
    for row in ws.iter_rows(min_row=header_row + 1, max_row=ws.max_row, values_only=True):
        raw_date = row[cols["date"]]
        day = raw_date.date() if isinstance(raw_date, datetime) else raw_date if isinstance(raw_date, date) else parse_date(str(raw_date or ""))
        if day is None:
            continue  # fila vacía o el segundo renglón de títulos
        items = tuple(l for l in _lines(row[cols["items"]]) if not NOT_AN_ITEM.match(l))
        type_lines = _lines(row[cols["type"]])
        head, pay = (type_lines[0] if type_lines else ""), " ".join(type_lines[1:])
        if re.search(r"\b(mercado|market)\b", _plain(head)):
            head = "Mercado de la comunidad"
        total_lines = _lines(row[cols["total"]])
        currency, total = parse_amount(total_lines[0]) if total_lines else (None, None)
        list_price = discount = None
        if "price" in cols:
            m = re.match(r"-(\d+)%\s*\n?\s*\$?\s*([\d.,]+)\s*USD", str(row[cols["price"]] or ""))
            if m:
                discount, list_price = int(m.group(1)), parse_amount(m.group(2))[1]
        result.append(
            clean(Transaction(
                day, day.isoformat(), items, classify(head, items), head, total, currency, pay or None,
                _signed(row[cols["change"]]) if "change" in cols else None, list_price, discount,
            ))
        )
    return result


def to_doc(transactions: list[Transaction], member: str, steamid: str) -> dict:
    """El JSON de `data/purchases/<steamID>.json`; el formato está en el README."""
    rows = []
    for t in transactions:
        row = {
            "date": t.day.isoformat() if t.day else t.raw_date,
            "kind": t.kind,
            "type": t.raw_type,
            "items": list(t.items),
            "total": t.total,
            "currency": t.currency,
            "payment": t.payment,
        }
        for key in ("wallet_change", "list_price", "discount_pct"):
            if getattr(t, key) is not None:
                row[key] = getattr(t, key)
        rows.append(row)
    return {"member": member, "steamid": steamid, "source": "historial de compras de Steam", "transactions": rows}


def purchases_dir(db_path: Path) -> Path:
    return db_path.parent / "purchases"


def write_doc(directory: Path, steamid: str, doc: dict, *, force: bool = False) -> tuple[Path, int | None]:
    """Guarda el JSON. Si ya había uno con más transacciones se frena (un export a medias, sin «Cargar más
    transacciones», borraría historia); `force` lo reemplaza igual. Devuelve (ruta, cantidad anterior)."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{steamid}.json"
    before = None
    if path.exists():
        try:
            before = len(json.loads(path.read_text(encoding="utf-8")).get("transactions") or [])
        except (ValueError, AttributeError):
            before = None
        if before is not None and len(doc["transactions"]) < before and not force:
            raise ValueError(
                f"El archivo nuevo tiene {len(doc['transactions'])} transacciones y el guardado {before}: "
                "seguro está incompleto (¿faltó «Cargar más transacciones»?). Usá --force para reemplazarlo igual."
            )
        path.with_suffix(".json.bak").write_bytes(path.read_bytes())
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path, before

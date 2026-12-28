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


SUMMARY_SHEET = re.compile(r"^compras\s+([A-Za-z]{3})$", re.IGNORECASE)
SUMMARY_TYPES = {"compra": "purchase", "regalo": "gift", "en juego": "ingame", "reembolso": "refund", "carga": "wallet"}
GIFT_RECIPIENT = re.compile(r"\s*\(a [^)]*\)\s*$", re.IGNORECASE)


def from_summary_workbook(wb) -> list[Transaction] | None:
    """Planilla ya ordenada, con una hoja por moneda («Compras USD», «Compras ARS») y las columnas Fecha,
    Juego / artículo, Tipo (Compra, Regalo, En juego, Reembolso, Carga), Pago, Precio lista, Descuento
    (fracción negativa, -0.3 = 30 %), Total y Movimiento Cartera. None si el libro no tiene ese formato.
    Un carrito viene como «Juego + Otro»; a un regalo se le saca el «(a destinatario)»; una carga de Cartera
    pasa a «Crédito de la Cartera», que es como Steam la llama y como la reconoce el resumen."""
    sheets = [(ws, m.group(1).upper()) for ws in wb.worksheets if (m := SUMMARY_SHEET.match(ws.title.strip()))]
    if not sheets:
        return None
    result = []
    for ws, currency in sheets:
        rows = ws.iter_rows(values_only=True)
        header = [_plain(str(c or "")).strip() for c in next(rows, ())]
        need = ("fecha", "juego / articulo", "tipo", "total")
        if any(h not in header for h in need):
            raise ValueError(f"La hoja «{ws.title}» no tiene las columnas {', '.join(need)}.")
        col = {h: i for i, h in enumerate(header)}
        for row in rows:
            raw_date = row[col["fecha"]]
            day = raw_date.date() if isinstance(raw_date, datetime) else raw_date if isinstance(raw_date, date) else parse_date(str(raw_date or ""))
            kind = SUMMARY_TYPES.get(_plain(str(row[col["tipo"]] or "")).strip())
            if day is None or kind is None or not isinstance(row[col["total"]], (int, float)):
                continue  # fila vacía o de otro tipo
            name = str(row[col["juego / articulo"]] or "").strip()
            if kind == "wallet":
                items = ("Crédito de la Cartera",)
            else:
                items = tuple(i.strip() for i in (GIFT_RECIPIENT.sub("", name) if kind == "gift" else name).split(" + ") if i.strip())
            list_price = row[col["precio lista"]] if "precio lista" in col else None
            discount = row[col["descuento"]] if "descuento" in col else None
            change = row[col["movimiento cartera"]] if "movimiento cartera" in col else None
            result.append(Transaction(
                day, day.isoformat(), items or ("(sin nombre)",), kind, str(row[col["tipo"]]).strip(), float(row[col["total"]]), currency,
                str(row[col["pago"]] or "") if "pago" in col else None,
                float(change) if isinstance(change, (int, float)) else None,
                float(list_price) if isinstance(list_price, (int, float)) and kind != "refund" and isinstance(discount, (int, float)) else None,
                round(-discount * 100) if isinstance(discount, (int, float)) and discount < 0 else None,
            ))
    result.sort(key=lambda t: t.day, reverse=True)
    return [clean(t) for t in result]


def from_xlsx(path: Path) -> list[Transaction]:
    """Lee la planilla con las columnas de la página de Steam (Fecha, Artículos, Tipo, Precio, Total y,
    bajo «Cartera», Cambio). Las columnas se buscan por su título, en español o en inglés."""
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=False)
    summary = from_summary_workbook(wb)
    if summary is not None:
        return summary
    ws = wb.active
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
    """El JSON de `data/purchases/<steamID>.json`; el formato está en data/README.md."""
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


class IncompleteHistory(ValueError):
    """El archivo nuevo tiene menos transacciones que el guardado: seguro es un export a medias."""

    def __init__(self, new: int, old: int) -> None:
        self.new, self.old = new, old
        super().__init__(
            f"El archivo nuevo tiene {new} transacciones y el guardado {old}: "
            "seguro está incompleto (¿faltó «Cargar más transacciones»?). Usá --force para reemplazarlo igual."
        )


def write_doc(directory: Path, steamid: str, doc: dict, *, force: bool = False) -> tuple[Path, int | None]:
    """Guarda el JSON. Si ya había uno con más transacciones se frena (un export a medias, sin «Cargar más
    transacciones», borraría historia); `force` lo reemplaza igual. Devuelve (ruta, cantidad anterior)."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{steamid}.json"
    before = None
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            before = len(old.get("transactions") or [])
            if isinstance(old.get("gifts_to"), dict) and "gifts_to" not in doc:
                doc = {**doc, "gifts_to": old["gifts_to"]}  # a quién le regalaste cada juego: no está en el historial
        except (ValueError, AttributeError):
            before = None
        if before is not None and len(doc["transactions"]) < before and not force:
            raise IncompleteHistory(len(doc["transactions"]), before)
        path.with_suffix(".json.bak").write_bytes(path.read_bytes())
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path, before


def read_gifts_to(directory: Path, steamid: str) -> dict[str, str | list[str]]:
    """Título -> integrante que recibió ese regalo (o la lista, una por copia, si se compró repetido),
    anotado a mano con `deal-radar gift`."""
    path = directory / f"{steamid}.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8")).get("gifts_to")
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): [str(x) for x in v] if isinstance(v, list) else str(v) for k, v in raw.items()}


def set_gift_recipient(directory: Path, steamid: str, query: str, recipient: str | list[str] | None) -> list[str]:
    """Anota (o borra, con `recipient=None`) quién recibió los regalos cuyo título contiene `query`. Con una
    lista, un destinatario por copia comprada (el mismo juego dos veces en un carrito). Devuelve los títulos
    afectados. Solo toca `gifts_to`; el resto del archivo queda igual."""
    from .purchases import normalize_title

    path = directory / f"{steamid}.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    wanted = normalize_title(query)
    titles = {item for row in doc.get("transactions", []) if row.get("kind") == "gift" for item in row.get("items", [])
              if wanted and wanted in normalize_title(item)}
    gifts_to = dict(doc.get("gifts_to") or {})
    for title in sorted(titles):
        if recipient:
            gifts_to[title] = recipient[0] if isinstance(recipient, list) and len(recipient) == 1 else recipient
        else:
            gifts_to.pop(title, None)
    if titles:
        doc["gifts_to"] = gifts_to
        if not gifts_to:
            doc.pop("gifts_to")
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(path)
    return sorted(titles)

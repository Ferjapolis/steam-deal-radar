"""DLC: de qué juego es cada uno y cuáles compró cada integrante.

Steam da la lista de DLC en la ficha del juego base y el nombre de cada DLC se pide aparte (en inglés, que es
como los nombra el historial de compras). Con eso se reconocen en las compras, que no traen appid, y se agrupan
bajo su juego base."""

from __future__ import annotations

import re
from collections import Counter
from typing import NamedTuple

from .purchases import _plain, normalize_title

SEPARATORS = ",;:-(["
# «Juego - Deluxe Edition» es otra edición del mismo juego, no un DLC
EDITION = re.compile(r"\b(edition|deluxe|complete|starter|standard|definitive|ultimate|goty|game of the year|final cut|gold|premium|"
                     r"collection|bundle|remaster(ed)?|anniversary|legendary|director'?s cut|enhanced|special|founder'?s?)\b")


class Candidate(NamedTuple):
    appid: int
    parent: int
    name: str
    key: str  # nombre normalizado
    plain: str  # minúsculas, sin tildes y con guiones unificados
    base_key: str = ""  # nombre normalizado del juego base


def _flat(text: str) -> str:
    return " ".join(_plain(text).replace("–", "-").replace("—", "-").split())


def build_dlc_map(details: dict[int, dict], names: dict[int, str | None]) -> dict[int, tuple[int, str | None]]:
    """appid del DLC -> (appid del juego base, nombre). Sale de las fichas de los juegos base y de las fichas
    de DLC que ya tenemos (por ejemplo, los que están en una wishlist)."""
    out: dict[int, tuple[int, str | None]] = {}
    for base, d in details.items():
        for child in (d or {}).get("dlc") or []:
            out[child] = (base, names.get(child))
    for appid, d in details.items():
        full = (d or {}).get("fullgame")
        if d and d.get("type") == "dlc" and full:
            out[appid] = (full["appid"], names.get(appid) or d.get("name"))
    return out


def _boundary(longer: str, shorter: str) -> bool:
    """`longer` empieza con `shorter` y lo que sigue es un separador («, Clan of…»), no más letras."""
    if not longer.startswith(shorter):
        return False
    rest = longer[len(shorter):].lstrip()
    return not rest or rest[0] in SEPARATORS


def candidates(dlc: dict[int, tuple[int, str | None]], base_titles: dict[int, str] | None = None) -> list[Candidate]:
    base_titles = base_titles or {}
    return [Candidate(a, parent, name, normalize_title(name), _flat(name), normalize_title(base_titles.get(parent) or ""))
            for a, (parent, name) in dlc.items() if name]


def match_dlc(title: str, pool: list[Candidate]) -> Candidate | None:
    """El DLC que corresponde a un título del historial: igual, o uno es el comienzo del otro cortado en un
    separador (el historial a veces omite el subtítulo). Ante un empate dudoso no elige ninguno."""
    key, plain = normalize_title(title), _flat(title)
    if len(key) < 5:
        return None
    exact = sorted(c.appid for c in pool if c.key == key and c.key != c.base_key)
    if exact:
        return next(c for c in pool if c.appid == exact[0])
    best: list[tuple[int, Candidate]] = []
    for c in pool:
        if c.base_key and (c.base_key == key or c.base_key.startswith(key + " ")):
            continue  # el título es el del juego base (o su comienzo), no uno de sus DLC
        if _boundary(c.plain, plain) or _boundary(plain, c.plain):
            best.append((abs(len(c.plain) - len(plain)), c))
    if not best:
        return None
    best.sort(key=lambda x: x[0])
    if len(best) > 1 and best[0][0] == best[1][0]:
        return None
    return best[0][1]


def _owned_base(row: dict, base_titles: dict[int, str], owned: set[int]) -> int | None:
    """DLC que Steam no lista en la ficha del juego («Juego - Extra»): el juego base es el único que tenemos en una
    biblioteca cuyo nombre es ese prefijo o empieza con él. Una fila con horas es un juego de la biblioteca, no un DLC."""
    if " - " not in row["title"] or any(m.get("hours") is not None for m in row["members"].values()):
        return None
    head, _, tail = row["title"].partition(" - ")
    if EDITION.search(_flat(tail)):
        return None
    prefix = normalize_title(head)
    if len(prefix) < 4:
        return None
    hits = {a for a in owned if (key := normalize_title(base_titles.get(a) or "")) and (key == prefix or key.startswith(prefix + " "))}
    return next(iter(hits)) if len(hits) == 1 else None


def annotate_games(
    games: list[dict], dlc: dict[int, tuple[int, str | None]], base_titles: dict[int, str], owned: set[int] | None = None
) -> dict[int, dict]:
    """Marca en la tabla de compras cuáles son DLC (`dlc_of` = juego base) y devuelve, por juego base, cuántos
    DLC existen y cuáles compró el grupo. Un DLC reconocido pasa a tener su appid."""
    pool = candidates(dlc, base_titles)
    found: dict[int, tuple[dict, int]] = {}  # id(fila) -> (fila, appid del DLC)
    inferred: dict[int, tuple[dict, int]] = {}  # id(fila) -> (fila, appid del juego base): el DLC no figura en la ficha
    for row in games:
        appid = row.get("appid")
        if appid in dlc:
            found[id(row)] = (row, appid)
        elif appid is None:
            hit = match_dlc(row["title"], pool)
            if hit:
                found[id(row)] = (row, hit.appid)
            elif (parent := _owned_base(row, base_titles, owned or set())) is not None:
                inferred[id(row)] = (row, parent)
    base_rows = [r for r in games if id(r) not in found and id(r) not in inferred]
    by_appid = {r["appid"]: r for r in base_rows if r.get("appid") is not None}
    by_key = {normalize_title(r["title"]): r for r in base_rows}

    def base_row(parent: int, parent_title: str | None) -> dict | None:
        if parent in by_appid:
            return by_appid[parent]
        if not parent_title:
            return None
        key = normalize_title(parent_title)
        if key in by_key:
            return by_key[key]
        # «Northgard: Definitive» en el historial, «Northgard: Definitive Edition» en la tienda
        near = [r for k, r in by_key.items() if len(k) >= 5 and (key.startswith(k + " ") or k.startswith(key + " "))]
        return near[0] if len(near) == 1 else None

    owned_dlc: dict[int, list[dict]] = {}
    for row, child in found.values():
        parent, _ = dlc[child]
        parent_title = base_titles.get(parent)
        base = base_row(parent, parent_title)
        row["appid"] = child
        row["dlc_of"] = {"appid": parent, "title": parent_title or (base["title"] if base else None),
                         "row": base["title"] if base else None}
        members = {
            who: {"paid": m["paid"], "currency": m["currency"], "day": m["day"], "refunded": m["refunded"],
                  "gift_from": m["gift_from"]}
            for who, m in row["members"].items() if m["paid"] or m["refunded"] or m["gift_from"]
        }
        owned_dlc.setdefault(parent, []).append({"appid": child, "title": row["title"], "members": members})
    for row, parent in inferred.values():
        parent_title = base_titles.get(parent)
        base = base_row(parent, parent_title)
        row["dlc_of"] = {"appid": parent, "title": parent_title, "row": base["title"] if base else None}
        members = {
            who: {"paid": m["paid"], "currency": m["currency"], "day": m["day"], "refunded": m["refunded"],
                  "gift_from": m["gift_from"]}
            for who, m in row["members"].items() if m["paid"] or m["refunded"] or m["gift_from"]
        }
        owned_dlc.setdefault(parent, []).append({"appid": None, "title": row["title"], "members": members})
    total = Counter(parent for parent, _ in dlc.values())
    return {
        parent: {"total": max(total[parent], len(owned_dlc.get(parent, []))),
                 "owned": sorted(owned_dlc.get(parent, []), key=lambda d: d["title"])}
        for parent in set(total) | set(owned_dlc)
    }

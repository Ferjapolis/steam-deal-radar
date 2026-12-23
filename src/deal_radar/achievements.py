"""Logros internos: aporte a la biblioteca y uso cruzado entre los integrantes del grupo.

Steam no informa cuántas horas juega alguien con la copia de otro (`GetOwnedGames` solo trae lo
que cada uno compró), así que el "uso cruzado" se mide por lo que sí se ve: qué juegos que alguien
desea ya están en la biblioteca de otro y se pueden prestar (sin multijugador, con Préstamo
familiar). Un integrante "aprovecha" cuando lo que desea ya lo cubre otro, y "aporta" cuando lo
suyo le ahorra la compra a otros.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from .family import COVERED, coverage

MIN_GAMES = 5  # menos juegos visibles que esto = biblioteca oculta o casi vacía; no compite
MIN_DISCOUNTED = 5  # compras con descuento conocido para opinar sobre quién caza más ofertas


@dataclass
class Stats:
    games: int = 0
    hours: float = 0.0
    value: float = 0.0  # precio de lista de lo que tiene
    unpriced: int = 0
    unplayed: int = 0
    exclusive: int = 0  # solo él lo tiene
    shared_with_others: int = 0  # también lo tiene otro integrante (doble compra)
    wishes_open: int = 0  # deseos que nadie del grupo tiene
    provides: list[int] = field(default_factory=list)  # juegos suyos que le ahorran la compra a otro
    provides_value: float = 0.0
    borrows: list[int] = field(default_factory=list)  # deseos suyos que ya cubre la biblioteca de otro
    borrows_value: float = 0.0
    benefits: dict[str, int] = field(default_factory=dict)  # a quién le ahorra juegos
    lenders: dict[str, int] = field(default_factory=dict)  # de quién aprovecha juegos
    # --- historial de compras (solo quien lo cargó)
    has_purchases: bool = False
    gifts: int = 0  # regalos que envió a otros
    refunds: int = 0
    ingame: int = 0  # compras dentro de juegos
    discount_sum: int = 0
    discount_n: int = 0
    first_day: date | None = None
    busiest_day: int = 0  # más compras (juegos y regalos) en un mismo día


def _price(prices: dict[int, float], appid: int) -> float | None:
    value = prices.get(appid)
    return value if value else None


def compute_stats(
    *,
    members: dict[str, str],  # steamid -> nombre
    libraries: dict[str, dict[int, tuple[str | None, int]]],
    wishlists: dict[str, set[int]],
    details: dict[int, dict],
    prices: dict[int, float],
) -> dict[str, Stats]:
    names = {sid: members.get(sid, sid) for sid in set(members) | set(libraries) | set(wishlists)}
    owners: dict[int, list[str]] = {}
    for sid, lib in libraries.items():
        for appid in lib:
            owners.setdefault(appid, []).append(names[sid])

    stats = {names[sid]: Stats() for sid in members}
    for sid, lib in libraries.items():
        s = stats.setdefault(names[sid], Stats())
        for appid, (_, minutes) in lib.items():
            s.games += 1
            s.hours += minutes / 60
            s.unplayed += minutes == 0
            price = _price(prices, appid)
            if price is None:
                s.unpriced += 1
            else:
                s.value += price
            if len(owners[appid]) == 1:
                s.exclusive += 1
            else:
                s.shared_with_others += 1

    for sid, wished in wishlists.items():
        who = names[sid]
        s = stats.setdefault(who, Stats())
        for appid in wished:
            mine_or_others = owners.get(appid, [])
            if who in mine_or_others:
                continue  # ya lo tiene
            if not mine_or_others:
                s.wishes_open += 1
                continue
            if coverage(details.get(appid, {}).get("categories"), mine_or_others) != COVERED:
                continue
            price = _price(prices, appid) or 0.0
            s.borrows.append(appid)
            s.borrows_value += price
            share = price / len(mine_or_others)  # varios dueños: el ahorro se reparte
            for lender in mine_or_others:
                lender_stats = stats.setdefault(lender, Stats())
                lender_stats.provides.append(appid)
                lender_stats.provides_value += share
                lender_stats.benefits[who] = lender_stats.benefits.get(who, 0) + 1
                s.lenders[lender] = s.lenders.get(lender, 0) + 1
    return stats


def purchase_stats(transactions: list, stats: Stats) -> None:
    """Vuelca en `stats` lo que cuenta el historial de compras de un integrante."""
    stats.has_purchases = True
    per_day: Counter = Counter()
    for t in transactions:
        if t.day and (stats.first_day is None or t.day < stats.first_day):
            if t.kind in ("purchase", "gift", "ingame", "refund"):
                stats.first_day = t.day
        if t.kind == "gift":
            stats.gifts += 1
        elif t.kind == "refund":
            stats.refunds += 1
        elif t.kind == "ingame":
            stats.ingame += 1
        if t.kind in ("purchase", "gift") and t.day:
            per_day[t.day] += 1
        if t.kind == "purchase" and t.discount_pct is not None:
            stats.discount_sum += t.discount_pct
            stats.discount_n += 1
    stats.busiest_day = max(per_day.values(), default=0)


@dataclass
class Badge:
    id: str
    icon: str
    title: str
    blurb: str
    metric: str  # clave de Stats o función
    fmt: str  # money | hours | count
    key: callable
    minimum: float = 1
    needs_priced: bool = False
    needs_purchases: bool = False  # compite solo quien cargó su historial de compras


def _badges() -> list[Badge]:
    return [
        Badge("rico", "💰", "Tío Rico", "El que más aportó a la biblioteca del grupo, medido en precio de lista.",
              "value", "money", lambda s: s.value, minimum=1, needs_priced=True),
        Badge("rata", "🐀", "El Rata", "Más deseos le cubre la biblioteca de otros, sin aportar tanto como recibe.",
              "borrows_value", "money", lambda s: s.borrows_value - s.provides_value if s.borrows_value > s.provides_value else 0,
              minimum=0.01, needs_priced=True),
        Badge("mecenas", "🛡️", "El Mecenas", "Sus juegos les ahorran más compras a los demás (sin multijugador y con Préstamo familiar).",
              "provides_value", "money", lambda s: s.provides_value - s.borrows_value if s.provides_value > s.borrows_value else 0,
              minimum=0.01, needs_priced=True),
        Badge("bibliotecario", "📚", "El Bibliotecario", "Más juegos que nadie más del grupo tiene.",
              "exclusive", "count", lambda s: s.exclusive, minimum=1),
        Badge("maratonista", "🏃", "El Maratonista", "Más horas acumuladas en su propia biblioteca.",
              "hours", "hours", lambda s: s.hours, minimum=1),
        Badge("constante", "🎯", "El Constante", "Más horas por cada juego que tiene: juega a fondo lo que compra.",
              "hours_per_game", "hours", lambda s: s.hours / s.games if s.games else 0, minimum=1),
        Badge("polvo", "🕸️", "Coleccionista de polvo", "La mayor proporción de su biblioteca sin siquiera abrir.",
              "unplayed", "pct", lambda s: s.unplayed / s.games if s.games else 0, minimum=0.01),
        Badge("gemelo", "👯", "El Gemelo", "La mayor proporción de su biblioteca repetida con otros (copias que el grupo pagó dos veces).",
              "shared_with_others", "pct", lambda s: s.shared_with_others / s.games if s.games else 0, minimum=0.01),
        Badge("sonador", "🌠", "El Soñador", "Más deseos que nadie del grupo tiene todavía.",
              "wishes_open", "count", lambda s: s.wishes_open, minimum=1),
        # --- salen del historial de compras de cada uno
        Badge("papanoel", "🎅", "Papá Noel", "El que más regalos mandó a otros por Steam.",
              "gifts", "count", lambda s: s.gifts, minimum=1, needs_purchases=True),
        Badge("cazaofertas", "🏷️", "El Cazaofertas", f"El mayor descuento promedio en sus compras (cuenta con {MIN_DISCOUNTED} compras con descuento conocido o más).",
              "discount", "pct", lambda s: (s.discount_sum / s.discount_n / 100) if s.discount_n >= MIN_DISCOUNTED else 0,
              minimum=0.01, needs_purchases=True),
        Badge("veterano", "🎖️", "El Veterano", "La cuenta con la compra más antigua en su historial.",
              "tenure", "years", lambda s: (date.today() - s.first_day).days if s.first_day else 0,
              minimum=30, needs_purchases=True),
        Badge("compulsivo", "🛍️", "El Compulsivo", "Más compras y regalos en un solo día.",
              "busiest_day", "count", lambda s: s.busiest_day, minimum=3, needs_purchases=True),
        Badge("arrepentido", "↩️", "El Arrepentido", "El que más reembolsos pidió.",
              "refunds", "count", lambda s: s.refunds, minimum=1, needs_purchases=True),
        Badge("ballena", "🐳", "La Ballena", "Más compras dentro de los juegos (microtransacciones, pases, DLC de juego).",
              "ingame", "count", lambda s: s.ingame, minimum=1, needs_purchases=True),
    ]


def _fmt(value: float, kind: str) -> str:
    if kind == "money":
        return f"US${value:,.0f}"
    if kind == "hours":
        return f"{value:,.0f} h"
    if kind == "pct":
        return f"{value * 100:.0f}%"
    if kind == "years":
        return f"{value / 365.25:.1f} años"
    return f"{int(value)}"


def build_achievements(
    *,
    members: dict[str, str],
    libraries: dict[str, dict[int, tuple[str | None, int]]],
    wishlists: dict[str, set[int]],
    details: dict[int, dict],
    prices: dict[int, float],
    titles: dict[int, str] | None = None,
    purchases: dict[str, list] | None = None,  # steamid -> transacciones (historial de compras cargado)
    gifts_given: dict[str, int] | None = None,  # nombre -> copias regaladas a otros (sin las que se quedó)
) -> dict | None:
    """None si no hay bibliotecas. Si no, `members` (aporte/uso de cada uno) y `badges` (los logros)."""
    if not any(libraries.values()):
        return None
    stats = compute_stats(members=members, libraries=libraries, wishlists=wishlists, details=details, prices=prices)
    titles = titles or {}
    for sid, transactions in (purchases or {}).items():
        if transactions and sid in members:
            who = members[sid]
            purchase_stats(transactions, stats.setdefault(who, Stats()))
            if gifts_given is not None:  # «compra como regalo» incluye las que el comprador se quedó
                stats[who].gifts = gifts_given.get(who, 0)
    competing = {who: s for who, s in stats.items() if s.games >= MIN_GAMES}
    buyers = {who: s for who, s in stats.items() if s.has_purchases}
    total_value = sum(s.value for s in competing.values()) or 1.0
    total_games = sum(s.games for s in competing.values()) or 1

    badges = []
    for badge in _badges():
        pool = buyers if badge.needs_purchases else competing
        ranking = sorted(
            ((who, badge.key(s)) for who, s in pool.items()),
            key=lambda item: (-item[1], item[0].lower()),
        )
        ranking = [(who, v) for who, v in ranking if v >= badge.minimum]
        if not ranking:
            continue
        winner = ranking[0][0]
        top_value = ranking[0][1]
        tie = [who for who, v in ranking if v == top_value]
        badges.append({
            "id": badge.id, "icon": badge.icon, "title": badge.title, "blurb": badge.blurb,
            "winner": winner if len(tie) == 1 else None, "winners": tie,
            "value": _fmt(top_value, badge.fmt),
            "ranking": [{"who": who, "value": _fmt(v, badge.fmt)} for who, v in ranking[:6]],
        })

    held: dict[str, list[dict]] = {who: [] for who in stats}
    for badge in badges:
        for who in badge["winners"]:
            held[who].append({"icon": badge["icon"], "title": badge["title"]})

    rows = {}
    for who, s in stats.items():
        competes = who in competing
        rows[who] = {
            "visible": s.games > 0,
            "competes": competes,
            "games": s.games,
            "hours": round(s.hours, 1),
            "value": round(s.value, 2),
            "unpriced": s.unpriced,
            "unplayed": s.unplayed,
            "exclusive": s.exclusive,
            "duplicated": s.shared_with_others,
            "wishes_open": s.wishes_open,
            "provides": len(s.provides),
            "provides_value": round(s.provides_value, 2),
            "borrows": len(s.borrows),
            "borrows_value": round(s.borrows_value, 2),
            "balance": round(s.provides_value - s.borrows_value, 2),
            "value_share": round(s.value / total_value, 3) if competes else 0.0,
            "games_share": round(s.games / total_games, 3) if competes else 0.0,
            "benefits": dict(sorted(s.benefits.items(), key=lambda kv: (-kv[1], kv[0]))),
            "lenders": dict(sorted(s.lenders.items(), key=lambda kv: (-kv[1], kv[0]))),
            "provides_games": [titles.get(a) or f"app {a}" for a in sorted(s.provides)[:12]],
            "borrows_games": [titles.get(a) or f"app {a}" for a in sorted(s.borrows)[:12]],
            "badges": held[who],
            "has_purchases": s.has_purchases,
            "gifts": s.gifts if s.has_purchases else None,
            "refunds": s.refunds if s.has_purchases else None,
        }
    return {
        "members": [who for who in members.values()],
        "min_games": MIN_GAMES,
        "currency": "USD",
        "rows": rows,
        "badges": badges,
        "purchases_members": [who for who in members.values() if stats.get(who) and stats[who].has_purchases],
    }

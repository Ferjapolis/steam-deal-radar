"""Web estática con el resumen del reporte: `index.html` + `data.json`."""

from __future__ import annotations

import json
import shutil
import socket
import webbrowser
from collections import Counter
from datetime import date
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ..analysis import VERDICT_ORDER, GameReport
from ..family import FamilyInsights

PAGE = Path(__file__).with_name("index.html")


def build_site(
    reports: list[GameReport],
    out_dir: Path,
    *,
    today: date,
    min_cut: int,
    source: str,
    details: dict[int, dict],
    reviews: dict[int, dict] | None = None,
    deck: dict[int, dict] | None = None,
    shops: dict[int, dict] | None = None,
    notice: str | None = None,
    family: FamilyInsights | None = None,
    history: dict | None = None,
    playtime: dict | None = None,
    engagement: dict | None = None,
    recommendations: dict | None = None,
    plan: dict | None = None,
    validation: dict | None = None,
    tax: dict | None = None,
    regional: dict[int, dict] | None = None,
    owned_hours: dict[int, dict[str, float]] | None = None,
    library_prices: dict | None = None,
    achievements: dict | None = None,
    fx: dict | None = None,
    purchases: dict | None = None,
    catalog: dict[int, dict] | None = None,
    dlc: dict[int, dict] | None = None,
    no_library: list[str] | None = None,
) -> Path:
    counts = Counter(r.verdict for r in reports)
    dlc = dlc or {}
    full = details
    details = {a: {k: v for k, v in (d or {}).items() if k != "dlc"} if d else d for a, d in details.items()}  # la lista de ids no la usa la página
    data = {
        "generated_on": f"{today:%d/%m/%Y}",
        "min_cut": min_cut,
        "source": source,
        "notice": notice,
        "summary": {v: counts[v] for v in VERDICT_ORDER if counts[v]},
        "family": _family_json(family),
        "history": history,
        "playtime": playtime,
        "engagement": engagement,
        "recommendations": recommendations,
        "plan": plan,
        "validation": validation,
        "tax": tax,
        "achievements": achievements,
        "no_library": no_library or [],  # integrantes de los que Steam no entrega la biblioteca (perfil privado)
        "fx": fx,
        "purchases": purchases,
        "library": _library_json(playtime, details, reviews or {}, shops or {}, family, library_prices or {}, reports, dlc),
        "games": [
            {
                "appid": r.appid,
                "title": r.title,
                "verdict": r.verdict,
                "reason": r.reason,
                "currency": r.currency,
                "regular": r.regular,
                "current_price": r.current_price,
                "current_cut": r.current_cut,
                "details": details.get(r.appid) or None,
                "dlc": dlc.get(r.appid),
                "dlc_of": _dlc_of(full.get(r.appid), full),
                "reviews": (reviews or {}).get(r.appid) or None,
                "deck": ((deck or {}).get(r.appid) or {}).get("category") or None,  # 1 no compatible, 2 jugable, 3 verificado
                "regional": (regional or {}).get(r.appid),  # precio de lista en Argentina contra lo que sugiere Valve
                "shops": _shops_json((shops or {}).get(r.appid), r.current_price),
                "catalog": _catalog_json((catalog or {}).get(r.appid), r.current_price, today),
                "at_low": _at_low(r),
                "family": _game_family(family, r.appid, (owned_hours or {}).get(r.appid)),
            }
            for r in reports
        ],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.copyfile(PAGE, out_dir / "index.html")
    return out_dir


def _library_json(playtime, details, reviews, shops, family, prices, reports, dlc=None) -> list[dict]:
    """El banco de juegos: cada juego de las bibliotecas con la misma forma que los de la wishlist,
    así la web usa una sola tarjeta y cruza fichas, precios y quién lo desea."""
    if not playtime:
        return []
    dlc = dlc or {}
    wished = {r.appid: r for r in reports}
    out = []
    for g in playtime.pop("library", []):
        appid = g["appid"]
        r = wished.get(appid)
        point = prices.get(appid)
        fam = _game_family(family, appid, g["hours"]) or {
            "wanted_by": [], "owned_by": g["owners"], "coverage": None, "owned_hours": g["hours"],
            "saga": None, "saga_owned": [], "saga_hours": 0, "score": 0,
        }
        fam["owned_by"], fam["owned_hours"] = g["owners"], g["hours"]
        d = details.get(appid) or None
        out.append({
            "appid": appid,
            "title": (d or {}).get("name") or g["title"],
            "verdict": "BIBLIOTECA",
            "reason": "",
            "currency": r.currency if r else (point.currency if point else "USD"),
            "regular": r.regular if r else (point.regular if point else None),
            "current_price": r.current_price if r else (point.price if point else None),
            "current_cut": r.current_cut if r else (point.cut if point else 0),
            "details": d,
            "dlc": dlc.get(appid),
            "dlc_of": _dlc_of(d, details),
            "reviews": reviews.get(appid) or None,
            "shops": _shops_json(shops.get(appid), r.current_price if r else (point.price if point else None)),
            "family": fam,
            "hours_total": round(sum(g["hours"].values()), 1),
            "wished": bool(fam["wanted_by"]),
        })
    return out


def _dlc_of(d: dict | None, details: dict[int, dict]) -> dict | None:
    """Si el juego es un DLC, de cuál: `{appid, title}` del juego base."""
    full = (d or {}).get("fullgame")
    if not d or d.get("type") != "dlc" or not full:
        return None
    return {"appid": full["appid"], "title": (details.get(full["appid"]) or {}).get("name") or full.get("name")}


def _at_low(r) -> bool:
    """Hoy está en su mínimo histórico (a 2% o menos). Con mínimos de EE. UU. el precio local ya viene
    trasladado por proporción (ver analyze_game); no se compara contra el precio en dólares de allá."""
    return bool(
        r.current_cut
        and r.low_price is not None
        and r.current_price is not None
        and r.current_price <= r.low_price * 1.02
    )


MIN_HOURS_FOR_VALUE = 1.0  # con menos de una hora típica el costo por hora no dice nada


def _catalog_json(row: dict | None, price: float | None, today: date) -> dict | None:
    """Lo que el catálogo público sabe de un juego y sirve para decidir: cuánto se juega de verdad (mediana de
    la comunidad, que no se infla con unos pocos que juegan cientos de horas), cuánto cuesta cada hora a este
    precio, qué tan popular es y cuánto hace que salió."""
    if not row:
        return None
    hours = None
    for key in ("median_playtime_min", "avg_playtime_min"):
        if row.get(key) and row[key] / 60 >= MIN_HOURS_FOR_VALUE:
            hours = round(row[key] / 60, 1)
            break
    released = row.get("release_date")
    out = {
        "hours": hours,
        "hours_avg": round(row["avg_playtime_min"] / 60, 1) if row.get("avg_playtime_min") else None,
        "per_hour": round(price / hours, 3) if price and hours and price > 0 else None,
        "owners": [row["owners_low"], row["owners_high"]] if row.get("owners_high") else None,
        "metacritic": row.get("metacritic") or None,
        "released": released.isoformat() if released else None,
        "age_years": round((today - released).days / 365.25, 1) if released and released <= today else None,
        "price_us": row.get("price"),
    }
    return out if any(v is not None for v in out.values()) else None


def _shops_json(shops: dict | None, steam_price: float | None) -> dict | None:
    """Mínimo histórico (GG.deals y CheapShark) y la mejor oferta fuera de Steam, si hay una."""
    if not shops or not (shops.get("deals") or shops.get("official_low")):
        return None
    others = [d for d in shops.get("deals", []) if not d["is_steam"]]
    best = others[0] if others else None  # vienen ordenadas por precio
    return {
        "lowest_ever": shops.get("lowest_ever"),
        "lowest_ever_at": shops.get("lowest_ever_at"),
        "official_low": shops.get("official_low"),  # GG.deals: solo tiendas oficiales
        "gg_url": shops.get("gg_url"),
        "best_other": best,
        "cheaper_than_steam": bool(best and steam_price is not None and best["price"] < steam_price - 0.005),
    }


def _family_json(family: FamilyInsights | None) -> dict | None:
    if family is None:
        return None
    return {
        "members": family.members,
        "has_library": family.has_library,
        "sagas": [
            {
                "name": s.name,
                "owned": s.owned,
                "hours": s.hours,
                "players": s.players,
                "wishlist": [{"appid": a, "title": t} for a, t in s.wishlist],
                "wanted_by": s.wanted_by,
            }
            for s in family.sagas
        ],
    }


def _game_family(family: FamilyInsights | None, appid: int, owned_hours: dict[str, float] | None = None) -> dict | None:
    game = family.games.get(appid) if family else None
    if game is None:
        return None
    return {
        "wanted_by": game.wanted_by,
        "owned_by": game.owned_by,
        "coverage": game.coverage,
        "owned_hours": owned_hours or {},  # horas de cada integrante que lo tiene
        "saga": game.saga,
        "saga_owned": game.saga_owned,
        "saga_hours": game.saga_hours,
        "score": game.score,
    }


def lan_addresses() -> list[str]:
    """IPv4 de esta máquina en la red local (sin loopback ni link-local)."""
    found: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    try:  # la IP de salida: no envía nada, solo elige la interfaz
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))
            found.add(probe.getsockname()[0])
    except OSError:
        pass
    return sorted(ip for ip in found if not ip.startswith(("127.", "169.254.")))


def serve(directory: Path, port: int, *, open_browser: bool = True, lan: bool = False) -> None:
    """Sirve `directory` hasta Ctrl+C: solo en esta máquina, o en toda la red local con `lan`."""
    handler = partial(SimpleHTTPRequestHandler, directory=str(directory))
    with ThreadingHTTPServer(("0.0.0.0" if lan else "127.0.0.1", port), handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Web en {url} (Ctrl+C para salir)")
        if lan:
            for ip in lan_addresses():
                print(f"  Desde otro dispositivo de la red: http://{ip}:{server.server_port}/")
            print("  Cualquiera en esa red puede ver el resumen (nombres, wishlists y horas).")
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

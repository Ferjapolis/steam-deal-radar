"""Genera una carpeta de DEMOSTRACIÓN con datos 100% inventados, para ver la web o sacar capturas sin tocar datos reales.

Los integrantes (Ana, Beto, Carla y Dani), sus SteamID (de mentira), bibliotecas, deseos, horas, compras y
precios son ficticios: usan títulos y appids reales de Steam solo para que se vean portadas y fichas, pero
nada de lo que pasa acá refleja a una persona ni a los juegos reales.

Uso:
    uv run python scripts/demo_data.py demo          # crea ./demo (base, family.toml y .env de mentira)
    cd demo && uv run --project .. deal-radar web    # la web con la demo, en http://127.0.0.1:9730

La carpeta `demo/` no se sube a git (agregarla al .gitignore si se crea dentro del repo).
"""

from __future__ import annotations

import json
import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from deal_radar.calendar import load_calendar  # noqa: E402
from deal_radar.db import Store, snapshot_key  # noqa: E402
from deal_radar.models import AppInfo, OwnedGame, PricePoint, WishlistItem  # noqa: E402
from deal_radar.purchases import Transaction  # noqa: E402

TODAY = date.today()
NOW = datetime.combine(TODAY, datetime.min.time()).replace(hour=16, minute=5)
CDN = "https://cdn.cloudflare.steamstatic.com/steam/apps/{}/header.jpg"
MEMBERS = [("76561190000000001", "Ana"), ("76561190000000002", "Beto"), ("76561190000000003", "Carla"), ("76561190000000004", "Dani")]

# (appid, título, precio de lista US$, géneros, modos, desarrollador, salida, metacritic, saga, reseñas (etiqueta, total, % positivo),
#  horas típicas, descuento típico de las ofertas, descripción)
GAMES = [
    (620, "Portal 2", 9.99, ["Acción", "Aventura"], "sp+coop", "Valve", "18 abr 2011", 95, "Portal", ("Extremadamente positivas", 330000, 98), 9, 75, "Rompecabezas en primera persona con portales y una campaña cooperativa."),
    (400, "Portal", 9.99, ["Acción"], "sp", "Valve", "10 oct 2007", 90, "Portal", ("Extremadamente positivas", 140000, 98), 3, 75, "El rompecabezas original: atravesar cámaras de pruebas con un arma de portales."),
    (550, "Left 4 Dead 2", 9.99, ["Acción"], "coop", "Valve", "17 nov 2009", 89, "Left 4 Dead", ("Muy positivas", 650000, 97), 14, 80, "Cuatro sobrevivientes contra hordas de infectados, en cooperativo."),
    (1145360, "Hades", 24.99, ["Acción", "Indie", "RPG"], "sp", "Supergiant Games", "17 sep 2020", 93, "Hades", ("Extremadamente positivas", 270000, 98), 22, 50, "Roguelike de acción: escapar del inframundo con combates veloces."),
    (413150, "Stardew Valley", 14.99, ["Indie", "RPG", "Simulación"], "sp+coop", "ConcernedApe", "26 feb 2016", 89, "Stardew Valley", ("Extremadamente positivas", 600000, 98), 55, 30, "Heredar una granja, cultivar, pescar, explorar cuevas y hacer amigos del pueblo."),
    (367520, "Hollow Knight", 14.99, ["Acción", "Aventura", "Indie"], "sp", "Team Cherry", "24 feb 2017", 87, "Hollow Knight", ("Extremadamente positivas", 330000, 97), 30, 50, "Aventura de acción en 2D por un reino subterráneo de insectos."),
    (504230, "Celeste", 19.99, ["Aventura", "Indie"], "sp", "Maddy Makes Games", "25 ene 2018", 92, "Celeste", ("Extremadamente positivas", 100000, 97), 9, 75, "Plataformas exigentes sobre escalar una montaña y enfrentar tus miedos."),
    (105600, "Terraria", 9.99, ["Acción", "Aventura", "Indie"], "sp+coop", "Re-Logic", "16 may 2011", 83, "Terraria", ("Extremadamente positivas", 1000000, 97), 40, 50, "Excavar, construir, combatir jefes y explorar un mundo generado al azar."),
    (1091500, "Cyberpunk 2077", 59.99, ["Acción", "RPG"], "sp", "CD PROJEKT RED", "10 dic 2020", 86, "Cyberpunk", ("Muy positivas", 650000, 85), 30, 65, "RPG de mundo abierto en una megaciudad obsesionada con el poder y la modificación corporal."),
    (1245620, "ELDEN RING", 59.99, ["Acción", "RPG"], "sp+multi", "FromSoftware", "24 feb 2022", 96, "Elden Ring", ("Muy positivas", 750000, 92), 60, 30, "Mundo abierto de fantasía oscura, con combates difíciles y jefes memorables."),
    (1086940, "Baldur's Gate 3", 59.99, ["Aventura", "RPG", "Estrategia"], "sp+coop", "Larian Studios", "3 ago 2023", 96, "Baldur's Gate", ("Extremadamente positivas", 600000, 97), 75, 15, "RPG por turnos basado en reglas de rol de mesa, solo o con amigos."),
    (646570, "Slay the Spire", 24.99, ["Estrategia", "Indie", "RPG"], "sp", "Mega Crit", "23 ene 2019", 89, "Slay the Spire", ("Extremadamente positivas", 150000, 97), 25, 50, "Juego de cartas roguelike: armar un mazo y ascender una torre."),
    (588650, "Dead Cells", 24.99, ["Acción", "Indie", "RPG"], "sp", "Motion Twin", "6 ago 2018", 89, "Dead Cells", ("Extremadamente positivas", 150000, 96), 18, 65, "Roguelite de acción en 2D con combates ágiles y un castillo que cambia."),
    (1794680, "Vampire Survivors", 4.99, ["Acción", "Indie"], "sp", "poncle", "20 oct 2022", 87, "Vampire Survivors", ("Extremadamente positivas", 190000, 98), 12, 25, "Sobrevivir a oleadas de monstruos mientras tu personaje se hace cada vez más fuerte."),
    (466560, "Northgard", 29.99, ["Estrategia", "Indie"], "sp+multi", "Shiro Games", "7 mar 2018", 78, "Northgard", ("Muy positivas", 50000, 90), 28, 75, "Estrategia en tiempo real: conducir un clan vikingo en una tierra inexplorada."),
    (553850, "HELLDIVERS 2", 39.99, ["Acción"], "multi", "Arrowhead Game Studios", "8 feb 2024", 82, "Helldivers", ("Mayormente positivas", 600000, 80), 40, 0, "Disparos cooperativos en tercera persona para defender la galaxia."),
    (1426210, "It Takes Two", 39.99, ["Acción", "Aventura"], "coop", "Hazelight Studios", "26 mar 2021", 88, "It Takes Two", ("Extremadamente positivas", 160000, 97), 14, 60, "Aventura pensada solo para dos jugadores: cada uno con su propio rol."),
    (632470, "Disco Elysium - The Final Cut", 39.99, ["RPG"], "sp", "ZA/UM", "15 oct 2019", 91, "Disco Elysium", ("Muy positivas", 140000, 94), 32, 75, "Un detective con amnesia, un caso, y un RPG donde casi todo se resuelve hablando."),
    (268910, "Cuphead", 19.99, ["Acción", "Indie"], "sp+coop", "Studio MDHR", "29 sep 2017", 86, "Cuphead", ("Muy positivas", 120000, 94), 11, 50, "Jefes difíciles con arte de dibujos animados de los años 30."),
    (427520, "Factorio", 35.0, ["Estrategia", "Simulación", "Indie"], "sp+multi", "Wube Software", "14 ago 2020", 90, "Factorio", ("Extremadamente positivas", 170000, 97), 90, 30, "Construir fábricas y automatizar todo hasta lanzar un cohete."),
    (294100, "RimWorld", 34.99, ["Estrategia", "Simulación", "Indie"], "sp", "Ludeon Studios", "17 oct 2018", 87, "RimWorld", ("Extremadamente positivas", 190000, 97), 80, 33, "Simulador de colonia con un narrador de historias que genera sucesos."),
    (322330, "Don't Starve Together", 14.99, ["Aventura", "Indie", "Simulación"], "multi", "Klei Entertainment", "21 abr 2016", 82, "Don't Starve", ("Muy positivas", 330000, 95), 45, 75, "Sobrevivir en un mundo hostil, ahora con amigos."),
    (632360, "Risk of Rain 2", 24.99, ["Acción", "Indie"], "sp+coop", "Hopoo Games", "11 ago 2020", 85, "Risk of Rain", ("Muy positivas", 200000, 95), 25, 50, "Disparos roguelike en tercera persona con objetos que se acumulan."),
    (892970, "Valheim", 19.99, ["Aventura", "Indie", "Simulación"], "coop", "Iron Gate AB", "2 feb 2021", 80, "Valheim", ("Muy positivas", 330000, 95), 40, 33, "Supervivencia cooperativa en un purgatorio vikingo generado al azar."),
    (526870, "Satisfactory", 39.99, ["Aventura", "Simulación", "Estrategia"], "sp+coop", "Coffee Stain Studios", "8 sep 2020", 88, "Satisfactory", ("Muy positivas", 150000, 97), 70, 30, "Construir fábricas en primera persona sobre un planeta alienígena."),
    (1966720, "Lethal Company", 9.99, ["Acción", "Indie"], "coop", "Zeekerss", "23 oct 2023", 84, "Lethal Company", ("Muy positivas", 250000, 97), 15, 25, "Recolectar chatarra en lunas peligrosas, en cooperativo."),
    (220, "Half-Life 2", 9.99, ["Acción"], "sp", "Valve", "16 nov 2004", 96, "Half-Life", ("Extremadamente positivas", 150000, 98), 13, 75, "Un clásico de disparos que redefinió la física y la narrativa en los shooters."),
]
NO_SHARE = {553850, 1966720}
DLC = {466560: [(9000001, "Northgard - Gardariki, Clan del Hipogrifo", "Northgard - Gardariki, Clan of the Hippogriff"),
                (9000002, "Northgard - Svardilfari, Clan del Caballo", "Northgard - Svardilfari, Clan of the Horse"),
                (9000003, "Northgard - Sváfnir, Clan del Dragón", "Northgard - Sváfnir, Clan of the Dragon")]}

# minutos jugados por integrante; deseos por integrante en orden de prioridad
OWN = {
    620: {"Ana": 1450, "Beto": 620}, 400: {"Ana": 190}, 550: {"Beto": 5200, "Dani": 2300, "Ana": 400},
    1145360: {"Carla": 3800}, 413150: {"Ana": 9100, "Carla": 4200, "Beto": 800}, 367520: {"Dani": 2900},
    504230: {"Carla": 700}, 105600: {"Beto": 7300, "Dani": 4100}, 1245620: {"Dani": 6200}, 1086940: {"Beto": 9800},
    646570: {"Carla": 2400, "Ana": 150}, 1794680: {"Beto": 1900}, 466560: {"Ana": 3100, "Beto": 1200},
    1426210: {"Ana": 900, "Carla": 880}, 268910: {"Dani": 600}, 427520: {"Beto": 4100}, 294100: {"Dani": 3300},
    322330: {"Carla": 2100, "Ana": 1500}, 632360: {"Beto": 1700, "Dani": 1300}, 1966720: {"Dani": 900}, 220: {"Ana": 1000},
}
WISH = {
    "Ana": [1145360, 892970, 1091500, 367520, 1086940, 632470, 294100, 632360, 1966720, 1794680],
    "Beto": [1091500, 892970, 553850, 1145360, 1245620, 646570, 294100, 268910, 526870, 1966720],
    "Carla": [892970, 1145360, 553850, 588650, 632470, 1086940, 105600, 367520, 1966720, 620],
    "Dani": [553850, 1091500, 892970, 1145360, 588650, 526870, 427520, 504230, 1426210, 413150],
}
GIFTS = [("Dani", "Celeste", "Carla", 504230), ("Ana", "Vampire Survivors", "Beto", 1794680)]  # (quién regala, título, a quién, appid)
SALE_OFFSET = {1091500: 66, 1145360: 50, 367520: 50, 892970: 33, 632470: 75, 553850: 25, 588650: 65, 1086940: 0, 1245620: 0, 294100: 33}


def categories(mode: str, appid: int) -> list[str]:
    cats = {"sp": ["Un jugador"], "sp+coop": ["Un jugador", "Multijugador", "Cooperativo", "Cooperativo en línea"],
            "sp+multi": ["Un jugador", "Multijugador", "JcJ"], "coop": ["Multijugador", "Cooperativo", "Cooperativo en línea"],
            "multi": ["Multijugador", "JcJ", "Cooperativo en línea"]}[mode]
    cats = cats + ["Logros de Steam", "Cromos de Steam"]
    return cats if appid in NO_SHARE else cats + ["Préstamo familiar"]


def snap(cut: int) -> int:
    return max(10, round(cut / 5) * 5)


def build(folder: Path) -> None:
    rng = random.Random(2026)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "data").mkdir(exist_ok=True)
    db_path = folder / "data" / "demo.duckdb"
    for stale in (db_path, Path(str(db_path) + ".wal")):
        if stale.exists():
            stale.unlink()
    events = [e for e in load_calendar(ROOT / "data" / "sales_calendar.csv") if e.kind == "seasonal" and date(2023, 1, 1) <= e.start <= TODAY]
    store = Store(db_path)
    members = dict(MEMBERS)
    by_name = {n: s for s, n in MEMBERS}
    games = {g[0]: g for g in GAMES}
    titles = {g[0]: g[1] for g in GAMES}
    store.sync_members(MEMBERS)

    # --- fichas, reseñas, sagas y catálogo público (todo inventado) ---
    for appid, title, price, genres, mode, dev, released, meta, saga, rev, hours, depth, text in GAMES:
        details = {"name": title, "description": text, "image": CDN.format(appid), "genres": genres, "categories": categories(mode, appid),
                   "developers": [dev], "release_date": released, "coming_soon": False, "metacritic": meta, "is_free": False,
                   "type": "game", "dlc": [d[0] for d in DLC.get(appid, [])], "fullgame": None}
        store.save_details(appid, details)
        store.save_app_info(appid, AppInfo(title, saga, dev))
        label, total, pct = rev
        store.save_external(appid, "reviews", {"label": label, "total": total, "percent": pct}, NOW)
        store.con.execute(
            "INSERT INTO dataset_catalog (appid, source, name, price, owners_low, owners_high, metacritic, positive, negative, "
            "median_playtime_min, avg_playtime_min, genres, categories) VALUES (?, 'huggingface-fronkon', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [appid, title, price, 200000 * (1 + appid % 7), 500000 * (1 + appid % 7), meta, int(total * pct / 100), int(total * (100 - pct) / 100),
             int(hours * 60 * 0.7), int(hours * 60 * 1.6), json.dumps(genres, ensure_ascii=False), json.dumps(categories(mode, appid), ensure_ascii=False)])
    for base, items in DLC.items():
        for appid, name_es, name_en in items:
            store.save_details(appid, {"name": name_es, "description": "", "image": None, "genres": [], "categories": [], "developers": [],
                                       "release_date": "", "coming_soon": False, "metacritic": None, "is_free": False, "type": "dlc",
                                       "dlc": [], "fullgame": {"appid": base, "name": titles[base]}})
            store.save_external(appid, "dlc_names", {"name": name_en, "parent": base}, NOW)

    # --- historial de precios: ofertas estacionales pasadas y la de hoy (Winter Sale 2026 sigue activa) ---
    lows: dict[int, tuple[float, datetime]] = {}
    for appid, title, price, *_rest in GAMES:
        depth = games[appid][11]
        points = [PricePoint(datetime(2025, 5, 20), price, price, 0)]
        best = (price, datetime(2025, 5, 20))
        for ev in (e for e in events if e.start >= date(2025, 5, 20)):
            if depth == 0 or rng.random() < 0.15:
                continue
            cut = snap(depth + rng.choice([-10, 0, 0, 10]))
            sale = round(price * (1 - cut / 100), 2)
            start = datetime.combine(ev.start, datetime.min.time()) + timedelta(hours=18)
            end = datetime.combine(ev.end, datetime.min.time()) + timedelta(hours=18)
            if end > NOW:  # la oferta de hoy sigue vigente
                cut = SALE_OFFSET.get(appid, snap(depth))
                sale = round(price * (1 - cut / 100), 2)
                if cut:
                    points.append(PricePoint(start, sale, price, cut))
            else:
                points += [PricePoint(start, sale, price, cut), PricePoint(end, price, price, 0)]
            if sale < best[0] and start <= NOW:
                best = (sale, start)
        store.insert_history(snapshot_key(appid), points)
        lows[appid] = (round(best[0] * rng.choice([0.9, 1.0, 1.0]), 2), best[1])
    for appid, (low, at) in lows.items():
        if appid % 3 == 0:  # mínimo histórico y una tienda alternativa más barata en algunos
            price = games[appid][2]
            deals = [{"store": "Steam", "is_steam": True, "price": price, "retail": price, "cut": 0, "deal_id": f"demo{appid}"},
                     {"store": "GOG", "is_steam": False, "price": round(price * 0.8, 2), "retail": price, "cut": 20, "deal_id": f"demo{appid}g"}]
            store.save_external(appid, "cheapshark", {"game_id": str(appid), "lowest_ever": low, "lowest_ever_at": int(at.timestamp()),
                                                      "deals": sorted(deals, key=lambda d: d["price"])}, NOW)

    # --- wishlists, bibliotecas y corridas de sync (tres fotos para ver la evolución) ---
    runs = [NOW - timedelta(days=d) for d in (63, 49, 35, 21, 14, 7, 2)] + [NOW]
    for run in runs:
        store.begin_run(run)
    snaps = [(NOW - timedelta(days=69), 0.55, 2), (NOW - timedelta(days=34), 0.8, 1), (NOW - timedelta(days=1), 1.0, 0)]
    union: dict[int, int] = {}
    for step, (when, scale, drop) in enumerate(snaps):
        for name, wished in WISH.items():
            steamid = by_name[name]
            current = wished[: len(wished) - drop] + ([504230] if step == 1 and name == "Carla" and 504230 not in wished else [])
            added = [WishlistItem(a, i + 1, datetime(2024, 1, 10) + timedelta(days=rng.randint(0, 900))) for i, a in enumerate(current)]
            store.replace_member_wishlist(steamid, added, when)
            if step == len(snaps) - 1:
                for item in added:
                    union.setdefault(item.appid, item.priority)
            owned = [(a, mins.get(name)) for a, mins in OWN.items() if name in mins]
            owned = owned[: len(owned) - drop]
            store.replace_member_library(steamid, [
                OwnedGame(a, titles[a], int(m * scale), int(m * 0.02 * rng.random()) if scale == 1.0 else 0,
                          NOW - timedelta(days=rng.randint(1, 120))) for a, m in owned], when)
    store.replace_wishlist([WishlistItem(a, p, None) for a, p in sorted(union.items(), key=lambda kv: kv[1])])
    for appid, title in titles.items():  # el título se guarda cuando la fila del juego ya existe
        store.save_title(appid, title)

    # --- compras ---
    sales = [(e.start, e.end) for e in events if e.end < TODAY]
    for name, steamid in ((n, s) for s, n in MEMBERS):
        txs: list[Transaction] = []

        def buy(title: str, price: float, when: date, cut: int | None, kind="purchase", raw="Compra", pay=None, currency="USD") -> None:
            total = round(price * (1 - (cut or 0) / 100), 2) if currency == "USD" else price
            pay = pay or rng.choice(["cartera", "cartera", "tarjeta"])
            txs.append(Transaction(when, when.isoformat(), (title,), kind, raw, total, currency, pay,
                                   -total if pay == "cartera" and kind == "purchase" else None,
                                   price if cut and currency == "USD" else None, cut or None))

        for appid, mins in OWN.items():
            if name not in mins or any(g[1] == titles[appid] and g[2] == name for g in GIFTS):
                continue
            ev = rng.choice(sales)
            late = max(ev[0], date(2023, 1, 1))
            if rng.random() < 0.7:
                when, cut = late + timedelta(days=rng.randint(0, 5)), snap(games[appid][11] + rng.choice([-10, 0, 10])) if games[appid][11] else 0
            else:
                when, cut = date(2023, 1, 1) + timedelta(days=rng.randint(0, 1400)), rng.choice([0, 0, 25])
            buy(titles[appid], games[appid][2], min(when, TODAY - timedelta(days=3)), cut)
        for giver, title, _to, appid in GIFTS:
            if giver == name:
                buy(title, games[appid][2], date(2025, 12, 24), 0, "gift", "Regalo", "tarjeta")
        if name == "Ana":
            buy("Northgard - Gardariki", 4.99, date(2025, 6, 28), 40)
            buy("Portal", 1899.0, date(2022, 11, 20), None, currency="ARS")
        if name == "Beto":
            buy("Northgard - Svardilfari", 4.99, date(2025, 12, 20), 50)
        if name == "Carla":
            buy("Dead Cells", games[588650][2], date(2026, 3, 20), 65)
            refund = txs[-1]
            txs.append(Transaction(date(2026, 3, 27), "2026-03-27", refund.items, "refund", "Reembolso", refund.total, "USD", refund.payment, None, None, None))
        store.replace_purchases(steamid, sorted(txs, key=lambda t: t.day))
    store.close()

    # --- archivos de configuración de la demo ---
    (folder / "family.toml").write_text("".join(f'[[member]]\nname = "{n}"\nsteamid = "{s}"\n\n' for s, n in MEMBERS), encoding="utf-8")
    (folder / ".env").write_text(
        f"COUNTRY=AR\nDB_PATH=data/demo.duckdb\nFAMILY_PATH=family.toml\nCALENDAR_PATH={(ROOT / 'data' / 'sales_calendar.csv').as_posix()}\n", encoding="utf-8")
    rates = {k: {"buy": v - 20, "sell": v, "at": NOW.isoformat()} for k, v in
             {"bolsa": 1450.0, "tarjeta": 1690.0, "oficial": 1410.0, "contadoconliqui": 1480.0, "blue": 1465.0, "mayorista": 1385.0, "cripto": 1470.0}.items()}
    (folder / "data" / "fx.json").write_text(json.dumps({"fetched_at": datetime.now().isoformat(timespec="seconds"), "rates": rates}), encoding="utf-8")
    print(f"Demo lista en {folder.resolve()} ({len(GAMES)} juegos, {len(MEMBERS)} integrantes inventados).")


if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "demo"))

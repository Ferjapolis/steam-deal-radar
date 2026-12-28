from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from types import SimpleNamespace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
from rich.console import Console

from .analysis import GameReport, analyze_game, apply_deck, sort_reports
from .calendar import load_calendar, upcoming
from .config import Settings
from .family import FamilyInsights, build_family
from .history import build_history
from .pdf import build_print_html, render_pdf
from .playtime import build_playtime
from .argentina import regional, tax_payload, with_pesos
from .backtest import run_backtest
from .budget import build_budget, build_plan
from .purchases import hours_per_money, load_json, normalize_title, read_history, summarize
from .purchases_import import clean, purchases_dir, read_gifts_to, set_gift_recipient, to_doc, write_doc
from .achievements import build_achievements
from .fx import KINDS as FX_KINDS, LABELS as FX_LABELS, fx_payload, get_rates, load_history, utcnow
from .purchases_fx import attribute_gifts, games_table, rate_on, title_index, to_pesos, web_payload
from .invested import build_investment, render_page
from .webapp import WebApp, serve_app
from .cheapshark import fetch_game, fetch_stores, lookup_game
from .ggdeals import BATCH as GGDEALS_BATCH, GGDealsError, fetch_batch as fetch_ggdeals_batch
from .db import Store, snapshot_key
from .dlc import annotate_games, build_dlc_map
from . import http as http_mod
from .http import make_client
from .itad import ItadClient
from .report import default_csv_path, render_calendar, render_reports, write_csv
from .deck import fetch_deck
from .engagement import build_engagement
from .recommend import MIN_RATIO, MIN_REVIEWS, build_backlog, build_recommendations, discovery_pool
from .steam import (
    INFO_BATCH,
    PRICE_BATCH,
    WishlistUnavailable,
    fetch_app_info,
    fetch_details,
    fetch_names,
    fetch_owned_games,
    fetch_player_achievements,
    fetch_prices,
    fetch_reviews,
    fetch_tag_names,
    fetch_tags,
    fetch_wishlist,
)
from .web import build_site

console = Console()

SNAPSHOT_NOTICE = (
    "Fuente provisional (tienda de Steam): el mínimo histórico sale de CheapShark (cualquier tienda, "
    "US$), y las proyecciones solo usan las estacionales en las que corriste sync."
)


def cmd_sync(settings: Settings, args: argparse.Namespace) -> int:
    settings.require_sync()
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    store = Store(settings.db_path)
    try:
        store.begin_run(now)
        with make_client() as http:
            if not _sync_family(store, http, settings, now):
                return 1
            _sync_purchases(store, settings)

            if not settings.itad_api_key:
                _sync_store_prices(store, http, settings.country, now, force=args.full)
                _sync_details(store, http, settings.country, now, force=args.full)
                _sync_dlc(store, http, settings.country, now, force=args.full)
                _sync_external(store, http, settings.country, now, settings.ggdeals_api_key)
                _sync_achievements(store, http, settings, now)
                _sync_datasets(store, settings)
                return 0

            itad = ItadClient(settings.itad_api_key, http)
            pending = store.appids_pending_lookup()
            if pending:
                try:
                    with console.status(f"Buscando {len(pending)} juegos en IsThereAnyDeal..."):
                        for appid in pending:
                            store.save_lookup(appid, itad.lookup_steam_app(appid))
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code not in (401, 403):
                        raise
                    console.print(
                        "[red]IsThereAnyDeal rechazó ITAD_API_KEY (error "
                        f"{exc.response.status_code}). Si no tenés una clave de ITAD, dejala vacía; "
                        "la clave de Steam va en STEAM_API_KEY.[/]"
                    )
                    return 1

            games = [g for g in store.wishlist_games() if g.itad_id]
            missing = len(store.wishlist_games()) - len(games)
            new_points = 0
            with console.status("Bajando historial de precios...") as status:
                for i, game in enumerate(games, 1):
                    status.update(f"Historial {i}/{len(games)}: {game.title}")
                    last = store.last_history_ts(game.itad_id)
                    if last and not args.full:
                        # pequeño solapamiento; los duplicados se ignoran por PK
                        since = (last - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
                    else:
                        since = settings.history_since
                    points = itad.steam_price_history(game.itad_id, settings.country, since)
                    new_points += store.insert_history(game.itad_id, points)
        console.print(
            f"Historial actualizado: [bold]{len(games)}[/] juegos, {new_points} cambios de precio nuevos."
        )
        if missing:
            console.print(f"[yellow]{missing} juego(s) no se encontraron en IsThereAnyDeal.[/]")
        with make_client() as http:
            _sync_details(store, http, settings.country, now, force=args.full)
            _sync_dlc(store, http, settings.country, now, force=args.full)
            _sync_external(store, http, settings.country, now, settings.ggdeals_api_key)
            _sync_achievements(store, http, settings, now)
        _sync_datasets(store, settings)
        return 0
    finally:
        store.close()


def _sync_family(store: Store, http: httpx.Client, settings: Settings, now: datetime) -> bool:
    """Wishlist y biblioteca de cada integrante; la wishlist conjunta es la que se analiza."""
    members = settings.members()
    store.sync_members([(m.steamid, m.name) for m in members])
    for m in members:
        try:
            items = fetch_wishlist(http, m.steamid)
        except WishlistUnavailable as exc:
            console.print(f"[yellow]{m.name}: {exc} Se conserva lo guardado antes.[/]")
            continue
        store.replace_member_wishlist(m.steamid, items, now)
        console.print(f"Wishlist de {m.name}: [bold]{len(items)}[/] juegos.")

    wishlist = store.union_wishlist()
    if not wishlist:
        console.print("[red]Ninguna wishlist disponible: revisá la privacidad de los perfiles.[/]")
        return False
    store.replace_wishlist(wishlist)
    if len(members) > 1:
        console.print(f"Wishlist conjunta: [bold]{len(wishlist)}[/] juegos.")

    if settings.steam_api_key:
        for m in members:
            try:
                owned = fetch_owned_games(http, settings.steam_api_key, m.steamid)
            except httpx.HTTPError as exc:
                console.print(f"[yellow]{m.name}: no pude leer su biblioteca ({exc}).[/]")
                continue
            if owned is None:
                console.print(f"[yellow]{m.name}: biblioteca oculta (Privacidad > Detalles del juego: Público).[/]")
                continue
            store.replace_member_library(m.steamid, owned, now)
            console.print(f"Biblioteca de {m.name}: [bold]{len(owned)}[/] juegos.")
    elif settings.family_path.exists():
        console.print("[yellow]Sin STEAM_API_KEY: no sé qué juegos ya tienen; no habrá análisis de sagas.[/]")

    _sync_app_info(store, http, settings.country, {i.appid for i in wishlist})
    return True


def _sync_app_info(store: Store, http: httpx.Client, country: str, wishlist: set[int]) -> None:
    """Franquicia y nombre de lo que está en wishlists y bibliotecas (para detectar sagas)."""
    wanted = set(wishlist)
    for lib in store.member_libraries().values():
        wanted |= set(lib)
    known = store.app_infos()
    pending = sorted(wanted - set(known))
    if not pending:
        return
    console.print(f"[dim]Datos de sagas: {len(wanted) - len(pending)} juegos ya estaban guardados; se piden {len(pending)}.[/]")
    with console.status(f"Datos de {len(pending)} juegos..."):
        for i in range(0, len(pending), INFO_BATCH):
            batch = pending[i : i + INFO_BATCH]
            try:
                infos = fetch_app_info(http, batch, country)
            except httpx.HTTPError:
                console.print("[yellow]Steam cortó las consultas; los datos de sagas faltantes se piden en el próximo sync.[/]")
                return
            for appid in batch:  # cada lote se guarda apenas llega: si se corta, no se repite lo ya traído
                store.save_app_info(appid, infos.get(appid))


PRICE_CHECK = "price_check"  # external_data: cuándo se consultó el precio de cada juego y si tenía
PRICE_MAX_AGE = timedelta(hours=12)  # un precio ya guardado hace menos de esto no se vuelve a pedir
NO_PRICE_MAX_AGE = timedelta(days=3)  # los gratis, sin lanzar o no vendidos en tu país cambian poco
DETAILS_UPCOMING_MAX_AGE = timedelta(days=3)  # la ficha de un juego sin lanzar todavía cambia


def _stale_prices(store: Store, appids: list[int], now: datetime, force: bool) -> list[int]:
    """Juegos cuyo precio vale la pena volver a pedir: nunca consultados o con la consulta vencida."""
    if force:
        return list(appids)
    checks = store.external(PRICE_CHECK)
    pending = []
    for appid in appids:
        saved = checks.get(appid)
        if saved is None:
            pending.append(appid)
            continue
        data, at = saved
        if now - at >= (PRICE_MAX_AGE if data.get("priced") else NO_PRICE_MAX_AGE):
            pending.append(appid)
    return pending


def _sync_store_prices(store: Store, http: httpx.Client, country: str, now: datetime, force: bool = False) -> None:
    """Fuente provisional sin ITAD: guarda una foto del precio actual de la tienda.
    Solo pide los juegos sin precio reciente; se recuerda también cuáles no tienen precio."""
    console.print("[yellow]Sin ITAD_API_KEY: guardo el precio actual de la tienda de Steam.[/]")
    appids = _catalog_appids(store)
    pending = _stale_prices(store, appids, now, force)
    if not pending:
        console.print(f"Precios al día: los {len(appids)} juegos se consultaron hace poco (no se pidió nada).")
        return
    saved = 0
    with console.status("Consultando precios...") as status:
        for i in range(0, len(pending), PRICE_BATCH):
            batch = pending[i : i + PRICE_BATCH]
            status.update(f"Precios {min(i + PRICE_BATCH, len(pending))}/{len(pending)}")
            try:
                prices = fetch_prices(http, batch, country)
            except httpx.HTTPError:
                console.print("[yellow]Steam cortó las consultas; los precios que faltan se piden en el próximo sync.[/]")
                break
            for appid, point in prices.items():
                store.insert_history(snapshot_key(appid), [point])
            for appid in batch:
                store.save_external(appid, PRICE_CHECK, {"priced": appid in prices}, now)
            saved += len(prices)
    console.print(f"Precios guardados: [bold]{saved}[/] ({len(pending)} consultados, {len(appids) - len(pending)} ya estaban al día).")


CATALOG_DETAILS_PER_SYNC = 150  # fichas de juegos que solo están en bibliotecas, por sync
DLC_REFRESH_PER_SYNC = 150  # fichas viejas que se piden de nuevo para traer su lista de DLC, por sync


def _catalog_appids(store: Store) -> list[int]:
    """El banco de juegos: wishlists (primero) y bibliotecas del grupo, sin repetir."""
    appids = [g.appid for g in store.wishlist_games()]
    seen = set(appids)
    for lib in store.member_libraries().values():
        for appid in sorted(lib):
            if appid not in seen:
                seen.add(appid)
                appids.append(appid)
    return appids


def _details_stale(saved: dict, now: datetime, force: bool) -> bool:
    """Una ficha de un juego sin lanzar se renueva cada tanto, no en cada sync."""
    if not saved.get("coming_soon"):
        return False
    try:
        age = now - datetime.fromisoformat(saved["fetched_at"])
    except (KeyError, TypeError, ValueError):
        return True  # sin fecha de consulta (fichas viejas): se pide una vez y queda fechada
    return force or age >= DETAILS_UPCOMING_MAX_AGE


def _sync_details(store: Store, http: httpx.Client, country: str, now: datetime, force: bool = False) -> None:
    """Baja la ficha (portada, descripción, géneros...) de los juegos que no la tienen.
    Las de juegos sin lanzar se renuevan cada pocos días porque todavía cambian."""
    known = store.details()
    wishlist = store.wishlist_games()
    pending = [g.appid for g in wishlist if g.appid not in known or _details_stale(known[g.appid], now, force)]
    titled = {g.appid: g.title for g in wishlist}
    rest = [a for a in _catalog_appids(store) if a not in titled and a not in known]
    pending += rest[:CATALOG_DETAILS_PER_SYNC]  # la biblioteca se completa en varios syncs
    # las fichas guardadas antes de que existiera la lista de DLC se vuelven a pedir de a poco (bibliotecas primero)
    owned = [a for lib in store.member_libraries().values() for a in sorted(lib)]
    legacy = [a for a in dict.fromkeys(owned + [g.appid for g in wishlist])
              if known.get(a) and "dlc" not in known[a] and a not in pending]
    pending += legacy[:DLC_REFRESH_PER_SYNC]
    if not pending:
        return
    saved = 0
    with console.status("Bajando fichas...") as status:
        for i, appid in enumerate(pending, 1):
            status.update(f"Ficha {i}/{len(pending)}")
            game = SimpleNamespace(appid=appid, title=titled.get(appid))
            try:
                details = fetch_details(http, game.appid, country)
            except httpx.HTTPError:
                console.print("[yellow]Steam cortó las consultas; las fichas que faltan se piden en el próximo sync.[/]")
                break
            store.save_details(game.appid, {**details, "fetched_at": now.isoformat(timespec="seconds")} if details else details)
            saved += 1
            if not game.title and details.get("name"):
                store.save_title(game.appid, details["name"])
    left = len(rest) - CATALOG_DETAILS_PER_SYNC
    console.print(
        f"Fichas actualizadas: [bold]{saved}[/] de {len(pending)}"
        + (f" ({left} juegos de bibliotecas pendientes para el próximo sync)." if left > 0 else ".")
    )


DLC_NAMES = "dlc_names"  # external_data: nombre en inglés de cada DLC y de qué juego es


def _sync_dlc(store: Store, http: httpx.Client, country: str, now: datetime, force: bool = False) -> None:
    """Nombre (en inglés, como los pone el historial de compras) de los DLC que listan las fichas de los juegos.
    Solo se piden los que todavía no se conocen; los que Steam ya no vende quedan anotados sin nombre."""
    parents = {child: base for base, d in store.details().items() for child in (d or {}).get("dlc") or []}
    known = store.external(DLC_NAMES)
    pending = [a for a in parents if force or a not in known]
    if not pending:
        return
    saved = 0
    with console.status("Bajando nombres de DLC...") as status:
        for i in range(0, len(pending), INFO_BATCH):
            batch = pending[i : i + INFO_BATCH]
            status.update(f"DLC {i + len(batch)}/{len(pending)}")
            try:
                names = fetch_names(http, batch, country)
            except httpx.HTTPError:
                console.print("[yellow]Steam cortó las consultas; los DLC que faltan se piden en el próximo sync.[/]")
                break
            for appid in batch:
                store.save_external(appid, DLC_NAMES, {"name": names.get(appid), "parent": parents[appid]}, now)
            saved += len(batch)
    console.print(f"Nombres de DLC: [bold]{saved}[/] de {len(pending)} ({len(parents) - len(pending)} ya estaban).")


REVIEWS_MAX_AGE = timedelta(days=7)
DECK_MAX_AGE = timedelta(days=30)  # la calificación de Steam Deck casi no cambia
TAGS_MAX_AGE = timedelta(days=30)  # las etiquetas de usuario se mueven despacio
TAG_NAMES = 0  # appid reservado para guardar el nombre de cada etiqueta
DECK_PER_SYNC = 300  # consultas por sync (es de a un juego); el resto queda para el próximo
DECK_PAUSE = 0.4
ACHIEVEMENTS_MAX_AGE = timedelta(days=14)  # los logros de lo que se jugó hace poco se piden de nuevo cada día
ACHIEVEMENTS_PER_SYNC = 250  # consultas por sync (una por integrante y juego); el resto queda para el próximo
ACHIEVEMENTS_PAUSE = 0.2
GGDEALS_MAX_AGE = timedelta(days=7)
DEALS_MAX_AGE = timedelta(hours=20)
# CheapShark bloquea por exceso de consultas: se pide de a una por segundo, con un presupuesto
# por día (se descuenta entre todos los syncs del día) y, si bloquea, no se insiste por un rato.
# Los que faltan o están más viejos van primero, así la lista se completa en varios días.
CHEAPSHARK_CALLS_PER_DAY = 300
CHEAPSHARK_PAUSE = 1.0
CHEAPSHARK_BLOCK_WAIT = timedelta(hours=2)
BUDGET_SOURCE = "cheapshark_budget"  # fila de external_data con appid 0: {"day", "calls", "blocked_until"}


def _cheapshark_budget(store: Store, now: datetime) -> dict:
    """Consultas ya gastadas hoy y, si CheapShark bloqueó hace poco, hasta cuándo no insistir."""
    saved = store.external(BUDGET_SOURCE).get(0)
    state = saved[0] if saved else {}
    if state.get("day") != now.date().isoformat():
        state = {"day": now.date().isoformat(), "calls": 0, "blocked_until": state.get("blocked_until")}
    return state


def _sync_achievements(store: Store, http: httpx.Client, settings: Settings, now: datetime) -> None:
    """Logros de Steam de cada integrante en los juegos que jugó (con logros según la ficha): una consulta por par."""
    if not settings.steam_api_key:
        return
    details = store.details()
    has_achievements = {a for a, d in details.items() if any("logros" in str(c).lower() or "achievements" in str(c).lower() for c in d.get("categories", []))}
    known = store.steam_achievements()
    pending = []
    for steamid, appid, _, minutes, minutes_2w, _ in store.member_playtime():
        if not minutes or appid not in has_achievements:
            continue
        seen = known.get((steamid, appid))
        age = now - seen[2] if seen else None
        if seen is None or age >= ACHIEVEMENTS_MAX_AGE or (minutes_2w and age >= timedelta(days=1)):
            pending.append((seen[2] if seen else datetime.min, steamid, appid))
    if not pending:
        return
    pending.sort()  # primero los que nunca se pidieron
    batch, saved, hidden = pending[:ACHIEVEMENTS_PER_SYNC], 0, set()
    try:
        with console.status("Consultando logros de Steam...") as status:
            for _, steamid, appid in batch:
                if steamid in hidden:
                    continue
                status.update(f"Logros {saved}/{len(batch)}")
                result = fetch_player_achievements(http, settings.steam_api_key, steamid, appid)
                if result is None:  # perfil que no muestra sus estadísticas: no se insiste con ese integrante
                    hidden.add(steamid)
                    continue
                store.save_steam_achievements(steamid, appid, result[0], result[1], now)
                saved += 1
                http_mod._sleep(ACHIEVEMENTS_PAUSE)
    except httpx.HTTPError:
        console.print("[yellow]Steam cortó las consultas de logros; se piden en el próximo sync.[/]")
    if hidden:
        names = store.members()
        console.print(f"[yellow]Logros: {', '.join(names.get(h, h) for h in hidden)} no muestra sus estadísticas (Privacidad > Detalles del juego: Público).[/]")
    left = len(pending) - saved
    console.print(f"Logros de Steam: [bold]{saved}[/] consultas" + (f" ({left} pendientes para el próximo sync)." if left else "."))


def _sync_deck(store: Store, http: httpx.Client, now: datetime) -> None:
    """Compatibilidad con Steam Deck de los juegos de la lista de deseos: una consulta por juego, cada 30 días."""
    appids = [g.appid for g in store.wishlist_games()]
    known = store.external("deck")
    pending = [a for a in appids if a not in known or now - known[a][1] >= DECK_MAX_AGE]
    if not pending:
        return
    pending.sort(key=lambda a: known[a][1] if a in known else datetime.min)  # primero los que nunca se pidieron
    batch, saved = pending[:DECK_PER_SYNC], 0
    try:
        with console.status("Consultando Steam Deck...") as status:
            for appid in batch:
                status.update(f"Steam Deck {saved}/{len(batch)}")
                store.save_external(appid, "deck", fetch_deck(http, appid), now)
                saved += 1
                http_mod._sleep(DECK_PAUSE)
    except httpx.HTTPError:
        console.print("[yellow]Steam cortó las consultas de Steam Deck; se piden en el próximo sync.[/]")
    left = len(pending) - saved
    console.print(f"Steam Deck: [bold]{saved}[/] juegos consultados" + (f" ({left} pendientes para el próximo sync)." if left else "."))


def _discovery_pool(store: Store) -> dict[int, dict]:
    """Los mejor reseñados del catálogo público que no están en la lista de deseos ni en ninguna biblioteca."""
    catalog = store.discovery_catalog(MIN_REVIEWS, MIN_RATIO)
    if not catalog:
        return {}
    taken = {g.appid for g in store.wishlist_games()} | {a for lib in store.member_libraries().values() for a in lib}
    return discovery_pool(catalog, taken)


def _sync_tags(store: Store, http: httpx.Client, country: str, now: datetime) -> None:
    """Etiquetas de usuario (género fino, ambientación, estilo) de la lista de deseos y de lo que cada
    integrante jugó: alimentan las recomendaciones. Se renuevan cada 30 días; si Steam falla se sigue sin ellas."""
    appids = {g.appid for g in store.wishlist_games()}
    appids |= {r[1] for r in store.member_playtime() if r[3]}
    appids |= set(_discovery_pool(store))
    known = store.external("tags")
    pending = sorted(a for a in appids if a not in known or now - known[a][1] >= TAGS_MAX_AGE)
    if not pending:
        return
    try:
        names = store.external("tag_names").get(TAG_NAMES)
        if names is None or now - names[1] >= TAGS_MAX_AGE:
            store.save_external(TAG_NAMES, "tag_names", {"names": {str(k): v for k, v in fetch_tag_names(http).items()}}, now)
        with console.status(f"Bajando etiquetas de {len(pending)} juegos..."):
            found = fetch_tags(http, pending, country)
    except httpx.HTTPError:
        console.print("[yellow]Steam cortó las consultas de etiquetas; se piden en el próximo sync.[/]")
        return
    for appid in pending:  # [] = sin etiquetas todavía; se reintenta en 30 días
        store.save_external(appid, "tags", {"tags": found.get(appid, [])}, now)
    console.print(f"Etiquetas actualizadas: [bold]{len(found)}[/] juegos de {len(pending)}.")


def _sync_external(
    store: Store, http: httpx.Client, country: str, now: datetime, ggdeals_key: str | None = None
) -> None:
    """Datos de fuentes sin clave: reseñas de Steam (se renuevan cada 7 días) y
    precios en otras tiendas de CheapShark (cada sync). Si una fuente falla se sigue sin ella."""
    appids = [g.appid for g in store.wishlist_games()]
    known = store.external("reviews")
    pending = [a for a in appids if a not in known or now - known[a][1] >= REVIEWS_MAX_AGE]
    if pending:
        try:
            with console.status(f"Bajando reseñas de {len(pending)} juegos..."):
                found = fetch_reviews(http, pending, country)
        except httpx.HTTPError:
            console.print("[yellow]Steam cortó las consultas de reseñas; se piden en el próximo sync.[/]")
        else:
            for appid in pending:  # {} = sin reseñas todavía; se reintenta en 7 días
                store.save_external(appid, "reviews", found.get(appid, {}), now)
            console.print(f"Reseñas actualizadas: [bold]{len(found)}[/] con reseñas de {len(pending)} juegos.")

    _sync_deck(store, http, now)
    _sync_tags(store, http, country, now)

    if ggdeals_key:
        _sync_ggdeals(store, http, ggdeals_key, appids, now)

    known = store.external("cheapshark")
    pending = [a for a in appids if a not in known or now - known[a][1] >= DEALS_MAX_AGE]
    if not pending:
        return
    pending.sort(key=lambda a: known[a][1] if a in known else datetime.min)
    budget = _cheapshark_budget(store, now)
    blocked_until = budget.get("blocked_until")
    if blocked_until and now.isoformat() < blocked_until:
        console.print(
            f"[yellow]CheapShark bloqueó hace poco; no se consulta hasta {blocked_until[:16].replace('T', ' ')} "
            f"({len(pending)} juegos pendientes).[/]"
        )
        return
    if budget["calls"] >= CHEAPSHARK_CALLS_PER_DAY:
        console.print(
            f"CheapShark: ya se usaron las {CHEAPSHARK_CALLS_PER_DAY} consultas de hoy; "
            f"quedan {len(pending)} juegos para mañana."
        )
        return
    budget["blocked_until"] = None
    saved, calls = 0, 0
    try:
        stores = fetch_stores(http)
        calls += 1
        with console.status("Consultando CheapShark...") as status:
            for appid in pending:
                game_id = known[appid][0].get("game_id") if appid in known else None  # el gameID no cambia
                if budget["calls"] + calls + (1 if game_id else 2) > CHEAPSHARK_CALLS_PER_DAY:
                    break
                status.update(f"CheapShark {saved}/{len(pending)}")
                if game_id is None and appid not in known:
                    http_mod._sleep(CHEAPSHARK_PAUSE)
                    game_id = lookup_game(http, appid)
                    calls += 1
                data = {}
                if game_id:
                    http_mod._sleep(CHEAPSHARK_PAUSE)
                    data = fetch_game(http, game_id, stores)
                    calls += 1
                store.save_external(appid, "cheapshark", data, now)
                saved += 1
    except httpx.HTTPError as exc:
        calls += 1  # la consulta que falló también cuenta
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
            budget["blocked_until"] = (now + CHEAPSHARK_BLOCK_WAIT).replace(microsecond=0).isoformat()
        console.print("[yellow]CheapShark cortó las consultas (límite de uso); el resto se pide en el próximo sync.[/]")
    budget["calls"] += calls
    store.save_external(0, BUDGET_SOURCE, budget, now)
    left = len(pending) - saved
    console.print(
        f"Precios de otras tiendas: [bold]{saved}[/] de {len(pending)} juegos"
        + (f" ({left} pendientes para el próximo sync)." if left else ".")
    )


def _sync_ggdeals(store: Store, http: httpx.Client, key: str, appids: list[int], now: datetime) -> None:
    """Mínimo histórico en tiendas oficiales (GG.deals, 100 juegos por consulta; se renueva cada 7 días).
    Se guarda también el precio de lista de EE. UU. (tienda de Steam) para comparar por proporción."""
    known = store.external("ggdeals")
    pending = [
        a for a in appids
        if a not in known or now - known[a][1] >= GGDEALS_MAX_AGE or (known[a][0] and "us_regular" not in known[a][0])
    ]
    if not pending:
        return
    done = with_low = 0
    for i in range(0, len(pending), GGDEALS_BATCH):  # cada lote se guarda al llegar: si uno falla no se pierde lo anterior
        batch = pending[i : i + GGDEALS_BATCH]
        try:
            with console.status(f"Consultando GG.deals ({done}/{len(pending)})..."):
                found = fetch_ggdeals_batch(http, key, batch)
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            hint = " Revisá GGDEALS_API_KEY y que hayas confirmado el email de tu cuenta." if code in (400, 401, 403) else ""
            console.print(f"[yellow]GG.deals respondió {code}; se sigue sin esa fuente.{hint}[/]")
            break
        except GGDealsError as exc:  # 200 sin resultado: no se guarda nada para no darlo por "desconocido"
            console.print(f"[yellow]GG.deals rechazó la consulta ({exc}); se reintenta en el próximo sync.[/]")
            break
        except httpx.HTTPError:
            console.print("[yellow]GG.deals no respondió; se reintenta en el próximo sync.[/]")
            break
        try:  # precio de lista de EE. UU.: sin él el mínimo no se puede trasladar a otro país
            us_lists = fetch_prices(http, list(found), "US")
        except httpx.HTTPError:
            console.print("[yellow]Steam cortó las consultas de precios de EE. UU.; GG.deals se reintenta en el próximo sync.[/]")
            break
        for appid in batch:  # {} = GG.deals no lo conoce; se reintenta en 7 días
            data = dict(found.get(appid, {}))
            if data and appid in us_lists:
                data["us_regular"] = us_lists[appid].regular
            store.save_external(appid, "ggdeals", data, now)
        done += len(batch)
        with_low += len(found)
    if done:
        left = len(pending) - done
        console.print(
            f"GG.deals: mínimo histórico de [bold]{with_low}[/] de {done} juegos"
            + (f" ({left} pendientes para el próximo sync)." if left else ".")
        )


def _sync_datasets(store: Store, settings: Settings) -> None:
    """Mantiene al día los datasets públicos ya bajados: SteamCozy en cada sync y el catálogo de Hugging Face una vez por mes."""
    from . import datasets as ds

    folder = ds.datasets_dir(settings.db_path)
    for name, refresh in (("SteamCozy", ds.refresh_steamcozy), ("Catálogo de Hugging Face", ds.refresh_catalog)):
        try:
            with console.status(f"Actualizando {name}..."):
                message = refresh(store, folder)
        except Exception as exc:  # una fuente opcional no puede tirar abajo el sync
            message = f"{name}: falló ({exc})."
        if message:
            warn = "no pude" in message or "falló" in message
            console.print(f"[yellow]{message}[/]" if warn else f"[dim]{message}[/]")


def _build_reports(settings: Settings, args: argparse.Namespace, today: date) -> list[GameReport]:
    events = load_calendar(settings.calendar_path)
    snapshots = not settings.itad_api_key
    store = Store(settings.db_path)
    try:
        lows = _known_lows(store)
        deck = {a: d.get("category") for a, (d, _) in store.external("deck").items()} if _uses_deck(settings, args) else {}
        reports = []
        for game in store.wishlist_games():
            key = snapshot_key(game.appid) if snapshots else game.itad_id
            points = store.history(key) if key else []
            reports.append(
                analyze_game(
                    appid=game.appid,
                    title=game.title or f"app {game.appid}",
                    priority=game.priority,
                    points=points,
                    events=events,
                    today=today,
                    min_cut=args.min_cut,
                    lookback=args.lookback,
                    snapshots=snapshots,
                    known_low=lows[game.appid][:2] if game.appid in lows else None,
                    known_low_source=lows[game.appid][2] if game.appid in lows else "CheapShark",
                    known_regular=lows[game.appid][3] if game.appid in lows else None,
                )
            )
            apply_deck(reports[-1], deck.get(game.appid))
    finally:
        store.close()

    return sort_reports(reports)


def _tax_extra(settings: Settings, args: argparse.Namespace) -> float:
    """Percepciones provinciales (%) que se suman al IVA: el ajuste de la web (data/web_settings.json) o `args.tax_extra`."""
    explicit = getattr(args, "tax_extra", None)
    if explicit is not None:
        return float(explicit)
    try:
        saved = json.loads((settings.db_path.parent / "web_settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0.0
    try:
        return float(saved.get("tax_extra") or 0) if isinstance(saved, dict) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _regional(reports, lows: dict, catalog: dict) -> dict[int, dict]:
    """Precio regional de cada juego (lista de Argentina contra lo que Valve sugiere para su precio de EE. UU.).
    El precio de lista de EE. UU. sale del mínimo conocido (GG.deals, CheapShark...) o, si no, del catálogo público."""
    out = {}
    for r in reports:
        if r.currency != "USD" or not r.regular:
            continue
        us = (lows.get(r.appid) or (None, None, None, None))[3] or (catalog.get(r.appid) or {}).get("price")
        found = regional(us, r.regular)
        if found:
            out[r.appid] = found
    return out


def _uses_deck(settings: Settings, args: argparse.Namespace) -> bool:
    """¿El grupo juega en Steam Deck? Lo decide el ajuste de la web (data/web_settings.json) o, si el comando lo trae, `args.uses_deck`."""
    explicit = getattr(args, "uses_deck", None)
    if explicit is not None:
        return bool(explicit)
    try:
        saved = json.loads((settings.db_path.parent / "web_settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(saved.get("uses_deck")) if isinstance(saved, dict) else False


def _known_lows(store: Store) -> dict[int, tuple[float, date | None, str, float]]:
    """Mínimo histórico en EE. UU. por juego, con el precio de lista de EE. UU. para trasladarlo
    a otro país por proporción: GG.deals (tiendas oficiales) si lo tiene; si no, CheapShark."""
    lows: dict[int, tuple[float, date | None, str, float]] = {}
    for appid, (data, _) in store.external("cheapshark").items():
        low = _known_low(data)
        retail = max((d["retail"] for d in data.get("deals") or []), default=None)
        if low and retail:
            lows[appid] = (*low, "CheapShark", retail)
    for appid, (data, _) in store.external("ggdeals").items():
        if data.get("retail_low") and data.get("us_regular"):
            low = data["retail_low"]
            other = lows.get(appid)  # la fecha de CheapShark vale solo si es el mismo mínimo
            same = other is not None and abs(other[0] - low) <= max(0.01, 0.01 * low)
            lows[appid] = (low, other[1] if same else None, "GG.deals", data["us_regular"])
    for source, label in (("mendeley", "Mendeley (2019-2020)"), ("steamcozy-prices", "SteamCozy (desde 07/2026)")):
        for appid, (low, day, regular) in store.dataset_lows(source).items():
            other = lows.get(appid)
            # solo si no había mínimo o es más profundo que el conocido: se compara la proporción mínimo / precio de lista
            # (no los dólares), porque el mínimo se traslada a cada tienda por esa proporción y la lista de 2019 era otra
            if other is None or (regular and low / regular < other[0] / other[3] * 0.99):
                lows[appid] = (low, day, label, regular)
    return lows


def _known_low(shops: dict) -> tuple[float, date | None] | None:
    if not shops.get("lowest_ever"):
        return None
    at = shops.get("lowest_ever_at")
    return shops["lowest_ever"], datetime.fromtimestamp(int(at), tz=timezone.utc).date() if at else None


def _has_data(settings: Settings) -> bool:
    if not settings.db_path.exists():
        console.print("[red]No hay datos todavía. Corré primero: deal-radar sync[/]")
        return False
    return True


def _today(args: argparse.Namespace) -> date:
    return date.fromisoformat(args.today) if args.today else date.today()


def cmd_report(settings: Settings, args: argparse.Namespace) -> int:
    if not _has_data(settings):
        return 1
    today = _today(args)
    reports = _build_reports(settings, args, today)
    if args.only:
        wanted = {v.strip().upper() for v in args.only.split(",")}
        reports = [r for r in reports if r.verdict.upper() in wanted]
    render_reports(reports, min_cut=args.min_cut, console=console)
    if not settings.itad_api_key:
        console.print(f"[yellow]{SNAPSHOT_NOTICE}[/]")
    if not args.no_csv:
        path = write_csv(reports, Path(args.csv) if args.csv else default_csv_path(today))
        console.print(f"[dim]CSV: {path}[/]")
    return 0


def _history(store: Store, settings: Settings, reports: list[GameReport], today: date) -> dict:
    members = store.members()
    return build_history(
        today=today,
        run_days=store.sync_run_days(),
        prices=store.price_series([r.appid for r in reports], itad=bool(settings.itad_api_key)),
        titles={r.appid: r.title for r in reports},
        members=members,
        wishlist_events=store.wishlist_events(),
        library_log=store.library_log(),
        seasonal=[e for e in load_calendar(settings.calendar_path) if e.kind == "seasonal"],
    )


def _owned_hours(store: Store) -> dict[int, dict[str, float]]:
    """appid -> {integrante: horas} para los juegos que cada uno tiene en su biblioteca."""
    names = store.members()
    hours: dict[int, dict[str, float]] = {}
    for steamid, appid, _, minutes, _, _ in store.member_playtime():
        hours.setdefault(appid, {})[names.get(steamid, steamid)] = round(minutes / 60, 1)
    return hours


def _playtime(store: Store) -> dict:
    return build_playtime(
        members=store.members(),
        rows=store.member_playtime(),
        infos=store.app_infos(),
        titles=store.titles(),
        library_log=store.library_log(),
        run_days=store.sync_run_days(),
    )


def _engagement(store: Store, today: date) -> dict:
    """Avance de cada integrante en los juegos de historia: horas contra lo estimado y logros de Steam."""
    rows = store.member_playtime()
    appids = list({r[1] for r in rows})
    return build_engagement(
        members=store.members(),
        rows=rows,
        details=store.details(),
        catalog=store.catalog_for(appids),
        achievements={k: (u, t) for k, (u, t, _) in store.steam_achievements().items()},
        titles=store.titles(),
        today=today,
    )


def _recommendations(store: Store, reports, details: dict, dlc_map: dict, engagement: dict | None = None) -> dict | None:
    """Qué juegos de la lista de deseos le van a cada integrante, según lo que juega y termina."""
    tags = {a: d.get("tags") or [] for a, (d, _) in store.external("tags").items()}
    names = {int(k): v for k, v in (store.external("tag_names").get(0, ({}, None))[0].get("names") or {}).items()}
    if not any(tags.values()):
        return None
    rows = store.member_playtime()
    appids = list({r[1] for r in rows} | {r.appid for r in reports})
    catalog = store.catalog_for(appids)
    result = build_recommendations(
        members=store.members(),
        rows=rows,
        wishlists=store.member_wishlists(),
        tags=tags,
        tag_names=names,
        details=details,
        catalog=catalog,
        titles=store.titles(),
        wishlist_games={r.appid: {"verdict": r.verdict} for r in reports},
        dlc=set(dlc_map),
        pool=_discovery_pool(store),
        lows=_known_lows(store),
    )
    result["backlog"] = build_backlog(
        members=store.members(), rows=rows, tags=tags, tag_names=names, details=details,
        catalog=catalog, titles=store.titles(), engagement=engagement,
    )
    return result


def _plan(store: Store, settings: Settings, reports, family, recommendations: dict | None, today: date, fx_kind: str | None) -> dict | None:
    """Presupuesto con rango por integrante (lo que se suele gastar por trimestre) y qué conviene comprar, y quién, dentro de él."""
    members = store.members()
    transactions = {name: txs for sid, name in members.items() if (txs := store.purchases(sid))}
    if not transactions:
        return None
    series = load_history(fx_kind or "bolsa", settings.db_path.parent, utcnow(), make_client)
    rate = (lambda day: rate_on(series, day)) if series else (lambda day: None)
    budget = build_budget(transactions, rate, today)
    return build_plan(budget, reports, family.games if family else {}, (recommendations or {}).get("fit") or {}, today)


def _achievements(store: Store, reports, library_prices: dict, settings: Settings | None = None) -> dict | None:
    """Aporte y uso cruzado por integrante; el precio de lista sale de la wishlist y de las fotos."""
    prices = {a: p.regular or p.price for a, p in library_prices.items()}
    prices.update({r.appid: (r.regular or r.current_price) for r in reports if (r.regular or r.current_price)})
    libraries = store.member_libraries()
    titles = dict(store.titles())
    for lib in libraries.values():
        for appid, (name, _) in lib.items():
            if name:
                titles.setdefault(appid, name)
    members = store.members()
    purchases = {sid: txs for sid in members if (txs := store.purchases(sid))}
    gifts_given = None
    if purchases and settings is not None:
        # a quién fue cada regalo se deduce de las bibliotecas (o de `deal-radar gift`): solo cuentan los que salieron
        by_name = {members[sid]: lib for sid, lib in libraries.items() if sid in members}
        folder = purchases_dir(settings.db_path)
        gifts_to = {name: read_gifts_to(folder, sid) for sid, name in members.items()}
        rows = attribute_gifts({members[sid]: txs for sid, txs in purchases.items()}, by_name, title_index(by_name, store.titles()), gifts_to, None)
        gifts_given = Counter(r["buyer"] for r in rows if r["status"] != "self")
    return build_achievements(
        members=members,
        libraries=libraries,
        wishlists=store.member_wishlists(),
        details=store.details(),
        prices=prices,
        titles=titles,
        purchases=purchases,
        gifts_given=gifts_given,
    )


def _family_insights(store: Store) -> FamilyInsights | None:
    members = store.members()
    if not members:
        return None
    return build_family(
        members=members,
        wishlists=store.member_wishlists(),
        libraries=store.member_libraries(),
        infos=store.app_infos(),
        titles=store.titles(),
        details=store.details(),
    )


def _purchases_payload(store: Store, settings: Settings, path_text: str, fx_kind: str | None) -> dict | None:
    """Pestaña Compras, solo con agregados: una vista por integrante y una de todos juntos. Si en Ajustes hay
    una ruta se lee ese archivo (una sola vista); sin ruta se usa lo que cargó el sync desde data/purchases/."""
    path_text = (path_text or "").strip().strip('"')
    members = settings.members()
    libraries = store.member_libraries()

    def library_of(steamid: str | None) -> dict[str, int]:
        return {n or str(a): mins for a, (n, mins) in libraries.get(steamid, {}).items()}

    groups: dict[str, tuple[list, dict[str, int]]] = {}
    if path_text:
        path = Path(path_text)
        if not path.is_file():
            return {"error": f"No encuentro el archivo {path}."}
        try:
            transactions, file_member = read_history(path)
        except ValueError as exc:
            return {"error": str(exc)}
        if not transactions:
            return {"error": "No reconocí ninguna transacción: tiene que ser la página del historial de compras guardada como HTML completo."}
        owner = _member_by_name(settings, file_member) or (members[0] if members else None)
        groups[file_member or "Archivo"] = (transactions, library_of(owner.steamid if owner else None))
    else:
        for m in members:
            transactions = store.purchases(m.steamid)
            if transactions:
                groups[m.name] = (transactions, library_of(m.steamid))
        if not groups:
            return None
    singles = dict(groups)
    if len(groups) > 1:  # todos juntos: sin costo por hora, que depende de la biblioteca de cada uno
        groups = {"Todos": ([t for tx, _ in groups.values() for t in tx], {}), **groups}
    kind = fx_kind if fx_kind in FX_LABELS else (None if fx_kind == "none" else "bolsa")
    series = load_history(kind, settings.db_path.parent, utcnow(), make_client) if kind else None
    names_by_steamid = {m.steamid: m.name for m in members}
    library_by_name = {names_by_steamid[sid]: lib for sid, lib in libraries.items() if sid in names_by_steamid}
    index = title_index(library_by_name, store.titles())
    weights = _list_weights(store, index, [t for tx, _ in singles.values() for t in tx])
    folder = purchases_dir(settings.db_path)
    gifts_to = {m.name: read_gifts_to(folder, m.steamid) for m in members}
    per_member = {n: tx for n, (tx, _) in singles.items()}
    gift_rows = attribute_gifts(per_member, library_by_name, index, gifts_to, weights)
    kept = {n: Counter(g["key"] for g in gift_rows if g["buyer"] == n and g["status"] == "self") for n in per_member}
    everyone = {g["key"] for g in gift_rows}  # en la vista de todos, un regalo es gasto de la familia en ese juego
    views = {
        name: web_payload(tx, summarize(tx, weights, everyone if name == "Todos" else kept.get(name)), series,
                          FX_LABELS.get(kind), lib, gift_rows, None if name == "Todos" else name)
        for name, (tx, lib) in groups.items()
    }
    reviews = {a: d for a, (d, _) in store.external("reviews").items()}
    games = games_table(per_member, library_by_name, store.titles(), reviews, gift_rows, weights)
    return {"order": list(views), "views": views, "games": games, "members": list(library_by_name) or list(singles)}


def _no_library(store: Store, settings: Settings) -> list[str]:
    """Integrantes sin ningún juego guardado (perfil privado) cuando el resto sí tiene biblioteca."""
    libraries = store.member_libraries()
    return [m.name for m in settings.members() if m.steamid not in libraries] if libraries else []


def _list_weights(store: Store, index: dict[str, int], transactions: list) -> dict[str, float]:
    """Precio de lista de hoy (US$) de los juegos de pedidos con varios títulos, para repartir lo cobrado."""
    from .purchases import normalize_title

    keys = {normalize_title(i) for t in transactions if len(t.items) > 1 for i in t.items}
    appids = {k: index[k] for k in keys if k in index}
    prices = store.price_series(sorted(set(appids.values())), itad=False)
    return {k: points[-1].regular for k, a in appids.items() if (points := prices.get(a)) and points[-1].regular > 0}


def _build_web(settings: Settings, args: argparse.Namespace) -> Path:
    """Genera reports/web (index.html + data.json) con los datos de la base."""
    today = _today(args)
    snapshots = not settings.itad_api_key
    reports = _build_reports(settings, args, today)
    store = Store(settings.db_path)
    try:
        details = store.details()
        reviews = {a: d for a, (d, _) in store.external("reviews").items()}
        deck = {a: d for a, (d, _) in store.external("deck").items()}
        shops = {a: d for a, (d, _) in store.external("cheapshark").items()}
        for appid, (gg, _) in store.external("ggdeals").items():
            if gg.get("retail_low"):  # se suma a lo de CheapShark; la web muestra los dos mínimos
                shops[appid] = {**shops.get(appid, {}), "official_low": gg["retail_low"], "gg_url": gg.get("url")}
        family = _family_insights(store)
        no_library = _no_library(store, settings)
        history = _history(store, settings, reports, today)
        playtime = _playtime(store)
        engagement = _engagement(store, today)
        owned_hours = _owned_hours(store)
        wished = {r.appid for r in reports}
        library_prices = {} if not snapshots else {
            appid: points[-1]
            for appid, points in store.price_series([a for a in _catalog_appids(store) if a not in wished], itad=False).items()
            if points
        }
        catalog = store.catalog_for([r.appid for r in reports])
        achievements = _achievements(store, reports, library_prices, settings)
        purchases = _purchases_payload(store, settings, getattr(args, "purchases_path", ""), getattr(args, "fx_kind", None))
        names = {a: d.get("name") for a, (d, _) in store.external(DLC_NAMES).items()}
        dlc_map = build_dlc_map(details, names)
        recommendations = _recommendations(store, reports, details, dlc_map, engagement)
        plan = _plan(store, settings, reports, family, recommendations, today, getattr(args, "fx_kind", None))
        validation = _validation(store)
        regional_prices = _regional(reports, _known_lows(store), store.catalog_for([r.appid for r in reports]))
        base_titles = {**store.titles(), **{a: d["name"] for a, d in details.items() if d and d.get("name")}}
        owned_appids = {a for lib in store.member_libraries().values() for a in lib}
        dlc = annotate_games((purchases or {}).get("games") or [], dlc_map, base_titles, owned_appids)
    finally:
        store.close()
    rates, fetched_at = get_rates(settings.db_path.parent / "fx.json", utcnow(), make_client)
    fx = fx_payload(rates, getattr(args, "fx_kind", None), fetched_at)
    tax = tax_payload(fx, _tax_extra(settings, args))
    plan = with_pesos(plan, tax)

    return build_site(
        reports,
        Path("reports") / "web",
        details=details,
        reviews=reviews,
        deck=deck,
        shops=shops,
        family=family,
        history=history,
        playtime=playtime,
        engagement=engagement,
        recommendations=recommendations,
        plan=plan,
        validation=validation,
        owned_hours=owned_hours,
        library_prices=library_prices,
        achievements=achievements,
        no_library=no_library,
        fx=fx,
        tax=tax,
        regional=regional_prices,
        purchases=purchases,
        dlc=dlc,
        catalog=catalog,
        today=today,
        min_cut=args.min_cut,
        source="tienda de Steam" if snapshots else "IsThereAnyDeal",
    )


def cmd_web(settings: Settings, args: argparse.Namespace) -> int:
    if not _has_data(settings):
        return 1
    env_path = Path(args.env)

    def rebuild(min_cut: int, fx_kind: str) -> None:
        _build_web(Settings.from_env(env_path), argparse.Namespace(**{**vars(args), "min_cut": min_cut, "fx_kind": fx_kind, "purchases_path": app.purchases_path(), "uses_deck": app.uses_deck(), "tax_extra": app.tax_extra()}))

    app = WebApp(
        env_path=env_path,
        out_dir=Path("."),
        rebuild=rebuild,
        default_min_cut=args.min_cut,
        lan=args.lan,
        token=os.environ.get("WEB_ADMIN_TOKEN") or None,
    )
    app.out_dir = _build_web(settings, argparse.Namespace(**{**vars(args), "min_cut": app.min_cut(), "fx_kind": app.fx_kind(), "purchases_path": app.purchases_path(), "uses_deck": app.uses_deck(), "tax_extra": app.tax_extra()}))
    try:
        serve_app(app, args.port, open_browser=not args.no_open)
    except OSError as exc:
        console.print(f"[red]No se pudo usar el puerto {args.port}: {exc}. Probá con --port.[/]")
        return 1
    return 0


def cmd_pdf(settings: Settings, args: argparse.Namespace) -> int:
    if not _has_data(settings):
        return 1
    site = _build_web(settings, args)
    data = json.loads((site / "data.json").read_text(encoding="utf-8"))
    html = site.parent / "resumen.html"
    html.write_text(build_print_html(data), encoding="utf-8")
    pdf = Path(args.output) if args.output else site.parent / f"resumen_{_today(args):%Y-%m-%d}.pdf"
    try:
        render_pdf(html, pdf)
    except (RuntimeError, OSError) as exc:
        console.print(f"[red]{exc}[/] Podés abrir {html} en un navegador e imprimirlo como PDF.")
        return 1
    console.print(f"PDF: [bold]{pdf}[/]")
    return 0


def _sync_purchases(store: Store, settings: Settings) -> None:
    """Carga a la base los historiales de compras de `data/purchases/<steamID>.json` (los deja
    `deal-radar import-purchases`). Cada archivo reemplaza lo guardado de ese integrante."""
    directory = purchases_dir(settings.db_path)
    if not directory.is_dir():
        return
    members = {m.steamid: m.name for m in settings.members()}
    for path in sorted(directory.glob("*.json")):
        name = members.get(path.stem)
        if name is None:
            console.print(f"[yellow]{path.name}: no corresponde a ningún integrante (el archivo se llama como su SteamID); se ignora.[/]")
            continue
        try:
            transactions, _ = load_json(path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            console.print(f"[yellow]Compras de {name}: {path.name} no se pudo leer ({exc}); se conserva lo guardado antes.[/]")
            continue
        store.replace_purchases(path.stem, transactions)
        console.print(f"Compras de {name}: [bold]{len(transactions)}[/] movimientos.")


def _member_by_name(settings: Settings, name: str | None):
    members = settings.members()
    if name:
        return next((m for m in members if m.name.lower() == name.lower()), None)
    return members[0] if len(members) == 1 else None


def cmd_import_purchases(settings: Settings, args: argparse.Namespace) -> int:
    """Pasa un historial de compras (HTML de Steam o planilla .xlsx) a data/purchases/<steamID>.json."""
    path = Path(args.file)
    if not path.is_file():
        console.print(f"[red]No encuentro {path}.[/]")
        return 1
    try:
        transactions, file_member = read_history(path)
    except (ValueError, OSError) as exc:
        console.print(f"[red]No pude leer el archivo: {exc}[/]")
        return 1
    if not transactions:
        console.print("[red]No reconocí ninguna transacción.[/] Tiene que ser la página del historial de compras de Steam (HTML completo) o una planilla con sus columnas.")
        return 1
    wanted = args.member or file_member
    member = _member_by_name(settings, wanted)
    if member is None:
        names = ", ".join(m.name for m in settings.members())
        console.print(f"[red]{'No conozco al integrante «' + wanted + '»' if wanted else 'Falta --member'}.[/] Integrantes: {names}.")
        return 1
    transactions = [clean(t) for t in transactions]
    try:
        out, before = write_doc(purchases_dir(settings.db_path), member.steamid, to_doc(transactions, member.name, member.steamid), force=args.force)
    except ValueError as exc:
        console.print(f"[red]{exc}[/]")
        return 1
    days = [t.day for t in transactions if t.day]
    span = f" del {min(days):%d/%m/%Y} al {max(days):%d/%m/%Y}" if days else ""
    console.print(
        f"{member.name}: [bold]{len(transactions)}[/] transacciones{span} -> [bold]{out}[/]"
        + (f" (reemplaza {before})" if before is not None else "")
    )
    console.print("[dim]Corré `deal-radar sync` para cargarlas a la base. El archivo no lleva dígitos de tarjeta, pero sí montos: no lo subas.[/]")
    return 0


def cmd_datasets(settings: Settings, args: argparse.Namespace) -> int:
    """Datasets públicos unidos en la tabla dataset_catalog: estado, bajar, importar y ver un juego."""
    from rich.table import Table

    from . import datasets as ds

    folder = ds.datasets_dir(settings.db_path)
    if args.action == "fetch":
        try:
            with console.status("Bajando el catálogo de Hugging Face (~190 MB)..."):
                path = ds.fetch_hf(folder, force=args.force)
            console.print(f"Catálogo de Hugging Face en [bold]{path}[/].")
            with console.status("Bajando o actualizando SteamCozy con git (la primera vez, ~1,7 GB)..."):
                path = ds.fetch_steamcozy(folder)
            console.print(f"SteamCozy en [bold]{path}[/].")
        except (httpx.HTTPError, RuntimeError) as exc:
            console.print(f"[red]No pude bajarlo: {exc}[/]")
            return 1
        console.print("Corré `deal-radar datasets import`.")
        return 0
    store = Store(settings.db_path)
    try:
        if args.action == "import":
            with console.status("Importando datasets..."):
                done = ds.import_all(store, folder)
            for source in ds.SOURCES:
                rows = done.get(source.key)
                console.print(f"{source.title}: " + (f"[bold]{rows:,}[/] juegos" if rows else "[yellow]sin importar[/] (falta el archivo o todavía no hay importador)"))
            return 0
        if args.action == "show":
            matches = [(a, t) for a, t in store.titles().items() if args.title.lower() in t.lower()]
            if not matches:
                found = store.con.execute("SELECT appid, name FROM dataset_catalog WHERE lower(name) LIKE ? LIMIT 5", [f"%{args.title.lower()}%"]).fetchall()
                matches = [(a, n) for a, n in found]
            if not matches:
                console.print(f"[yellow]No encuentro «{args.title}» en la base ni en los datasets.[/]")
                return 1
            for appid, name in matches[:3]:
                console.print(f"[bold]{name}[/] (appid {appid})")
                console.print_json(json.dumps(ds.unified(store, appid), ensure_ascii=False, default=str))
            return 0
        counts = store.catalog_counts()
        wanted = set(_catalog_appids(store))
        table = Table(title="Datasets unidos", show_lines=False)
        for column in ("Fuente", "Archivo", "Juegos", "De la familia", "Aporta"):
            table.add_column(column)
        for source in ds.SOURCES:
            present = all((folder / source.key / f).exists() for f in source.files)
            rows = counts.get(source.key, 0)
            known = store.dataset_appids(source.key)
            rows = len(known)
            family = len(known & wanted)
            table.add_row(source.title, "[green]bajado[/]" if present else "[yellow]falta[/]", f"{rows:,}" if rows else "—",
                          f"{family} de {len(wanted)}" if rows else "—", source.what)
        console.print(table)
        missing = [s for s in ds.SOURCES if not all((folder / s.key / f).exists() for f in s.files)]
        for s in missing:
            console.print(f"{'Corré `deal-radar datasets fetch`' if s.auto else f'Bajalo a mano desde {s.url} y dejá ' + ', '.join(s.files) + f' en {folder / s.key}'} ({s.key}).")
        return 0
    finally:
        store.close()


def cmd_gift(settings: Settings, args: argparse.Namespace) -> int:
    """Anota a quién le regalaste un juego (el historial de Steam no lo dice) en el JSON del comprador."""
    recipient = None
    if not args.clear:
        found = [_member_by_name(settings, name) for name in args.to or []]
        if not found or None in found:
            console.print(f"[red]Falta --to con integrantes de family.toml.[/] Integrantes: {', '.join(m.name for m in settings.members())}.")
            return 1
        recipient = [m.name for m in found]
    buyers = [m for m in settings.members() if not args.sender or m.name.lower() == args.sender.lower()]
    if not buyers:
        console.print(f"[red]No conozco al integrante «{args.sender}».[/]")
        return 1
    folder = purchases_dir(settings.db_path)
    done = 0
    for buyer in buyers:
        if not (folder / f"{buyer.steamid}.json").exists():
            continue
        for title in set_gift_recipient(folder, buyer.steamid, args.title, recipient):
            console.print(f"{buyer.name}: «{title}» " + (f"-> regalo para [bold]{', '.join(recipient)}[/]" if recipient else "-> sin destinatario anotado"))
            done += 1
    if not done:
        console.print(f"[yellow]No encontré regalos que contengan «{args.title}» en data/purchases/.[/] Tiene que figurar como «Compra como regalo» en el historial importado.")
        return 1
    console.print("[dim]Se ve en la pestaña Compras al regenerar la web (o con el próximo sync).[/]")
    return 0


def _load_purchases(settings: Settings, args: argparse.Namespace):
    """(transacciones, nombre del integrante) desde el archivo dado o, sin archivo, desde la base
    (lo que cargó el último sync). None si no se pudo, avisando por qué."""
    if args.file:
        path = Path(args.file)
        if not path.is_file():
            console.print(f"[red]No encuentro {path}.[/] Guardá la página del historial de compras de Steam como HTML, o pasá un .xlsx o .json.")
            return None
        try:
            transactions, file_member = read_history(path)
        except (ValueError, OSError) as exc:
            console.print(f"[red]No pude leer el archivo: {exc}[/]")
            return None
        if not transactions:
            console.print("[red]No reconocí ninguna transacción en ese archivo.[/] Tiene que ser la página del historial de compras guardada como HTML completo (con «Cargar más transacciones» antes de guardar), una planilla o un .json transcripto.")
            return None
        return transactions, args.member or file_member
    member = _member_by_name(settings, args.member) or settings.members()[0]
    if args.member and member.name.lower() != args.member.lower():
        console.print(f"[red]No conozco al integrante «{args.member}».[/]")
        return None
    transactions = []
    if settings.db_path.exists():
        store = Store(settings.db_path)
        try:
            transactions = store.purchases(member.steamid)
        finally:
            store.close()
    if not transactions:
        console.print(
            f"[red]No hay compras guardadas de {member.name}.[/] Pasá un archivo, o importalo con "
            f"`deal-radar import-purchases <archivo> --member {member.name}` y corré `deal-radar sync`."
        )
        return None
    return transactions, member.name


def cmd_purchases(settings: Settings, args: argparse.Namespace) -> int:
    """Resumen del historial de compras de Steam (HTML guardado a mano; todo corre local)."""
    from rich.table import Table

    loaded = _load_purchases(settings, args)
    if loaded is None:
        return 1
    transactions, file_member = loaded
    summary = summarize(transactions)
    console.print(
        f"[bold]{summary.count}[/] transacciones del {summary.first:%d/%m/%Y} al {summary.last:%d/%m/%Y}: "
        + ", ".join(f"{n} {k}" for k, n in sorted(summary.kinds.items(), key=lambda kv: -kv[1]))
        if summary.first and summary.last
        else f"[bold]{summary.count}[/] transacciones (sin fechas reconocibles)."
    )
    if summary.unrecognized:
        console.print(f"[yellow]{len(summary.unrecognized)} fila(s) de compra/reembolso sin fecha o monto legible; no se cuentan.[/]")

    library = {}
    if settings.db_path.exists():
        store = Store(settings.db_path)
        try:
            members = {m.name.lower(): m.steamid for m in settings.members()}
            steamid = members.get((args.member or file_member or "").lower()) or next(iter(members.values()), None)
            library = {n or str(a): mins for a, (n, mins) in store.member_libraries().get(steamid, {}).items()}
        finally:
            store.close()

    for cs in summary.by_currency.values():
        net = cs.spent - cs.refunded
        console.print(f"\n[bold]{cs.currency}[/]: gastado {cs.spent:,.2f} − reembolsado {cs.refunded:,.2f} = [bold]{net:,.2f}[/]")
        extras = []
        if cs.gifts:
            extras.append(f"{cs.gifts:,.2f} del gasto fueron regalos para otros")
        if cs.topups:
            extras.append(f"cargaste {cs.topups:,.2f} de crédito en la cartera (no cuenta como gasto: se gasta al comprar)")
        if extras:
            console.print("[dim]" + "; ".join(extras) + ".[/]")
        months = Table("Mes", "Neto", title="Por mes", title_justify="left")
        for month, value in sorted(cs.by_month.items())[-12:]:
            months.add_row(month, f"{value:,.2f}")
        console.print(months)
        games = Table("Juego", "Neto", title="Más gastado por juego", title_justify="left")
        for name, value in sorted(cs.by_game.items(), key=lambda kv: -kv[1])[:10]:
            games.add_row(name, f"{value:,.2f}")
        console.print(games)
        per_hour = hours_per_money(cs, library) if library else []
        if per_hour:
            table = Table("Juego", "Pagado", "Horas", "Por hora", title="Costo por hora (juegos de tu biblioteca)", title_justify="left")
            for name, paid, hours, cost in per_hour:
                table.add_row(name, f"{paid:,.2f}", f"{hours:.1f}", "sin jugar" if cost is None else f"{cost:,.2f}")
            console.print(table)
    _print_pesos(transactions, args.dolar, settings)
    if summary.refunds:
        console.print(f"\n[bold]{len(summary.refunds)}[/] reembolso(s):")
        for t in summary.refunds[-10:]:
            console.print(f"  {t.day:%d/%m/%Y}  {', '.join(t.items) or '—'}  {abs(t.total):,.2f} {t.currency}")
    if args.csv:
        import csv

        with open(args.csv, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["fecha", "tipo", "items", "total", "moneda", "pago"])
            for t in transactions:
                w.writerow([t.day or t.raw_date, t.kind, " | ".join(t.items), t.total, t.currency, t.payment or ""])
        console.print(f"[dim]CSV: {args.csv}[/]")
    return 0


def _print_pesos(transactions: list, kind: str, settings: Settings) -> None:
    """Lo gastado en dólares, en pesos al dólar de la fecha de cada compra."""
    from rich.table import Table

    if kind == "none" or not any(t.currency == "USD" for t in transactions):
        return
    series = load_history(kind, settings.db_path.parent, utcnow(), make_client)
    if not series:
        console.print("[yellow]\nNo pude bajar la cotización histórica del dólar (ArgentinaDatos); sin red no hay pesos.[/]")
        return
    p = to_pesos(transactions, series)
    if not p.converted:
        console.print("[yellow]\nNinguna compra en USD cae en un período con cotización.[/]")
        return
    console.print(
        f"\n[bold]En pesos[/] (al dólar {FX_LABELS[kind]} de cada día): gastado ${p.ars_spent:,.0f} − reembolsado "
        f"${p.ars_refunded:,.0f} = [bold]${p.net:,.0f}[/]"
    )
    if p.average_rate:
        console.print(f"[dim]Dólar promedio pagado: ${p.average_rate:,.0f} por US$ (US${p.usd_spent - p.usd_refunded:,.2f} netos).[/]")
    if p.skipped:
        console.print(f"[yellow]{p.skipped} compra(s) anteriores a la serie de cotizaciones no se convirtieron.[/]")
    months = Table("Mes", "Neto en pesos", title="Por mes (pesos del momento)", title_justify="left")
    for month, value in sorted(p.by_month.items())[-12:]:
        months.add_row(month, f"${value:,.0f}")
    console.print(months)
    console.print("[dim]Estimación: con tarjeta, el banco convierte con su propia cotización al acreditar el consumo.[/]")


def cmd_invested(settings: Settings, args: argparse.Namespace) -> int:
    """Página con lo invertido (compras, biblioteca y aporte familiar) en dólares y pesos.
    Queda en un archivo local de `reports/` (git lo ignora): no pasa por la web, que puede abrirse a la red."""
    import webbrowser

    loaded = _load_purchases(settings, args)
    if loaded is None:
        return 1
    transactions, file_member = loaded
    kind = args.dolar
    series = load_history(kind, settings.db_path.parent, utcnow(), make_client)
    if not series:
        console.print("[red]No pude bajar la cotización histórica del dólar (ArgentinaDatos) y no hay copia local.[/]")
        return 1
    rates, _ = get_rates(settings.db_path.parent / "fx.json", utcnow(), make_client)
    rate_now = (rates.get(kind) or {}).get("sell")

    libraries, members, prices, details = {}, {}, {}, {}
    if settings.db_path.exists():
        store = Store(settings.db_path)
        try:
            libraries, members, details = store.member_libraries(), store.members(), store.details()
            for appid in {a for lib in libraries.values() for a in lib}:
                points = store.history(snapshot_key(appid))
                if points and points[-1].regular:
                    prices[appid] = points[-1].regular
        finally:
            store.close()
    else:
        console.print("[yellow]Sin base de datos: la página mostrará solo las compras (corré sync para ver bibliotecas y familia).[/]")
    me = args.member or file_member or settings.members()[0].name
    data = build_investment(
        transactions=transactions, series=series, rate_now=rate_now, libraries=libraries, members=members,
        prices=prices, details=details, me=me, fx_label=FX_LABELS[kind], today=date.today(),
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_page(data), encoding="utf-8")
    t = data["totals"]
    console.print(f"Invertido neto: [bold]US${t['usd_net']:,.2f}[/] ≈ [bold]${t['ars_net']:,.0f}[/] pesos del momento ({data['fx']['label']}).")
    lib = data["library"]["me"]
    if lib:
        console.print(f"Biblioteca de {lib['name']}: [bold]US${lib['value_usd']:,.2f}[/] a precio de lista ({lib['priced']} de {lib['games']} juegos con precio).")
    if data["skipped"]:
        console.print(f"[yellow]{data['skipped']} movimiento(s) sin cotización para su fecha no se cuentan.[/]")
    console.print(f"Página: [bold]{out}[/] (datos de pago: no la compartas ni la subas)")
    if not args.no_open:
        webbrowser.open(out.resolve().as_uri())
    return 0


def _validation(store: Store) -> dict | None:
    """Prueba de los perfiles contra lo ya jugado (ver `backtest.py`); None si todavía no hay etiquetas de Steam."""
    tags = {a: d.get("tags") or [] for a, (d, _) in store.external("tags").items()}
    if not any(tags.values()):
        return None
    rows = store.member_playtime()
    members = store.members()
    libraries = store.member_libraries()
    acquired = {}
    for steamid in members:
        names = {normalize_title(n): a for a, (n, _) in libraries.get(steamid, {}).items() if n}
        days: dict[int, date] = {}
        for t in store.purchases(steamid):
            if t.kind != "purchase" or not t.day:
                continue
            for item in t.items:
                appid = names.get(normalize_title(item))
                if appid is not None and (appid not in days or t.day < days[appid]):
                    days[appid] = t.day
        acquired[steamid] = days
    return run_backtest(
        members=members, rows=rows, tags=tags, details=store.details(),
        catalog=store.catalog_for(list({r[1] for r in rows})), acquired=acquired,
    )


def cmd_validate(settings: Settings, args: argparse.Namespace) -> int:
    """¿Los perfiles aciertan? Mide, con lo que cada integrante ya jugó, si la afinidad separa lo que juega de lo que compró y no tocó."""
    from rich.table import Table

    if not _has_data(settings):
        return 1
    store = Store(settings.db_path)
    try:
        result = _validation(store)
    finally:
        store.close()
    if result is None:
        console.print("[red]Faltan las etiquetas de Steam: corré deal-radar sync.[/]")
        return 1
    pct = lambda v: "—" if v is None else f"{v:.2f}".replace(".", ",")
    table = Table(title="Los perfiles contra lo que ya se jugó (AUC: 0,50 = azar, 1 = perfecto)")
    for head in ("Integrante", "Jugó (5 h o +)", "Sin tocar (< 1 h)", "Perfil", "Popularidad", "Reseñas", "Perfil + popularidad", "Jugó, cuarto con más afinidad", "Jugó, cuarto con menos"):
        table.add_column(head, justify="left" if head == "Integrante" else "right")
    entries = [*result["members"].items(), *([("Todos", result["all"])] if result["all"] else [])]
    quartile = lambda v: "—" if v is None else f"{v:.0%}"
    for who, e in entries:
        table.add_row(
            who, str(e["played"]), str(e["unplayed"]), pct(e["auc_profile"]), pct(e["auc_popularity"]), pct(e["auc_quality"]), pct(e["auc_blend"]),
            quartile(e.get("top_quartile_played")), quartile(e.get("bottom_quartile_played")),
        )
    console.print(table)
    dated = [(who, e["by_date"]) for who, e in result["members"].items() if e.get("by_date")]
    if dated:
        later = Table(title="Por fecha: perfil armado con lo comprado antes del corte, evaluado sobre lo comprado después")
        for head in ("Integrante", "Corte", "Juegos", "Perfil", "Popularidad", "Perfil + popularidad"):
            later.add_column(head, justify="left" if head == "Integrante" else "right")
        for who, d in dated:
            later.add_row(who, date.fromisoformat(d["cut"]).strftime("%d/%m/%Y"), str(d["played"] + d["unplayed"]), pct(d["auc_profile"]), pct(d["auc_popularity"]), pct(d["auc_blend"]))
        console.print(later)
    console.print("[dim]Cada juego se evalúa con un perfil armado sin él. «Perfil» es el modelo de las recomendaciones; «Popularidad» y «Reseñas» no conocen a la persona; «Perfil + popularidad» suma las dos señales. Los cuartos son el % de juegos que se jugaron entre el cuarto de la biblioteca con más y con menos afinidad.[/]")
    return 0


def cmd_budget(settings: Settings, args: argparse.Namespace) -> int:
    """¿Se gasta un monto parecido por trimestre? Sirve para ajustar cuántas propuestas de compra tienen sentido."""
    from rich.table import Table

    if not _has_data(settings):
        return 1
    store = Store(settings.db_path)
    try:
        members = store.members()
        transactions = {name: txs for sid, name in members.items() if (txs := store.purchases(sid))}
    finally:
        store.close()
    if not transactions:
        console.print("[red]No hay compras guardadas: importalas con deal-radar import-purchases.[/]")
        return 1
    series = load_history(args.dolar, settings.db_path.parent, utcnow(), make_client)
    rate = (lambda day: rate_on(series, day)) if series else (lambda day: None)
    if not series:
        console.print("[yellow]No pude bajar la cotización: las compras en pesos no se cuentan.[/]")
    try:
        events = load_calendar(settings.calendar_path)
    except OSError:
        events = None
    result = build_budget(transactions, rate, date.today(), events)
    money = lambda v: "—" if v is None else f"US${v:,.0f}".replace(",", ".")
    table = Table(title="Gasto por trimestre en dólares (compras, regalos y gastos en juegos, menos reembolsos)")
    for head in ("", "Trimestres", "Promedio", "Mediana", "Desvío", "Variación", "Últimos 8: promedio", "Últimos 4: promedio", "4 anteriores", "Sin compras", "En una estacional", "Lectura"):
        table.add_column(head, justify="left" if head in ("", "Lectura") else "right")
    sales = {**result["in_sales"], "Grupo": result["all_sales"]}
    for who, info in [*result["members"].items(), ("Grupo", result["group"])]:
        if not info or not info.get("enough"):
            table.add_row(who, "—", *["—"] * 9, "pocos datos")
            continue
        a, r = info["all"], info["recent"]
        share = (sales.get(who) or {}).get("share_inside")
        table.add_row(
            who, str(a["quarters"]), money(a["mean"]), money(a["median"]), money(a["stdev"]), f"{r['cv']:.2f}".replace(".", ","),
            money(r["mean"]), money(info["last4_mean"]), money(info["previous4_mean"]), str(info["zero_quarters"]),
            "—" if share is None else f"{share:.0%}", info["verdict"],
        )
    console.print(table)
    g = result["group"]
    if g and g.get("enough"):
        console.print("\n[bold]Grupo, trimestre a trimestre (US$):[/] " + "  ".join(f"{s['quarter']}: {s['usd']:,.0f}".replace(",", ".") for s in g["series"][-12:]))
        console.print(f"[bold]En curso ({g['current']['quarter']}):[/] {money(g['current']['usd'])} hasta hoy. [bold]Promedio por trimestre del año:[/] " + ", ".join(f"{k} {money(v)}" for k, v in g["by_calendar_quarter"].items()))
    console.print("[dim]Variación = desvío ÷ promedio de los últimos 8 trimestres: hasta 0,35 casi fijo, hasta 0,75 variable, más irregular. Un trimestre sin compras cuenta como cero.[/]")
    return 0


def cmd_calendar(settings: Settings, args: argparse.Namespace) -> int:
    if args.verify:
        return _verify_calendar(settings)
    events = upcoming(load_calendar(settings.calendar_path), date.today(), kind="seasonal")
    render_calendar(events, console=console)
    return 0


def _verify_calendar(settings: Settings) -> int:
    """Compara las estacionales del calendario con las rebajas reales que se ven en los precios de SteamCozy."""
    from rich.table import Table

    from . import datasets as ds

    if not _has_data(settings):
        return 1
    store = Store(settings.db_path)
    try:
        windows, span = ds.sale_windows(store)
    finally:
        store.close()
    if span is None:
        console.print("[yellow]No hay precios de SteamCozy importados: corré `deal-radar datasets fetch` y `datasets import`.[/]")
        return 1
    events = [e for e in load_calendar(settings.calendar_path) if e.kind == "seasonal"]
    table = Table(title=f"Calendario contra SteamCozy ({span[0]:%d/%m/%Y} al {span[1]:%d/%m/%Y})")
    for column in ("Oferta", "Calendario", "Estado", "Detalle"):
        table.add_column(column)
    colors = {"ok": "green", "en curso": "cyan", "difiere": "red", "sin detectar": "red", "sin datos": "dim"}
    bad = 0
    for event, state, detail in ds.check_calendar(events, windows, span):
        if state == "sin datos" and (event.end < span[0] or event.start > span[1]):
            continue  # fuera del período: no aporta nada mostrarlas todas
        bad += state in ("difiere", "sin detectar")
        table.add_row(event.name, f"{event.start:%d/%m} al {event.end:%d/%m/%Y}", f"[{colors[state]}]{state}[/]", detail)
    console.print(table)
    known = [(e.start, e.end) for e in events]
    extra = [w for w in windows if not any(w[0] <= end + timedelta(days=4) and w[1] >= start - timedelta(days=4) for start, end in known)]
    for w in extra:
        console.print(f"[yellow]Rebaja detectada sin estar en el calendario: {w[0]:%d/%m/%Y} al {w[1]:%d/%m/%Y} ({w[2]:.0f} % de los juegos con descuento).[/]")
    console.print("[dim]Se considera rebaja estacional un día con más del 40 % de los juegos con descuento (fuera de ellas son 8-25 %). Black Friday no llega: sube a ~25 %.[/]")
    return 1 if bad or extra else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deal-radar",
        description="Cruza tu wishlist de Steam con el historial de descuentos y proyecta cuándo comprar.",
    )
    parser.add_argument("--env", default=".env", help="archivo .env (default: .env)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_sync = sub.add_parser("sync", help="baja wishlist + historial de precios")
    p_sync.add_argument("--full", action="store_true", help="re-baja todo el historial desde HISTORY_SINCE")
    p_sync.set_defaults(func=cmd_sync)

    p_rep = sub.add_parser("report", help="muestra la proyección por juego")
    p_rep.add_argument("--min-cut", type=int, default=50, help="descuento objetivo en %% (default 50)")
    p_rep.add_argument("--lookback", type=int, default=6, help="estacionales a considerar (default 6)")
    p_rep.add_argument("--only", help="filtrar veredictos, ej: COMPRAR,ESPERAR")
    p_rep.add_argument("--csv", help="ruta del CSV de salida")
    p_rep.add_argument("--no-csv", action="store_true", help="no escribir CSV")
    p_rep.add_argument("--today", help=argparse.SUPPRESS)  # para pruebas / simular fechas
    p_rep.set_defaults(func=cmd_report)

    p_web = sub.add_parser("web", help="muestra el resumen en el navegador")
    p_web.add_argument("--min-cut", type=int, default=50, help="descuento objetivo en %% (default 50)")
    p_web.add_argument("--lookback", type=int, default=6, help="estacionales a considerar (default 6)")
    p_web.add_argument("--port", type=int, default=9730, help="puerto local (default 9730)")
    p_web.add_argument("--no-open", action="store_true", help="no abrir el navegador")
    p_web.add_argument("--lan", action="store_true", help="aceptar conexiones de otros dispositivos de la red local")
    p_web.add_argument("--today", help=argparse.SUPPRESS)
    p_web.set_defaults(func=cmd_web)

    p_pdf = sub.add_parser("pdf", help="genera un PDF del resumen para compartir")
    p_pdf.add_argument("--min-cut", type=int, default=50, help="descuento objetivo en %% (default 50)")
    p_pdf.add_argument("--lookback", type=int, default=6, help="estacionales a considerar (default 6)")
    p_pdf.add_argument("--output", help="ruta del PDF (default reports/resumen_AAAA-MM-DD.pdf)")
    p_pdf.add_argument("--today", help=argparse.SUPPRESS)
    p_pdf.set_defaults(func=cmd_pdf)

    p_imp = sub.add_parser("import-purchases", help="pasa un historial de compras (HTML de Steam o planilla .xlsx) a data/purchases/<steamID>.json")
    p_imp.add_argument("file", help="historial de compras de Steam: la página guardada como HTML o una planilla .xlsx")
    p_imp.add_argument("--member", help="integrante de quien es el historial (nombre en family.toml)")
    p_imp.add_argument("--force", action="store_true", help="reemplazar el archivo guardado aunque el nuevo tenga menos transacciones")
    p_imp.set_defaults(func=cmd_import_purchases)

    p_ds = sub.add_parser("datasets", help="datasets públicos de Steam unidos en una tabla propia (status, fetch, import, show)")
    p_ds.add_argument("action", nargs="?", choices=["status", "fetch", "import", "show"], default="status")
    p_ds.add_argument("title", nargs="?", default="", help="con show: parte del título del juego")
    p_ds.add_argument("--force", action="store_true", help="con fetch: bajarlo de nuevo aunque ya esté")
    p_ds.set_defaults(func=cmd_datasets)

    p_gift = sub.add_parser("gift", help="anota a quién le regalaste un juego (Steam no lo informa); sin esto se deduce de las bibliotecas")
    p_gift.add_argument("title", help="parte del título del juego regalado")
    p_gift.add_argument("--to", action="append", help="integrante que lo recibió; repetilo si compraste el mismo juego dos veces (una por copia, en orden; pasá tu nombre para la que te quedaste)")
    p_gift.add_argument("--from", dest="sender", help="quién lo compró (si se repite entre integrantes)")
    p_gift.add_argument("--clear", action="store_true", help="borrar la anotación y volver a deducirlo")
    p_gift.set_defaults(func=cmd_gift)

    p_buy = sub.add_parser("purchases", help="resume el historial de compras de Steam (HTML, .xlsx, .json o lo guardado por el sync)")
    p_buy.add_argument("file", nargs="?", help="historial de compras (HTML guardado, .xlsx o .json); sin archivo usa lo que cargó el sync del integrante")
    p_buy.add_argument("--dolar", choices=[*FX_KINDS, "none"], default="bolsa",
                       help="cotización para pasar las compras a pesos al dólar de cada día (default bolsa = MEP; none = no convertir)")
    p_buy.add_argument("--member", help="integrante cuya biblioteca se cruza para el costo por hora (default: el del JSON, si lo trae; si no, el primero)")
    p_buy.add_argument("--csv", help="guardar las transacciones leídas en un CSV (cuidado: son datos de pago)")
    p_buy.set_defaults(func=cmd_purchases)

    p_inv = sub.add_parser("invested", help="página con lo invertido: compras, biblioteca y aporte a la familia (US$ y pesos)")
    p_inv.add_argument("file", nargs="?", help="historial de compras (HTML guardado, .xlsx o .json); sin archivo usa lo que cargó el sync del integrante")
    p_inv.add_argument("--member", help="integrante cuya biblioteca es la tuya (default: el primero)")
    p_inv.add_argument("--dolar", choices=FX_KINDS, default="bolsa", help="cotización para pasar a pesos (default bolsa = MEP)")
    p_inv.add_argument("--out", default="reports/inversion.html", help="archivo de salida (default reports/inversion.html)")
    p_inv.add_argument("--no-open", action="store_true", help="no abrir en el navegador")
    p_inv.set_defaults(func=cmd_invested)

    p_bud = sub.add_parser("budget", help="gasto por trimestre: ¿se gasta un monto parecido o es irregular?")
    p_bud.add_argument("--dolar", choices=FX_KINDS, default="bolsa", help="cotización para pasar lo cobrado en pesos a dólares (default bolsa = MEP)")
    p_bud.set_defaults(func=cmd_budget)

    p_val = sub.add_parser("validate", help="mide si los perfiles de las recomendaciones aciertan con lo que cada integrante ya jugó")
    p_val.set_defaults(func=cmd_validate)

    p_cal = sub.add_parser("calendar", help="próximas ofertas estacionales")
    p_cal.add_argument("--verify", action="store_true", help="compara el calendario con las rebajas reales que se ven en SteamCozy")
    p_cal.set_defaults(func=cmd_calendar)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings.from_env(Path(args.env))
    return args.func(settings, args)


if __name__ == "__main__":
    raise SystemExit(main())

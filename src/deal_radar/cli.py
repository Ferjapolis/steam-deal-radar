from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

import httpx
from rich.console import Console

from .analysis import GameReport, analyze_game, sort_reports
from .calendar import load_calendar, upcoming
from .config import Settings
from .family import FamilyInsights, build_family
from .db import Store, snapshot_key
from .http import make_client
from .itad import ItadClient
from .report import default_csv_path, render_calendar, render_reports, write_csv
from .steam import (
    WishlistUnavailable,
    fetch_app_info,
    fetch_details,
    fetch_owned_games,
    fetch_prices,
    fetch_wishlist,
)
from .web import build_site, serve

console = Console()

SNAPSHOT_NOTICE = (
    "Fuente provisional (tienda de Steam): sin mínimo histórico, y las proyecciones "
    "solo usan las estacionales en las que corriste sync."
)


def cmd_sync(settings: Settings, args: argparse.Namespace) -> int:
    settings.require_sync()
    store = Store(settings.db_path)
    try:
        with make_client() as http:
            if not _sync_family(store, http, settings):
                return 1

            if not settings.itad_api_key:
                _sync_store_prices(store, http, settings.country)
                _sync_details(store, http, settings.country)
                return 0

            itad = ItadClient(settings.itad_api_key, http)
            pending = store.appids_pending_lookup()
            if pending:
                with console.status(f"Buscando {len(pending)} juegos en IsThereAnyDeal..."):
                    for appid in pending:
                        store.save_lookup(appid, itad.lookup_steam_app(appid))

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
            _sync_details(store, http, settings.country)
        return 0
    finally:
        store.close()


def _sync_family(store: Store, http: httpx.Client, settings: Settings) -> bool:
    """Wishlist y biblioteca de cada integrante; la wishlist conjunta es la que se analiza."""
    members = settings.members()
    store.sync_members([(m.steamid, m.name) for m in members])
    for m in members:
        try:
            items = fetch_wishlist(http, m.steamid)
        except WishlistUnavailable as exc:
            console.print(f"[yellow]{m.name}: {exc} Se conserva lo guardado antes.[/]")
            continue
        store.replace_member_wishlist(m.steamid, items)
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
            store.replace_member_library(m.steamid, owned)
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
    try:
        with console.status(f"Datos de {len(pending)} juegos..."):
            infos = fetch_app_info(http, pending, country)
    except httpx.HTTPError:
        console.print("[yellow]Steam cortó las consultas; los datos de sagas faltantes se piden en el próximo sync.[/]")
        return
    for appid in pending:
        store.save_app_info(appid, infos.get(appid))


def _sync_store_prices(store: Store, http: httpx.Client, country: str) -> None:
    """Fuente provisional sin ITAD: guarda una foto del precio actual de la tienda."""
    console.print("[yellow]Sin ITAD_API_KEY: guardo el precio actual de la tienda de Steam.[/]")
    games = store.wishlist_games()
    with console.status("Consultando precios..."):
        prices = fetch_prices(http, [g.appid for g in games], country)
        for appid, point in prices.items():
            store.insert_history(snapshot_key(appid), [point])
    console.print(f"Precios guardados: [bold]{len(prices)}[/] de {len(games)} juegos.")


def _sync_details(store: Store, http: httpx.Client, country: str) -> None:
    """Baja la ficha (portada, descripción, géneros...) de los juegos que no la tienen.
    Las de juegos sin lanzar se vuelven a pedir porque todavía cambian."""
    known = store.details()
    pending = [
        g for g in store.wishlist_games() if g.appid not in known or known[g.appid].get("coming_soon")
    ]
    if not pending:
        return
    saved = 0
    with console.status("Bajando fichas...") as status:
        for i, game in enumerate(pending, 1):
            status.update(f"Ficha {i}/{len(pending)}")
            try:
                details = fetch_details(http, game.appid, country)
            except httpx.HTTPError:
                console.print("[yellow]Steam cortó las consultas; las fichas que faltan se piden en el próximo sync.[/]")
                break
            store.save_details(game.appid, details)
            saved += 1
            if not game.title and details.get("name"):
                store.save_title(game.appid, details["name"])
    console.print(f"Fichas actualizadas: [bold]{saved}[/] de {len(pending)}.")


def _build_reports(settings: Settings, args: argparse.Namespace, today: date) -> list[GameReport]:
    events = load_calendar(settings.calendar_path)
    snapshots = not settings.itad_api_key
    store = Store(settings.db_path)
    try:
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
                )
            )
    finally:
        store.close()

    return sort_reports(reports)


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
    )


def cmd_web(settings: Settings, args: argparse.Namespace) -> int:
    if not _has_data(settings):
        return 1
    today = _today(args)
    snapshots = not settings.itad_api_key
    reports = _build_reports(settings, args, today)
    store = Store(settings.db_path)
    try:
        details = store.details()
        family = _family_insights(store)
    finally:
        store.close()
    out_dir = build_site(
        reports,
        Path("reports") / "web",
        details=details,
        family=family,
        today=today,
        min_cut=args.min_cut,
        source="tienda de Steam" if snapshots else "IsThereAnyDeal",
        notice=SNAPSHOT_NOTICE if snapshots else None,
    )
    try:
        serve(out_dir, args.port, open_browser=not args.no_open)
    except OSError as exc:
        console.print(f"[red]No se pudo usar el puerto {args.port}: {exc}. Probá con --port.[/]")
        return 1
    return 0


def cmd_calendar(settings: Settings, args: argparse.Namespace) -> int:
    events = upcoming(load_calendar(settings.calendar_path), date.today(), kind="seasonal")
    render_calendar(events, console=console)
    return 0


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
    p_web.add_argument("--today", help=argparse.SUPPRESS)
    p_web.set_defaults(func=cmd_web)

    p_cal = sub.add_parser("calendar", help="próximas ofertas estacionales")
    p_cal.set_defaults(func=cmd_calendar)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings.from_env(Path(args.env))
    return args.func(settings, args)


if __name__ == "__main__":
    raise SystemExit(main())

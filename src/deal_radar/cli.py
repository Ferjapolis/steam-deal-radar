from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

from rich.console import Console

from .analysis import analyze_game, sort_reports
from .calendar import load_calendar, upcoming
from .config import Settings
from .db import Store
from .http import make_client
from .itad import ItadClient
from .report import default_csv_path, render_calendar, render_reports, write_csv
from .steam import WishlistUnavailable, fetch_wishlist

console = Console()


def cmd_sync(settings: Settings, args: argparse.Namespace) -> int:
    settings.require_sync()
    store = Store(settings.db_path)
    try:
        with make_client() as http:
            try:
                wishlist = fetch_wishlist(http, settings.steam_id64)
            except WishlistUnavailable as exc:
                console.print(f"[red]{exc}[/]")
                return 1
            store.replace_wishlist(wishlist)
            console.print(f"Wishlist: [bold]{len(wishlist)}[/] juegos.")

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
        return 0
    finally:
        store.close()


def cmd_report(settings: Settings, args: argparse.Namespace) -> int:
    if not settings.db_path.exists():
        console.print("[red]No hay datos todavía. Corré primero: deal-radar sync[/]")
        return 1
    today = date.fromisoformat(args.today) if args.today else date.today()
    events = load_calendar(settings.calendar_path)
    store = Store(settings.db_path)
    try:
        reports = []
        for game in store.wishlist_games():
            points = store.history(game.itad_id) if game.itad_id else []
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
                )
            )
    finally:
        store.close()

    reports = sort_reports(reports)
    if args.only:
        wanted = {v.strip().upper() for v in args.only.split(",")}
        reports = [r for r in reports if r.verdict.upper() in wanted]
    render_reports(reports, min_cut=args.min_cut, console=console)
    if not args.no_csv:
        path = write_csv(reports, Path(args.csv) if args.csv else default_csv_path(today))
        console.print(f"[dim]CSV: {path}[/]")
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

    p_cal = sub.add_parser("calendar", help="próximas ofertas estacionales")
    p_cal.set_defaults(func=cmd_calendar)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings.from_env(Path(args.env))
    return args.func(settings, args)


if __name__ == "__main__":
    raise SystemExit(main())

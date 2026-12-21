from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

from rich.console import Console
from rich.table import Table

from .analysis import GameReport, Verdict
from .models import SaleEvent

VERDICT_STYLE = {
    Verdict.BUY: "bold green",
    Verdict.WAIT: "yellow",
    Verdict.UNLIKELY: "red",
    Verdict.FEW_DATA: "dim",
    Verdict.NO_DATA: "dim",
}


def _usd(value: float | None) -> str:
    return "—" if value is None else f"{value:,.2f}"


def render_reports(reports: list[GameReport], *, min_cut: int, console: Console | None = None) -> None:
    console = console or Console()
    goal = f"−{min_cut}%"
    if any(r.low_price is not None for r in reports):
        goal += " o mínimo histórico"
    table = Table(
        title=f"Wishlist — objetivo: {goal} (precios en US$)",
        show_lines=False,
        header_style="bold",
    )
    table.add_column("Juego", overflow="fold", max_width=34)
    table.add_column("Ahora", justify="right")
    table.add_column("Normal", justify="right")
    table.add_column("Mín. hist.", justify="right")
    table.add_column("Típico", justify="right")
    table.add_column("Acierto", justify="right")
    table.add_column("Veredicto")
    table.add_column("Detalle", overflow="fold")

    for r in reports:
        now = _usd(r.current_price) + (f" (−{r.current_cut}%)" if r.current_cut else "")
        table.add_row(
            r.title,
            now,
            _usd(r.regular),
            _usd(r.low_price),
            f"−{r.typical_cut}%" if r.typical_cut else "—",
            f"{r.hit_rate:.0%}" if r.hit_rate is not None else "—",
            f"[{VERDICT_STYLE.get(r.verdict, '')}]{r.verdict}[/]",
            r.reason,
        )
    console.print(table)
    console.print(
        "[dim]Típico = mediana de los últimos 3 descuentos estacionales. "
        "Acierto = qué tan seguido llegó al objetivo en las últimas estacionales (pesan más las recientes).[/]"
    )


def render_calendar(events: list[SaleEvent], console: Console | None = None) -> None:
    console = console or Console()
    table = Table(title="Próximas ofertas estacionales", header_style="bold")
    table.add_column("Evento")
    table.add_column("Desde")
    table.add_column("Hasta")
    table.add_column("Estado")
    for e in events:
        table.add_row(
            e.name,
            f"{e.start:%d/%m/%Y}",
            f"{e.end:%d/%m/%Y}",
            "estimada" if e.is_estimated else "confirmada",
        )
    console.print(table)


def write_csv(reports: list[GameReport], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "appid", "title", "priority", "currency", "regular", "current_price", "current_cut",
                "low_price", "low_date", "best_cut", "typical_cut", "hit_rate", "days_discounted_365",
                "next_event", "next_event_start", "next_event_estimated", "probability",
                "expected_cut", "expected_price", "verdict", "reason",
            ]
        )
        for r in reports:
            f = r.forecast
            writer.writerow(
                [
                    r.appid, r.title, r.priority, r.currency, r.regular, r.current_price, r.current_cut,
                    r.low_price, r.low_date, r.best_cut, r.typical_cut,
                    None if r.hit_rate is None else round(r.hit_rate, 3), r.days_discounted_365,
                    f.event.name if f else None,
                    f.event.start if f else None,
                    f.event.is_estimated if f else None,
                    round(f.probability, 3) if f else None,
                    f.expected_cut if f else None,
                    f.expected_price if f else None,
                    r.verdict, r.reason,
                ]
            )
    return path


def default_csv_path(today: date) -> Path:
    return Path("reports") / f"proyeccion_{today:%Y-%m-%d}.csv"

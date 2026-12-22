"""PDF para compartir: un resumen impreso de la wishlist del grupo y de lo que juegan.

Se arma como HTML de impresión (sin JavaScript) a partir del mismo `data.json` de la web y
lo convierte con el Chrome o Edge que haya instalado (`--print-to-pdf`). No incluye
SteamID ni claves: solo nombres, juegos, precios y horas.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from html import escape
from pathlib import Path

PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
TOP_BUY = 25
TOP_SHARED = 15
TOP_BARS = 10

CSS = """
@page { size: A4; margin: 14mm 12mm; }
* { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { font: 10pt/1.4 "Segoe UI", system-ui, sans-serif; color: #1b1f24; margin: 0; }
h1 { font-size: 20pt; margin: 0; }
h2 { font-size: 13pt; margin: 18px 0 6px; border-bottom: 1px solid #d0d5dd; padding-bottom: 3px; break-after: avoid; }
p { margin: 3px 0; } .muted { color: #667085; font-size: 9pt; }
.tiles { display: flex; gap: 8px; margin: 12px 0 4px; }
.tile { flex: 1; border: 1px solid #d0d5dd; border-radius: 6px; padding: 6px 10px; }
.tile b { display: block; font-size: 15pt; }
table { border-collapse: collapse; width: 100%; font-size: 9pt; }
th, td { text-align: left; padding: 3px 8px 3px 0; border-bottom: 1px solid #eaecf0; vertical-align: top; }
th { font-weight: 600; } tr { break-inside: avoid; } td.n, th.n { text-align: right; white-space: nowrap; }
.off { color: #16794a; font-weight: 600; }
.bars { display: grid; grid-template-columns: 150px minmax(0, 1fr) 34px; gap: 3px 8px; align-items: center; font-size: 9pt; break-inside: avoid; }
.track { display: flex; gap: 1px; height: 10px; } .track span { display: block; height: 100%; }
.val { text-align: right; font-weight: 600; }
.legend { font-size: 9pt; margin: 2px 0 6px; } .legend i { display: inline-block; width: 12px; height: 3px; margin: 0 4px 2px 10px; }
.cols { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 0 18px; }
.cols > div { break-inside: avoid; min-width: 0; }
footer { margin-top: 18px; color: #667085; font-size: 8.5pt; }
"""


def _money(value: float | None) -> str:
    return "—" if value is None else f"US${value:,.2f}"


def _plain(text: str) -> str:
    return text.replace("\u00a0", " ")


def _tally(wishes: list[tuple[dict, str]], keys_of) -> list[tuple[str, dict[str, int]]]:
    """Cuenta deseos (juego × integrante) por clave, repartidos por integrante."""
    counts: dict[str, dict[str, int]] = {}
    for game, who in wishes:
        for key in set(keys_of(game)):
            by = counts.setdefault(key, {})
            by[who] = by.get(who, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-sum(kv[1].values()), kv[0].lower()))


def _bars(rows: list[tuple[str, dict[str, int]]], members: list[str]) -> str:
    if not rows:
        return '<p class="muted">Sin datos.</p>'
    top = max(sum(by.values()) for _, by in rows)
    cells = []
    for name, by in rows:
        segments = "".join(
            f'<span style="width:{n / top * 100:.1f}%;background:{PALETTE[members.index(who) % 8]}" '
            f'title="{escape(who)}: {n}"></span>'
            for who, n in sorted(by.items(), key=lambda kv: -kv[1])
            if who in members
        )
        cells.append(
            f"<div>{escape(_plain(name))}</div><div class=\"track\">{segments}</div>"
            f'<div class="val">{sum(by.values())}</div>'
        )
    return f'<div class="bars">{"".join(cells)}</div>'


def _legend(members: list[str]) -> str:
    items = "".join(
        f'<i style="background:{PALETTE[i % 8]}"></i>{escape(name)}' for i, name in enumerate(members)
    )
    return f'<div class="legend">{items}</div>'


def _table(headers: list[str], rows: list[list[str]], numeric: tuple[int, ...] = ()) -> str:
    head = "".join(f'<th class="n">{escape(h)}</th>' if i in numeric else f"<th>{escape(h)}</th>" for i, h in enumerate(headers))
    body = "".join(
        "<tr>" + "".join(f'<td class="n">{c}</td>' if i in numeric else f"<td>{c}</td>" for i, c in enumerate(row)) + "</tr>"
        for row in rows
    )
    return f"<table><tr>{head}</tr>{body}</table>"


def _hours(value: float) -> str:
    return f"{value:,.1f} h".replace(",", " ")


def build_print_html(data: dict) -> str:
    family = data.get("family") or {}
    members: list[str] = family.get("members", [])
    games = [g for g in data["games"] if (g.get("family") or {}).get("wanted_by")]
    wishes = [(g, who) for g in games for who in g["family"]["wanted_by"]]
    shared = sum(len(g["family"]["wanted_by"]) > 1 for g in games)
    # lo que otro integrante ya tiene, es de un jugador y admite Préstamo familiar no hace falta comprarlo
    covered = [g for g in games if g["family"].get("coverage") == "covered"]
    to_buy = [g for g in games if g["family"].get("coverage") != "covered"]
    priced = [g for g in to_buy if g["current_price"] is not None]
    saved = sum(g["current_price"] or 0 for g in covered)
    on_sale = [g for g in to_buy if g["verdict"] == "COMPRAR"]

    tiles = "".join(
        f'<div class="tile"><b>{escape(str(value))}</b>{escape(label)}</div>'
        for value, label in [
            (len(games), "juegos deseados"),
            (len(wishes), "deseos en total"),
            (shared, "deseados por 2 o más"),
            (len(on_sale), f"en oferta hoy (−{data['min_cut']}% o más)"),
            (_money(sum(g["current_price"] for g in priced)).replace(".00", ""), "costo hoy, sin los ya cubiertos"),
        ]
        + ([(_money(saved).replace(".00", ""), f"ahorro: {len(covered)} juegos cubiertos por Préstamo familiar")] if covered else [])
    )

    buy = sorted(on_sale, key=lambda g: (-len(g["family"]["wanted_by"]), -g["current_cut"], g["title"].lower()))[:TOP_BUY]
    buy_rows = [
        [
            escape(g["title"]),
            escape(", ".join(g["family"]["wanted_by"])),
            f'<span class="off">{_money(g["current_price"])}</span> <span class="muted">({_money(g["regular"])})</span>',
            f'<span class="off">−{g["current_cut"]}%</span>',
            escape(", ".join(g["family"]["owned_by"])) or "—",
        ]
        for g in buy
    ]

    covered_rows = [
        [
            escape(g["title"]),
            escape(", ".join(w for w in g["family"]["wanted_by"] if w not in g["family"]["owned_by"])),
            escape(", ".join(f"{who} ({_hours(g['family'].get('owned_hours', {}).get(who, 0))})" for who in g["family"]["owned_by"])),
            _money(g["current_price"]),
        ]
        for g in sorted(covered, key=lambda g: -(g["current_price"] or 0))
    ]
    top = sorted(
        (g for g in games if len(g["family"]["wanted_by"]) > 1),
        key=lambda g: (-len(g["family"]["wanted_by"]), -g["family"]["score"], g["title"].lower()),
    )[:TOP_SHARED]
    top_rows = [
        [
            escape(g["title"]),
            escape(", ".join(g["family"]["wanted_by"])),
            _money(g["current_price"]) + (f' <span class="muted">(−{g["current_cut"]}%)</span>' if g["current_cut"] else ""),
        ]
        for g in top
    ]

    genres = _tally(wishes, lambda g: (g.get("details") or {}).get("genres", []))[:TOP_BARS]
    per_category: dict[str, int] = {}
    for g in games:
        for c in set((g.get("details") or {}).get("categories", [])):
            per_category[c] = per_category.get(c, 0) + 1
    common = {c for c, n in per_category.items() if games and n / len(games) > 0.8}
    categories = _tally(
        wishes, lambda g: [c for c in (g.get("details") or {}).get("categories", []) if c not in common]
    )[:TOP_BARS]
    developers = [r for r in _tally(wishes, lambda g: (g.get("details") or {}).get("developers", [])) if sum(r[1].values()) > 1][:TOP_BARS]
    sagas = [r for r in _tally(wishes, lambda g: [g["family"]["saga"]] if g["family"].get("saga") else []) if sum(r[1].values()) > 1][:8]

    profile_rows = []
    for who in members:
        mine = [g for g, w in wishes if w == who]
        mine_to_buy = [g for g in mine if g["family"].get("coverage") != "covered"]
        mine_wishes = [(g, who) for g in mine]
        pick = lambda keys, n: ", ".join(  # noqa: E731
            f"{escape(_plain(k))} ({sum(by.values())})" for k, by in _tally(mine_wishes, keys)[:n]
        ) or "—"
        profile_rows.append(
            [
                escape(who),
                str(len(mine)),
                pick(lambda g: (g.get("details") or {}).get("genres", []), 3),
                pick(lambda g: [c for c in (g.get("details") or {}).get("categories", []) if c not in common], 3),
                _money(sum(g["current_price"] for g in mine_to_buy if g["current_price"] is not None)),
            ]
        )

    sections = [
        f"<h2>Para comprar hoy</h2><p class=\"muted\">Lo que alguien del grupo desea y hoy está con descuento, empezando por lo que más integrantes quieren. "
        f"Entre paréntesis, el precio normal. «Ya lo tiene» indica quién lo tiene en su biblioteca.</p>"
        + _table(["Juego", "Lo desean", "Precio hoy", "Desc.", "Ya lo tiene"], buy_rows, numeric=(3,)),
    ]
    if covered_rows:
        sections.append(
            "<h2>Ya cubiertos por el grupo</h2>"
            '<p class="muted">Otro integrante ya los tiene, son de un jugador y admiten Préstamo familiar: no hace falta comprarlos. '
            "Quien presta no puede jugar a la vez que el prestatario.</p>"
            + _table(["Juego", "Lo desea", "Lo tiene (horas)", "Precio hoy"], covered_rows, numeric=(3,))
        )
    if top_rows:
        sections.append(
            "<h2>Deseados por más de un integrante</h2>" + _table(["Juego", "Lo desean", "Precio hoy"], top_rows)
        )
    sections.append(
        "<h2>Qué se desea más</h2>"
        + (_legend(members) if len(members) > 1 else "")
        + '<div class="cols"><div><h3>Géneros</h3>'
        + _bars(genres, members)
        + "</div><div><h3>Categorías</h3>"
        + _bars(categories, members)
        + "</div></div>"
        + (f'<p class="muted">Se omiten las categorías que casi todos los juegos tienen: {escape(", ".join(sorted(map(_plain, common))))}.</p>' if common else "")
    )
    if developers or sagas:
        sections.append(
            '<div class="cols">'
            + (f"<div><h3>Desarrolladores</h3>{_bars(developers, members)}</div>" if developers else "")
            + (f"<div><h3>Sagas</h3>{_bars(sagas, members)}</div>" if sagas else "")
            + "</div>"
        )
    if len(members) > 1:
        sections.append(
            "<h2>Perfil de cada integrante</h2>"
            + _table(["Integrante", "Deseos", "Géneros", "Categorías", "Costo hoy"], profile_rows, numeric=(1, 4))
        )

    play = data.get("playtime") or {}
    if play.get("has"):
        per = play["per_member"]
        play_rows = [
            [escape(name), str(per[name]["games"]) if per[name]["games"] else "—",
             _hours(per[name]["hours"]) if per[name]["games"] else "biblioteca oculta",
             str(per[name]["unplayed"]) if per[name]["games"] else "—",
             _hours(per[name]["hours_2w"]) if per[name]["games"] else "—"]
            for name in play["members"]
        ]
        most_played = [
            (g["title"], {who: round(h) for who, h in g["hours"].items()}) for g in play["games"][:TOP_BARS]
        ]
        sections.append(
            "<h2>Lo que juegan</h2>"
            + _table(["Integrante", "Juegos", "Horas", "Sin jugar", "Últimas 2 semanas"], play_rows, numeric=(1, 2, 3, 4))
            + '<div class="cols"><div><h3>Juegos más jugados (horas)</h3>'
            + _bars(most_played, play["members"])
            + "</div><div><h3>Sagas por horas</h3>"
            + _bars([(s["name"], {w: round(h) for w, h in s["players"].items()}) for s in play["sagas"][:TOP_BARS]], play["members"])
            + "</div></div>"
        )

    return (
        '<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Steam Deal Radar</title>'
        f"<style>{CSS}</style></head><body>"
        f"<h1>Steam Deal Radar — resumen del grupo</h1>"
        f'<p class="muted">{escape(", ".join(members))} · generado el {escape(data["generated_on"])} · precios de {escape(data["source"])}, en US$</p>'
        f'<div class="tiles">{tiles}</div>'
        + "".join(sections)
        + "<footer>Las ofertas y precios cambian a diario: este resumen vale para la fecha indicada. "
        "Los deseos y las horas salen de los perfiles públicos de Steam; si alguien tiene el perfil privado no aparece. "
        "No es el Replay oficial de Steam.</footer></body></html>"
    )


def find_browser() -> Path | None:
    for name in ("msedge", "chrome", "google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return Path(found)
    roots = [os.environ.get(v) for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    for root in filter(None, roots):
        for rel in (
            r"Microsoft\Edge\Application\msedge.exe",
            r"Google\Chrome\Application\chrome.exe",
        ):
            if (Path(root) / rel).exists():
                return Path(root) / rel
    return None


def render_pdf(html_path: Path, pdf_path: Path, browser: Path | None = None) -> None:
    browser = browser or find_browser()
    if browser is None:
        raise RuntimeError("No encontré Edge ni Chrome para generar el PDF.")
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        subprocess.run(
            [
                str(browser), "--headless", "--disable-gpu", "--no-pdf-header-footer",
                f"--user-data-dir={profile}",
                f"--print-to-pdf={pdf_path.resolve()}",
                html_path.resolve().as_uri(),
            ],
            check=True,
            capture_output=True,
            timeout=120,
        )
    if not pdf_path.exists():
        raise RuntimeError("El navegador terminó sin generar el PDF.")

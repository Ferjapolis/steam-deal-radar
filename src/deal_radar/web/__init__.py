"""Web estática con el resumen del reporte: `index.html` + `data.json`."""

from __future__ import annotations

import json
import shutil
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
    notice: str | None = None,
    family: FamilyInsights | None = None,
) -> Path:
    counts = Counter(r.verdict for r in reports)
    data = {
        "generated_on": f"{today:%d/%m/%Y}",
        "min_cut": min_cut,
        "source": source,
        "notice": notice,
        "summary": {v: counts[v] for v in VERDICT_ORDER if counts[v]},
        "family": _family_json(family),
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
                "family": _game_family(family, r.appid),
            }
            for r in reports
        ],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.copyfile(PAGE, out_dir / "index.html")
    return out_dir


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


def _game_family(family: FamilyInsights | None, appid: int) -> dict | None:
    game = family.games.get(appid) if family else None
    if game is None:
        return None
    return {
        "wanted_by": game.wanted_by,
        "owned_by": game.owned_by,
        "saga": game.saga,
        "saga_owned": game.saga_owned,
        "saga_hours": game.saga_hours,
        "score": game.score,
    }


def serve(directory: Path, port: int, *, open_browser: bool = True) -> None:
    """Sirve `directory` solo en esta máquina hasta Ctrl+C."""
    handler = partial(SimpleHTTPRequestHandler, directory=str(directory))
    with ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Web en {url} (Ctrl+C para salir)")
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

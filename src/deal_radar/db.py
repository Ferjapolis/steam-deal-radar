from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import duckdb

from .models import ItadGame, PricePoint, WishlistItem

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    appid          INTEGER PRIMARY KEY,
    itad_id        VARCHAR,
    title          VARCHAR,
    priority       INTEGER,
    wishlisted_at  TIMESTAMP,
    on_wishlist    BOOLEAN NOT NULL DEFAULT TRUE,
    lookup_done    BOOLEAN NOT NULL DEFAULT FALSE,
    history_synced TIMESTAMP
);

CREATE TABLE IF NOT EXISTS price_history (
    itad_id  VARCHAR   NOT NULL,
    ts       TIMESTAMP NOT NULL,
    price    DOUBLE    NOT NULL,
    regular  DOUBLE    NOT NULL,
    cut      INTEGER   NOT NULL,
    currency VARCHAR   NOT NULL,
    PRIMARY KEY (itad_id, ts)
);

CREATE TABLE IF NOT EXISTS game_details (
    appid      INTEGER PRIMARY KEY,
    details    VARCHAR   NOT NULL,  -- JSON de la ficha de la tienda
    fetched_at TIMESTAMP NOT NULL DEFAULT now()
);
"""


@dataclass(frozen=True)
class GameRow:
    appid: int
    itad_id: str | None
    title: str | None
    priority: int | None


def snapshot_key(appid: int) -> str:
    return f"steam:{appid}"


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.con = duckdb.connect(str(path))
        self.con.execute(SCHEMA)

    def close(self) -> None:
        self.con.close()

    # --- wishlist -------------------------------------------------------
    def replace_wishlist(self, items: list[WishlistItem]) -> None:
        """Marca la wishlist actual; los que salieron quedan con on_wishlist = false
        (se conserva su historial por si vuelven)."""
        self.con.execute("BEGIN")
        self.con.execute("UPDATE games SET on_wishlist = FALSE")
        for item in items:
            self.con.execute(
                """
                INSERT INTO games (appid, priority, wishlisted_at, on_wishlist)
                VALUES (?, ?, ?, TRUE)
                ON CONFLICT (appid) DO UPDATE SET
                    priority = excluded.priority,
                    wishlisted_at = excluded.wishlisted_at,
                    on_wishlist = TRUE
                """,
                [item.appid, item.priority, item.added_at],
            )
        self.con.execute("COMMIT")

    def appids_pending_lookup(self) -> list[int]:
        rows = self.con.execute(
            "SELECT appid FROM games WHERE on_wishlist AND NOT lookup_done ORDER BY appid"
        ).fetchall()
        return [r[0] for r in rows]

    def save_lookup(self, appid: int, game: ItadGame | None) -> None:
        self.con.execute(
            "UPDATE games SET itad_id = ?, title = COALESCE(?, title), lookup_done = TRUE WHERE appid = ?",
            [game.id if game else None, game.title if game else None, appid],
        )

    def save_title(self, appid: int, title: str) -> None:
        self.con.execute("UPDATE games SET title = ? WHERE appid = ?", [title, appid])

    def save_details(self, appid: int, details: dict) -> None:
        self.con.execute(
            "INSERT OR REPLACE INTO game_details (appid, details) VALUES (?, ?)",
            [appid, json.dumps(details, ensure_ascii=False)],
        )

    def details(self) -> dict[int, dict]:
        rows = self.con.execute("SELECT appid, details FROM game_details").fetchall()
        return {appid: json.loads(raw) for appid, raw in rows}

    def wishlist_games(self) -> list[GameRow]:
        rows = self.con.execute(
            """
            SELECT appid, itad_id, title, priority FROM games
            WHERE on_wishlist
            ORDER BY COALESCE(NULLIF(priority, 0), 999999), appid
            """
        ).fetchall()
        return [GameRow(*r) for r in rows]

    # --- historial ------------------------------------------------------
    # price_history.itad_id es la clave de la serie: el id de ITAD o, para las
    # fotos tomadas de la tienda, `snapshot_key(appid)`.
    def last_history_ts(self, itad_id: str) -> datetime | None:
        row = self.con.execute(
            "SELECT max(ts) FROM price_history WHERE itad_id = ?", [itad_id]
        ).fetchone()
        return row[0] if row else None

    def insert_history(self, itad_id: str, points: list[PricePoint]) -> int:
        before = self._count(itad_id)
        for p in points:
            self.con.execute(
                """
                INSERT INTO price_history (itad_id, ts, price, regular, cut, currency)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT DO NOTHING
                """,
                [itad_id, p.ts, p.price, p.regular, p.cut, p.currency],
            )
        self.con.execute(
            "UPDATE games SET history_synced = now() WHERE itad_id = ?", [itad_id]
        )
        return self._count(itad_id) - before

    def history(self, itad_id: str) -> list[PricePoint]:
        rows = self.con.execute(
            """
            SELECT ts, price, regular, cut, currency FROM price_history
            WHERE itad_id = ? ORDER BY ts
            """,
            [itad_id],
        ).fetchall()
        return [PricePoint(*r) for r in rows]

    def _count(self, itad_id: str) -> int:
        return self.con.execute(
            "SELECT count(*) FROM price_history WHERE itad_id = ?", [itad_id]
        ).fetchone()[0]

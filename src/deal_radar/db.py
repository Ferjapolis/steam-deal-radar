from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import duckdb

from .models import AppInfo, ItadGame, OwnedGame, PricePoint, WishlistItem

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

CREATE TABLE IF NOT EXISTS members (
    steamid VARCHAR PRIMARY KEY,
    name    VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS member_wishlist (
    steamid       VARCHAR NOT NULL,
    appid         INTEGER NOT NULL,
    priority      INTEGER,
    wishlisted_at TIMESTAMP,
    PRIMARY KEY (steamid, appid)
);

CREATE TABLE IF NOT EXISTS member_library (
    steamid          VARCHAR NOT NULL,
    appid            INTEGER NOT NULL,
    name             VARCHAR,
    playtime_minutes INTEGER NOT NULL,
    PRIMARY KEY (steamid, appid)
);

CREATE TABLE IF NOT EXISTS app_info (
    appid     INTEGER PRIMARY KEY,
    name      VARCHAR,
    franchise VARCHAR,
    developer VARCHAR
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

    # --- grupo familiar -------------------------------------------------
    def sync_members(self, members: list[tuple[str, str]]) -> None:
        """Deja solo a estos integrantes (steamid, nombre) y borra los datos de los demás."""
        ids = [m[0] for m in members]
        self.con.execute("BEGIN")
        for table in ("members", "member_wishlist", "member_library"):
            self.con.execute(f"DELETE FROM {table} WHERE steamid NOT IN (SELECT unnest(?))", [ids])
        for steamid, name in members:
            self.con.execute(
                "INSERT INTO members VALUES (?, ?) ON CONFLICT (steamid) DO UPDATE SET name = excluded.name",
                [steamid, name],
            )
        self.con.execute("COMMIT")

    def members(self) -> dict[str, str]:
        return dict(self.con.execute("SELECT steamid, name FROM members ORDER BY name").fetchall())

    def replace_member_wishlist(self, steamid: str, items: list[WishlistItem]) -> None:
        self.con.execute("BEGIN")
        self.con.execute("DELETE FROM member_wishlist WHERE steamid = ?", [steamid])
        for item in items:
            self.con.execute(
                "INSERT OR REPLACE INTO member_wishlist VALUES (?, ?, ?, ?)",
                [steamid, item.appid, item.priority, item.added_at],
            )
        self.con.execute("COMMIT")

    def union_wishlist(self) -> list[WishlistItem]:
        """Wishlist conjunta: mejor prioridad y fecha más antigua entre los integrantes."""
        rows = self.con.execute(
            """
            SELECT appid, min(NULLIF(priority, 0)), min(wishlisted_at)
            FROM member_wishlist GROUP BY appid ORDER BY appid
            """
        ).fetchall()
        return [WishlistItem(*r) for r in rows]

    def member_wishlists(self) -> dict[str, set[int]]:
        result: dict[str, set[int]] = {}
        for steamid, appid in self.con.execute("SELECT steamid, appid FROM member_wishlist").fetchall():
            result.setdefault(steamid, set()).add(appid)
        return result

    def replace_member_library(self, steamid: str, games: list[OwnedGame]) -> None:
        self.con.execute("BEGIN")
        self.con.execute("DELETE FROM member_library WHERE steamid = ?", [steamid])
        for g in games:
            self.con.execute(
                "INSERT OR REPLACE INTO member_library VALUES (?, ?, ?, ?)",
                [steamid, g.appid, g.name, g.playtime_minutes],
            )
        self.con.execute("COMMIT")

    def member_libraries(self) -> dict[str, dict[int, tuple[str | None, int]]]:
        result: dict[str, dict[int, tuple[str | None, int]]] = {}
        rows = self.con.execute("SELECT steamid, appid, name, playtime_minutes FROM member_library").fetchall()
        for steamid, appid, name, minutes in rows:
            result.setdefault(steamid, {})[appid] = (name, minutes)
        return result

    def app_infos(self) -> dict[int, AppInfo]:
        rows = self.con.execute("SELECT appid, name, franchise, developer FROM app_info").fetchall()
        return {r[0]: AppInfo(*r[1:]) for r in rows}

    def save_app_info(self, appid: int, info: AppInfo | None) -> None:
        """`None` = la tienda no lo conoce; se guarda vacío para no volver a pedirlo."""
        info = info or AppInfo(None)
        self.con.execute(
            "INSERT OR REPLACE INTO app_info VALUES (?, ?, ?, ?)",
            [appid, info.name, info.franchise, info.developer],
        )

    def titles(self) -> dict[int, str]:
        rows = self.con.execute("SELECT appid, title FROM games WHERE title IS NOT NULL").fetchall()
        return dict(rows)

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

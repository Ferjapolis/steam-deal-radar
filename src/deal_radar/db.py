from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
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
    playtime_2weeks  INTEGER NOT NULL DEFAULT 0,
    last_played      TIMESTAMP,
    PRIMARY KEY (steamid, appid)
);

CREATE TABLE IF NOT EXISTS member_steam_achievements (
    steamid    VARCHAR   NOT NULL,
    appid      INTEGER   NOT NULL,
    unlocked   INTEGER   NOT NULL,
    total      INTEGER   NOT NULL,
    fetched_at TIMESTAMP NOT NULL,
    PRIMARY KEY (steamid, appid)
);

CREATE TABLE IF NOT EXISTS app_info (
    appid     INTEGER PRIMARY KEY,
    name      VARCHAR,
    franchise VARCHAR,
    developer VARCHAR
);

CREATE TABLE IF NOT EXISTS sync_runs (
    ts TIMESTAMP PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS wishlist_events (
    steamid VARCHAR   NOT NULL,
    appid   INTEGER   NOT NULL,
    kind    VARCHAR   NOT NULL,  -- 'added' | 'removed'
    ts      TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS library_log (
    steamid          VARCHAR   NOT NULL,
    appid            INTEGER   NOT NULL,
    ts               TIMESTAMP NOT NULL,
    playtime_minutes INTEGER   NOT NULL,
    baseline         BOOLEAN   NOT NULL,  -- visto en el primer sync del integrante: no se sabe cuándo se compró
    PRIMARY KEY (steamid, appid, ts)
);

CREATE TABLE IF NOT EXISTS game_details (
    appid      INTEGER PRIMARY KEY,
    details    VARCHAR   NOT NULL,  -- JSON de la ficha de la tienda
    fetched_at TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS purchase_history (
    steamid       VARCHAR NOT NULL,
    seq           INTEGER NOT NULL,  -- orden del archivo; las filas repetidas son compras reales
    day           DATE,
    kind          VARCHAR NOT NULL,
    raw_type      VARCHAR,
    items         VARCHAR NOT NULL,  -- JSON
    total         DOUBLE,
    currency      VARCHAR,
    payment       VARCHAR,           -- categoría (cartera/tarjeta/mixto/clave), nunca dígitos de tarjeta
    wallet_change DOUBLE,
    list_price    DOUBLE,
    discount_pct  INTEGER,
    PRIMARY KEY (steamid, seq)
);

CREATE TABLE IF NOT EXISTS external_data (
    appid      INTEGER   NOT NULL,
    source     VARCHAR   NOT NULL,  -- 'reviews' | 'cheapshark'
    data       VARCHAR   NOT NULL,  -- JSON
    fetched_at TIMESTAMP NOT NULL,
    PRIMARY KEY (appid, source)
);

-- Datasets públicos unidos (ver datasets.py): una fila por juego y fuente.
CREATE TABLE IF NOT EXISTS dataset_catalog (
    appid        INTEGER NOT NULL,
    source       VARCHAR NOT NULL,
    name         VARCHAR,
    release_date DATE,
    price        DOUBLE,   -- precio de lista en US$ al momento del dataset
    owners_low   BIGINT,   -- dueños estimados (rango)
    owners_high  BIGINT,
    peak_ccu     BIGINT,
    metacritic   INTEGER,
    positive     BIGINT,
    negative     BIGINT,
    recommendations BIGINT,
    achievements BIGINT,
    avg_playtime_min    BIGINT,
    median_playtime_min BIGINT,
    genres       VARCHAR,  -- JSON
    categories   VARCHAR,  -- JSON
    developers   VARCHAR,  -- JSON
    publishers   VARCHAR,  -- JSON
    PRIMARY KEY (appid, source)
);

-- Precios diarios de datasets públicos (US$ de la tienda de EE. UU.): una fila por juego, fuente y día.
CREATE TABLE IF NOT EXISTS dataset_prices (
    appid        INTEGER NOT NULL,
    source       VARCHAR NOT NULL,
    day          DATE    NOT NULL,
    initial      DOUBLE,   -- precio de lista ese día
    final        DOUBLE,   -- precio cobrado ese día
    discount_pct INTEGER,
    PRIMARY KEY (appid, source, day)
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
        self.con.execute("ALTER TABLE member_library ADD COLUMN IF NOT EXISTS playtime_2weeks INTEGER DEFAULT 0")
        self.con.execute("ALTER TABLE member_library ADD COLUMN IF NOT EXISTS last_played TIMESTAMP")
        # wishlists guardadas antes de registrar eventos: línea base con la fecha de Steam
        self.con.execute(
            """
            INSERT INTO wishlist_events
            SELECT steamid, appid, 'added', COALESCE(wishlisted_at, now()) FROM member_wishlist mw
            WHERE NOT EXISTS (SELECT 1 FROM wishlist_events e WHERE e.steamid = mw.steamid)
            """
        )
        # historias previas al registro de syncs: se toman de las fotos de precio
        self.con.execute(
            """
            INSERT INTO sync_runs SELECT DISTINCT ts FROM price_history
            WHERE itad_id LIKE 'steam:%' AND NOT EXISTS (SELECT 1 FROM sync_runs)
            """
        )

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
        for table in ("members", "member_wishlist", "member_library", "purchase_history", "member_steam_achievements"):
            self.con.execute(f"DELETE FROM {table} WHERE steamid NOT IN (SELECT unnest(?))", [ids])
        for steamid, name in members:
            self.con.execute(
                "INSERT INTO members VALUES (?, ?) ON CONFLICT (steamid) DO UPDATE SET name = excluded.name",
                [steamid, name],
            )
        self.con.execute("COMMIT")

    def members(self) -> dict[str, str]:
        return dict(self.con.execute("SELECT steamid, name FROM members ORDER BY name").fetchall())

    def begin_run(self, now: datetime) -> None:
        self.con.execute("INSERT OR IGNORE INTO sync_runs VALUES (?)", [now])

    def replace_member_wishlist(
        self, steamid: str, items: list[WishlistItem], now: datetime | None = None
    ) -> None:
        now = now or datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        previous = {
            r[0] for r in self.con.execute("SELECT appid FROM member_wishlist WHERE steamid = ?", [steamid]).fetchall()
        }
        has_events = self.con.execute(
            "SELECT count(*) FROM wishlist_events WHERE steamid = ?", [steamid]
        ).fetchone()[0]
        current = {i.appid: i for i in items}
        # Primera vez: línea base con la fecha en que Steam dice que se agregó cada juego.
        added = set(current) if not has_events else set(current) - previous
        removed = set() if not has_events else previous - set(current)
        self.con.execute("BEGIN")
        for appid in added:
            self.con.execute(
                "INSERT INTO wishlist_events VALUES (?, ?, 'added', ?)",
                [steamid, appid, current[appid].added_at or now],
            )
        for appid in removed:
            self.con.execute("INSERT INTO wishlist_events VALUES (?, ?, 'removed', ?)", [steamid, appid, now])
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

    def replace_member_library(
        self, steamid: str, games: list[OwnedGame], now: datetime | None = None
    ) -> None:
        now = now or datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        last = dict(
            self.con.execute(
                """
                SELECT appid, arg_max(playtime_minutes, ts) FROM library_log
                WHERE steamid = ? GROUP BY appid
                """,
                [steamid],
            ).fetchall()
        )
        baseline = not last
        self.con.execute("BEGIN")
        for g in games:
            if last.get(g.appid) != g.playtime_minutes:
                self.con.execute(
                    "INSERT OR IGNORE INTO library_log VALUES (?, ?, ?, ?, ?)",
                    [steamid, g.appid, now, g.playtime_minutes, baseline],
                )
        self.con.execute("DELETE FROM member_library WHERE steamid = ?", [steamid])
        for g in games:
            self.con.execute(
                """
                INSERT OR REPLACE INTO member_library
                    (steamid, appid, name, playtime_minutes, playtime_2weeks, last_played)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [steamid, g.appid, g.name, g.playtime_minutes, g.playtime_2weeks, g.last_played],
            )
        self.con.execute("COMMIT")

    def member_libraries(self) -> dict[str, dict[int, tuple[str | None, int]]]:
        result: dict[str, dict[int, tuple[str | None, int]]] = {}
        rows = self.con.execute("SELECT steamid, appid, name, playtime_minutes FROM member_library").fetchall()
        for steamid, appid, name, minutes in rows:
            result.setdefault(steamid, {})[appid] = (name, minutes)
        return result

    def sync_run_days(self) -> list[date]:
        return [r[0].date() for r in self.con.execute("SELECT ts FROM sync_runs ORDER BY ts").fetchall()]

    def wishlist_events(self) -> list[tuple[str, int, str, datetime]]:
        return self.con.execute("SELECT steamid, appid, kind, ts FROM wishlist_events").fetchall()

    def library_log(self) -> list[tuple[str, int, datetime, int, bool]]:
        return self.con.execute(
            "SELECT steamid, appid, ts, playtime_minutes, baseline FROM library_log"
        ).fetchall()

    def price_series(self, appids: list[int], itad: bool) -> dict[int, list[PricePoint]]:
        """Serie de cada juego: fotos de la tienda, o el historial de ITAD si se usa su clave."""
        series: dict[int, list[PricePoint]] = {}
        for appid in appids:
            key = (
                self.con.execute("SELECT itad_id FROM games WHERE appid = ?", [appid]).fetchone() or [None]
            )[0] if itad else snapshot_key(appid)
            if key:
                series[appid] = self.history(key)
        return series

    def save_steam_achievements(self, steamid: str, appid: int, unlocked: int, total: int, now: datetime) -> None:
        self.con.execute(
            "INSERT OR REPLACE INTO member_steam_achievements VALUES (?, ?, ?, ?, ?)", [steamid, appid, unlocked, total, now]
        )

    def steam_achievements(self) -> dict[tuple[str, int], tuple[int, int, datetime]]:
        rows = self.con.execute("SELECT steamid, appid, unlocked, total, fetched_at FROM member_steam_achievements").fetchall()
        return {(steamid, appid): (unlocked, total, at) for steamid, appid, unlocked, total, at in rows}

    def member_playtime(self) -> list[tuple[str, int, str | None, int, int, datetime | None]]:
        return self.con.execute(
            """
            SELECT steamid, appid, name, playtime_minutes, COALESCE(playtime_2weeks, 0), last_played
            FROM member_library
            """
        ).fetchall()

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

    def replace_purchases(self, steamid: str, transactions: list) -> None:
        """Deja el historial de compras de un integrante igual al archivo (se reemplaza entero)."""
        self.con.execute("BEGIN")
        self.con.execute("DELETE FROM purchase_history WHERE steamid = ?", [steamid])
        for seq, t in enumerate(transactions):
            self.con.execute(
                "INSERT INTO purchase_history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [steamid, seq, t.day, t.kind, t.raw_type, json.dumps(list(t.items), ensure_ascii=False),
                 t.total, t.currency, t.payment, t.wallet_change, t.list_price, t.discount_pct],
            )
        self.con.execute("COMMIT")

    def purchases(self, steamid: str) -> list:
        from .purchases import Transaction

        rows = self.con.execute(
            """
            SELECT day, kind, raw_type, items, total, currency, payment, wallet_change, list_price, discount_pct
            FROM purchase_history WHERE steamid = ? ORDER BY seq
            """,
            [steamid],
        ).fetchall()
        return [
            Transaction(r[0], r[0].isoformat() if r[0] else "", tuple(json.loads(r[3])), r[1], r[2] or r[1],
                        r[4], r[5], r[6], r[7], r[8], r[9])
            for r in rows
        ]

    def save_external(self, appid: int, source: str, data: dict, now: datetime | None = None) -> None:
        now = now or datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        self.con.execute(
            "INSERT OR REPLACE INTO external_data VALUES (?, ?, ?, ?)",
            [appid, source, json.dumps(data, ensure_ascii=False), now],
        )

    def external(self, source: str) -> dict[int, tuple[dict, datetime]]:
        rows = self.con.execute(
            "SELECT appid, data, fetched_at FROM external_data WHERE source = ?", [source]
        ).fetchall()
        return {appid: (json.loads(raw), at) for appid, raw, at in rows}

    def catalog_rows(self, appid: int) -> dict[str, dict]:
        """Lo que cada dataset sabe de un juego: fuente -> campos."""
        cur = self.con.execute("SELECT * FROM dataset_catalog WHERE appid = ?", [appid])
        names = [d[0] for d in cur.description]
        out = {}
        for row in cur.fetchall():
            data = dict(zip(names, row))
            for key in ("genres", "categories", "developers", "publishers"):
                data[key] = json.loads(data[key]) if data[key] else []
            if data["release_date"]:
                data["release_date"] = data["release_date"].isoformat()
            source = data.pop("source")
            out[source] = {k: v for k, v in data.items() if k != "appid" and v not in (None, [])}
        return out

    def catalog_for(self, appids: list[int]) -> dict[int, dict]:
        """Una fila del catálogo por juego, para analizar. Si hay varias fuentes gana la primera por nombre."""
        if not appids:
            return {}
        cur = self.con.execute(
            "SELECT * FROM dataset_catalog WHERE appid IN (SELECT unnest(?::INTEGER[])) ORDER BY source DESC", [list(appids)]
        )
        names = [d[0] for d in cur.description]
        return {row[0]: dict(zip(names, row)) for row in cur.fetchall()}  # ORDER BY DESC: la fuente preferida pisa al final

    def discovery_catalog(self, min_reviews: int, min_ratio: float) -> list[dict]:
        """Juegos del catálogo público bien reseñados y de pago, para proponer lo que nadie del grupo tiene."""
        cur = self.con.execute(
            """
            SELECT appid, name, release_date, price, positive, negative, developers
            FROM dataset_catalog
            WHERE source = 'huggingface-fronkon' AND price > 0 AND release_date <= current_date
              AND positive + negative >= ? AND positive * 1.0 / (positive + negative) >= ?
            """,
            [min_reviews, min_ratio],
        )
        names = [d[0] for d in cur.description]
        out = []
        for row in cur.fetchall():
            item = dict(zip(names, row))
            try:
                item["developers"] = json.loads(item["developers"] or "[]")
            except ValueError:
                item["developers"] = []
            out.append(item)
        return out

    def dataset_appids(self, source: str) -> set[int]:
        """Juegos que una fuente conoce, ya sea en el catálogo o con precios."""
        rows = self.con.execute(
            "SELECT appid FROM dataset_catalog WHERE source = ? UNION SELECT appid FROM dataset_prices WHERE source = ?", [source, source]
        ).fetchall()
        return {r[0] for r in rows}

    def dataset_lows(self, source: str) -> dict[int, tuple[float, date, float]]:
        """Mínimo cobrado de cada juego en una fuente de precios: (precio, día en que se vio, precio de lista más alto)."""
        rows = self.con.execute(
            """
            SELECT appid, min(final), arg_min(day, final), max(initial)
            FROM dataset_prices WHERE source = ? AND final > 0 AND initial > 0 GROUP BY appid
            """,
            [source],
        ).fetchall()
        return {appid: (low, day, regular) for appid, low, day, regular in rows}

    def catalog_counts(self) -> dict[str, int]:
        return dict(self.con.execute("SELECT source, count(*) FROM dataset_catalog GROUP BY source").fetchall())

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

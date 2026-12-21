from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: Path) -> None:
    """Parser mínimo de .env (no pisa variables ya definidas en el entorno)."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    itad_api_key: str | None
    steam_id64: str | None
    country: str
    history_since: str
    db_path: Path
    calendar_path: Path

    @classmethod
    def from_env(cls, env_file: Path = Path(".env")) -> "Settings":
        load_dotenv(env_file)
        env = os.environ
        return cls(
            itad_api_key=env.get("ITAD_API_KEY") or None,
            steam_id64=env.get("STEAM_ID64") or None,
            country=env.get("COUNTRY", "AR"),
            history_since=env.get("HISTORY_SINCE", "2018-01-01T00:00:00Z"),
            db_path=Path(env.get("DB_PATH", "data/deal_radar.duckdb")),
            calendar_path=Path(env.get("CALENDAR_PATH", "data/sales_calendar.csv")),
        )

    def require_sync(self) -> None:
        missing = [
            name
            for name, value in (("ITAD_API_KEY", self.itad_api_key), ("STEAM_ID64", self.steam_id64))
            if not value
        ]
        if missing:
            raise SystemExit(
                f"Faltan variables en .env: {', '.join(missing)}. Copiá .env.example a .env y completalas."
            )

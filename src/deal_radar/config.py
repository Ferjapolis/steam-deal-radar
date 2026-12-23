from __future__ import annotations

import os
import re
import tomllib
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
class Member:
    name: str
    steamid: str


def load_members(path: Path) -> list[Member]:
    """Integrantes desde family.toml: una tabla [[member]] con name y steamid por persona."""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    members = []
    for entry in data.get("member", []):
        name, steamid = str(entry.get("name", "")).strip(), str(entry.get("steamid", "")).strip()
        if not name or not re.fullmatch(r"\d{17}", steamid):
            raise SystemExit(f"{path}: cada [[member]] necesita name y steamid (17 dígitos); revisá '{name or steamid}'.")
        members.append(Member(name, steamid))
    if not members:
        raise SystemExit(f"{path} no tiene ningún [[member]].")
    return members


@dataclass(frozen=True)
class Settings:
    itad_api_key: str | None
    steam_id64: str | None
    steam_api_key: str | None
    ggdeals_api_key: str | None
    family_path: Path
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
            steam_api_key=env.get("STEAM_API_KEY") or None,
            ggdeals_api_key=env.get("GGDEALS_API_KEY") or None,
            family_path=Path(env.get("FAMILY_PATH", "family.toml")),
            country=env.get("COUNTRY", "AR"),
            history_since=env.get("HISTORY_SINCE", "2018-01-01T00:00:00Z"),
            db_path=Path(env.get("DB_PATH", "data/deal_radar.duckdb")),
            calendar_path=Path(env.get("CALENDAR_PATH", "data/sales_calendar.csv")),
        )

    def require_sync(self) -> None:
        self.members()

    def members(self) -> list[Member]:
        """El grupo de family.toml o, si no existe, solo STEAM_ID64."""
        if self.family_path.exists():
            return load_members(self.family_path)
        if not self.steam_id64:
            raise SystemExit(
                f"Falta STEAM_ID64 en .env (o un {self.family_path} con los integrantes). "
                "Copiá .env.example a .env y completala."
            )
        return [Member("Yo", self.steam_id64)]

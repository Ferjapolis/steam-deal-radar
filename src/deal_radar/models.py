from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class WishlistItem:
    appid: int
    priority: int | None
    added_at: datetime | None


@dataclass(frozen=True)
class ItadGame:
    id: str
    title: str
    slug: str | None = None


@dataclass(frozen=True)
class PricePoint:
    """Un cambio de precio en Steam. Vale desde `ts` hasta el siguiente punto.

    `ts` siempre en UTC naive.
    """

    ts: datetime
    price: float
    regular: float
    cut: int
    currency: str = "USD"


@dataclass(frozen=True)
class SaleEvent:
    name: str
    kind: str  # "seasonal" por ahora
    start: date
    end: date
    status: str  # "confirmed" | "estimated"

    @property
    def is_estimated(self) -> bool:
        return self.status != "confirmed"


@dataclass(frozen=True)
class OwnedGame:
    appid: int
    name: str | None
    playtime_minutes: int
    playtime_2weeks: int = 0
    last_played: datetime | None = None


@dataclass(frozen=True)
class AppInfo:
    name: str | None
    franchise: str | None = None
    developer: str | None = None

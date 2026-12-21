from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from deal_radar import http as http_mod
from deal_radar.calendar import load_calendar
from deal_radar.models import PricePoint

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(http_mod, "_sleep", lambda s: None)


@pytest.fixture
def calendar():
    return load_calendar(ROOT / "data" / "sales_calendar.csv")


def series(regular: float, changes: list[tuple[str, int]]) -> list[PricePoint]:
    """changes: [("2024-03-14", 60), ("2024-03-21", 0), ...]"""
    pts = []
    for day, cut in changes:
        ts = datetime.fromisoformat(day) + timedelta(hours=17)
        pts.append(PricePoint(ts=ts, price=round(regular * (1 - cut / 100), 2), regular=regular, cut=cut))
    return pts


def seasonal_pattern(calendar, regular: float, cut: int, until: date, first: date = date(2023, 1, 10)):
    """Arranca a precio lleno y aplica `cut` en cada estacional entre first y until."""
    changes = [(first.isoformat(), 0)]
    for e in calendar:
        if e.kind == "seasonal" and e.start >= first and e.end < until:
            changes.append((e.start.isoformat(), cut))
            changes.append(((e.end + timedelta(days=1)).isoformat(), 0))
    return series(regular, changes)

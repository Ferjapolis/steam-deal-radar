from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

from .models import SaleEvent


def load_calendar(path: Path) -> list[SaleEvent]:
    with path.open(encoding="utf-8", newline="") as fh:
        events = [
            SaleEvent(
                name=row["name"].strip(),
                kind=row["kind"].strip(),
                start=date.fromisoformat(row["start_date"].strip()),
                end=date.fromisoformat(row["end_date"].strip()),
                status=row.get("status", "confirmed").strip() or "confirmed",
            )
            for row in csv.DictReader(fh)
            if row.get("name")
        ]
    events.sort(key=lambda e: e.start)
    return events


def upcoming(events: list[SaleEvent], today: date, kind: str | None = None) -> list[SaleEvent]:
    return [e for e in events if e.end >= today and (kind is None or e.kind == kind)]

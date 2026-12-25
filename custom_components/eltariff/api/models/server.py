"""Server-related dataclasses."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass
class ServerInfo:
    timezone: str
    tariff_data_last_updated: datetime | None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ServerInfo:
        # E.ON's /info uses "lastUpdated" and "timeZone" instead of the specified names.
        raw_ts = d.get("tariffDataLastUpdated") or d.get("lastUpdated")
        return cls(
            timezone=d.get("timezone") or d.get("timeZone") or "Europe/Stockholm",
            tariff_data_last_updated=datetime.fromisoformat(raw_ts) if raw_ts else None,
        )

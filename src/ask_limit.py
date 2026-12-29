"""The daily limit on POST /ask. Every question is a paid model run, so each one takes a slot first.

In Postgres the check and the count are one statement, so simultaneous requests on different
instances cannot go over the limit. Schema: db/003_ask_usage.sql. The day is a UTC day.
"""

from __future__ import annotations

import threading
from datetime import date, datetime, timezone
from typing import Protocol


def today() -> date:
    return datetime.now(timezone.utc).date()


class DailyLimit(Protocol):
    def take(self, limit: int) -> int | None:
        """Use one slot. Returns how many are left today, or None if the limit is reached."""


class MemoryLimit:
    """A local server without DATABASE_URL, and tests."""

    def __init__(self) -> None:
        self.used: dict[date, int] = {}
        self._lock = threading.Lock()

    def take(self, limit: int) -> int | None:
        with self._lock:
            used = self.used.get(today(), 0)
            if used >= limit:
                return None
            self.used = {today(): used + 1}
            return limit - used - 1


class PostgresLimit:
    def __init__(self, url: str):
        self.url = url

    def take(self, limit: int) -> int | None:
        from src.approvals import connect
        with connect(self.url) as c:
            row = c.execute("INSERT INTO ask_usage AS u (day, calls) VALUES (%s, 1) "
                            "ON CONFLICT (day) DO UPDATE SET calls = u.calls + 1 WHERE u.calls < %s "
                            "RETURNING calls", (today(), limit)).fetchone()
        return None if row is None else limit - row["calls"]

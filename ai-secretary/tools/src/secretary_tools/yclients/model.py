"""PII-free booking records.

Everything that leaves the YCLIENTS source is one of these. Client names and
phone numbers are dropped at the adapter; the client is reduced to an opaque
key used only for counting new and returning clients inside the tool.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

# YCLIENTS attendance codes (to confirm against the official docs)
CAME = 1
WAITING = 0
CONFIRMED = 2
NO_SHOW = -1


@dataclass(frozen=True)
class Service:
    title: str
    cost: float


@dataclass(frozen=True)
class Booking:
    record_id: int
    company_id: int
    staff_id: int
    client_key: str          # opaque hash; "" when the booking has no client
    start: datetime
    length_min: int
    created: datetime
    attendance: int
    online: bool             # True = online booking link; False = created by staff
    services: tuple[Service, ...] = field(default_factory=tuple)
    deleted: bool = False

    @property
    def day(self) -> date:
        return self.start.date()

    @property
    def revenue(self) -> float:
        return sum(s.cost for s in self.services)

    @property
    def same_day(self) -> bool:
        return self.created.date() == self.start.date()


class ReportUnavailable(RuntimeError):
    """YCLIENTS could not be reached or returned unusable data. No numbers are shown."""

"""Report metrics, computed in code from PII-free bookings.

Working definitions (PRD, "Working definitions, to confirm against the YCLIENTS
screens"). Each one is a single function so it can be changed in one place once
the YCLIENTS formula is confirmed.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Iterable

from ..config import ReportSettings
from .model import CAME, NO_SHOW, Booking


def live(bs: Iterable[Booking]) -> list[Booking]:
    return [b for b in bs if not b.deleted]


def visits(bs: Iterable[Booking]) -> list[Booking]:
    return [b for b in live(bs) if b.attendance == CAME]


def in_range(bs: Iterable[Booking], start: date, end: date) -> list[Booking]:
    return [b for b in bs if start <= b.day <= end]


def booked_minutes(bs: list[Booking], s: ReportSettings) -> int:
    return sum(b.length_min for b in live(bs)
               if s.fill_rate_counts_no_shows or b.attendance != NO_SHOW)


def fill_rate(bs: list[Booking], working_min: int, s: ReportSettings) -> float | None:
    """Booked time divided by scheduled working time, in percent. None (never a guess) without a schedule."""
    if not working_min:
        return None
    return round(100.0 * booked_minutes(bs, s) / working_min, 1)


def average_check(bs: list[Booking]) -> float | None:
    """Revenue from a visit's services divided by visits."""
    v = visits(bs)
    if not v:
        return None
    return round(sum(b.revenue for b in v) / len(v), 2)


def no_shows(bs: list[Booking]) -> int:
    return sum(1 for b in live(bs) if b.attendance == NO_SHOW)


def addon_services(bs: list[Booking]) -> int:
    """Services in a visit beyond the first one (rule still to be agreed with the owner)."""
    return sum(max(0, len(b.services) - 1) for b in visits(bs))


def first_visits(history: list[Booking], scope: str) -> dict[tuple, Booking]:
    """First attended visit per client (scope=business) or per (client, master) (scope=master)."""
    first: dict[tuple, Booking] = {}
    for b in sorted(visits(history), key=lambda b: b.start):
        if not b.client_key:
            continue
        key = (b.client_key,) if scope == "business" else (b.client_key, b.staff_id)
        first.setdefault(key, b)
    return first


def new_clients_by_master(history: list[Booking], start: date, end: date, scope: str) -> dict[int, int]:
    """Clients whose first visit falls in the period, attributed to the master of that visit."""
    out: dict[int, int] = defaultdict(int)
    for b in first_visits(history, scope).values():
        if start <= b.day <= end:
            out[b.staff_id] += 1
    return dict(out)


def return_rate(bs: list[Booking]) -> float | None:
    """Share of a master's clients in the window who came back (2+ visits in the window), percent."""
    per_client: dict[str, int] = defaultdict(int)
    for b in visits(bs):
        if b.client_key:
            per_client[b.client_key] += 1
    if not per_client:
        return None
    returned = sum(1 for n in per_client.values() if n >= 2)
    return round(100.0 * returned / len(per_client))


def channel_split(bs: Iterable[Booking]) -> dict[str, int]:
    bs = live(bs)
    return {"online": sum(b.online for b in bs), "staff": sum(not b.online for b in bs),
            "same_day": sum(b.same_day for b in bs), "in_advance": sum(not b.same_day for b in bs)}


@dataclass
class Tolerance:
    pct_points: float = 1.0      # return rate, fill rate
    check_rel: float = 0.01      # average check
    new_exact: bool = True


def compare_to_fixture(computed: dict[str, dict], fixture: dict[str, dict], tol: Tolerance = Tolerance()) -> list[str]:
    """Acceptance check 5. Returns a list of mismatches (empty = pass).

    Both inputs: master name -> {return_rate, fill_rate, average_check, new_clients}.
    """
    problems = []
    for master, exp in fixture.items():
        got = computed.get(master)
        if got is None:
            problems.append(f"{master}: missing from computed report")
            continue
        for k in ("return_rate", "fill_rate"):
            if got.get(k) is None or abs(got[k] - exp[k]) > tol.pct_points:
                problems.append(f"{master}: {k} {got.get(k)} vs {exp[k]}")
        if got.get("average_check") is None or abs(got["average_check"] - exp["average_check"]) > tol.check_rel * exp["average_check"]:
            problems.append(f"{master}: average_check {got.get('average_check')} vs {exp['average_check']}")
        if got.get("new_clients") != exp["new_clients"]:
            problems.append(f"{master}: new_clients {got.get('new_clients')} vs {exp['new_clients']}")
    return problems

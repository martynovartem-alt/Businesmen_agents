"""Where bookings come from: the live YCLIENTS API (read-only), a mock, or a blocked stub.

Y1/Y2: the live client only issues GET requests to a fixed set of endpoints.
There is no code path that creates, changes or deletes anything.
Y3: the adapter keeps an allow-list of fields; client names and phones are
never copied out of the raw JSON.

The endpoint paths and field names follow the third-party yclients-api client
library and still need a manual check against the official documentation
(PRD, "Risks"). They are isolated in `LiveSource` so a correction touches one place.

Fail closed: because the field names are unverified, the adapter has no silent
defaults. A record without one of the fields the reports are computed from
(visit time, length, attendance, creation time, channel, services) is a schema
mismatch, and any mismatch makes the whole call fail with ReportUnavailable.
A wrong field name therefore shows up as "report unavailable: missing field X",
never as a report with plausible wrong numbers.
"""
from __future__ import annotations

import hashlib
import hmac
import random
from datetime import date, datetime, time, timedelta
from typing import Protocol

from ..config import env
from .model import CAME, CONFIRMED, NO_SHOW, Booking, ReportUnavailable, Service


class BookingSource(Protocol):
    def staff(self, company_id: int) -> dict[int, str]: ...
    def bookings(self, company_id: int, start: date, end: date) -> list[Booking]: ...
    def working_minutes(self, company_id: int, staff_id: int, start: date, end: date) -> dict[date, int]: ...


# ---------------------------------------------------------------------------- live

_ALLOWED_GET_PATHS = (
    "/records/{company_id}",
    "/company/{company_id}/staff",
    "/schedule/{company_id}/{staff_id}/{start}/{end}",
)
MAX_PAGES = 2000          # 400 000 bookings per request at the default page size
MIN_SALT_LEN = 16
# fields every booking record must carry (see "Fail closed" above)
_REQUIRED = ("id", "staff_id", "datetime", "create_date", "seance_length", "attendance", "online", "services")


class _BadRecord(ValueError):
    """A record does not look the way the adapter expects. Carries a field name, never a value."""


class LiveSource:
    def __init__(self, base_url: str, partner_token: str, user_token: str,
                 client_salt: str, timeout_s: float = 20.0, page_size: int = 200, transport=None):
        import httpx

        if not partner_token or not user_token:
            raise ReportUnavailable("YCLIENTS tokens are not configured")
        if len(client_salt) < MIN_SALT_LEN:
            raise ReportUnavailable(f"YCLIENTS_CLIENT_SALT is not set (need {MIN_SALT_LEN}+ random characters)")
        if not base_url.lower().startswith("https://"):
            raise ReportUnavailable("YCLIENTS base_url must be https")  # tokens never travel in clear text
        self._salt = client_salt.encode()
        self._page = max(1, int(page_size))
        self._http = httpx.Client(
            base_url=base_url, timeout=timeout_s, transport=transport, follow_redirects=False,
            headers={"Authorization": f"Bearer {partner_token}, User {user_token}",
                     "Accept": "application/vnd.yclients.v2+json",
                     "Content-Type": "application/json"},
        )

    def _get(self, template: str, params: dict | None = None, **path) -> dict:
        if template not in _ALLOWED_GET_PATHS:   # not an assert: must hold under `python -O` too
            raise ReportUnavailable("endpoint not on the read-only allow-list")
        import httpx

        try:
            r = self._http.get(template.format(**path), params=params)
        except httpx.HTTPError as e:
            raise ReportUnavailable(f"YCLIENTS unreachable: {type(e).__name__}") from e
        if r.status_code in (401, 403):
            raise ReportUnavailable(f"YCLIENTS refused access ({r.status_code})")
        if r.status_code >= 300:
            raise ReportUnavailable(f"YCLIENTS error {r.status_code}")
        try:
            body = r.json()
        except ValueError as e:   # an HTML error or block page instead of JSON
            raise ReportUnavailable("YCLIENTS returned something that is not JSON") from e
        if not isinstance(body, dict):
            raise ReportUnavailable("YCLIENTS reply has an unexpected shape")
        if body.get("success") is False:
            raise ReportUnavailable(f"YCLIENTS error: {str((body.get('meta') or {}).get('message', 'unknown'))[:120]}")
        if not isinstance(body.get("data"), list):
            raise ReportUnavailable("YCLIENTS reply has no data list")
        return body

    def _client_key(self, client: dict | None) -> str:
        if not isinstance(client, dict) or not client.get("id"):
            return ""
        return hmac.new(self._salt, str(client["id"]).encode(), hashlib.sha256).hexdigest()[:16]

    def staff(self, company_id: int) -> dict[int, str]:
        body = self._get("/company/{company_id}/staff", company_id=company_id)
        try:
            return {int(s["id"]): str(s["name"]) for s in body["data"]
                    if not s.get("fired") and not s.get("is_deleted")}
        except (KeyError, TypeError, ValueError) as e:
            raise ReportUnavailable(f"YCLIENTS staff list is not in the expected format ({type(e).__name__}: {e})") from e

    def bookings(self, company_id: int, start: date, end: date) -> list[Booking]:
        out: list[Booking] = []
        bad: list[str] = []
        page = 1
        while True:
            body = self._get("/records/{company_id}", company_id=company_id, params={
                "start_date": start.isoformat(), "end_date": end.isoformat(),
                "page": page, "count": self._page})
            data = body["data"]
            for raw in data:
                try:
                    out.append(self._adapt(company_id, raw))
                except _BadRecord as e:
                    bad.append(str(e))
            total = (body.get("meta") or {}).get("total_count")
            if not data or len(data) < self._page or (total is not None and page * self._page >= int(total)):
                break
            page += 1
            if page > MAX_PAGES:
                raise ReportUnavailable("YCLIENTS paging did not end; refusing to guess")
        if bad:
            raise ReportUnavailable(
                f"YCLIENTS bookings are not in the expected format: {len(bad)} of {len(bad) + len(out)} "
                f"records ({bad[0]}). Check the field names in LiveSource against the API.")
        return out

    def _adapt(self, company_id: int, raw: dict) -> Booking:
        """Allow-list adapter. Nothing outside these fields is read, and nothing is defaulted."""
        if not isinstance(raw, dict):
            raise _BadRecord("record is not an object")
        for key in _REQUIRED:
            if raw.get(key) is None:
                raise _BadRecord(f"missing field '{key}'")
        try:
            services = tuple(Service(str(s.get("title", "")), float(s["cost"])) for s in raw["services"])
            return Booking(
                record_id=int(raw["id"]), company_id=company_id, staff_id=int(raw["staff_id"]),
                client_key=self._client_key(raw.get("client")), start=_parse_dt(raw["datetime"]),
                length_min=int(raw["seance_length"]) // 60, created=_parse_dt(raw["create_date"]),
                attendance=int(raw["attendance"]), online=bool(raw["online"]), services=services,
                deleted=bool(raw.get("deleted", False)),
            )
        except (KeyError, TypeError, ValueError) as e:
            # name the kind of problem and the field, never the value (it may be client data)
            raise _BadRecord(f"unreadable field ({type(e).__name__})") from None

    def working_minutes(self, company_id: int, staff_id: int, start: date, end: date) -> dict[date, int]:
        body = self._get("/schedule/{company_id}/{staff_id}/{start}/{end}", company_id=company_id,
                         staff_id=staff_id, start=start.isoformat(), end=end.isoformat())
        out: dict[date, int] = {}
        try:
            for d in body["data"]:
                if not d["is_working"]:
                    continue
                minutes = 0
                for slot in d["slots"]:
                    f = datetime.strptime(slot["from"], "%H:%M")
                    t = datetime.strptime(slot["to"], "%H:%M")
                    minutes += int((t - f).total_seconds() // 60)
                out[date.fromisoformat(str(d["date"])[:10])] = minutes
        except (KeyError, TypeError, ValueError) as e:
            raise ReportUnavailable(f"YCLIENTS schedule is not in the expected format ({type(e).__name__}: {e})") from e
        return out


def _parse_dt(s: str) -> datetime:
    s = str(s).replace("T", " ")
    s = s.split("+")[0].strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    raise ValueError(s)


# ---------------------------------------------------------------------------- mock

# The "(тест)" suffix travels into every message and sheet row built from mock data.
MOCK_COMPANIES = {101: "Точка 1 (тест)", 102: "Точка 2 (тест)"}
MOCK_STAFF = {101: {1: "Алексей", 2: "Мария", 3: "Сергей"}, 102: {4: "Ольга", 5: "Павел"}}


class MockSource:
    """Deterministic synthetic data: two locations, five masters, a returning client pool.

    Masters work 2-on/2-off, 10:00-22:00. The same date range always yields the
    same bookings, so reports are repeatable in development and the demo fallback.
    """

    def __init__(self, seed: int = 7):
        self.seed = seed

    def staff(self, company_id: int) -> dict[int, str]:
        return dict(MOCK_STAFF.get(company_id, {}))

    def _works(self, staff_id: int, d: date) -> bool:
        return ((d.toordinal() + staff_id) % 4) < 2

    def working_minutes(self, company_id: int, staff_id: int, start: date, end: date) -> dict[date, int]:
        out = {}
        d = start
        while d <= end:
            if self._works(staff_id, d):
                out[d] = 12 * 60
            d += timedelta(days=1)
        return out

    def bookings(self, company_id: int, start: date, end: date) -> list[Booking]:
        out: list[Booking] = []
        d = start
        while d <= end:
            for sid in self.staff(company_id):
                if not self._works(sid, d):
                    continue
                rnd = random.Random(f"{self.seed}-{sid}-{d.isoformat()}")
                slot = datetime.combine(d, time(10, 0))
                n = rnd.randint(6, 11)
                for i in range(n):
                    length = rnd.choice([45, 60, 60, 90])
                    if slot + timedelta(minutes=length) > datetime.combine(d, time(22, 0)):
                        break
                    client = rnd.randint(1, 140) + sid * 1000 if rnd.random() < 0.8 else rnd.randint(1, 10**6)
                    attendance = rnd.choices([CAME, NO_SHOW, CONFIRMED], [0.9, 0.06, 0.04])[0]
                    lead = rnd.choice([0, 0, 1, 2, 3, 7])
                    services = [Service("Стрижка", float(rnd.choice([1500, 1800, 2000, 2500])))]
                    if rnd.random() < 0.25:
                        services.append(Service("Борода", 800.0))
                    out.append(Booking(
                        record_id=int(f"{sid}{d.strftime('%y%m%d')}{i:02d}"), company_id=company_id,
                        staff_id=sid, client_key=f"c{client}", start=slot, length_min=length,
                        created=slot - timedelta(days=lead, hours=rnd.randint(1, 5)),
                        attendance=attendance, online=rnd.random() < 0.55, services=tuple(services)))
                    slot += timedelta(minutes=length + rnd.choice([0, 0, 15, 30, 60]))
            d += timedelta(days=1)
        return out


class BlockedSource:
    """No data, with a reason: a simulated outage (acceptance check 10) or a broken configuration."""

    def __init__(self, reason: str = "YCLIENTS unreachable (blocked)"):
        self.reason = reason

    def staff(self, *args, **kwargs):
        raise ReportUnavailable(self.reason)

    bookings = working_minutes = staff  # type: ignore[assignment]


def make_source(mode: str, base_url: str = "", timeout_s: float = 20.0, page_size: int = 200) -> BookingSource:
    """Never raises. A live source that cannot be set up becomes a BlockedSource carrying the reason,
    and an unknown mode is blocked too: only the exact word "mock" gives mock data."""
    if mode == "live":
        try:
            return LiveSource(base_url, env("YCLIENTS_PARTNER_TOKEN"), env("YCLIENTS_USER_TOKEN"),
                              env("YCLIENTS_CLIENT_SALT"), timeout_s, page_size)
        except ReportUnavailable as e:
            return BlockedSource(str(e))
    if mode == "mock":
        return MockSource()
    if mode == "blocked":
        return BlockedSource()
    if mode == "feed":
        # daily results arrive as messages from the franchise bot (feed.py); there are no booking records to read
        return BlockedSource("booking records are not available in feed mode")
    if mode == "browser":
        # weekly and monthly totals come from files (imported.py); there are no booking records to read
        return BlockedSource("booking records are not available in browser mode")
    return BlockedSource(f"YCLIENTS_MODE {mode!r} is not one of live, mock, blocked, browser, feed")

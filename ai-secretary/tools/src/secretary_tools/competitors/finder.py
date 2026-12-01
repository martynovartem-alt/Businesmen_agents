"""Competitors around a branch: who is within a radius, how far, and how they are rated.

Sources, both free and both optional (a missing key switches that source off):
  - Yandex Organization Search API (YANDEX_MAPS_API_KEY): the list of places Yandex Maps files under
    the category, with coordinates. Its answer carries no rating, no review count and no prices.
  - 2GIS Places API (DGIS_API_KEY): the same kind of list, plus review statistics.
When both are on, the list is Yandex's and each place gets its 2GIS rating when a place of a similar
name stands within 80 m. The report always says where the rating came from.

Rules:
  - Only this module talks to the map services. The assistant never opens a web page.
  - Text written by strangers does not pass through: names are cut to 60 characters, and no reviews
    or descriptions are returned.
  - Nothing is stored: Yandex's free terms forbid keeping its data. A report is built, sent and gone.
  - Prices are not available from either source, and the report says so instead of guessing.
  - Fail closed: no key, no address found or a service error returns {"ok": false} with no list.
"""
from __future__ import annotations

import logging
import math
import re

from ..config import ClientConfig, env

log = logging.getLogger(__name__)
YANDEX_URL = "https://search-maps.yandex.ru/v1/"
DGIS_URL = "https://catalog.api.2gis.com/3.0/items"
DGIS_GEOCODE_URL = "https://catalog.api.2gis.com/3.0/items/geocode"
MATCH_M = 80
VERBATIM = "Send `text` exactly as it is. After it you may add one short line offering another branch or radius."


class FinderError(Exception):
    """Carries a reason that is safe to show: no key, no response body."""


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> int:
    """Straight-line distance between two (lat, lon) points."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return round(2 * 6371000 * math.asin(math.sqrt(h)))


def _clean(name) -> str:
    return " ".join(str(name or "").split())[:60]


def _key(name: str) -> str:
    return re.sub(r"[^a-zа-я0-9]+", "", name.casefold().replace("ё", "е"))


def _similar(a: str, b: str) -> bool:
    ka, kb = _key(a), _key(b)
    return bool(ka and kb) and (ka in kb or kb in ka)


class Finder:
    def __init__(self, cfg: ClientConfig, http=None):
        self.cfg = cfg
        self._http = http
        self.yandex_key = env("YANDEX_MAPS_API_KEY")
        self.dgis_key = env("DGIS_API_KEY")

    def _get(self, url: str, params: dict, service: str) -> dict:
        if self._http is None:
            import httpx
            self._http = httpx.Client(timeout=20)
        try:
            r = self._http.get(url, params=params)
        except Exception as e:
            raise FinderError(f"{service} could not be reached ({type(e).__name__})") from None
        if r.status_code != 200:
            raise FinderError(f"{service} answered HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError:
            raise FinderError(f"{service} sent an answer that is not JSON") from None

    # ------------------------------------------------------------------ Yandex
    def yandex_geocode(self, address: str) -> tuple[float, float]:
        data = self._get(YANDEX_URL, {"apikey": self.yandex_key, "text": address, "type": "geo", "lang": "ru_RU",
                                      "results": 1}, "Yandex")
        feats = data.get("features") or []
        if not feats:
            raise FinderError("the address was not found on the map")
        lon, lat = feats[0]["geometry"]["coordinates"]
        return float(lat), float(lon)

    def yandex_search(self, centre: tuple[float, float], radius_m: int, category: str) -> list[dict]:
        lat, lon = centre
        spn = f"{2 * radius_m / (111320 * math.cos(math.radians(lat))):.6f},{2 * radius_m / 110540:.6f}"
        out = []
        for skip in (0, 50):
            data = self._get(YANDEX_URL, {"apikey": self.yandex_key, "text": category, "type": "biz", "lang": "ru_RU",
                                          "ll": f"{lon},{lat}", "spn": spn, "rspn": 1, "results": 50, "skip": skip},
                             "Yandex")
            feats = data.get("features") or []
            for f in feats:
                meta = (f.get("properties") or {}).get("CompanyMetaData") or {}
                try:
                    flon, flat = f["geometry"]["coordinates"]
                except (KeyError, TypeError, ValueError):
                    continue
                oid = str(meta.get("id") or "")
                out.append({"name": _clean(meta.get("name")), "point": (float(flat), float(flon)),
                            "address": _clean(meta.get("address")),
                            "link": f"https://yandex.ru/maps/org/{oid}" if oid.isdigit() else "",
                            "rating": None, "rating_count": None, "rating_source": None})
            if len(feats) < 50:
                break
        return out

    # ------------------------------------------------------------------ 2GIS
    def dgis_geocode(self, address: str) -> tuple[float, float]:
        data = self._get(DGIS_GEOCODE_URL, {"key": self.dgis_key, "q": address, "fields": "items.point"}, "2GIS")
        items = (data.get("result") or {}).get("items") or []
        if not items or "point" not in items[0]:
            raise FinderError("the address was not found on the map")
        return float(items[0]["point"]["lat"]), float(items[0]["point"]["lon"])

    def dgis_search(self, centre: tuple[float, float], radius_m: int, category: str) -> list[dict]:
        out = []
        for page in (1, 2, 3):
            data = self._get(DGIS_URL, {"key": self.dgis_key, "q": category, "point": f"{centre[1]},{centre[0]}",
                                        "radius": radius_m, "type": "branch", "page_size": 10, "page": page,
                                        "fields": "items.point,items.reviews,items.address_name"}, "2GIS")
            items = (data.get("result") or {}).get("items") or []
            for it in items:
                p = it.get("point") or {}
                if "lat" not in p or "lon" not in p:
                    continue
                rev = it.get("reviews") or {}
                rating = rev.get("general_rating", rev.get("rating"))
                count = rev.get("general_review_count", rev.get("review_count"))
                out.append({"name": _clean(it.get("name")), "point": (float(p["lat"]), float(p["lon"])),
                            "address": _clean(it.get("address_name")), "link": "",
                            "rating": float(rating) if isinstance(rating, (int, float)) and rating > 0 else None,
                            "rating_count": int(count) if isinstance(count, (int, float)) else None,
                            "rating_source": "2ГИС"})
            if len(items) < 10:
                break
        return out

    # ------------------------------------------------------------------ the report
    def find(self, where: str, radius_m: int | None = None) -> dict:
        c = self.cfg.competitors
        try:
            return self._find(where, radius_m)
        except FinderError as e:
            return {"ok": False, "reason": str(e),
                    "instruction": "Tell the owner in one sentence that the list of competitors could not be built "
                                   "right now and why, in plain words. Show no names and no numbers."}
        except Exception as e:
            log.exception("competitors failed")
            return {"ok": False, "reason": f"internal error ({type(e).__name__})",
                    "instruction": "Tell the owner in one sentence that the list could not be built. Show nothing else."}

    def _find(self, where: str, radius_m: int | None) -> dict:
        c = self.cfg.competitors
        where = " ".join(str(where or "").split())
        if not where:
            raise FinderError("no branch or address was given")
        radius = int(radius_m or c.default_radius_m)
        if not 100 <= radius <= c.max_radius_m:
            raise FinderError(f"the radius must be between 100 and {c.max_radius_m} metres")
        if not (self.yandex_key or self.dgis_key):
            raise FinderError("no map service key is configured")
        label, address = where, where
        for name, addr in c.branches.items():
            if _key(name) == _key(where):
                label, address = name, addr
        centre = self.yandex_geocode(address) if self.yandex_key else self.dgis_geocode(address)
        rated = self.dgis_search(centre, radius, c.category) if self.dgis_key else []
        places = self.yandex_search(centre, radius, c.category) if self.yandex_key else rated
        if self.yandex_key and rated:
            for p in places:
                near = [r for r in rated if r["rating"] is not None and distance_m(p["point"], r["point"]) <= MATCH_M
                        and _similar(p["name"], r["name"])]
                if near:
                    best = min(near, key=lambda r: distance_m(p["point"], r["point"]))
                    p.update(rating=best["rating"], rating_count=best["rating_count"], rating_source="2ГИС")
        seen, ours, rows = set(), [], []
        for p in places:
            p["distance_m"] = distance_m(centre, p["point"])
            k = (_key(p["name"]), round(p["point"][0], 4), round(p["point"][1], 4))
            if not p["name"] or p["distance_m"] > radius or k in seen:
                continue
            seen.add(k)
            mine = any(_key(o) and _key(o) in _key(p["name"]) for o in c.own_names)
            (ours if mine else rows).append(p)
        rows.sort(key=lambda p: p["distance_m"])
        total, rows = len(rows), rows[:c.max_results]
        return {"ok": True, "where": label, "radius_m": radius, "found": total, "competitors": [
                    {k: p[k] for k in ("name", "distance_m", "rating", "rating_count", "rating_source", "address", "link")}
                    for p in rows],
                "text": self._text(label, address, radius, total, rows, ours), "instruction": VERBATIM}

    def _text(self, label, address, radius, total, rows, ours) -> str:
        c = self.cfg.competitors
        today = self.cfg.today()
        km = f"{radius / 1000:g} км" if radius >= 1000 else f"{radius} м"
        place = f"«{label}» ({address})" if label != address else address
        head = f"Конкуренты в {km} от {place} · найдено {total} · {today.day:02d}.{today.month:02d}.{today.year}"

        def rate(p):
            if p["rating"] is None:
                return "рейтинг: нет данных"
            n = f" ({p['rating_count']} оценок)" if p.get("rating_count") else ""
            return f"рейтинг {p['rating_source']} {p['rating']:.1f}{n}"
        lines = [head, ""]
        if not rows:
            lines.append(f"В этом радиусе других мест в категории «{c.category}» не найдено.")
        for i, p in enumerate(rows, 1):
            lines.append(f"{i}. {p['name']} · {p['distance_m']} м · {rate(p)}" + (f" · {p['link']}" if p["link"] else ""))
        if total > len(rows):
            lines.append(f"…и ещё {total - len(rows)} дальше по расстоянию.")
        if ours:
            lines += ["", "Наша точка: " + "; ".join(f"{p['name']} · {rate(p)}" for p in ours[:2])]
        src = " и ".join(s for s, on in (("Яндекс Карты", self.yandex_key), ("2ГИС", self.dgis_key)) if on)
        lines += ["", f"Список: {src}. Расстояние по прямой.",
                  "Цены на стрижку и бороду: в бесплатных источниках их нет, поэтому не показываю."]
        if self.yandex_key and not self.dgis_key:
            lines.append("Рейтинг: сервис Яндекса его не отдаёт; для рейтинга нужен ключ 2ГИС.")
        return "\n".join(lines)

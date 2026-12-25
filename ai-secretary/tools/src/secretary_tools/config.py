"""Client configuration.

Everything specific to one client lives in a YAML file outside the repo
(default: $HERMES_HOME/local/client.yaml, override with SECRETARY_CONFIG).
Secrets come from environment variables only, never from this file.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml


def _hermes_home() -> Path:
    return Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))


def env(name: str, default: str = "") -> str:
    """Environment value, or `default` when it is unset, empty, or an unfilled placeholder.

    Hermes passes MCP servers their environment from config.yaml (`KEY: "${KEY}"`) and
    leaves the literal text `${KEY}` in place when KEY is empty or unset. Such a value
    means "not configured", never a real sheet ID, token or mode.
    """
    value = (os.environ.get(name) or "").strip()
    if not value or (value.startswith("${") and value.endswith("}")):
        return default
    return value


@dataclass
class ReportSettings:
    # Y6: return rate over the last two months, other metrics over the last month
    return_window_months: int = 2
    other_window_months: int = 1
    # "business" = first visit to the business; "master" = first visit to this master
    new_client_scope: str = "business"
    # how far back to look when deciding whether a client is new
    history_months: int = 24
    # fill rate: whether no-show bookings count as booked time
    fill_rate_counts_no_shows: bool = True


@dataclass
class YclientsSettings:
    mode: str = "mock"  # live | mock | blocked | browser | feed
    base_url: str = "https://api.yclients.com/api/v1"
    # company (branch) id -> display name used in reports
    companies: dict[int, str] = field(default_factory=dict)
    timeout_s: float = 20.0
    page_size: int = 200
    # browser mode: folder where the outside collector drops its files of totals
    import_dir: Path = field(default_factory=lambda: _hermes_home() / "local" / "yclients_import")
    # daily results from the franchise bot: header line in its message -> name shown to the owner
    feed_branches: dict[str, str] = field(default_factory=dict)


@dataclass
class CompetitorSettings:
    """Finding places of the same kind around a branch (competitors/finder.py)."""
    category: str = "барбершоп"
    default_radius_m: int = 1000
    max_radius_m: int = 5000
    max_results: int = 15
    branches: dict[str, str] = field(default_factory=dict)     # name the owner uses -> full address with the city
    own_names: list[str] = field(default_factory=list)         # how the owner's own places are named on the map


@dataclass
class CreativeSettings:
    """The second, stronger model used only for the writing in creative sessions."""
    model: str = "anthropic/claude-opus-5.5"       # any OpenRouter model ID
    temperature: dict[str, float] = field(default_factory=lambda: {"options": 1.0, "develop": 0.8, "critique": 0.3})
    max_tokens: int = 3000
    daily_limit: int = 40                           # calls a day; caps the spend


@dataclass
class LegalSettings:
    """Legal support (legal/)."""
    writer_model: str = "anthropic/claude-fable-5.2"       # researches and writes; any OpenRouter model ID
    examiner_model: str = "openai/gpt-6.2-sol"             # attacks the draft; from another vendor on purpose
    lawyer_threshold_rub: int = 300_000                    # from this amount the answer says to show it to a lawyer
    keep_days: int = 90                                    # how long a question and its answer stay in legal.db
    max_minutes: int = 12                                  # a job that runs longer is stopped and reported as failed
    prompt_caching: bool = True                            # the repeated start of a prompt is re-read at a tenth of the price
    daily_limit_usd: float = 15.0                          # no model call once today's legal spend reaches it; 0 = no limit
    extra_sites: list[str] = field(default_factory=list)   # allowed on top of the built-in list (legal/probe.py)


@dataclass
class CardsSettings:
    """Knowledge cards about people, companies and matters (cards/)."""
    vault_dir: str = ""                 # empty: the folder `vault` inside data_dir
    quote_window_minutes: int = 180     # how far back the owner's words are looked for before a fact is written
    index_limit: int = 200              # cards listed in the index the assistant picks from


@dataclass
class ClientConfig:
    client_name: str = "client"
    timezone: str = "Europe/Moscow"
    language: str = "ru"
    data_dir: Path = field(default_factory=lambda: _hermes_home() / "local" / "data")
    glossary_path: Path = field(default_factory=lambda: _hermes_home() / "local" / "glossary.yaml")
    sheet_id: str = ""          # empty -> local-only task store (development / tests)
    google_key_path: str = ""   # path to the service-account JSON
    # optional second sheet for the daily results of feed mode; empty -> they go to sheet_id
    reports_sheet_id: str = ""
    yclients: YclientsSettings = field(default_factory=YclientsSettings)
    reports: ReportSettings = field(default_factory=ReportSettings)
    creative: CreativeSettings = field(default_factory=CreativeSettings)
    competitors: CompetitorSettings = field(default_factory=CompetitorSettings)
    legal: LegalSettings = field(default_factory=LegalSettings)
    cards: CardsSettings = field(default_factory=CardsSettings)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def today(self) -> date:
        return self.now().date()


def load_config(path: str | os.PathLike | None = None) -> ClientConfig:
    path = Path(path or env("SECRETARY_CONFIG") or _hermes_home() / "local" / "client.yaml")
    raw: dict = {}
    if path.exists():
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    cfg = ClientConfig()
    for key in ("client_name", "timezone", "language", "sheet_id", "google_key_path", "reports_sheet_id"):
        if key in raw:
            setattr(cfg, key, raw[key])
    if "data_dir" in raw:
        cfg.data_dir = Path(os.path.expandvars(str(raw["data_dir"]))).expanduser()
    if "glossary_path" in raw:
        cfg.glossary_path = Path(os.path.expandvars(str(raw["glossary_path"]))).expanduser()

    # env overrides (secrets and switch-over values)
    cfg.sheet_id = env("SECRETARY_SHEET_ID", cfg.sheet_id or "")
    cfg.google_key_path = env("GOOGLE_APPLICATION_CREDENTIALS", cfg.google_key_path or "")

    y = raw.get("yclients", {}) or {}
    cfg.yclients = YclientsSettings(
        mode=env("YCLIENTS_MODE", str(y.get("mode", "mock"))).lower(),
        base_url=y.get("base_url", YclientsSettings.base_url),
        companies={int(k): str(v) for k, v in (y.get("companies") or {}).items()},
        timeout_s=float(y.get("timeout_s", 20.0)),
        page_size=int(y.get("page_size", 200)),
        feed_branches={str(k): str(v) for k, v in (y.get("feed_branches") or {}).items()},
        # next to the data folder unless client.yaml says otherwise (in Docker: /data/local/yclients_import)
        import_dir=(Path(os.path.expandvars(str(y["import_dir"]))).expanduser() if y.get("import_dir")
                    else cfg.data_dir.parent / "yclients_import"),
    )
    co = raw.get("competitors", {}) or {}
    cfg.competitors = CompetitorSettings(
        category=str(co.get("category", "барбершоп")), default_radius_m=int(co.get("default_radius_m", 1000)),
        max_radius_m=int(co.get("max_radius_m", 5000)), max_results=int(co.get("max_results", 15)),
        branches={str(k): str(v) for k, v in (co.get("branches") or {}).items()},
        own_names=[str(x) for x in (co.get("own_names") or [])])
    cr = raw.get("creative", {}) or {}
    cfg.creative = CreativeSettings(
        model=str(cr.get("model", CreativeSettings.model)),
        temperature={**CreativeSettings().temperature,
                     **{k: float(v) for k, v in (cr.get("temperature") or {}).items() if k in ("options", "develop", "critique")}},
        max_tokens=int(cr.get("max_tokens", 3000)), daily_limit=int(cr.get("daily_limit", 40)))
    lg = raw.get("legal", {}) or {}
    cfg.legal = LegalSettings(writer_model=str(lg.get("writer_model", LegalSettings.writer_model)),
                              examiner_model=str(lg.get("examiner_model", LegalSettings.examiner_model)),
                              lawyer_threshold_rub=int(lg.get("lawyer_threshold_rub", 300_000)),
                              keep_days=int(lg.get("keep_days", 90)),
                              max_minutes=int(lg.get("max_minutes", 12)),
                              prompt_caching=bool(lg.get("prompt_caching", True)),
                              daily_limit_usd=float(lg.get("daily_limit_usd", 15.0)),
                              extra_sites=[str(x) for x in (lg.get("extra_sites") or [])])
    ca = raw.get("cards", {}) or {}
    cfg.cards = CardsSettings(vault_dir=os.path.expandvars(str(ca.get("vault_dir", ""))),
                              quote_window_minutes=int(ca.get("quote_window_minutes", 180)),
                              index_limit=int(ca.get("index_limit", 200)))
    r = raw.get("reports", {}) or {}
    cfg.reports = ReportSettings(**{k: v for k, v in r.items() if k in ReportSettings.__dataclass_fields__})

    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    return cfg

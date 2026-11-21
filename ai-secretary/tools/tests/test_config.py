"""Configuration: what an unset variable looks like when Hermes passes it to an MCP server."""
from secretary_tools.config import env, load_config
from secretary_tools.sheets import MemoryWorkbook
from secretary_tools.tasks.store import TaskStore


def test_unfilled_placeholders_mean_not_configured(monkeypatch, tmp_path):
    """Hermes resolves `KEY: "${KEY}"` and leaves the literal text when KEY is empty or unset."""
    cfg_file = tmp_path / "client.yaml"
    cfg_file.write_text(f"data_dir: {tmp_path / 'data'}\nyclients: {{mode: mock}}\n", encoding="utf-8")
    monkeypatch.setenv("SECRETARY_CONFIG", str(cfg_file))
    for name in ("SECRETARY_SHEET_ID", "GOOGLE_APPLICATION_CREDENTIALS", "YCLIENTS_MODE", "YCLIENTS_PARTNER_TOKEN"):
        monkeypatch.setenv(name, "${" + name + "}")
    cfg = load_config()
    assert cfg.sheet_id == "" and cfg.google_key_path == "" and cfg.yclients.mode == "mock"
    assert env("YCLIENTS_PARTNER_TOKEN") == ""

    # so the task server runs local-only instead of trying to open a sheet called "${SECRETARY_SHEET_ID}"
    store = TaskStore(cfg, MemoryWorkbook() if cfg.sheet_id else None)
    (t,) = store.add_tasks([{"text": "без таблицы"}])
    assert t.id == "T-0001" and store.sheet_status == "local-only"


def test_real_values_and_overrides(monkeypatch, tmp_path):
    cfg_file = tmp_path / "client.yaml"
    cfg_file.write_text(f"data_dir: {tmp_path / 'data'}\nsheet_id: from-yaml\nyclients: {{mode: mock}}\n", encoding="utf-8")
    monkeypatch.setenv("SECRETARY_CONFIG", str(cfg_file))
    monkeypatch.setenv("SECRETARY_SHEET_ID", "")
    monkeypatch.setenv("YCLIENTS_MODE", " Live ")
    cfg = load_config()
    assert cfg.sheet_id == "from-yaml" and cfg.yclients.mode == "live"
    monkeypatch.setenv("SECRETARY_SHEET_ID", "from-env")
    assert load_config().sheet_id == "from-env"

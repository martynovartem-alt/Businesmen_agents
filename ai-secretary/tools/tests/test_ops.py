"""Operator commands: checks that must not pass by accident, and file ownership under root."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from secretary_tools import ops
from secretary_tools.config import ClientConfig


def test_finance_check_does_not_pass_when_nothing_was_checked(tmp_path, monkeypatch):
    cfg = ClientConfig(data_dir=tmp_path)
    with pytest.raises(SystemExit) as e:                 # no locations configured
        ops.cmd_finance_refused(cfg, None)
    assert "nothing was checked" in str(e.value)
    cfg.yclients.companies = {1: "Точка"}
    monkeypatch.delenv("YCLIENTS_PARTNER_TOKEN", raising=False)
    with pytest.raises(SystemExit) as e:                 # no tokens
        ops.cmd_finance_refused(cfg, None)
    assert "nothing was checked" in str(e.value)


def test_finance_check_verdicts(tmp_path, monkeypatch):
    import httpx
    cfg = ClientConfig(data_dir=tmp_path)
    cfg.yclients.companies = {1: "Точка"}
    monkeypatch.setenv("YCLIENTS_PARTNER_TOKEN", "p")
    monkeypatch.setenv("YCLIENTS_USER_TOKEN", "u")

    def answer(status, body):
        monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(status, json=body))

    answer(403, {"success": False})
    ops.cmd_finance_refused(cfg, None)                   # every probe refused: passes, no exit
    answer(404, {"success": False})
    with pytest.raises(SystemExit, match="NOT PROVEN"):  # a wrong path proves nothing
        ops.cmd_finance_refused(cfg, None)
    answer(200, {"success": True, "data": []})
    with pytest.raises(SystemExit, match="FAIL"):
        ops.cmd_finance_refused(cfg, None)


@pytest.mark.skipif(os.geteuid() != 0, reason="needs root to change file ownership")
def test_run_as_root_the_store_file_belongs_to_the_data_owner():
    """`docker compose exec` runs as root; the DB it creates must stay writable for the assistant's user."""
    import tempfile
    tmp_path = Path(tempfile.mkdtemp(dir="/tmp"))     # pytest's tmp_path sits under a root-only folder
    os.chmod(tmp_path, 0o755)
    local = tmp_path / "local"
    local.mkdir()
    os.chown(local, 12345, 12345)
    cfg_file = local / "client.yaml"
    cfg_file.write_text(f"data_dir: {local / 'data'}\nglossary_path: {local / 'glossary.yaml'}\n", encoding="utf-8")
    os.chown(cfg_file, 12345, 12345)
    env = {**os.environ, "SECRETARY_CONFIG": str(cfg_file), "SECRETARY_SHEET_ID": "", "HOME": str(tmp_path)}
    r = subprocess.run([sys.executable, "-m", "secretary_tools.ops", "stats"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    db = local / "data" / "tasks.db"
    assert db.exists() and db.stat().st_uid == 12345 and (local / "data").stat().st_uid == 12345
    import shutil
    shutil.rmtree(tmp_path, ignore_errors=True)

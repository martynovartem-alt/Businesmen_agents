"""The container start-up hook, run outside the image with stand-ins for the commands only the image has."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
HOOK = REPO / "docker" / "cont-init.d" / "03-secretary"
SECRET = "SENTINEL-do-not-write-me-to-disk"
pytestmark = pytest.mark.skipif(not HOOK.exists(), reason="needs the repo checkout (not present inside the image)")


@pytest.fixture
def box(tmp_path):
    """Lay out what the Dockerfile copies into /opt/secretary, plus stand-ins for id/chown/s6/secretary-ops."""
    root = tmp_path / "opt-secretary"
    (root / "profile").mkdir(parents=True)
    for f in ("SOUL.md", "config.yaml", "distribution.yaml"):
        shutil.copy(REPO / f, root / "profile" / f)
    shutil.copytree(REPO / "skills", root / "profile" / "skills")
    shutil.copytree(REPO / "config", root / "config")
    shutil.copytree(REPO / "scripts", root / "scripts")
    stubs = tmp_path / "bin"
    stubs.mkdir()
    log = tmp_path / "calls.log"
    for name, body in {"id": 'echo 10000', "chown": f'echo "chown $*" >> {log}',
                       "s6-setuidgid": f'echo "as $*" >> {log}'}.items():
        (stubs / name).write_text(f"#!/bin/sh\n{body}\n")
        (stubs / name).chmod(0o755)
    home, local = tmp_path / "hermes-home", tmp_path / "local"
    home.mkdir()
    env = {"PATH": f"{stubs}:{os.environ['PATH']}", "HERMES_HOME": str(home), "SECRETARY_ROOT": str(root),
           "SECRETARY_LOCAL": str(local), "TELEGRAM_BOT_TOKEN": SECRET, "OPENROUTER_API_KEY": SECRET,
           "YCLIENTS_USER_TOKEN": SECRET, "SECRETARY_SHEET_ID": "sheet-123"}

    def run():
        return subprocess.run(["bash", str(HOOK)], env=env, capture_output=True, text=True)
    return home, local, log, run


def test_hook_installs_the_profile_and_leaves_hermes_env_alone(box):
    home, local, log, run = box
    (home / ".env").write_text("API_SERVER_KEY=generated-by-hermes-0123456789\n")     # Hermes' own start-up wrote this
    r = run()
    assert r.returncode == 0, r.stderr
    assert (home / ".env").read_text() == "API_SERVER_KEY=generated-by-hermes-0123456789\n"
    assert (home / "SOUL.md").read_text() == (REPO / "SOUL.md").read_text()
    installed = sorted(p.name for p in (home / "skills").iterdir())
    assert installed == ["creative-session", "daily-feed", "daily-results", "evening-summary", "first-run", "knowledge-cards", "legal-support", "monthly-report", "morning-plan",
                         "secretary-capture", "write-message", "yclients-reports"]
    assert (home / "scripts" / "cost_line.sh").exists() and (home / "scripts" / "legal_delivery_test.sh").exists()
    assert (local / "client.yaml").exists() and (local / "glossary.yaml").exists() and (local / "data").is_dir()
    assert "as hermes secretary-ops init-sheet" in log.read_text()        # sheet set-up runs as the assistant's user


def test_hook_writes_no_secret_to_disk(box, tmp_path):
    home, local, log, run = box
    assert run().returncode == 0
    for p in list(home.rglob("*")) + list(local.rglob("*")):
        if p.is_file():
            assert SECRET not in p.read_text(errors="ignore"), p


def test_hook_keeps_operator_edits_and_refreshes_core_skills(box):
    home, local, log, run = box
    assert run().returncode == 0
    (home / "config.yaml").write_text((home / "config.yaml").read_text() + "\n# operator tweak\n")
    (local / "glossary.yaml").write_text("terms: []\n")
    (home / "skills" / "morning-plan" / "SKILL.md").write_text("tampered by the agent")
    (home / "skills" / "agent-made").mkdir()
    assert run().returncode == 0
    assert "# operator tweak" in (home / "config.yaml").read_text()
    assert (local / "glossary.yaml").read_text() == "terms: []\n"
    assert "tampered" not in (home / "skills" / "morning-plan" / "SKILL.md").read_text()   # core skills are frozen
    assert (home / "skills" / "agent-made").is_dir()                                      # the agent's own stay

    # Hermes may rewrite the file and drop its comments: still the operator's, still kept
    (home / "config.yaml").write_text("model:\n  default: operator-choice\n")
    assert run().returncode == 0
    assert (home / "config.yaml").read_text() == "model:\n  default: operator-choice\n"


def test_hook_replaces_the_default_config_hermes_seeds_on_first_boot(box):
    home, local, log, run = box
    (home / "config.yaml").write_text("model:\n  default: hermes-seeded-default\n")
    assert run().returncode == 0
    assert "mcp_servers" in (home / "config.yaml").read_text() and (home / ".secretary-config-installed").exists()

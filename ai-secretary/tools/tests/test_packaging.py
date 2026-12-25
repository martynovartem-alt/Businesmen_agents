"""The image must hold every command the package defines and every command the config starts.

The Dockerfile links an explicit list of commands into /usr/local/bin. A tool server added to
pyproject.toml and config.yaml but not to that list is installed, tested and then missing at
run time: Hermes reports "missing executable" and the assistant quietly works without the tools.
"""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[2]


def linked_commands() -> set[str]:
    text = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
    m = re.search(r"for b in ([\w\- ]+); do", text)
    assert m, "the Dockerfile no longer links commands in a `for b in …` loop: update this test"
    return set(m.group(1).split())


def test_every_package_command_is_linked_into_the_image():
    text = (ROOT / "tools" / "pyproject.toml").read_text(encoding="utf-8")
    scripts = text.split("[project.scripts]", 1)[1].split("\n[", 1)[0]
    defined = set(re.findall(r"^([\w\-]+)\s*=", scripts, flags=re.M))
    assert defined and defined <= linked_commands(), f"not linked in docker/Dockerfile: {sorted(defined - linked_commands())}"


def test_every_server_the_config_starts_exists_in_the_image():
    servers = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))["mcp_servers"]
    for name, server in servers.items():
        command = Path(server["command"])
        assert command.parent == Path("/usr/local/bin") and command.name in linked_commands(), f"server {name}: {command}"

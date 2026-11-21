from datetime import datetime
from pathlib import Path

import pytest

from secretary_tools.config import ClientConfig
from secretary_tools.sheets import MemoryWorkbook
from secretary_tools.tasks.store import TaskStore


class FixedClockConfig(ClientConfig):
    """Config whose clock the test controls."""
    _now: datetime = datetime(2026, 12, 1, 10, 0)

    def now(self):
        return self._now.replace(tzinfo=self.tz)

    def set(self, *args):
        self._now = datetime(*args)


@pytest.fixture
def cfg(tmp_path: Path):
    c = FixedClockConfig(data_dir=tmp_path, glossary_path=tmp_path / "glossary.yaml")
    c._now = datetime(2026, 12, 1, 10, 0)  # Tuesday
    return c


@pytest.fixture
def wb():
    return MemoryWorkbook()


@pytest.fixture
def store(cfg, wb):
    return TaskStore(cfg, wb)

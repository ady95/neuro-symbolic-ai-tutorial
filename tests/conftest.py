import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "data"))

from build_db import build  # noqa: E402
from nsai.facts import connect, load_order_facts  # noqa: E402


@pytest.fixture()
def con(tmp_path):
    c = connect(build(tmp_path / "amc.db"))
    yield c
    c.close()


@pytest.fixture()
def o17(con):
    return load_order_facts(con, "O-17")
